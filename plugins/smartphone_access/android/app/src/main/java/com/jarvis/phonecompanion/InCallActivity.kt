package com.jarvis.phonecompanion

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView

/** Incoming and ongoing call screen for the explicit default-dialer role. */
class InCallActivity : Activity() {
    private lateinit var stateLabel: TextView
    private lateinit var numberLabel: TextView
    private lateinit var answerButton: Button
    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) { refreshCallUi() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        window.statusBarColor = android.graphics.Color.rgb(9, 6, 5)
        window.navigationBarColor = android.graphics.Color.rgb(9, 6, 5)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            setPadding(dp(24), dp(24), dp(24), dp(24)); setBackgroundColor(android.graphics.Color.rgb(9, 6, 5))
        }
        root.addView(TextView(this).apply {
            text = "JARVIS PHONE"; textSize = 14f; letterSpacing = .13f
            setTextColor(android.graphics.Color.rgb(255, 178, 63)); gravity = Gravity.CENTER
        }, LinearLayout.LayoutParams(-1, dp(50)))
        numberLabel = TextView(this).apply {
            textSize = 25f; gravity = Gravity.CENTER; setTextColor(android.graphics.Color.WHITE)
        }
        root.addView(numberLabel, LinearLayout.LayoutParams(-1, dp(75)))
        stateLabel = TextView(this).apply {
            textSize = 14f; gravity = Gravity.CENTER; setTextColor(android.graphics.Color.rgb(255, 211, 110))
        }
        root.addView(stateLabel, LinearLayout.LayoutParams(-1, dp(50)))
        answerButton = Button(this).apply {
            text = "ANSWER"; setOnClickListener { PhoneInCallService.answerCurrentCall(); refreshCallUi() }
        }
        root.addView(answerButton, LinearLayout.LayoutParams(-1, dp(58)).apply { topMargin = dp(12) })
        root.addView(Button(this).apply {
            text = "END CALL"; setOnClickListener { PhoneInCallService.endCurrentCall(); finish() }
        }, LinearLayout.LayoutParams(-1, dp(54)).apply { topMargin = dp(10) })
        root.addView(TextView(this).apply {
            text = "Busy Mode uses your saved reply when enabled."
            textSize = 11f; gravity = Gravity.CENTER; setTextColor(android.graphics.Color.rgb(177, 151, 119))
        }, LinearLayout.LayoutParams(-1, dp(56)))
        setContentView(root)
        handleCallIntent(intent)
        refreshCallUi()
    }

    override fun onStart() {
        super.onStart()
        val filter = IntentFilter(PhoneInCallService.ACTION_CALL_STATE)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(receiver, filter, RECEIVER_NOT_EXPORTED) else registerReceiver(receiver, filter)
        refreshCallUi()
    }

    override fun onStop() {
        try { unregisterReceiver(receiver) } catch (_: Exception) { }
        super.onStop()
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent); handleCallIntent(intent); refreshCallUi() }

    private fun handleCallIntent(intent: Intent?) {
        when (intent?.action) {
            ACTION_ANSWER -> PhoneInCallService.answerCurrentCall()
            ACTION_DECLINE -> { PhoneInCallService.endCurrentCall(); finish() }
        }
    }

    private fun refreshCallUi() {
        if (!::stateLabel.isInitialized) return
        val call = PhoneInCallService.currentCall()
        if (call == null) { finish(); return }
        numberLabel.text = call.details.handle?.schemeSpecificPart ?: "Unknown caller"
        stateLabel.text = when (call.state) {
            android.telecom.Call.STATE_RINGING -> "Incoming call"
            android.telecom.Call.STATE_DIALING -> "Calling…"
            android.telecom.Call.STATE_ACTIVE -> "Call connected"
            android.telecom.Call.STATE_HOLDING -> "Call on hold"
            else -> "Call status ${call.state}"
        }
        answerButton.visibility = if (call.state == android.telecom.Call.STATE_RINGING) android.view.View.VISIBLE else android.view.View.GONE
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    companion object {
        const val ACTION_ANSWER = "com.jarvis.phonecompanion.ANSWER_CALL"
        const val ACTION_DECLINE = "com.jarvis.phonecompanion.DECLINE_CALL"
    }
}
