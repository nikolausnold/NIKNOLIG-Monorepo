package com.niknolig.defense

import android.content.Context
import android.util.Base64

/** Keeps the long-term memory consent receipt sealed with a Keystore key; the server only stores its hash. */
internal class MemoryConsentStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("memory_consent", Context.MODE_PRIVATE)
    private val sealer = KeystoreSealer("niknolig_defense_memory_consent_v1")

    fun load(): String? {
        val sealed = prefs.getString("receipt", null) ?: return null
        return runCatching {
            String(sealer.open(Base64.decode(sealed, Base64.NO_WRAP)), Charsets.UTF_8)
        }.getOrNull()
    }

    fun save(receipt: String) {
        val sealed = sealer.seal(receipt.toByteArray(Charsets.UTF_8))
        prefs.edit().putString("receipt", Base64.encodeToString(sealed, Base64.NO_WRAP)).commit()
    }

    fun clear() {
        prefs.edit().clear().commit()
        runCatching { sealer.delete() }
    }
}
