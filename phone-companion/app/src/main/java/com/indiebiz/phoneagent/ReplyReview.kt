package com.indiebiz.phoneagent

import android.app.Activity
import android.app.KeyguardManager
import android.app.Notification
import android.app.RemoteInput
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.service.notification.StatusBarNotification
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.util.UUID

/** Remote clients may propose text. Only a local button can invoke the live reply action. */
object ReplyReview {
    private data class Target(val pkg: String, val title: String, val stamp: String, val until: Long)
    private data class Draft(val ticket: String, val target: Target, val body: String)
    private val targets = mutableMapOf<String, Target>()
    private val drafts = mutableMapOf<String, Draft>()
    private fun id() = UUID.randomUUID().toString().replace("-", "")
    private fun now() = SystemClock.elapsedRealtime()
    private fun receipts(ctx: Context) = ctx.getSharedPreferences("reply_receipts", Context.MODE_PRIVATE)
    private fun hash(value: String) = MessageDigest.getInstance("SHA-256")
        .digest(value.toByteArray()).joinToString("") { "%02x".format(it) }

    @Synchronized fun awaiting() = drafts.values.any { it.target.until > now() }

    @Synchronized fun clear() { targets.clear(); drafts.clear() }

    private fun action(s: StatusBarNotification) = s.notification.actions?.singleOrNull { a ->
        a.semanticAction == Notification.Action.SEMANTIC_ACTION_REPLY &&
            a.actionIntent?.creatorPackage == s.packageName &&
            a.remoteInputs?.singleOrNull { it.allowFreeFormInput } != null
    }

    private fun target(s: StatusBarNotification): Target? {
        val a = action(s) ?: return null
        val n = s.notification
        val title = n.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: return null
        if (title.isBlank() || n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return null
        val stamp = hash(JSONArray(listOf(s.key, s.user.toString(), s.postTime, n.shortcutId, n.channelId,
            title, n.extras.getCharSequence(Notification.EXTRA_TEXT)?.toString(),
            a.actionIntent.hashCode(), a.remoteInputs.map { it.resultKey })).toString())
        return Target(s.packageName, title, stamp, now() + 120_000)
    }

    private fun live(t: Target): Notification.Action {
        val service = NotificationCaptureService.live ?: error("LISTENER_OFF")
        check(t.until > now() && ControlReview.allowReply(service, t.pkg)) { "REPLY_EXPIRED" }
        val matches = service.activeNotifications.filter {
            it.packageName == t.pkg && target(it)?.stamp == t.stamp
        }
        check(ControlPolicy.canReply(now(), t.until, ControlReview.allowReply(service, t.pkg), matches.size)) {
            "NOTIFICATION_CHANGED"
        }
        return action(matches.single()) ?: error("NOTIFICATION_GONE")
    }

    @Synchronized fun call(args: JSONObject): JSONObject {
        val service = NotificationCaptureService.live ?: error("LISTENER_OFF")
        ControlReview.checkControl(service)
        check(ControlReview.strictMode()) { "PLAN_REQUIRED" }
        targets.entries.removeAll { it.value.until <= now() }
        drafts.entries.removeAll { it.value.target.until <= now() }
        val out = JSONObject().put("success", true)
        when (args.getString("action")) {
            "reply_targets" -> {
                val pkg = args.getString("package")
                check(ControlReview.allowReply(service, pkg)) { "REPLY_APP_NOT_ALLOWED" }
                val items = JSONArray()
                service.activeNotifications.filter { it.packageName == pkg }.mapNotNull { target(it) }.take(20).forEach { t ->
                    if (targets.size >= 100) targets.remove(targets.keys.first())
                    val ref = id()
                    targets[ref] = t
                    items.put(JSONObject().put("title", t.title.take(160)).put("reply_ref", ref))
                }
                out.put("items", items)
            }
            "reply_prepare" -> {
                val t = targets.remove(args.getString("reply_ref")) ?: error("REPLY_EXPIRED")
                live(t)
                val ticket = args.getString("request_id")
                val body = args.getString("text")
                check(drafts.size < 8 && drafts[ticket] == null && !receipts(service).contains(ticket)) { "DUPLICATE_REQUEST" }
                drafts[ticket] = Draft(ticket, t, body)
                out.put("state", "awaiting_owner").put("ticket", ticket)
            }
            "reply_status" -> {
                val ticket = args.getString("ticket")
                val state = if (ticket in drafts) "awaiting_owner" else receipts(service).getString(ticket, "expired_or_unknown")
                out.put("state", state).put("ticket", ticket)
            }
            else -> error("UNKNOWN_ACTION")
        }
        return out
    }

    private fun duplicateKey(d: Draft) = "duplicate_" + hash(JSONArray(listOf(d.target.pkg, d.target.title, d.body)).toString())

    @Synchronized private fun send(activity: Activity, d: Draft) {
        check(activity.hasWindowFocus() && ControlReview.reviewing &&
            !activity.getSystemService(KeyguardManager::class.java).isKeyguardLocked)
        check(drafts.remove(d.ticket) === d)
        val state = receipts(activity)
        val duplicateKey = duplicateKey(d)
        check(!ControlPolicy.duplicate(System.currentTimeMillis(), state.getLong(duplicateKey, 0L))) { "DUPLICATE_SUSPECTED" }
        val a = live(d.target)
        val input = a.remoteInputs.single { it.allowFreeFormInput }
        val intent = Intent()
        RemoteInput.addResultsToIntent(arrayOf(input), intent, Bundle().apply { putCharSequence(input.resultKey, d.body) })
        check(state.edit().putString(d.ticket, "unknown").putLong(duplicateKey, System.currentTimeMillis()).commit())
        check(live(d.target).actionIntent == a.actionIntent)
        a.actionIntent.send(activity, 0, intent)
        state.edit().putString(d.ticket, "submitted_to_app").commit()
    }

    @Synchronized fun render(activity: Activity, root: LinearLayout) {
        drafts.values.filter { it.target.until > now() }.forEach { d ->
            root.addView(TextView(activity).apply {
                text = "\n알림 답장 검토\n앱 " + d.target.pkg + "\n대화 " + d.target.title + "\n본문\n" + d.body
                textSize = 17f
            })
            root.addView(Button(activity).apply {
                text = "위 대화에 한 번 전송"
                filterTouchesWhenObscured = true
                setOnClickListener {
                    isEnabled = false
                    val result = runCatching { send(activity, d) }
                    text = if (result.isSuccess) "앱에 전달함 · 수신 미확인" else "중단 · 알림과 전송 여부 확인"
                }
            })
            root.addView(Button(activity).apply {
                text = "거절"
                filterTouchesWhenObscured = true
                setOnClickListener {
                    synchronized(ReplyReview) {
                        if (drafts.remove(d.ticket) != null) receipts(activity).edit().putString(d.ticket, "denied").commit()
                    }
                    activity.recreate()
                }
            })
        }
    }
}
