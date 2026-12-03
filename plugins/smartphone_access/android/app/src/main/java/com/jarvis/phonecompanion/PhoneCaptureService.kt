package com.jarvis.phonecompanion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import java.io.ByteArrayOutputStream

/** Captures only after the system screen-share consent activity returns a grant. */
class PhoneCaptureService : Service() {
    private var projection: MediaProjection? = null
    private var reader: ImageReader? = null
    private var display: VirtualDisplay? = null
    private var lastFrameAt = 0L
    private val mainHandler = Handler(Looper.getMainLooper())

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopCapture()
            return START_NOT_STICKY
        }
        if (projection != null) return START_NOT_STICKY
        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, 0) ?: 0
        val resultData = if (Build.VERSION.SDK_INT >= 33) {
            intent?.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_RESULT_DATA)
        }
        if (resultCode == 0 || resultData == null) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        createNotificationChannel()
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle("JARVIS screen sharing is active")
            .setContentText("Open JARVIS Phone and tap Stop Sharing to end this session.")
            .setOngoing(true)
            .build()
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
            } else startForeground(NOTIFICATION_ID, notification)
            beginCapture(resultCode, resultData)
        } catch (_: Exception) {
            stopCapture()
        }
        return START_NOT_STICKY
    }

    private fun beginCapture(resultCode: Int, resultData: Intent) {
        val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val activeProjection = manager.getMediaProjection(resultCode, resultData)
        projection = activeProjection
        val metrics = resources.displayMetrics
        val width = metrics.widthPixels.coerceAtLeast(1)
        val height = metrics.heightPixels.coerceAtLeast(1)
        val density = metrics.densityDpi
        val imageReader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        reader = imageReader
        imageReader.setOnImageAvailableListener({ source ->
            val now = SystemClock.elapsedRealtime()
            if (now - lastFrameAt < 500) {
                source.acquireLatestImage()?.close()
                return@setOnImageAvailableListener
            }
            val image = source.acquireLatestImage() ?: return@setOnImageAvailableListener
            lastFrameAt = now
            try { publishJpeg(image) } catch (_: Exception) { } finally { image.close() }
        }, mainHandler)
        activeProjection.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() { stopCapture() }
        }, mainHandler)
        display = activeProjection.createVirtualDisplay(
            "JARVIS Phone Screen", width, height, density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR, imageReader.surface, null, mainHandler
        )
    }

    private fun publishJpeg(image: Image) {
        val plane = image.planes.firstOrNull() ?: return
        val buffer = plane.buffer
        val pixelStride = plane.pixelStride.coerceAtLeast(1)
        val rowPadding = (plane.rowStride - pixelStride * image.width).coerceAtLeast(0)
        val paddedWidth = image.width + rowPadding / pixelStride
        val padded = Bitmap.createBitmap(paddedWidth, image.height, Bitmap.Config.ARGB_8888)
        try {
            padded.copyPixelsFromBuffer(buffer)
            val cropped = if (paddedWidth == image.width) padded else Bitmap.createBitmap(padded, 0, 0, image.width, image.height)
            val targetWidth = minOf(540, image.width).coerceAtLeast(1)
            val targetHeight = (image.height * (targetWidth.toFloat() / image.width)).toInt().coerceAtLeast(1)
            val scaled = if (cropped.width == targetWidth && cropped.height == targetHeight) cropped
                else Bitmap.createScaledBitmap(cropped, targetWidth, targetHeight, true)
            try {
                val bytes = ByteArrayOutputStream(48_000)
                scaled.compress(Bitmap.CompressFormat.JPEG, 46, bytes)
                val frame = bytes.toByteArray()
                if (frame.size <= MAX_FRAME_BYTES) PhoneLinkService.sendCurrentScreenFrame(frame)
            } finally {
                if (scaled !== cropped && scaled !== padded) scaled.recycle()
                if (cropped !== padded) cropped.recycle()
            }
        } finally { padded.recycle() }
    }

    private fun stopCapture() {
        PhoneLinkService.notifyScreenStopped()
        try { display?.release() } catch (_: Exception) { }
        display = null
        try { reader?.setOnImageAvailableListener(null, null); reader?.close() } catch (_: Exception) { }
        reader = null
        val oldProjection = projection
        projection = null
        try { oldProjection?.stop() } catch (_: Exception) { }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL, "JARVIS screen sharing", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    override fun onDestroy() {
        PhoneLinkService.notifyScreenStopped()
        try { display?.release() } catch (_: Exception) { }
        try { reader?.close() } catch (_: Exception) { }
        try { projection?.stop() } catch (_: Exception) { }
        display = null; reader = null; projection = null
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.jarvis.phonecompanion.START_CAPTURE"
        const val ACTION_STOP = "com.jarvis.phonecompanion.STOP_CAPTURE"
        const val EXTRA_RESULT_CODE = "capture_result_code"
        const val EXTRA_RESULT_DATA = "capture_result_data"
        private const val CHANNEL = "jarvis_screen_capture"
        private const val NOTIFICATION_ID = 7320
        private const val MAX_FRAME_BYTES = 1_100_000
    }
}
