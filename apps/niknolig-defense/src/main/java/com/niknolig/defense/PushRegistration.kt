package com.niknolig.defense

import android.content.Context
import com.google.android.gms.tasks.Tasks
import com.google.firebase.messaging.FirebaseMessaging
import java.util.concurrent.TimeUnit
import org.niknolig.devicelink.DeviceLinkBlockedException
import org.niknolig.devicelink.DeviceLinkException
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.HttpsTransport

/** Access to the authenticated device session without ever creating keys or registering a device in the background. */
internal sealed class LinkAccess {
    data class Ready(val service: DeviceLinkService) : LinkAccess()
    data object BackendMissing : LinkAccess()
    data object GateClosed : LinkAccess()
    data object Unsupported : LinkAccess()
    data object NotRegistered : LinkAccess()
    data object KeyUnavailable : LinkAccess()
}

internal fun openLinkAccess(context: Context): LinkAccess {
    val app = context.applicationContext
    val backend = BuildConfig.BACKEND_BASE_URL
    if (!backend.startsWith("https://", ignoreCase = true)) return LinkAccess.BackendMissing
    val gate = deviceLinkGate()
    if (!gate.isOpen) return LinkAccess.GateClosed
    if (!KeystoreDeviceSigner.isSupported()) return LinkAccess.Unsupported
    val store = PrefsLinkStateStore(app, DeviceLinkProfile.STATE_KEY_ALIAS)
    if (store.deviceId() == null) return LinkAccess.NotRegistered
    return runCatching {
        LinkAccess.Ready(
            DeviceLinkService(
                gate,
                HttpsTransport(backend),
                DeviceKeys.openExisting(app, DeviceLinkProfile.DEVICE_KEY_ALIAS),
                store,
            ),
        )
    }.getOrDefault(LinkAccess.KeyUnavailable)
}

/** Keeps this installation's Firebase token registered with the backend, for this app's own Firebase project only. */
internal object PushRegistration {
    private const val REFRESH_AFTER_MILLIS = 7L * 24 * 60 * 60 * 1000
    private const val TOKEN_TIMEOUT_SECONDS = 20L
    private val lock = Any()

    /** Blocking; call off the main thread. Registers a new or changed token and refreshes an old registration. */
    fun ensure(context: Context, force: Boolean = false, nowMillis: Long = System.currentTimeMillis()): PushStatus =
        synchronized(lock) {
            val app = context.applicationContext
            val prefs = BackgroundPrefs(app)
            attempt(app, prefs, force, nowMillis).also { prefs.pushStatus = it }
        }

    /** Removes the backend registration and invalidates the Firebase token, e.g. on sign-out. Best effort. */
    fun release(context: Context) = synchronized(lock) {
        val app = context.applicationContext
        val prefs = BackgroundPrefs(app)
        if (prefs.registeredToken != null) {
            (openLinkAccess(app) as? LinkAccess.Ready)?.let { runCatching { it.service.unregisterPushToken() } }
        }
        if (FirebaseSettings.fromBuild().isConfigured && FirebaseSetup.initialize(app)) {
            runCatching { Tasks.await(FirebaseMessaging.getInstance().deleteToken(), TOKEN_TIMEOUT_SECONDS, TimeUnit.SECONDS) }
        }
        prefs.registeredToken = null
        prefs.registeredAtMillis = 0
        prefs.pushStatus = PushStatus.UNKNOWN
    }

    private fun attempt(app: Context, prefs: BackgroundPrefs, force: Boolean, now: Long): PushStatus {
        if (!FirebaseSettings.fromBuild().isConfigured || !FirebaseSetup.initialize(app)) {
            return PushStatus.NOT_CONFIGURED
        }
        if (!prefs.pushEnabled) {
            if (prefs.registeredToken != null) {
                val access = openLinkAccess(app)
                if (access is LinkAccess.Ready) {
                    try {
                        access.service.unregisterPushToken()
                        prefs.registeredToken = null
                        prefs.registeredAtMillis = 0
                    } catch (_: Exception) {
                        // The next run retries; push stays disabled locally either way.
                    }
                }
            }
            return PushStatus.DISABLED
        }
        val access = when (val opened = openLinkAccess(app)) {
            is LinkAccess.Ready -> opened
            LinkAccess.GateClosed, LinkAccess.BackendMissing -> return PushStatus.GATE_CLOSED
            LinkAccess.Unsupported -> return PushStatus.UNSUPPORTED_ANDROID
            LinkAccess.NotRegistered -> return PushStatus.NOT_REGISTERED
            LinkAccess.KeyUnavailable -> return PushStatus.FAILED
        }
        val token = runCatching {
            Tasks.await(FirebaseMessaging.getInstance().token, TOKEN_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        }.getOrNull()
        if (token.isNullOrBlank()) return PushStatus.TOKEN_UNAVAILABLE
        if (!force && token == prefs.registeredToken && now - prefs.registeredAtMillis < REFRESH_AFTER_MILLIS) {
            return PushStatus.REGISTERED
        }
        return try {
            access.service.registerPushToken(token)
            prefs.registeredToken = token
            prefs.registeredAtMillis = now
            PushStatus.REGISTERED
        } catch (_: DeviceLinkBlockedException) {
            PushStatus.GATE_CLOSED
        } catch (error: DeviceLinkException) {
            if (error.statusCode == 503) PushStatus.BACKEND_PUSH_UNAVAILABLE
            else if (error.isReconnectable()) PushStatus.OFFLINE
            else PushStatus.FAILED
        } catch (error: Exception) {
            if (error.isReconnectable()) PushStatus.OFFLINE else PushStatus.FAILED
        }
    }
}
