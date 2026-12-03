package com.jarvis.phonecompanion

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build

class PairingBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val profile = PairingStore.load(context)
        if (intent.action != Intent.ACTION_BOOT_COMPLETED || profile == null ||
            profile.optString("host").isBlank() || profile.optString("token").isBlank()) return
        try {
            val service = Intent(context, PhoneLinkService::class.java).setAction(PhoneLinkService.ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(service)
            else context.startService(service)
        } catch (_: Exception) { }
    }
}
