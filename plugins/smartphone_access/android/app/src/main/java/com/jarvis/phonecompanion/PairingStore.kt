package com.jarvis.phonecompanion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Keeps the long-lived pairing profile encrypted by a non-exportable Android Keystore key. */
object PairingStore {
    private const val alias = "jarvis_phone_pairing_v1"
    private const val prefsName = "phone_link_secure"
    private const val profileKey = "encrypted_profile"

    @Synchronized private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(alias,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true)
            .build())
        return generator.generateKey()
    }

    @Synchronized fun save(context: Context, profile: JSONObject) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val ciphertext = cipher.doFinal(profile.toString().toByteArray(Charsets.UTF_8))
        val packed = cipher.iv + ciphertext
        context.getSharedPreferences(prefsName, Context.MODE_PRIVATE).edit()
            .putString(profileKey, Base64.encodeToString(packed, Base64.NO_WRAP)).apply()
    }

    @Synchronized fun load(context: Context): JSONObject? {
        val encoded = context.getSharedPreferences(prefsName, Context.MODE_PRIVATE)
            .getString(profileKey, null) ?: return null
        return try {
            val packed = Base64.decode(encoded, Base64.NO_WRAP)
            require(packed.size > 12)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, packed.copyOfRange(0, 12)))
            JSONObject(String(cipher.doFinal(packed.copyOfRange(12, packed.size)), Charsets.UTF_8))
        } catch (_: Exception) { null }
    }

    @Synchronized fun clear(context: Context) {
        val tree = load(context)?.optString("tree_uri").orEmpty()
        if (tree.isNotBlank()) {
            try { context.contentResolver.releasePersistableUriPermission(android.net.Uri.parse(tree), android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            catch (_: Exception) { }
        }
        context.getSharedPreferences(prefsName, Context.MODE_PRIVATE).edit().remove(profileKey).apply()
        try {
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        } catch (_: Exception) { }
    }
}
