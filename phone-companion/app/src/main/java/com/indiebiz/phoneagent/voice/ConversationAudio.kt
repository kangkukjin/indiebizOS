package com.indiebiz.phoneagent.voice

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.ToneGenerator
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebView
import org.json.JSONObject
import java.util.Locale

/** Only the selected foreground launcher document holds this port. */
internal class ConversationAudio(private val activity: Activity) {
    private val main = Handler(Looper.getMainLooper())
    private val wake = WakeListener(activity.applicationContext)
    private var port: WebMessagePort? = null
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var tone: ToneGenerator? = null
    private var foreground = false
    private var announced = false
    private var asked = false
    private var serial = 0
    private var commandToken = 0
    private var failures = 0
    private var watchdog: Runnable? = null

    fun attach(web: WebView) {
        detach()
        val channels = web.createWebMessageChannel()
        port = channels[0]
        channels[0].setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
            override fun onMessage(source: WebMessagePort, message: WebMessage) {
                if (source !== port || !foreground || !permitted()) return
                val request = try { JSONObject(message.data ?: return) } catch (_: Exception) { return }
                stopAudio()
                commandToken = request.optInt("token")
                val current = serial
                try {
                    when (request.optString("op")) {
                        "wake" -> wake.start { error -> main.post {
                            if (live(current)) emit(if (error == null) "detected" else "error", error)
                        } }
                        "listen" -> listen(current, request.optBoolean("chime"))
                        "speak" -> speak(current, request.getString("text"))
                    }
                } catch (e: Exception) { fail(current, e.localizedMessage ?: "음성 장치 오류") }
            }
        })
        web.postWebMessage(WebMessage("indiebiz-phone-voice", arrayOf(channels[1])), Uri.parse("http://127.0.0.1:8765"))
        if (foreground) activate()
    }

    fun resume() { foreground = true; if (port != null) activate() }
    fun pause() { foreground = false; announced = false; emit("pause"); stopAudio() }
    fun detach() { stopAudio(); port?.close(); port = null; asked = false; announced = false }
    fun close() { detach(); wake.close(); tts?.shutdown(); tts = null; tone?.release(); tone = null }

    fun permissionResult() { if (foreground && port != null) activate() }
    private fun permitted() = activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    private fun activate() {
        if (!permitted()) {
            if (!asked) {
                asked = true
                activity.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MICROPHONE)
            } else emit("unavailable","앱 설정에서 마이크를 허용해 주세요.")
            return
        }
        if (announced) return
        announced = true
        if (tts == null) initSpeech()
        failures = 0
        emit("resume")
    }

    private fun live(current: Int) = foreground && port != null && current == serial
    private fun emit(event: String, message: String? = null, text: String? = null) {
        val data = JSONObject().put("event", event).put("token",commandToken)
        message?.let { data.put("message", it) }; text?.let { data.put("text", it) }
        port?.postMessage(WebMessage(data.toString()))
    }

    private fun stopRecognition() {
        watchdog?.let(main::removeCallbacks); watchdog = null
        recognizer?.let { it.cancel(); it.destroy() }; recognizer = null
    }
    private fun stopAudio() {
        serial++; wake.stop(); stopRecognition(); tts?.stop()
    }
    private fun fail(current: Int, message: String) {
        if (!live(current)) return
        stopAudio(); emit("error",message)
    }
    private fun guard(current: Int, milliseconds: Long, message: String) {
        watchdog?.let(main::removeCallbacks)
        watchdog = Runnable { fail(current, message) }.also { main.postDelayed(it,milliseconds) }
    }

    private fun listen(current: Int, chime: Boolean) {
        check(SpeechRecognizer.isRecognitionAvailable(activity)) { "한국어 음성 인식 서비스를 설치하거나 활성화해 주세요." }
        val sr = SpeechRecognizer.createSpeechRecognizer(activity)
        recognizer = sr
        fun active() = live(current) && recognizer === sr
        fun finish(event: String, value: String? = null) {
            if (!active()) return
            recognizer = null
            watchdog?.let(main::removeCallbacks); watchdog = null
            sr.destroy(); emit(event, text = value)
        }
        sr.setRecognitionListener(object : RecognitionListener {
            private var inSpeech = false
            private var lastActivity = 0L
            override fun onReadyForSpeech(params: Bundle?) {
                if (!active()) return
                if (chime) {
                    val player = tone ?: ToneGenerator(AudioManager.STREAM_MUSIC, 70).also { tone = it }
                    player.startTone(ToneGenerator.TONE_PROP_ACK, 110)
                }
                guard(current, 40000, "받아쓰기 응답 시간이 지났습니다.")
                emit("ready")
            }
            override fun onBeginningOfSpeech() {
                if (!active()) return
                inSpeech = true
                guard(current,120000,"받아쓰기 시간이 지났습니다.")
                emit("speech")
            }
            override fun onEndOfSpeech() {
                if (!active()) return
                inSpeech = false
                guard(current,15000,"음성 인식 결과를 받지 못했습니다.")
                emit("speechEnd")
            }
            override fun onResults(results: Bundle?) {
                val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                failures = 0
                finish(if (text.isEmpty()) "empty" else "result", text)
            }
            override fun onError(error: Int) {
                if (!active()) return
                when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> { failures = 0; finish("empty") }
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> if (++failures <= 3) finish("empty") else fail(current,"마이크가 사용 중입니다.")
                    else -> fail(current,"한국어 음성 인식 오류 ($error). 앱 권한과 음성 서비스 설정을 확인해 주세요.")
                }
            }
            override fun onRmsChanged(rmsdB: Float) {
                val now = android.os.SystemClock.elapsedRealtime()
                if (active() && inSpeech && rmsdB > 3 && now - lastActivity >= 1000) {
                    lastActivity = now
                    emit("speech")
                }
            }
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onPartialResults(results: Bundle?) {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        guard(current,10000,"마이크가 준비되지 않았습니다.")
        sr.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        })
    }

    private fun initSpeech() {
        tts = TextToSpeech(activity.applicationContext) { status ->
            main.post { ttsReady = status == TextToSpeech.SUCCESS && (tts?.setLanguage(Locale.KOREAN) ?: -1) >= 0 }
        }
        tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) {}
            override fun onDone(id: String?) = completed(id, true)
            @Deprecated("Android callback")
            override fun onError(id: String?) = completed(id, false)
            private fun completed(id: String?, ok: Boolean) {
                main.post {
                    if (id?.toIntOrNull() == serial && live(serial)) {
                        watchdog?.let(main::removeCallbacks); watchdog = null
                        if (ok) emit("done") else fail(serial,"답변을 읽지 못했습니다. 한국어 TTS 설정을 확인해 주세요.")
                    }
                }
            }
        })
    }
    private fun speak(current: Int, text: String) {
        check(ttsReady) { "답변이 화면에 저장됐습니다. 한국어 TTS 음성을 설치하거나 활성화해 주세요." }
        guard(current,90000,"답변 낭독 완료를 확인하지 못했습니다.")
        check(tts?.speak(text.take(400), TextToSpeech.QUEUE_FLUSH, null, current.toString()) == TextToSpeech.SUCCESS) {
            "음성 출력을 시작할 수 없습니다."
        }
    }
    companion object { const val MICROPHONE = 1003 }
}
