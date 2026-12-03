package com.jarvis.phonecompanion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.Bitmap
import android.graphics.ImageFormat
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.ImageReader
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import java.io.ByteArrayOutputStream

/** User-started camera stream. It runs only as a visible camera foreground service. */
class PhoneCameraService : Service() {
    private var camera: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: ImageReader? = null
    private var cameraThread: HandlerThread? = null
    private var cameraHandler: Handler? = null
    private var facing = android.hardware.camera2.CameraCharacteristics.LENS_FACING_BACK
    private var lastFrameAt = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) { stopCamera(); return START_NOT_STICKY }
        if (camera != null) return START_NOT_STICKY
        facing = intent?.getIntExtra(EXTRA_FACING, android.hardware.camera2.CameraCharacteristics.LENS_FACING_BACK)
            ?: android.hardware.camera2.CameraCharacteristics.LENS_FACING_BACK
        if (checkSelfPermission(android.Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            stopSelf(startId); return START_NOT_STICKY
        }
        createNotificationChannel()
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("JARVIS camera stream is active")
            .setContentText("Open JARVIS Phone and tap Stop Camera to end this session.")
            .setOngoing(true).build()
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA)
            } else startForeground(NOTIFICATION_ID, notification)
            openCamera()
        } catch (_: Exception) { stopCamera() }
        return START_NOT_STICKY
    }

    private fun openCamera() {
        val manager = getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val selected = manager.cameraIdList.firstOrNull { id ->
            manager.getCameraCharacteristics(id).get(android.hardware.camera2.CameraCharacteristics.LENS_FACING) == facing
        } ?: throw IllegalStateException("Requested phone camera is unavailable")
        val characteristics = manager.getCameraCharacteristics(selected)
        val map = characteristics.get(android.hardware.camera2.CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
            ?: throw IllegalStateException("Phone camera does not expose image output")
        val sizes = map.getOutputSizes(ImageFormat.JPEG).orEmpty()
        val size = sizes.filter { it.width <= 960 && it.height <= 1280 }
            .maxByOrNull { it.width.toLong() * it.height }
            ?: sizes.minByOrNull { it.width.toLong() * it.height }
            ?: throw IllegalStateException("Phone camera has no JPEG output size")
        val imageReader = ImageReader.newInstance(size.width, size.height, ImageFormat.JPEG, 2)
        reader = imageReader
        val thread = HandlerThread("jarvis-phone-camera").apply { start() }
        cameraThread = thread
        val handler = Handler(thread.looper)
        cameraHandler = handler
        imageReader.setOnImageAvailableListener({ source ->
            val image = source.acquireLatestImage() ?: return@setOnImageAvailableListener
            val now = android.os.SystemClock.elapsedRealtime()
            try {
                if (now - lastFrameAt >= 700) {
                    lastFrameAt = now
                    val plane = image.planes.firstOrNull()
                    val bytes = plane?.buffer?.let { buffer -> ByteArray(buffer.remaining()).also(buffer::get) }
                    if (bytes != null) PhoneLinkService.sendCurrentScreenFrame(compressIfNeeded(bytes))
                }
            } catch (_: Exception) { } finally { image.close() }
        }, handler)
        manager.openCamera(selected, object : CameraDevice.StateCallback() {
            override fun onOpened(device: CameraDevice) {
                camera = device
                device.createCaptureSession(listOf(imageReader.surface), object : CameraCaptureSession.StateCallback() {
                    override fun onConfigured(active: CameraCaptureSession) {
                        session = active
                        captureNext(active, device, imageReader)
                    }
                    override fun onConfigureFailed(active: CameraCaptureSession) { stopCamera() }
                }, handler)
            }
            override fun onDisconnected(device: CameraDevice) { device.close(); if (camera === device) stopCamera() }
            override fun onError(device: CameraDevice, error: Int) { device.close(); stopCamera() }
        }, handler)
    }

    private fun captureNext(active: CameraCaptureSession, device: CameraDevice, imageReader: ImageReader) {
        val handler = cameraHandler ?: return
        try {
            val request = device.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE).apply {
                addTarget(imageReader.surface)
                set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO)
            }.build()
            active.capture(request, object : CameraCaptureSession.CaptureCallback() {
                override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest,
                    result: android.hardware.camera2.TotalCaptureResult) {
                    handler.postDelayed({ if (this@PhoneCameraService.session === active) captureNext(active, device, imageReader) }, 750)
                }
                override fun onCaptureFailed(session: CameraCaptureSession, request: CaptureRequest,
                    failure: android.hardware.camera2.CaptureFailure) {
                    handler.postDelayed({ if (this@PhoneCameraService.session === active) captureNext(active, device, imageReader) }, 1500)
                }
            }, handler)
        } catch (_: Exception) { stopCamera() }
    }

    private fun compressIfNeeded(jpeg: ByteArray): ByteArray {
        if (jpeg.size <= MAX_FRAME_BYTES) return jpeg
        val bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size) ?: return ByteArray(0)
        try {
            val width = minOf(bitmap.width, 640)
            val height = (bitmap.height * (width.toFloat() / bitmap.width)).toInt().coerceAtLeast(1)
            val scaled = Bitmap.createScaledBitmap(bitmap, width, height, true)
            return try { ByteArrayOutputStream().use { out -> scaled.compress(Bitmap.CompressFormat.JPEG, 45, out); out.toByteArray() } }
            finally { if (scaled !== bitmap) scaled.recycle() }
        } finally { bitmap.recycle() }
    }

    private fun stopCamera() {
        PhoneLinkService.notifyScreenStopped()
        try { session?.close() } catch (_: Exception) { }
        session = null
        try { camera?.close() } catch (_: Exception) { }
        camera = null
        try { reader?.setOnImageAvailableListener(null, null); reader?.close() } catch (_: Exception) { }
        reader = null
        cameraThread?.quitSafely(); cameraThread = null; cameraHandler = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel(CHANNEL, "JARVIS camera stream", NotificationManager.IMPORTANCE_LOW))
    }

    override fun onDestroy() {
        PhoneLinkService.notifyScreenStopped()
        try { session?.close() } catch (_: Exception) { }
        try { camera?.close() } catch (_: Exception) { }
        try { reader?.close() } catch (_: Exception) { }
        cameraThread?.quitSafely()
        session = null; camera = null; reader = null; cameraThread = null; cameraHandler = null
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.jarvis.phonecompanion.START_CAMERA"
        const val ACTION_STOP = "com.jarvis.phonecompanion.STOP_CAMERA"
        const val EXTRA_FACING = "camera_facing"
        private const val CHANNEL = "jarvis_camera_stream"
        private const val NOTIFICATION_ID = 7321
        private const val MAX_FRAME_BYTES = 1_100_000
    }
}
