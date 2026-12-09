package com.indiebiz.phoneagent.voice

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.ToneGenerator
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebView
import org.json.JSONObject

/** Only the selected foreground launcher document holds this port. */
internal class ConversationAudio(private val activity: Activity) {
    private val main = Handler(Looper.getMainLooper())
    private val wake = WakeListener(activity.applicationContext)
    private var port: WebMessagePort? = null
    private var tone: ToneGenerator? = null
    private var foreground = false
    private var announced = false
    private var asked = false
    private var serial = 0
    private var commandToken = 0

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
                        "chime" -> {
                            val player = tone ?: ToneGenerator(AudioManager.STREAM_MUSIC, 70).also { tone = it }
                            player.startTone(ToneGenerator.TONE_PROP_ACK, 110)
                        }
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
    fun close() { detach(); wake.close(); tone?.release(); tone = null }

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
        emit("resume")
    }

    private fun live(current: Int) = foreground && port != null && current == serial
    private fun emit(event: String, message: String? = null) {
        val data = JSONObject().put("event", event).put("token",commandToken)
        message?.let { data.put("message", it) }
        port?.postMessage(WebMessage(data.toString()))
    }

    private fun stopAudio() { serial++; wake.stop() }
    fun allowsWebMicrophone() = foreground && port != null && permitted()
    private fun fail(current: Int, message: String) {
        if (!live(current)) return
        stopAudio(); emit("error",message)
    }
    companion object { const val MICROPHONE = 1003 }
}
