package com.niknolig.defense

import android.content.Context
import android.content.SharedPreferences
import android.util.Base64
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.HttpsTransport
import org.niknolig.devicelink.LedgerStorage
import org.niknolig.devicelink.MessageSync
import org.niknolig.devicelink.MessagingLedger
import org.niknolig.devicelink.SyncResult
import org.niknolig.devicelink.asMessagingRemote

/** Keystore-sealed on-device storage for the messaging ledger (messages, outbox, activity feed, peer cache). */
internal class PrefsLedgerStorage(context: Context, alias: String) : LedgerStorage {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("messaging_ledger", Context.MODE_PRIVATE)
    private val sealer = KeystoreSealer(alias)

    override fun read(): String? {
        val sealed = prefs.getString(KEY, null) ?: return null
        return runCatching { String(sealer.open(Base64.decode(sealed, Base64.NO_WRAP)), Charsets.UTF_8) }.getOrNull()
    }

    override fun write(text: String) {
        val sealed = sealer.seal(text.toByteArray(Charsets.UTF_8))
        prefs.edit().putString(KEY, Base64.encodeToString(sealed, Base64.NO_WRAP)).commit()
    }

    override fun clear() {
        prefs.edit().remove(KEY).commit()
        sealer.delete()
    }

    private companion object {
        const val KEY = "ledger"
    }
}

/** Process-wide access to the local message store and its synchronisation with the backend. */
internal object LocalMessaging {
    private val syncLock = Any()
    @Volatile private var cached: MessagingLedger? = null

    fun ledger(context: Context): MessagingLedger = cached ?: synchronized(this) {
        cached ?: MessagingLedger(
            PrefsLedgerStorage(context.applicationContext, DeviceLinkProfile.MESSAGING_KEY_ALIAS),
        ).also { cached = it }
    }

    /** Blocking; call off the main thread. Sends the outbox and merges received events; failures keep the outbox. */
    fun sync(context: Context): SyncResult = synchronized(syncLock) {
        val app = context.applicationContext
        runCatching {
            val token = AccountSession.token()
            val store = PrefsLinkStateStore(app, DeviceLinkProfile.STATE_KEY_ALIAS)
            val service = DeviceLinkService(
                deviceLinkGate(),
                HttpsTransport(BuildConfig.BACKEND_BASE_URL),
                DeviceKeys.open(app, DeviceLinkProfile.DEVICE_KEY_ALIAS),
                store,
            )
            if (!service.isRegistered) {
                if (token == null) throw DeviceLinkNetworkException(false)
                DeviceRegistration.ensureRegistered(app, token)
            }
            MessageSync.run(ledger(app), service.asMessagingRemote(store.deviceId()))
        }.getOrElse { SyncResult(0, 0, it) }
    }

    fun clear(context: Context) = synchronized(this) {
        ledger(context).clear()
        cached = null
    }
}
