package com.indiebiz.phoneagent

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.app.KeyguardManager
import android.content.Context
import android.os.Bundle
import android.os.SystemClock
import android.view.WindowManager
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject

/** Pure rules also exercised on the host JVM. */
internal object ControlPolicy {
    fun routeKey(digest: String, version: Long, languages: String) = "$digest:$version:$languages"

    // Only a narrow, unfocused system handle at the display edge can coexist
    // with a full app window. The input guard still checks target occlusion.
    fun edgeHandle(focused: Boolean, atEdge: Boolean, width: Int, height: Int, density: Float) =
        !focused && atEdge && width > 0 && width <= 20 * density &&
            height >= 3 * width && height <= 128 * density

    fun writable(action: String, limit: Int) =
        action == "app_launch" || action == "tap" || action == "ui_read_list" && limit > 0

    fun canUse(pkg: String, write: Boolean, blocked: Boolean, readable: Set<String>, writable: Set<String>) =
        !blocked && pkg.isNotBlank() && (pkg in writable || !write && pkg in readable)

    fun canReply(now: Long, until: Long, allowed: Boolean, matches: Int) =
        allowed && now < until && matches == 1

    fun duplicate(now: Long, previous: Long) = previous > 0 && now - previous <= 60_000L
}

/** No remote operation grants permission. The owner reviews the exact route on the device. */
object ControlReview {
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("control_review", Context.MODE_PRIVATE)
    private fun packages(ctx: Context, key: String) = prefs(ctx).getString(key, "").orEmpty()
        .split(',', '\n', ' ').filter { it.isNotBlank() }.toSet()

    @Volatile var reviewing = false
    @Volatile var current: String? = null
        private set
    @Volatile private var cancelled = false
    @Volatile private var authorizedTap = false
    @Volatile private var strict = false
    @Volatile private var humanUntil = 0L
    @Volatile private var pending: Pair<String, String>? = null
    @Volatile private var pendingUntil = 0L
    private const val NOTICE = 18114

    private fun show(ctx: Context, message: String) {
        // The system notification contains no screen, account or message contents.
        runCatching {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            val channel = "indiebiz_control"
            nm.createNotificationChannel(NotificationChannel(channel, "AI 제어 관리", NotificationManager.IMPORTANCE_LOW))
            val open = PendingIntent.getActivity(ctx, NOTICE, Intent(ctx, ControlReviewActivity::class.java),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val note = Notification.Builder(ctx, channel).setContentTitle("IndieBiz AI 제어")
                .setContentText(message).setContentIntent(open).setAutoCancel(true).setTimeoutAfter(300_000)
                .setSmallIcon(android.R.drawable.ic_dialog_info).build()
            nm.notify(NOTICE, note)
        }
    }

    fun paused(ctx: Context) = prefs(ctx).getBoolean("paused", false)
    fun allowReply(ctx: Context, pkg: String) = !paused(ctx) && !blocked(ctx, pkg) && pkg in packages(ctx, "reply")
    fun active(id: String) = current == id && !cancelled && !reviewing
    fun strictMode() = strict
    fun approved() = authorizedTap && !cancelled && current != null
    fun blocked(ctx: Context, pkg: String) = pkg in packages(ctx, "blocked") ||
        pkg == ctx.packageName || pkg == "com.android.permissioncontroller" ||
        pkg == "com.google.android.permissioncontroller" || pkg == "com.android.packageinstaller"

    @Synchronized fun takeover() {
        cancelled = true
        humanUntil = SystemClock.elapsedRealtime() + 1500
    }

    @Synchronized fun begin(ctx: Context, id: String, request: JSONObject, digest: String): String {
        if (paused(ctx) || reviewing) return "CONTROL_PAUSED"
        if (SystemClock.elapsedRealtime() < humanUntil || current != null) return "SCREEN_BUSY"
        if (ctx.getSystemService(KeyguardManager::class.java).isKeyguardLocked) return "DEVICE_LOCKED"
        val steps = request.optJSONArray("steps") ?: JSONArray().put(request)
        var tap = false
        var routePkg = ""
        for (i in 0 until steps.length()) {
            val step = steps.getJSONObject(i)
            val action = step.getString("action")
            if (action.startsWith("reply_")) continue
            val pkg = (step.optJSONObject("target") ?: step.optJSONObject("until") ?: step).optString("package")
            if (pkg.isNotBlank() && blocked(ctx, pkg)) return "PROTECTED_APP"
            if (digest.isBlank()) continue
            val write = ControlPolicy.writable(action, step.optInt("max_scrolls", 5))
            if (pkg.isNotBlank() && !allowed(ctx, pkg, write)) return "APP_NOT_ALLOWED: 폰의 AI 제어 관리에서 허용하세요."
            if (action == "tap") { tap = true; routePkg = pkg }
        }
        if (tap) {
            val version = ctx.packageManager.getPackageInfo(routePkg, 0).lastUpdateTime
            val key = ControlPolicy.routeKey(digest, version, ctx.resources.configuration.locales.toLanguageTags())
            if (prefs(ctx).getString("route", null) != key) {
                pending = key to request.toString(2)
                pendingUntil = SystemClock.elapsedRealtime() + 300_000L
                show(ctx, "자동 조작 경로 검토 대기")
                return "ROUTE_REVIEW_REQUIRED: 폰에서 경로를 검토한 후 같은 계획을 새로 요청하세요."
            }
        }
        current = id
        cancelled = false
        strict = digest.isNotBlank()
        authorizedTap = tap
        if (strict) show(ctx, "작업 " + id.take(8) + " 진행 중 · 눌러서 중지 및 관리")
        return "ok"
    }

    fun allowed(ctx: Context, pkg: String, write: Boolean) =
        ControlPolicy.canUse(pkg, write, blocked(ctx, pkg), packages(ctx, "read"), packages(ctx, "write"))

    @Synchronized fun finish(ctx: Context, id: String) {
        if (current != id) return
        if (strict) {
            if (ReplyReview.awaiting()) show(ctx, "알림 답장 검토 대기")
            else runCatching { ctx.getSystemService(NotificationManager::class.java).cancel(NOTICE) }
        }
        current = null
        strict = false
        authorizedTap = false
        cancelled = false
    }

    fun checkControl(ctx: Context) {
        check(!reviewing && !paused(ctx) && (current == null || !cancelled)) { "CONTROL_PAUSED" }
    }

    fun render(activity: Activity, root: LinearLayout) {
        val store = prefs(activity)
        fun label(msg: String) = root.addView(TextView(activity).apply { text = msg; textSize = 16f })
        fun button(msg: String, run: () -> Unit) = root.addView(Button(activity).apply {
            text = msg
            filterTouchesWhenObscured = true
            setOnClickListener { run() }
        })
        label("AI 제어 관리\n" + (current?.let { "중지 요청한 작업 " + it.take(8) } ?: "실행 중인 화면 작업 없음"))
        val stopped = paused(activity)
        button(if (stopped) "제어 재개" else "화면 제어·답장 일시정지") {
            check(store.edit().putBoolean("paused", !stopped).commit())
            if (!stopped) { takeover(); ReplyReview.clear() }
            activity.recreate()
        }
        label("새 화면 기능에 허용할 앱 패키지명을 쉼표로 구분하세요. 차단 목록은 허용보다 우선합니다.")
        val fields = listOf("read" to "화면 조회", "write" to "조회·실행·스크롤·승인 경로",
            "reply" to "알림 답장 후보", "blocked" to "보호 앱").associate { (key, name) ->
            label(name)
            val field = EditText(activity).apply {
                hint = "예: com.example.shop"
                setText(store.getString(key, ""))
            }
            root.addView(field)
            key to field
        }
        button("허용 목록 저장 · 경로 승인 초기화") {
            val edit = store.edit().remove("route")
            fields.forEach { (key, field) -> edit.putString(key, field.text.toString()) }
            check(edit.commit())
            ReplyReview.clear()
            activity.recreate()
        }
        val review = pending
        if (review != null && !stopped && pendingUntil > SystemClock.elapsedRealtime()) {
            label("승인 대기 경로\n결제·전송·삭제 등 외부 변경이 포함된 경로는 승인하지 마세요.\n" + review.second)
            button("이 앱 판본에서 이 경로 허용") {
                if (pending == review && pendingUntil > SystemClock.elapsedRealtime()) {
                    check(store.edit().putString("route", review.first).commit())
                    pending = null
                }
                activity.recreate()
            }
            button("경로 거절") { pending = null; activity.recreate() }
        }
        if (!stopped) ReplyReview.render(activity, root)
    }
}

class ControlReviewActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(36, 48, 36, 48) }
        setContentView(ScrollView(this).apply { addView(root) })
        ControlReview.render(this, root)
    }

    override fun onStart() {
        super.onStart()
        ControlReview.reviewing = true
        ControlReview.takeover()
    }

    override fun onStop() { ControlReview.reviewing = false; super.onStop() }
}
