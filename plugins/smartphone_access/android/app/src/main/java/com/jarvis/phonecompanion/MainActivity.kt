package com.jarvis.phonecompanion

import android.Manifest
import android.app.Activity
import android.animation.ValueAnimator
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.RadialGradient
import android.graphics.Shader
import android.net.Uri
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import org.json.JSONObject
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning

class MainActivity : Activity() {
    companion object {
        @Volatile private var visibleActivity: MainActivity? = null

        fun startPhoneActionIfVisible(payload: String): Boolean {
            val activity = visibleActivity ?: return false
            if (activity.isFinishing || activity.isDestroyed) return false
            activity.runOnUiThread { activity.executePhoneAction(payload) }
            return true
        }
    }
    private lateinit var root: LinearLayout
    private lateinit var core: ReactorCoreView
    private lateinit var connectionText: TextView
    private lateinit var connectionDetailText: TextView
    private lateinit var pairingProgress: ProgressBar
    private var connected = false
    private var linkPhase = "idle"
    private var pendingCameraFacing: Int? = null
    private var pendingMicrophoneStart = false
    private val linkReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == PhoneMicrophoneService.ACTION_MIC_STATUS) {
                core.listening = intent.getBooleanExtra("active", false)
                core.invalidate()
                return
            }
            connected = intent?.getBooleanExtra("connected", false) ?: false
            val message = intent?.getStringExtra("message") ?: "Link status unavailable"
            val phase = intent?.getStringExtra("phase") ?: if (connected) "connected" else "error"
            updateStatus(message, phase)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = color("#090605")
        window.navigationBarColor = color("#090605")
        window.decorView.systemUiVisibility = 0
        buildDashboard()
        val filter = IntentFilter(PhoneLinkService.ACTION_STATUS).apply { addAction(PhoneMicrophoneService.ACTION_MIC_STATUS) }
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(linkReceiver, filter, RECEIVER_NOT_EXPORTED)
        else registerReceiver(linkReceiver, filter)
        handlePhoneRequest(intent)
        if (hasPairing()) startLinkService(null)
    }

    private fun buildDashboard() {
        root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(color("#090605"))
            setPadding(dp(22), dp(18), dp(22), dp(24))
        }
        root.addView(TextView(this).apply {
            text = "JARVIS PHONE"
            setTextColor(color("#FFF0D6")); textSize = 18f
            typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
            letterSpacing = .18f; gravity = Gravity.CENTER
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(54)))
        core = ReactorCoreView(this).apply {
            connected = false
            contentDescription = "JARVIS phone connection status"
        }
        root.addView(core, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        connectionText = TextView(this).apply {
            text = "PAIRING REQUIRED"; setTextColor(color("#D29A53")); textSize = 12f
            typeface = Typeface.MONOSPACE; letterSpacing = .12f; gravity = Gravity.CENTER
            setPadding(0, dp(10), 0, dp(4))
        }
        root.addView(connectionText)
        connectionDetailText = TextView(this).apply {
            text = "Scan the pairing QR shown by JARVIS on your computer"
            setTextColor(color("#B5A28A")); textSize = 11f; gravity = Gravity.CENTER
            maxLines = 3; setPadding(dp(8), dp(4), dp(8), dp(18))
        }
        root.addView(connectionDetailText)
        pairingProgress = ProgressBar(this).apply { isIndeterminate = true; visibility = View.GONE }
        root.addView(pairingProgress, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(4)))
        root.addView(accentButton("SCAN PAIRING QR") { scanPairingQr() })
        root.addView(secondaryButton("CONNECT") {
            if (hasPairing()) startLinkService(null)
            else updateStatus("Scan the pairing QR shown by JARVIS on your computer", "error")
        })
        root.addView(secondaryButton("DISCONNECT") {
            startService(Intent(this, PhoneLinkService::class.java).setAction(PhoneLinkService.ACTION_DISCONNECT))
            connected = false
            updateStatus("Disconnected · saved pairing is ready to reconnect", "idle")
        })
        setContentView(root)
    }
    private fun scanPairingQr() {
        val options = GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .enableAutoZoom()
            .build()
        GmsBarcodeScanning.getClient(this, options).startScan()
            .addOnSuccessListener { barcode ->
                val raw = barcode.rawValue.orEmpty()
                try {
                    val profile = JSONObject(raw)
                    val host = profile.optString("host").trim()
                    val port = profile.optInt("port", -1)
                    val token = profile.optString("token").trim()
                    val fingerprint = profile.optString("fingerprint").replace(":", "").lowercase()
                    if (profile.optString("type") != "jarvis_phone_pair" || profile.optInt("version") != 1 ||
                        host.isBlank() || port !in 1024..65535 || token.length < 20 ||
                        !fingerprint.matches(Regex("[0-9a-f]{64}"))) {
                        throw IllegalArgumentException("This QR is not a valid JARVIS pairing code")
                    }
                    startLinkService(JSONObject().put("host", host).put("port", port)
                        .put("token", token).put("fingerprint", fingerprint))
                } catch (e: Exception) {
                    updateStatus(e.message ?: "That QR code could not be used for JARVIS pairing.", "error")
                }
            }
            .addOnCanceledListener { updateStatus("QR scan canceled. You can scan again.") }
            .addOnFailureListener { error ->
                updateStatus("QR scanner could not start: ${error.localizedMessage ?: "check Google Play services"}", "error")
            }
    }

    private fun startLinkService(profile: JSONObject?) {
        connected = false
        updateStatus("Connecting to the JARVIS computer…", "connecting")
        val service = Intent(this, PhoneLinkService::class.java).setAction(PhoneLinkService.ACTION_START)
        if (profile != null) service.putExtra(PhoneLinkService.EXTRA_PROFILE, profile.toString())
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(service) else startService(service)
        } catch (e: Exception) { updateStatus("Could not start the visible link service: ${e.message}") }
    }

    private fun hasPairing(): Boolean {
        val profile = PairingStore.load(this) ?: return false
        return profile.optString("host").isNotBlank() && profile.optString("token").isNotBlank() && profile.optString("fingerprint").length == 64
    }

    private fun chooseSharedFolder() {
        startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), 42)
    }

    private fun startScreenShare() {
        try {
            val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            startActivityForResult(manager.createScreenCaptureIntent(), 44)
        } catch (e: Exception) { updateStatus("Unable to request screen-share approval: ${e.message}") }
    }

    private fun stopScreenShare() {
        stopService(Intent(this, PhoneCaptureService::class.java).setAction(PhoneCaptureService.ACTION_STOP))
        updateStatus("Screen sharing stopped")
    }

    private fun startCamera(facing: Int) {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            pendingCameraFacing = facing
            requestPermissions(arrayOf(Manifest.permission.CAMERA), 45)
            return
        }
        val cameraIntent = Intent(this, PhoneCameraService::class.java)
            .setAction(PhoneCameraService.ACTION_START)
            .putExtra(PhoneCameraService.EXTRA_FACING, facing)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(cameraIntent) else startService(cameraIntent)
            updateStatus("Camera session requested · the ongoing notification will confirm it is active")
        } catch (e: Exception) { updateStatus("Could not start the camera session: ${e.message}") }
    }

    private fun stopCamera() {
        startService(Intent(this, PhoneCameraService::class.java).setAction(PhoneCameraService.ACTION_STOP))
        updateStatus("Camera session stopped")
    }

    private fun startMicrophone() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingMicrophoneStart = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 46)
            return
        }
        val micIntent = Intent(this, PhoneMicrophoneService::class.java).setAction(PhoneMicrophoneService.ACTION_START)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(micIntent) else startService(micIntent)
            updateStatus("Phone microphone is active · use Stop Microphone to end the session")
        } catch (e: Exception) { updateStatus("Could not start phone microphone: ${e.message}") }
    }

    private fun stopMicrophone() {
        startService(Intent(this, PhoneMicrophoneService::class.java).setAction(PhoneMicrophoneService.ACTION_STOP))
        updateStatus("Phone microphone stopped")
    }

    @Deprecated("Use Activity Result APIs in next UI pass")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 44) {
            if (resultCode == RESULT_OK && data != null) {
                val capture = Intent(this, PhoneCaptureService::class.java)
                    .setAction(PhoneCaptureService.ACTION_START)
                    .putExtra(PhoneCaptureService.EXTRA_RESULT_CODE, resultCode)
                    .putExtra(PhoneCaptureService.EXTRA_RESULT_DATA, data)
                try {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(capture) else startService(capture)
                    updateStatus("Screen sharing is active · use Stop Sharing to end it")
                } catch (e: Exception) { updateStatus("Could not start screen sharing: ${e.message}") }
            } else updateStatus("Screen-share request was cancelled")
        }
        if (requestCode == 42 && resultCode == RESULT_OK && data?.data != null) {
            val uri = data.data!!
            val readFlag = data.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION
            runCatching {
                contentResolver.takePersistableUriPermission(uri, readFlag)
                val profile = PairingStore.load(this) ?: JSONObject()
                profile.put("tree_uri", uri.toString())
                PairingStore.save(this, profile)
            }.onSuccess { updateStatus("Shared folder access saved") }
                .onFailure { updateStatus("Folder access could not be saved: ${it.message}") }
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 45) {
            val facing = pendingCameraFacing
            pendingCameraFacing = null
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED && facing != null) startCamera(facing)
            else updateStatus("Camera permission was not granted")
        }
        if (requestCode == 46) {
            val shouldStart = pendingMicrophoneStart
            pendingMicrophoneStart = false
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED && shouldStart) startMicrophone()
            else updateStatus("Microphone permission was not granted")
        }
    }

    private fun handlePhoneRequest(intent: Intent?) {
        if (intent?.action != PhoneLinkService.ACTION_PHONE_REQUEST) return
        val payload = intent.getStringExtra(PhoneLinkService.EXTRA_REQUEST) ?: return
        executePhoneAction(payload)
    }

    private fun executePhoneAction(payload: String) {
        val request = runCatching { JSONObject(payload) }.getOrNull() ?: return
        val action = request.optString("action")
        val args = request.optJSONObject("params") ?: JSONObject()
        try {
            when (action) {
                "choose_shared_folder" -> chooseSharedFolder()
                "open_wifi_settings" -> startActivity(Intent(Settings.ACTION_WIFI_SETTINGS))
                "open_bluetooth_settings" -> startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
                "start_screen_share" -> startScreenShare()
                "stop_screen_share" -> stopScreenShare()
                "start_microphone" -> startMicrophone()
                "stop_microphone" -> stopMicrophone()
                "start_camera" -> {
                    val facing = if (args.optString("facing", "rear").equals("front", true))
                        android.hardware.camera2.CameraCharacteristics.LENS_FACING_FRONT
                    else android.hardware.camera2.CameraCharacteristics.LENS_FACING_BACK
                    startCamera(facing)
                }
                "stop_camera" -> stopCamera()
                "prepare_call" -> startActivity(Intent(Intent.ACTION_DIAL, Uri.fromParts("tel", args.optString("phone_number"), null)))
                "prepare_sms" -> startActivity(Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:${Uri.encode(args.optString("phone_number"))}"))
                    .putExtra("sms_body", args.optString("message")))
                "open_app" -> {
                    val query = args.optString("app_name").trim()
                    val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                    val match = packageManager.queryIntentActivities(launcher, 0).firstOrNull { info ->
                        info.loadLabel(packageManager).toString().equals(query, true) || info.activityInfo.packageName.equals(query, true)
                    } ?: throw IllegalArgumentException("No launchable app matched that name")
                    startActivity(packageManager.getLaunchIntentForPackage(match.activityInfo.packageName)
                        ?: throw IllegalArgumentException("This app cannot be launched"))
                }
            }
            updateStatus("Phone action started: $action")
        } catch (e: Exception) { updateStatus("Could not open phone action: ${e.message}") }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent); setIntent(intent); handlePhoneRequest(intent)
    }

    override fun onResume() {
        super.onResume()
        visibleActivity = this
        val prefs = getSharedPreferences("phone_preferences", MODE_PRIVATE)
        val pendingPhoneAction = prefs.getString("pending_phone_action", "").orEmpty()
        if (pendingPhoneAction.isNotBlank()) {
            prefs.edit().remove("pending_phone_action").apply()
            executePhoneAction(pendingPhoneAction)
        }
    }

    override fun onPause() {
        if (visibleActivity === this) visibleActivity = null
        super.onPause()
    }

    private fun updateStatus(message: String, phase: String? = null) {
        if (!::connectionText.isInitialized) return
        if (phase != null) {
            linkPhase = phase
            if (::connectionDetailText.isInitialized) connectionDetailText.text = message
            if (::pairingProgress.isInitialized) {
                pairingProgress.visibility = if (phase in setOf("connecting", "authenticating", "syncing", "retrying")) View.VISIBLE else View.GONE
            }
        }
        core.connectionPhase = linkPhase
        core.connected = connected && (linkPhase == "connected" || linkPhase == "sync_pending")
        core.invalidate()
        connectionText.text = when (linkPhase) {
            "connected" -> "PHONE SYNCHRONIZED"
            "syncing" -> "SYNCHRONIZING PHONE"
            "sync_pending" -> "LINK ONLINE · SYNC PENDING"
            "authenticating" -> "VERIFYING SECURE LINK"
            "connecting" -> "CONNECTING TO COMPUTER"
            "retrying" -> "RETRYING CONNECTION"
            "error" -> "CONNECTION FAILED"
            else -> if (hasPairing()) "PAIR SAVED · RECONNECTING" else "PAIRING REQUIRED"
        }
        connectionText.setTextColor(color(if (linkPhase == "connected" || linkPhase == "sync_pending") "#FFB23F" else "#C3975B"))
    }

    private fun accentButton(label: String, action: () -> Unit): Button = Button(this).apply {
        text = label; textSize = 11f; letterSpacing = .05f; setTextColor(color("#241304")); isAllCaps = false
        background = rounded("#FFAE32", "#FFCA70", 12); setOnClickListener { action() }
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48)).apply { topMargin = dp(2) }
    }

    private fun secondaryButton(label: String, action: () -> Unit): Button = Button(this).apply {
        text = label; textSize = 10f; letterSpacing = .025f; setTextColor(color("#E4C49A")); isAllCaps = false
        background = rounded("#1A1008", "#523615", 11); setOnClickListener { action() }
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(44)).apply { topMargin = dp(5); bottomMargin = dp(6) }
    }

    private fun rounded(fill: String, stroke: String, radius: Int): GradientDrawable = GradientDrawable().apply {
        setColor(color(fill)); setStroke(dp(1), color(stroke)); cornerRadius = dp(radius).toFloat()
    }
    private fun color(hex: String) = android.graphics.Color.parseColor(hex)
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    override fun onDestroy() {
        try { unregisterReceiver(linkReceiver) } catch (_: Exception) { }
        super.onDestroy()
    }
}

private class ReactorCoreView(context: Context) : View(context) {
    @Volatile var connected = false
    @Volatile var listening = false
    @Volatile var connectionPhase = "idle"
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()
    private val gold = android.graphics.Color.rgb(255, 151, 32)
    private val pale = android.graphics.Color.rgb(255, 211, 121)

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val cx = width / 2f; val cy = height / 2f
        val base = minOf(width, height) * .31f
        val phase = (SystemClock.uptimeMillis() % 5200L) / 5200f
        val stateColor = when (connectionPhase) {
            "connected" -> gold
            "syncing" -> pale
            else -> android.graphics.Color.rgb(174, 100, 31)
        }
        val pulse = .9f + .1f * kotlin.math.sin(phase * Math.PI * 2).toFloat()
        paint.style = Paint.Style.FILL
        paint.shader = RadialGradient(cx, cy, base * 1.5f,
            intArrayOf((stateColor and 0x00FFFFFF) or 0x99000000.toInt(),
                (stateColor and 0x00FFFFFF) or 0x44000000, (stateColor and 0x00FFFFFF) or 0x12000000,
                android.graphics.Color.TRANSPARENT),
            floatArrayOf(0f, .24f, .58f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(cx, cy, base * 1.5f, paint); paint.shader = null

        // Fine radial beams echo the reference reactor's bright energy spokes.
        paint.style = Paint.Style.STROKE
        for (i in 0 until 16) {
            val a = i * Math.PI / 8.0 + phase * Math.PI * 2
            val inner = base * .32f
            val outer = base * (1.0 + .23 * ((i * 7) % 5) / 4.0)
            paint.strokeWidth = dpLocal(if (i % 4 == 0) 1.4f else .65f)
            paint.color = (gold and 0x00FFFFFF) or ((if (i % 4 == 0) 155 else 70) shl 24)
            canvas.drawLine(cx + kotlin.math.cos(a).toFloat() * inner, cy + kotlin.math.sin(a).toFloat() * inner,
                cx + kotlin.math.cos(a).toFloat() * outer.toFloat(), cy + kotlin.math.sin(a).toFloat() * outer.toFloat(), paint)
        }

        // Concentric energy rings and rotating elliptical orbits.
        for (i in 0..3) {
            val radius = base * (.55f + i * .18f)
            paint.color = (gold and 0x00FFFFFF) or ((if (i == 1) 145 else 72) shl 24)
            paint.strokeWidth = dpLocal(if (i == 1) 1.4f else .8f)
            rect.set(cx - radius, cy - radius, cx + radius, cy + radius)
            canvas.drawCircle(cx, cy, radius, paint)
        }
        for (i in 0..2) {
            val save = canvas.save()
            canvas.rotate(phase * 360f * (if (i == 1) -1f else 1f) + i * 61f, cx, cy)
            val rx = base * (1.06f + i * .12f); val ry = base * (.48f + i * .08f)
            rect.set(cx - rx, cy - ry, cx + rx, cy + ry)
            paint.color = (gold and 0x00FFFFFF) or ((if (i == 0) 185 else 82) shl 24)
            paint.strokeWidth = dpLocal(if (i == 0) 1.5f else .8f)
            canvas.drawOval(rect, paint)
            canvas.restoreToCount(save)
        }

        // Repeatable pseudo-random orbit particles, animated without allocating objects per frame.
        paint.style = Paint.Style.FILL
        for (i in 0 until 110) {
            val seed = i * 2.3999632
            val orbit = base * (.72 + ((i * 37) % 100) / 100.0 * .52)
            val angle = seed + phase * Math.PI * 2 * (if (i % 2 == 0) 1 else -1)
            val jitter = kotlin.math.sin(seed * 11 + phase * 17) * base * .035
            val x = cx + (kotlin.math.cos(angle) * (orbit + jitter)).toFloat()
            val y = cy + (kotlin.math.sin(angle * (1.0 + (i % 3) * .09)) * (orbit * .8)).toFloat()
            paint.color = (if (i % 9 == 0) pale else gold) and 0x00FFFFFF or
                ((if (i % 7 == 0) 220 else 105) shl 24)
            canvas.drawCircle(x, y, dpLocal(if (i % 9 == 0) 1.6f else .8f), paint)
        }

        if (connectionPhase == "connecting" || connectionPhase == "authenticating" ||
            connectionPhase == "syncing" || connectionPhase == "retrying") {
            paint.style = Paint.Style.STROKE
            paint.strokeCap = Paint.Cap.ROUND
            paint.strokeWidth = dpLocal(3f)
            paint.color = (if (connectionPhase == "syncing") pale else gold) and 0x00FFFFFF or (220 shl 24)
            val orbit = base * 1.34f
            rect.set(cx - orbit, cy - orbit, cx + orbit, cy + orbit)
            val direction = if (connectionPhase == "retrying") -1f else 1f
            canvas.drawArc(rect, phase * 720f * direction, if (connectionPhase == "syncing") 115f else 82f, false, paint)
        }

        // Hot center with a white-gold core and soft breathing halo.
        paint.shader = RadialGradient(cx, cy, base * .42f,
            intArrayOf(0xFFFFF6CD.toInt(), 0xFFFFC450.toInt(), 0xFFFF8415.toInt(), android.graphics.Color.TRANSPARENT),
            floatArrayOf(0f, .28f, .62f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(cx, cy, base * .42f * pulse, paint); paint.shader = null
        if (listening) {
            paint.style = Paint.Style.STROKE
            for (i in 0..3) {
                val wave = ((phase + i * .24f) % 1f)
                paint.color = (pale and 0x00FFFFFF) or (((1f - wave) * 165).toInt().coerceIn(18, 165) shl 24)
                paint.strokeWidth = dpLocal(if (i == 0) 1.4f else .9f)
                canvas.drawCircle(cx, cy, base * (.38f + wave * .52f), paint)
            }
        }
        paint.style = Paint.Style.FILL
        paint.color = 0xFFFFF7DA.toInt()
        canvas.drawCircle(cx, cy, base * .12f * pulse, paint)
        if (isShown && ValueAnimator.areAnimatorsEnabled()) postInvalidateDelayed(40)
    }

    private fun dpLocal(value: Float) = value * resources.displayMetrics.density
}
