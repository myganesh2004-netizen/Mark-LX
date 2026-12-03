package com.jarvis.phonecompanion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.IBinder
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Explicit phone microphone session. Captures PCM in two-second chunks for desktop transcription. */
class PhoneMicrophoneService : Service() {
    @Volatile private var running = false
    @Volatile private var recorder: AudioRecord? = null
    private var worker: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { stopMicrophone(); return START_NOT_STICKY }
        if (running) return START_NOT_STICKY
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            stopSelf(startId); return START_NOT_STICKY
        }
        createNotificationChannel()
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("JARVIS phone microphone is active")
            .setContentText("Audio is being sent to the paired computer for transcription. Tap Stop Microphone in the app to end it.")
            .setOngoing(true).build()
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            } else startForeground(NOTIFICATION_ID, notification)
            beginRecording()
        } catch (_: Exception) { stopMicrophone() }
        return START_NOT_STICKY
    }

    private fun beginRecording() {
        val sampleRate = 16_000
        val minBuffer = AudioRecord.getMinBufferSize(sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (minBuffer <= 0) throw IllegalStateException("Phone microphone format is unavailable")
        val audio = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, sampleRate,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuffer, sampleRate * 2))
        if (audio.state != AudioRecord.STATE_INITIALIZED) {
            audio.release()
            throw IllegalStateException("Phone microphone could not be initialized")
        }
        recorder = audio
        audio.startRecording()
        running = true
        worker = Thread({ captureLoop(audio) }, "jarvis-phone-microphone").apply { isDaemon = true; start() }
        publishMicState(true)
    }

    private fun captureLoop(audio: AudioRecord) {
        val samplesPerChunk = 32_000 // 2 seconds at 16 kHz mono.
        val samples = ShortArray(samplesPerChunk)
        while (running && recorder === audio) {
            var count = 0
            while (running && count < samples.size) {
                val read = audio.read(samples, count, samples.size - count, AudioRecord.READ_BLOCKING)
                if (read <= 0) break
                count += read
            }
            if (!running || count == 0) break
            val bytes = ByteBuffer.allocate(count * 2).order(ByteOrder.LITTLE_ENDIAN).apply {
                asShortBuffer().put(samples, 0, count)
            }.array()
            PhoneLinkService.sendCurrentAudioFrame(bytes)
        }
    }

    private fun stopMicrophone() {
        running = false
        val active = recorder
        recorder = null
        try { active?.stop() } catch (_: Exception) { }
        try { active?.release() } catch (_: Exception) { }
        worker?.interrupt(); worker = null
        PhoneLinkService.notifyAudioStopped()
        publishMicState(false)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel(CHANNEL, "JARVIS phone microphone", NotificationManager.IMPORTANCE_LOW))
    }

    private fun publishMicState(active: Boolean) {
        sendBroadcast(Intent(ACTION_MIC_STATUS).setPackage(packageName).putExtra("active", active))
    }

    override fun onDestroy() {
        running = false
        val active = recorder; recorder = null
        try { active?.stop() } catch (_: Exception) { }
        try { active?.release() } catch (_: Exception) { }
        worker?.interrupt(); worker = null
        PhoneLinkService.notifyAudioStopped()
        publishMicState(false)
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.jarvis.phonecompanion.START_MICROPHONE"
        const val ACTION_STOP = "com.jarvis.phonecompanion.STOP_MICROPHONE"
        const val ACTION_MIC_STATUS = "com.jarvis.phonecompanion.MIC_STATUS"
        private const val CHANNEL = "jarvis_phone_microphone"
        private const val NOTIFICATION_ID = 7322
    }
}
