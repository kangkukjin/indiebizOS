package com.indiebiz.phoneagent.voice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.sqrt

/** Only the foreground keyword spotter sees idle audio. The rolling PCM buffer stays in memory. */
internal class WakeListener(private val context: Context) {
    private val worker = Executors.newSingleThreadExecutor()
    private var listening: AtomicBoolean? = null
    private var model: OrtSession? = null // worker-owned
    private val environment by lazy { OrtEnvironment.getEnvironment() }

    fun start(finished: (String?) -> Unit) {
        stop()
        val active = AtomicBoolean(true)
        listening = active
        worker.execute {
            val error = try {
                if (active.get()) capture(active)
                null
            } catch (e: Exception) {
                "호출 대기를 시작할 수 없습니다 · ${e.localizedMessage}"
            }
            // capture has already released the microphone before the dictation service starts.
            if (active.get()) finished(error)
        }
    }

    @SuppressLint("MissingPermission")
    private fun capture(active: AtomicBoolean) {
        val classifier = model ?: OrtSession.SessionOptions().use { options ->
            options.setIntraOpNumThreads(2)
            context.assets.open("voice/baduga.onnx").use { environment.createSession(it.readBytes(), options) }
        }.also { model = it }
        if (!active.get()) return
        val minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        require(minimum > 0) { "16 kHz 마이크를 사용할 수 없습니다" }
        val recorder = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, 16000,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, 12800))
        try {
            check(recorder.state == AudioRecord.STATE_INITIALIZED) { "마이크 초기화 실패" }
            recorder.startRecording()
            check(recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "마이크 사용 중" }
            val segment = WakeSegment()
            val chunk = ShortArray(320) // 20 ms at 16 kHz
            while (active.get()) {
                var count = 0
                while (active.get() && count < chunk.size) {
                    val n = recorder.read(chunk, count, chunk.size - count)
                    check(n > 0) { "마이크 읽기 오류 ($n)" }
                    count += n
                }
                if (active.get() && segment.accept(chunk) && segment.matches { window ->
                    OnnxTensor.createTensor(environment, FloatBuffer.wrap(window), longArrayOf(1, 19200)).use { input ->
                        classifier.run(mapOf("mel/input" to input)).use { result ->
                            (result[0] as OnnxTensor).floatBuffer.get(0) >= 1.0f
                        }
                    }
                }) return
            }
        } finally {
            try { if (recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) recorder.stop() }
            finally { recorder.release() }
        }
    }

    fun stop() { listening?.set(false); listening = null }
    fun close() {
        stop()
        worker.execute { model?.close(); model = null }
        worker.shutdown()
    }
}

/** Score a short, completed utterance. Silence and uninterrupted room noise need no neural inference. */
internal class WakeSegment {
    private val ring = FloatArray(22400)
    private var cursor = 0
    private var frames = 0
    private var quiet = 0
    private var floor = 55.0
    private var peak = 0.0

    fun accept(chunk: ShortArray): Boolean {
        var power = 0.0
        for (sample in chunk) {
            ring[cursor] = sample.toFloat()
            cursor = (cursor + 1) % ring.size
            power += sample.toDouble() * sample
        }
        val rms = sqrt(power / chunk.size)
        if (frames == 0) {
            if (rms < maxOf(110.0, 3 * floor)) {
                floor = .95 * floor + .05 * minOf(rms, 350.0)
                return false
            }
            peak = rms
        }
        frames++
        peak = maxOf(peak, rms)
        // A sustained change in ambient level (e.g. a fan) must not lock the listener in speech.
        if (frames > 100) floor += .02 * (minOf(rms, 1500.0) - floor)
        quiet = if (rms < maxOf(75.0, 1.7 * floor, peak * .04)) quiet + 1 else 0
        if (quiet < 12) return false
        val length = frames - quiet
        frames = 0
        quiet = 0
        return length in 6..95
    }

    fun matches(score: (FloatArray) -> Boolean): Boolean {
        val window = FloatArray(19200)
        var previous = false
        for (back in intArrayOf(3200, 1600, 0)) {
            val start = (cursor + ring.size - window.size - back) % ring.size
            val first = minOf(window.size, ring.size - start)
            ring.copyInto(window, 0, start, start + first)
            ring.copyInto(window, first, 0, window.size - first)
            val hit = score(window)
            if (previous && hit) return true
            previous = hit
        }
        return false
    }
}
