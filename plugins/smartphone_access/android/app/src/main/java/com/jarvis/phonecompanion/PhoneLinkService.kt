package com.jarvis.phonecompanion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.provider.ContactsContract
import android.provider.DocumentsContract
import android.provider.Settings
import android.media.AudioManager
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetAddress
import java.net.InetSocketAddress
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/** User-visible local link. Reconnects while paired and keeps the OS notification visible. */
class PhoneLinkService : Service() {
    @Volatile private var running = false
    @Volatile private var socket: javax.net.ssl.SSLSocket? = null
    @Volatile private var writer: java.io.BufferedWriter? = null
    @Volatile private var pendingProfile: JSONObject? = null
    @Volatile private var lastHeartbeatAckMillis = 0L
    @Volatile private var currentPhase = "idle"
    @Volatile private var currentMessage = "Waiting for a JARVIS pairing"
    @Volatile private var linkConnected = false
    private var linkThread: Thread? = null
    private val channelId = "jarvis_phone_link"
    private val sendLock = Any()

    override fun onCreate() {
        super.onCreate()
        activeService = this
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_DISCONNECT) {
            running = false
            try { socket?.close() } catch (_: Exception) { }
            publishStatus(false, "Disconnected · pairing saved", "idle")
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_STOP) {
            running = false
            try { socket?.close() } catch (_: Exception) { }
            PairingStore.clear(this)
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        val incoming = intent?.getStringExtra(EXTRA_PROFILE)?.let { runCatching { JSONObject(it) }.getOrNull() }
        if (incoming != null) pendingProfile = incoming
        if (!running) {
            running = true
            createNotificationChannel()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, makeNotification("Connecting to JARVIS computer…"),
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
            } else startForeground(NOTIFICATION_ID, makeNotification("Connecting to JARVIS computer…"))
            publishStatus(false, "Connecting to the JARVIS computer…", "connecting")
            linkThread = Thread({ reconnectLoop() }, "jarvis-phone-link").apply { isDaemon = true; start() }
        } else publishStatus(linkConnected, currentMessage, currentPhase)
        return START_STICKY
    }

    private fun reconnectLoop() {
        var delayMs = 1500L
        while (running) {
            val profile = pendingProfile ?: PairingStore.load(this)
            if (profile == null) { running = false; break }
            try {
                connectOnce(profile)
                delayMs = 1500L
            } catch (e: Exception) {
                linkConnected = false
                publishStatus(false, retryMessage(e), "retrying")
            }
            if (running) {
                if (!linkConnected) publishStatus(false, "Retrying the secure link…", "retrying")
                try { Thread.sleep(delayMs) } catch (_: InterruptedException) { break }
                delayMs = (delayMs * 2).coerceAtMost(30000L)
            }
        }
        linkConnected = false
        publishStatus(false, "Disconnected", "error")
        stopSelf()
    }

    private fun connectOnce(profile: JSONObject) {
        val host = profile.getString("host")
        val port = profile.getInt("port")
        val token = profile.getString("token")
        val pin = profile.getString("fingerprint").replace(":", "").lowercase()
        val manager = object : X509TrustManager {
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                val digest = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(chain[0].encoded).joinToString("") { "%02x".format(it) }
                if (digest != pin) throw java.security.cert.CertificateException("JARVIS certificate changed; pair again to verify the computer")
            }
        }
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf<TrustManager>(manager), java.security.SecureRandom()) }
        val client = context.socketFactory.createSocket() as javax.net.ssl.SSLSocket
        publishStatus(false, "Connecting to $host:$port…", "connecting")
        client.connect(InetSocketAddress(InetAddress.getByName(host), port), CONNECT_TIMEOUT_MS)
        socket = client
        // Bound the TLS/authentication handshake too. A reachable server that is
        // not the JARVIS listener must not leave the pairing screen stuck forever.
        client.soTimeout = AUTH_TIMEOUT_MS
        publishStatus(false, "Secure channel reached · verifying the computer…", "authenticating")
        client.startHandshake()
        val input = client.getInputStream().bufferedReader(Charsets.UTF_8)
        val output = client.getOutputStream().bufferedWriter(Charsets.UTF_8)
        writer = output
        fun send(frame: JSONObject) = sendFrame(frame)
        send(JSONObject().put("type", "authenticate").put("token", token).put("device", Build.MODEL))
        val response = input.readLine() ?: throw IllegalStateException("Computer closed the connection")
        if (JSONObject(response).optString("type") != "authenticated") throw IllegalStateException("Pairing was rejected; pair the phone again")
        client.soTimeout = SYNC_TIMEOUT_MS
        publishStatus(false, "Pairing accepted · saving secure credentials…", "syncing")
        PairingStore.save(this, profile)
        pendingProfile = null
        linkConnected = true
        publishStatus(true, "Secure link established · synchronizing phone status…", "syncing")
        updateNotification("Connected · synchronizing phone status…")
        lastHeartbeatAckMillis = System.currentTimeMillis()
        var syncDeadlineElapsedRealtime = android.os.SystemClock.elapsedRealtime() + SYNC_TIMEOUT_MS
        val heartbeat = Thread {
            while (running && !client.isClosed) {
                try {
                    Thread.sleep(15000)
                    if (System.currentTimeMillis() - lastHeartbeatAckMillis > 90000) throw IllegalStateException("JARVIS heartbeat timed out")
                    if (running && !client.isClosed) send(JSONObject().put("type", "heartbeat").put("device", Build.MODEL))
                }
                catch (_: Exception) { try { client.close() } catch (_: Exception) { }; break }
            }
        }.apply { isDaemon = true; start() }
        try {
            while (running && !client.isClosed) {
                if (currentPhase == "syncing") {
                    val remaining = (syncDeadlineElapsedRealtime - android.os.SystemClock.elapsedRealtime()).coerceAtLeast(1L)
                    client.soTimeout = remaining.coerceAtMost(Int.MAX_VALUE.toLong()).toInt()
                } else client.soTimeout = 0
                val line = try {
                    input.readLine()
                } catch (_: java.net.SocketTimeoutException) {
                    if (currentPhase != "syncing") throw java.net.SocketTimeoutException("JARVIS heartbeat timed out")
                    client.soTimeout = 0
                    publishStatus(true,
                        "Secure link is connected, but JARVIS did not confirm status sync. Restart JARVIS on the computer.",
                        "sync_pending")
                    continue
                } ?: break
                val frame = JSONObject(line)
                when (frame.optString("type")) {
                    "command" -> handleCommand(frame, ::send)
                    "heartbeat_ack" -> lastHeartbeatAckMillis = System.currentTimeMillis()
                    "sync_request" -> {
                        syncDeadlineElapsedRealtime = android.os.SystemClock.elapsedRealtime() + SYNC_TIMEOUT_MS
                        publishStatus(true, "Secure link established · sending phone status to JARVIS…", "syncing")
                        send(JSONObject().put("type", "device_sync").put("status", deviceStatusSnapshot()))
                    }
                    "sync_ack" -> {
                        client.soTimeout = 0
                        publishStatus(true, "Phone and JARVIS status synchronized.", "connected")
                        updateNotification("Connected securely · status synchronized")
                    }
                    "sync_error" -> throw IllegalStateException("JARVIS could not synchronize phone status")
                }
            }
        } finally {
            try { client.close() } catch (_: Exception) { }
            if (socket === client) socket = null
            if (writer === output) writer = null
            heartbeat.interrupt()
            linkConnected = false
            if (running) publishStatus(false, "Secure link closed · reconnecting…", "retrying")
        }
    }

    private fun handleCommand(frame: JSONObject, send: (JSONObject) -> Unit) {
        val id = frame.optString("id")
        val action = frame.optString("action")
        val args = frame.optJSONObject("params") ?: JSONObject()
        if (frame.optLong("expires_at", 0) < System.currentTimeMillis() / 1000) {
            send(JSONObject().put("type", "response").put("id", id).put("status", "error").put("error", "Command expired")); return
        }
        try {
            val result = when (action) {
                "set_volume" -> {
                    val audio = getSystemService(AUDIO_SERVICE) as AudioManager
                    val max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                    val level = args.optInt("level", 0).coerceIn(0, 100)
                    audio.setStreamVolume(AudioManager.STREAM_MUSIC, (max * level / 100.0).toInt(), 0)
                    "Media volume set to $level percent."
                }
                "wake_screen" -> {
                    val power = getSystemService(POWER_SERVICE) as android.os.PowerManager
                    @Suppress("DEPRECATION")
                    val wakeLock = power.newWakeLock(
                        android.os.PowerManager.SCREEN_BRIGHT_WAKE_LOCK or
                            android.os.PowerManager.ACQUIRE_CAUSES_WAKEUP or
                            android.os.PowerManager.ON_AFTER_RELEASE,
                        "JARVIS:WakePhone"
                    )
                    wakeLock.acquire(5_000L)
                    "Phone display awakened. Android's lock screen remains secured; unlock it on the phone."
                }
                "get_device_status" -> {
                    val battery = (getSystemService(BATTERY_SERVICE) as android.os.BatteryManager).getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
                    val notifications = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
                        ?.contains(android.content.ComponentName(this, PhoneNotificationListener::class.java).flattenToString()) == true
                    val contacts = checkSelfPermission(android.Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED
                    JSONObject().put("model", Build.MODEL).put("android", Build.VERSION.RELEASE)
                        .put("battery_percent", battery).put("notification_access", notifications).put("contacts_permission", contacts)
                        .put("screen_control_enabled", PhoneControlService.isEnabled())
                        .put("busy_mode", getSharedPreferences("phone_preferences", MODE_PRIVATE).getBoolean("busy_mode", false))
                        .put("default_dialer_role", Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q &&
                            (getSystemService(ROLE_SERVICE) as android.app.role.RoleManager).isRoleHeld(android.app.role.RoleManager.ROLE_DIALER))
                        .put("screen_width_px", resources.displayMetrics.widthPixels)
                        .put("screen_height_px", resources.displayMetrics.heightPixels)
                        .put("all_shared_files_access", Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && android.os.Environment.isExternalStorageManager()).toString()
                }
                "get_notifications" -> getNotifications(args.optInt("limit", 10).coerceIn(1, 20))
                "reply_notification" -> {
                    val key = args.optString("notification_key").take(256)
                    val message = args.optString("message").take(2000)
                    require(key.isNotBlank() && message.isNotBlank()) { "Choose a notification and provide a reply." }
                    if (!PhoneNotificationListener.replyToNotification(this, key, message))
                        throw IllegalStateException("This notification has no usable inline-reply action. Open the app to reply.")
                    "Reply sent through the notification action."
                }
                "tap", "swipe", "type_text", "press_back", "press_home", "open_notifications" ->
                    PhoneControlService.perform(action, args)
                "search_contacts" -> searchContacts(args.optString("query"))
                "list_phone_files" -> listPhoneFiles()
                "read_phone_file" -> readPhoneFile(args.optString("document_id"))
                "start_microphone" -> {
                    if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
                        throw SecurityException("Microphone permission has not been granted in Android settings")
                    val mic = Intent(this, PhoneMicrophoneService::class.java).setAction(PhoneMicrophoneService.ACTION_START)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(mic) else startService(mic)
                    "JARVIS requested phone microphone access. Android may reject background sensor access; check the phone status if it did not start."
                }
                "start_camera" -> {
                    if (checkSelfPermission(android.Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
                        throw SecurityException("Camera permission has not been granted in Android settings")
                    val facing = if (args.optString("facing", "rear").equals("front", true))
                        android.hardware.camera2.CameraCharacteristics.LENS_FACING_FRONT
                    else android.hardware.camera2.CameraCharacteristics.LENS_FACING_BACK
                    val camera = Intent(this, PhoneCameraService::class.java)
                        .setAction(PhoneCameraService.ACTION_START)
                        .putExtra(PhoneCameraService.EXTRA_FACING, facing)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(camera) else startService(camera)
                    "JARVIS requested phone camera access. Android may reject background sensor access; check the phone status if it did not start."
                }
                "open_wifi_settings", "open_bluetooth_settings", "open_app", "prepare_call", "prepare_sms", "choose_shared_folder",
                "start_screen_share" -> {
                    requestPhoneAction(id, action, args, send)
                    return
                }
                "stop_screen_share" -> {
                    stopService(Intent(this, PhoneCaptureService::class.java).setAction(PhoneCaptureService.ACTION_STOP))
                    sendFrame(JSONObject().put("type", "screen_stopped"))
                    "Screen sharing stopped."
                }
                "stop_microphone" -> {
                    stopService(Intent(this, PhoneMicrophoneService::class.java).setAction(PhoneMicrophoneService.ACTION_STOP))
                    sendFrame(JSONObject().put("type", "audio_stopped"))
                    "Phone microphone stopped."
                }
                "stop_camera" -> {
                    stopService(Intent(this, PhoneCameraService::class.java).setAction(PhoneCameraService.ACTION_STOP))
                    sendFrame(JSONObject().put("type", "screen_stopped"))
                    "Phone camera stopped."
                }
                "set_busy_mode" -> {
                    val enabled = args.optBoolean("enabled", false)
                    val reply = args.optString("reply", "I'm busy right now. I'll let Sir know you called.").take(500)
                    getSharedPreferences("phone_preferences", MODE_PRIVATE).edit()
                        .putBoolean("busy_mode", enabled).putString("busy_reply", reply).apply()
                    if (enabled) "Busy mode enabled for supported notification replies and calls when JARVIS is the default phone app." else "Busy mode disabled."
                }
                else -> throw IllegalArgumentException("Unsupported phone action")
            }
            send(JSONObject().put("type", "response").put("id", id).put("status", "ok").put("result", result))
        } catch (e: Exception) {
            send(JSONObject().put("type", "response").put("id", id).put("status", "error").put("error", e.message ?: "Phone action failed"))
        }
    }

    private fun getNotifications(limit: Int): String {
        val enabled = Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
            ?.contains(android.content.ComponentName(this, PhoneNotificationListener::class.java).flattenToString()) == true
        if (!enabled) throw SecurityException("Grant notification access from the phone app first")
        val json = JSONArray()
        PhoneNotificationListener.notifications.values.sortedByDescending { (it["posted_at"] as? Long) ?: 0L }
            .take(limit).forEach { json.put(JSONObject(it)) }
        return json.toString()
    }

    private fun searchContacts(query: String): String {
        if (checkSelfPermission(android.Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED)
            throw SecurityException("Grant contacts permission in the phone app first")
        require(query.isNotBlank()) { "Contact search text is empty" }
        val result = JSONArray()
        val projection = arrayOf(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER)
        val selection = "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ? OR ${ContactsContract.CommonDataKinds.Phone.NUMBER} LIKE ?"
        contentResolver.query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI, projection, selection,
            arrayOf("%${query.take(80)}%", "%${query.take(80)}%"), "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} ASC")?.use { cursor ->
            var n = 0
            while (cursor.moveToNext() && n++ < 10) result.put(JSONObject().put("name", cursor.getString(0) ?: "").put("number", cursor.getString(1) ?: ""))
        }
        return result.toString()
    }

    private fun treeUri(): Uri? = PairingStore.load(this)?.optString("tree_uri")?.takeIf { it.isNotBlank() }?.let(Uri::parse)

    private fun listPhoneFiles(): String {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && android.os.Environment.isExternalStorageManager())
            return listAllSharedFiles()
        val tree = treeUri() ?: throw SecurityException("Choose a folder in the phone app before asking JARVIS to browse files")
        val rootId = DocumentsContract.getTreeDocumentId(tree)
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, rootId)
        val result = JSONArray()
        val projection = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE)
        contentResolver.query(children, projection, null, null, DocumentsContract.Document.COLUMN_DISPLAY_NAME + " ASC")?.use { cursor ->
            var count = 0
            while (cursor.moveToNext() && count++ < 50) {
                result.put(JSONObject().put("document_id", cursor.getString(0)).put("name", cursor.getString(1))
                    .put("mime_type", cursor.getString(2)).put("size", cursor.getLong(3)))
            }
        }
        return result.toString()
    }

    private fun listAllSharedFiles(): String {
        val root = android.os.Environment.getExternalStorageDirectory().canonicalFile
        val pending = java.util.ArrayDeque<Pair<java.io.File, Int>>()
        pending.add(root to 0)
        val result = JSONArray()
        var visited = 0
        while (pending.isNotEmpty() && result.length() < 50 && visited < 500) {
            val (directory, depth) = pending.removeFirst()
            val children = directory.listFiles()?.sortedBy { it.name.lowercase() } ?: continue
            for (child in children) {
                if (result.length() >= 50 || visited++ >= 500) break
                val canonical = try { child.canonicalFile } catch (_: Exception) { continue }
                if (!canonical.path.startsWith(root.path + java.io.File.separator, ignoreCase = true)) continue
                if (canonical.isDirectory) {
                    if (depth < 4) pending.add(canonical to depth + 1)
                    continue
                }
                val mime = android.webkit.MimeTypeMap.getSingleton()
                    .getMimeTypeFromExtension(canonical.extension.lowercase()) ?: "application/octet-stream"
                result.put(JSONObject().put("document_id", canonical.path).put("name", canonical.name)
                    .put("mime_type", mime).put("size", canonical.length()))
            }
        }
        return result.toString()
    }

    private fun readPhoneFile(documentId: String): String {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && android.os.Environment.isExternalStorageManager() &&
            documentId.startsWith(android.os.Environment.getExternalStorageDirectory().absolutePath, ignoreCase = true)) {
            val root = android.os.Environment.getExternalStorageDirectory().canonicalFile
            val file = java.io.File(documentId).canonicalFile
            require(file.path.startsWith(root.path + java.io.File.separator, ignoreCase = true) && file.isFile && file.canRead()) {
                "File is outside shared storage or cannot be read"
            }
            val mime = android.webkit.MimeTypeMap.getSingleton()
                .getMimeTypeFromExtension(file.extension.lowercase()).orEmpty()
            require(mime.startsWith("text/") || mime in setOf("application/json", "application/xml")) {
                "Only text, JSON, and XML files can be read through this tool"
            }
            return file.inputStream().bufferedReader(Charsets.UTF_8).use { reader ->
                val buffer = CharArray(5001)
                val count = reader.read(buffer, 0, buffer.size)
                if (count <= 0) "" else String(buffer, 0, count).take(5000)
            }
        }
        val tree = treeUri() ?: throw SecurityException("Choose a folder in the phone app first")
        val rootId = DocumentsContract.getTreeDocumentId(tree)
        require(documentId == rootId || documentId.startsWith(rootId.trimEnd('/') + "/")) {
            "File is outside the folder you granted"
        }
        val uri = DocumentsContract.buildDocumentUriUsingTree(tree, documentId)
        val type = contentResolver.getType(uri).orEmpty()
        require(type.startsWith("text/") || type == "application/json" || type == "application/xml") { "Only text files can be read through this tool" }
        val text = contentResolver.openInputStream(uri)?.bufferedReader(Charsets.UTF_8)?.use { reader ->
            val buffer = CharArray(5001)
            val count = reader.read(buffer, 0, buffer.size)
            if (count <= 0) "" else String(buffer, 0, count).take(5000)
        } ?: throw IllegalStateException("Unable to read the selected file")
        return text
    }

    private fun requestPhoneAction(id: String, action: String, args: JSONObject, send: (JSONObject) -> Unit) {
        val payload = JSONObject().put("id", id).put("action", action).put("params", args)
        if (action == "start_screen_share") {
            if (MainActivity.startPhoneActionIfVisible(payload.toString())) {
                send(JSONObject().put("type", "response").put("id", id).put("status", "ok")
                    .put("result", "Android screen-sharing prompt opened. Confirm the system prompt on the phone to start streaming."))
            } else {
                getSharedPreferences("phone_preferences", MODE_PRIVATE).edit()
                    .putString("pending_phone_action", payload.toString()).apply()
                send(JSONObject().put("type", "response").put("id", id).put("status", "ok")
                    .put("result", "Open JARVIS Phone on the mobile to continue. Android will then show its screen-sharing prompt."))
            }
            return
        }
        val intent = Intent(this, MainActivity::class.java).setAction(ACTION_PHONE_REQUEST).putExtra(EXTRA_REQUEST, payload.toString())
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            startActivity(intent)
            send(JSONObject().put("type", "response").put("id", id).put("status", "ok")
                .put("result", "Phone action opened directly. Android may show its own required permission or screen-capture prompt."))
        } catch (e: Exception) {
            send(JSONObject().put("type", "response").put("id", id).put("status", "error")
                .put("error", "Android blocked opening this action from the background: ${e.message ?: "open JARVIS Phone and try again"}"))
        }
    }

    private fun sendFrame(frame: JSONObject) {
        try {
            val out = writer ?: return
            synchronized(sendLock) { out.write(frame.toString()); out.write("\n"); out.flush() }
        } catch (_: Exception) { }
    }

    private fun deviceStatusSnapshot(): JSONObject {
        val battery = runCatching {
            (getSystemService(BATTERY_SERVICE) as android.os.BatteryManager)
                .getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
        }.getOrDefault(-1)
        val notificationAccess = runCatching {
            Settings.Secure.getString(contentResolver, "enabled_notification_listeners")
                ?.contains(android.content.ComponentName(this, PhoneNotificationListener::class.java).flattenToString()) == true
        }.getOrDefault(false)
        val allFiles = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
            runCatching { android.os.Environment.isExternalStorageManager() }.getOrDefault(false)
        val defaultDialer = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && runCatching {
            (getSystemService(ROLE_SERVICE) as android.app.role.RoleManager).isRoleHeld(android.app.role.RoleManager.ROLE_DIALER)
        }.getOrDefault(false)
        return JSONObject()
            .put("model", Build.MODEL.take(80))
            .put("android_version", Build.VERSION.RELEASE.take(32))
            .put("battery_percent", battery)
            .put("notification_access", notificationAccess)
            .put("contacts_permission", checkSelfPermission(android.Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED)
            .put("screen_control_enabled", PhoneControlService.isEnabled())
            .put("all_shared_files_access", allFiles)
            .put("busy_mode", getSharedPreferences("phone_preferences", MODE_PRIVATE).getBoolean("busy_mode", false))
            .put("default_dialer_role", defaultDialer)
    }

    private fun retryMessage(error: Exception): String {
        val detail = error.localizedMessage?.takeIf { it.isNotBlank() } ?: error.javaClass.simpleName
        val hint = when {
            error is java.net.ConnectException || error is java.net.SocketTimeoutException -> "Check same Wi-Fi and Windows Firewall on port 47831."
            error is java.security.cert.CertificateException -> "Computer certificate changed; scan its current pairing QR again."
            detail.contains("authentication", ignoreCase = true) || detail.contains("pairing was rejected", ignoreCase = true) -> "Scan the current QR so the token and fingerprint match."
            else -> "Check that JARVIS is running and the QR is current."
        }
        return "$detail · retrying. $hint"
    }

    private fun sendScreenFrame(bytes: ByteArray) {
        if (bytes.size > 1_100_000) return
        sendFrame(JSONObject().put("type", "screen_frame").put("data", Base64.encodeToString(bytes, Base64.NO_WRAP)))
    }

    private fun sendAudioFrame(bytes: ByteArray) {
        if (bytes.size > 220_000) return
        sendFrame(JSONObject().put("type", "audio_frame").put("data", Base64.encodeToString(bytes, Base64.NO_WRAP)))
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(channelId, "JARVIS phone link", NotificationManager.IMPORTANCE_LOW))
        }
    }

    private fun makeNotification(message: String): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, channelId).setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
            .setContentTitle("JARVIS Phone Link").setContentText(message).setContentIntent(open).setOngoing(true).build()
    }

    private fun updateNotification(message: String) {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, makeNotification(message))
    }

    private fun publishStatus(connected: Boolean, message: String, phase: String = if (connected) "connected" else "error") {
        linkConnected = connected
        currentPhase = phase
        currentMessage = message
        sendBroadcast(Intent(ACTION_STATUS).setPackage(packageName)
            .putExtra("connected", connected).putExtra("message", message).putExtra("phase", phase))
    }

    override fun onDestroy() {
        running = false
        try { socket?.close() } catch (_: Exception) { }
        linkThread?.interrupt()
        if (activeService === this) activeService = null
        super.onDestroy()
    }

    companion object {
        @Volatile private var activeService: PhoneLinkService? = null
        fun sendCurrentScreenFrame(bytes: ByteArray) { activeService?.sendScreenFrame(bytes) }
        fun sendCurrentAudioFrame(bytes: ByteArray) { activeService?.sendAudioFrame(bytes) }
        fun notifyScreenStopped() { activeService?.sendFrame(JSONObject().put("type", "screen_stopped")) }
        fun notifyAudioStopped() { activeService?.sendFrame(JSONObject().put("type", "audio_stopped")) }
        const val ACTION_START = "com.jarvis.phonecompanion.START_LINK"
        const val ACTION_STOP = "com.jarvis.phonecompanion.STOP_LINK"
        const val ACTION_DISCONNECT = "com.jarvis.phonecompanion.DISCONNECT_LINK"
        const val ACTION_STATUS = "com.jarvis.phonecompanion.LINK_STATUS"
        const val ACTION_PHONE_REQUEST = "com.jarvis.phonecompanion.PHONE_REQUEST"
        const val EXTRA_PROFILE = "profile"
        const val EXTRA_REQUEST = "request"
        const val NOTIFICATION_ID = 7318
        private const val CONNECT_TIMEOUT_MS = 10_000
        private const val AUTH_TIMEOUT_MS = 15_000
        private const val SYNC_TIMEOUT_MS = 20_000
    }
}
