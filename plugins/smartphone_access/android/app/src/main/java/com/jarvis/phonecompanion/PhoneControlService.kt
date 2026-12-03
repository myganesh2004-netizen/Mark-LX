package com.jarvis.phonecompanion

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.accessibility.AccessibilityNodeInfo
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Optional user-enabled bridge for direct screen gestures and focused text entry. */
class PhoneControlService : AccessibilityService() {
    override fun onServiceConnected() {
        super.onServiceConnected()
        activeService = this
    }

    override fun onAccessibilityEvent(event: android.view.accessibility.AccessibilityEvent?) = Unit
    override fun onInterrupt() = Unit

    override fun onDestroy() {
        if (activeService === this) activeService = null
        super.onDestroy()
    }

    private fun execute(action: String, args: org.json.JSONObject): String {
        val accepted = AtomicBoolean(false)
        val completed = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post {
            try {
                accepted.set(when (action) {
                    "tap", "swipe" -> {
                        val metrics = resources.displayMetrics
                        val x = args.optInt("x", -1); val y = args.optInt("y", -1)
                        require(x in 0 until metrics.widthPixels && y in 0 until metrics.heightPixels) { "Touch point is outside the phone display" }
                        val x2 = args.optInt("x2", x); val y2 = args.optInt("y2", y)
                        if (action == "swipe") require(x2 in 0 until metrics.widthPixels && y2 in 0 until metrics.heightPixels) {
                            "Swipe endpoint is outside the phone display"
                        }
                        val path = Path().apply {
                            moveTo(x.toFloat(), y.toFloat())
                            if (action == "swipe") lineTo(x2.toFloat(), y2.toFloat())
                        }
                        val duration = if (action == "tap") 80L else args.optLong("duration_ms", 400L).coerceIn(100L, 1500L)
                        dispatchGesture(GestureDescription.Builder().addStroke(
                            GestureDescription.StrokeDescription(path, 0, duration)
                        ).build(), null, null)
                    }
                    "type_text" -> {
                        val text = args.optString("text").take(2000)
                        val node = rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                        if (node == null) false else {
                            val values = Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text) }
                            node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, values)
                        }
                    }
                    "press_back" -> performGlobalAction(GLOBAL_ACTION_BACK)
                    "press_home" -> performGlobalAction(GLOBAL_ACTION_HOME)
                    "open_notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
                    else -> false
                })
            } catch (_: Exception) { accepted.set(false) }
            finally { completed.countDown() }
        }
        if (!completed.await(2, TimeUnit.SECONDS)) throw IllegalStateException("Phone control timed out")
        if (!accepted.get()) throw IllegalStateException("The accessibility action was not accepted")
        return when (action) {
            "tap", "swipe" -> "Phone gesture dispatched."
            "type_text" -> "Text entered in the focused phone field."
            else -> "Phone navigation action completed."
        }
    }

    companion object {
        @Volatile private var activeService: PhoneControlService? = null

        fun isEnabled(): Boolean = activeService != null
        fun perform(action: String, args: org.json.JSONObject): String =
            (activeService ?: throw SecurityException("Enable JARVIS Phone Control in Android Accessibility settings first"))
                .execute(action, args)
    }
}
