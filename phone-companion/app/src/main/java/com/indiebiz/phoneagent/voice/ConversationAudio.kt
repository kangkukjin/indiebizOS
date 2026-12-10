package com.indiebiz.phoneagent.voice

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.ToneGenerator
import android.net.Uri
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebView
import org.json.JSONObject

/**
 * 대화 모드 런처 문서와 앱 사이의 통로. 앞에 떠 있는 그 문서만 포트를 갖는다.
 * 음성대화는 화면의 '대화 시작' 버튼으로 시작하고(호출어 없음), 여기서는 마이크 권한을 받고
 * 화면을 떠나면 알리며, 연결되면 시작음을 낸다.
 */
internal class ConversationAudio(private val activity: Activity) {
    private var port: WebMessagePort? = null
    private var tone: ToneGenerator? = null
    private var foreground = false
    private var announced = false
    private var asked = false

    fun attach(web: WebView) {
        detach()
        val channels = web.createWebMessageChannel()
        port = channels[0]
        channels[0].setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
            override fun onMessage(source: WebMessagePort, message: WebMessage) {
                if (source !== port || !foreground) return
                val request = try { JSONObject(message.data ?: return) } catch (_: Exception) { return }
                if (request.optString("op") != "chime") return
                try {
                    val player = tone ?: ToneGenerator(AudioManager.STREAM_MUSIC, 70).also { tone = it }
                    player.startTone(ToneGenerator.TONE_PROP_ACK, 110)
                } catch (_: Exception) { /* 시작음은 없어도 대화는 된다 */ }
            }
        })
        web.postWebMessage(WebMessage("indiebiz-phone-voice", arrayOf(channels[1])), Uri.parse("http://127.0.0.1:8765"))
        if (foreground) activate()
    }

    fun resume() { foreground = true; if (port != null) activate() }
    fun pause() { foreground = false; announced = false; emit("pause") }
    fun detach() { port?.close(); port = null; asked = false; announced = false }
    fun close() { detach(); tone?.release(); tone = null }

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

    private fun emit(event: String, message: String? = null) {
        val data = JSONObject().put("event", event)
        message?.let { data.put("message", it) }
        port?.postMessage(WebMessage(data.toString()))
    }

    fun allowsWebMicrophone() = foreground && port != null && permitted()
    companion object { const val MICROPHONE = 1003 }
}
