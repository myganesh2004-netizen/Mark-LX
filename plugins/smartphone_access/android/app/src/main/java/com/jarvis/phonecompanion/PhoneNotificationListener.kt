package com.jarvis.phonecompanion

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.app.RemoteInput
import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import java.util.concurrent.ConcurrentHashMap

class PhoneNotificationListener : NotificationListenerService() {
    override fun onListenerConnected() {
        super.onListenerConnected()
        activeNotifications?.forEach { remember(it) }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) = remember(sbn)

    override fun onNotificationRemoved(sbn: StatusBarNotification) {
        notifications.remove(sbn.key)
        replyActions.remove(sbn.key)
        lastAutoReplyAt.remove(sbn.key)
    }

    private fun remember(sbn: StatusBarNotification) {
        val extras = sbn.notification.extras
        val title = extras.getCharSequence("android.title")?.toString().orEmpty().take(160)
        val body = (extras.getCharSequence("android.bigText") ?: extras.getCharSequence("android.text"))
            ?.toString().orEmpty().take(500)
        notifications[sbn.key] = mapOf(
            "key" to sbn.key.take(256), "app" to sbn.packageName.take(120), "title" to title,
            "text" to body, "posted_at" to sbn.postTime
        )
        val action = sbn.notification.actions?.firstOrNull { !it.remoteInputs.isNullOrEmpty() && it.actionIntent != null }
        if (action != null) replyActions[sbn.key] = action else replyActions.remove(sbn.key)
        if (action != null && sbn.packageName != packageName) autoReplyIfBusy(sbn, action)
    }

    private fun autoReplyIfBusy(sbn: StatusBarNotification, action: android.app.Notification.Action) {
        val prefs = getSharedPreferences("phone_preferences", MODE_PRIVATE)
        if (!prefs.getBoolean("busy_mode", false)) return
        val message = prefs.getString("busy_reply", DEFAULT_BUSY_REPLY).orEmpty().take(500)
        if (message.isBlank()) return
        val now = SystemClock.elapsedRealtime()
        val prior = lastAutoReplyAt[sbn.key]
        if (prior != null && now - prior < 30_000) return
        val remoteInputs = action.remoteInputs?.filter { it.allowFreeFormInput }.orEmpty()
        if (remoteInputs.isEmpty()) return
        val results = Bundle()
        remoteInputs.forEach { results.putCharSequence(it.resultKey, message) }
        val replyIntent = Intent()
        RemoteInput.addResultsToIntent(remoteInputs.toTypedArray(), replyIntent, results)
        try {
            action.actionIntent.send(this, 0, replyIntent)
            lastAutoReplyAt[sbn.key] = now
        } catch (_: Exception) { }
    }

    companion object {
        val notifications = ConcurrentHashMap<String, Map<String, Any>>()
        private val replyActions = ConcurrentHashMap<String, android.app.Notification.Action>()
        private val lastAutoReplyAt = ConcurrentHashMap<String, Long>()
        private const val DEFAULT_BUSY_REPLY = "I'm busy right now. I'll let Sir know you called."

        fun replyToNotification(context: android.content.Context, key: String, message: String): Boolean {
            val action = replyActions[key] ?: return false
            val inputs = action.remoteInputs ?: return false
            if (inputs.isEmpty()) return false
            val fillIn = Intent()
            val results = Bundle()
            inputs.forEach { input -> results.putCharSequence(input.resultKey, message) }
            RemoteInput.addResultsToIntent(inputs, fillIn, results)
            return try { action.actionIntent.send(context, 0, fillIn); true }
            catch (_: Exception) { false }
        }
    }
}
