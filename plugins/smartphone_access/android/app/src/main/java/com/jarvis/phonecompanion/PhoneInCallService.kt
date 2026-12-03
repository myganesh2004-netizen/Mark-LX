package com.jarvis.phonecompanion

import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Person
import android.speech.tts.TextToSpeech
import android.telecom.Call
import android.telecom.CallAudioState
import android.telecom.CallEndpoint
import android.telecom.InCallService
import android.telecom.VideoProfile
import android.media.AudioAttributes
import java.util.Collections
import java.util.Locale

/** Default dialer call controller and Busy Mode voice response. */
class PhoneInCallService : InCallService() {
    private val calls = Collections.synchronizedList(mutableListOf<Call>())
    private val busyAnswered = Collections.synchronizedSet(mutableSetOf<Call>())
    private val spoken = Collections.synchronizedSet(mutableSetOf<Call>())
    private val mainHandler = Handler(Looper.getMainLooper())
    private var speech: TextToSpeech? = null
    private var speechReady = false
    private var availableEndpoints: List<CallEndpoint> = emptyList()

    private val callback = object : Call.Callback() {
        override fun onStateChanged(call: Call, state: Int) {
            publishCallState(call, state)
            if (state != Call.STATE_RINGING) cancelIncomingNotification(call)
            if (state == Call.STATE_ACTIVE && busyAnswered.contains(call)) {
                routeToSpeaker()
                mainHandler.postDelayed({ speakBusyReply(call) }, 900)
            }
            if (state == Call.STATE_DISCONNECTED) mainHandler.postDelayed({ showCallUi() }, 150)
        }
    }

    override fun onCallAdded(call: Call) {
        super.onCallAdded(call)
        calls.add(call)
        call.registerCallback(callback, mainHandler)
        publishCallState(call, call.state)
        showCallUi()
        if (call.state == Call.STATE_RINGING) showIncomingCallNotification(call)
        val busy = getSharedPreferences("phone_preferences", MODE_PRIVATE).getBoolean("busy_mode", false)
        if (busy && call.state == Call.STATE_RINGING && call.details.callDirection == Call.Details.DIRECTION_INCOMING) {
            busyAnswered.add(call)
            try { call.answer(VideoProfile.STATE_AUDIO_ONLY) }
            catch (_: Exception) { busyAnswered.remove(call) }
        }
    }

    override fun onCallRemoved(call: Call) {
        try { call.unregisterCallback(callback) } catch (_: Exception) { }
        calls.remove(call)
        busyAnswered.remove(call)
        spoken.remove(call)
        cancelIncomingNotification(call)
        publishCallState(call, Call.STATE_DISCONNECTED)
        if (calls.isEmpty()) {
            speech?.stop()
            speech?.shutdown()
            speech = null
            speechReady = false
        }
        super.onCallRemoved(call)
    }

    override fun onBringToForeground(showDialpad: Boolean) {
        super.onBringToForeground(showDialpad)
        showCallUi()
    }

    @Suppress("DEPRECATION")
    override fun onCallAudioStateChanged(audioState: CallAudioState) {
        super.onCallAudioStateChanged(audioState)
        if (calls.any { busyAnswered.contains(it) && it.state == Call.STATE_ACTIVE } &&
            audioState.route != CallAudioState.ROUTE_SPEAKER) routeToSpeaker()
    }

    override fun onAvailableCallEndpointsChanged(callEndpoints: MutableList<CallEndpoint>) {
        super.onAvailableCallEndpointsChanged(callEndpoints)
        availableEndpoints = callEndpoints
        if (calls.any { busyAnswered.contains(it) && it.state == Call.STATE_ACTIVE }) routeToSpeaker()
    }

    private fun routeToSpeaker() {
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                val speaker = availableEndpoints.firstOrNull { it.endpointType == CallEndpoint.TYPE_SPEAKER }
                    ?: return
                requestCallEndpointChange(speaker, mainExecutor, object : android.os.OutcomeReceiver<Void?, android.telecom.CallEndpointException> {
                    override fun onResult(result: Void?) = Unit
                    override fun onError(error: android.telecom.CallEndpointException) = Unit
                })
            } else {
                @Suppress("DEPRECATION")
                setAudioRoute(CallAudioState.ROUTE_SPEAKER)
            }
        } catch (_: Exception) { }
    }

    private fun speakBusyReply(call: Call) {
        if (call.state != Call.STATE_ACTIVE || !busyAnswered.contains(call) || !spoken.add(call)) return
        val message = getSharedPreferences("phone_preferences", MODE_PRIVATE)
            .getString("busy_reply", DEFAULT_REPLY).orEmpty().trim().ifBlank { DEFAULT_REPLY }
        if (speech == null) {
            speech = TextToSpeech(this) { status ->
                if (status == TextToSpeech.SUCCESS) {
                    speechReady = true
                    speech?.language = Locale.getDefault()
                    speech?.setAudioAttributes(AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                    speech?.speak(message, TextToSpeech.QUEUE_FLUSH, Bundle(), "jarvis-busy-call-${System.currentTimeMillis()}")
                }
            }
        } else if (speechReady) {
            speech?.speak(message, TextToSpeech.QUEUE_FLUSH, Bundle(), "jarvis-busy-call-${System.currentTimeMillis()}")
        }
    }

    private fun publishCallState(call: Call, state: Int) {
        val number = call.details.handle?.schemeSpecificPart.orEmpty().take(80)
        sendBroadcast(android.content.Intent(ACTION_CALL_STATE).setPackage(packageName)
            .putExtra("state", state).putExtra("number", number))
    }

    private fun showCallUi() {
        if (calls.isEmpty()) return
        try {
            startActivity(android.content.Intent(this, InCallActivity::class.java)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK or
                    android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP or android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP))
        } catch (_: Exception) { }
    }

    private fun showIncomingCallNotification(call: Call) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                getSystemService(NotificationManager::class.java).createNotificationChannel(
                    NotificationChannel(CALL_CHANNEL, "Incoming phone calls", NotificationManager.IMPORTANCE_HIGH)
                )
            }
            val requestCode = call.hashCode()
            val answer = callActivityPendingIntent(requestCode, InCallActivity.ACTION_ANSWER)
            val decline = callActivityPendingIntent(requestCode + 1, InCallActivity.ACTION_DECLINE)
            val number = call.details.handle?.schemeSpecificPart.orEmpty().ifBlank { "Unknown caller" }
            val builder = Notification.Builder(this, CALL_CHANNEL)
                .setSmallIcon(android.R.drawable.sym_call_incoming)
                .setContentTitle("Incoming call")
                .setContentText(number)
                .setCategory(Notification.CATEGORY_CALL)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setOngoing(true)
                .setFullScreenIntent(answer, true)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val person = Person.Builder().setName(number).build()
                builder.setStyle(Notification.CallStyle.forIncomingCall(person, decline, answer))
            } else builder.setContentIntent(answer)
            getSystemService(NotificationManager::class.java).notify(requestCode, builder.build())
        } catch (_: Exception) { }
    }

    private fun callActivityPendingIntent(requestCode: Int, action: String): PendingIntent {
        val intent = android.content.Intent(this, InCallActivity::class.java)
            .setAction(action)
            .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP or android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP)
        return PendingIntent.getActivity(this, requestCode, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    private fun cancelIncomingNotification(call: Call) {
        try { getSystemService(NotificationManager::class.java).cancel(call.hashCode()) } catch (_: Exception) { }
    }

    companion object {
        @Volatile private var service: PhoneInCallService? = null
        const val ACTION_CALL_STATE = "com.jarvis.phonecompanion.CALL_STATE"
        private const val DEFAULT_REPLY = "I'm busy right now. I'll let Sir know you called."
        private const val CALL_CHANNEL = "jarvis_incoming_calls"

        fun currentCall(): Call? = service?.calls?.lastOrNull { it.state != Call.STATE_DISCONNECTED }
        fun answerCurrentCall() { currentCall()?.let { if (it.state == Call.STATE_RINGING) it.answer(VideoProfile.STATE_AUDIO_ONLY) } }
        fun endCurrentCall() { currentCall()?.disconnect() }
    }

    override fun onCreate() { super.onCreate(); service = this }
    override fun onDestroy() { if (service === this) service = null; speech?.shutdown(); super.onDestroy() }
}
