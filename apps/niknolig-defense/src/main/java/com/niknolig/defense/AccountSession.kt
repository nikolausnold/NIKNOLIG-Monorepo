package com.niknolig.defense

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.util.Base64
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import org.niknolig.devicelink.AppAreaClaim
import org.niknolig.devicelink.Json

/** Persists only the refresh token, AES-GCM sealed under a non-exportable Keystore key private to this app. */
internal class RefreshTokenStore(context: Context, alias: String) {
    private val prefs = context.applicationContext.getSharedPreferences("account_session", Context.MODE_PRIVATE)
    private val sealer = KeystoreSealer(alias)

    fun load(): String? {
        val sealed = prefs.getString(KEY, null) ?: return null
        return runCatching {
            String(sealer.open(Base64.decode(sealed, Base64.NO_WRAP)), Charsets.UTF_8)
        }.getOrNull()?.takeIf { it.isNotBlank() }
    }

    fun save(refreshToken: String) {
        val sealed = sealer.seal(refreshToken.toByteArray(Charsets.UTF_8))
        prefs.edit().putString(KEY, Base64.encodeToString(sealed, Base64.NO_WRAP)).commit()
    }

    fun clear() {
        prefs.edit().remove(KEY).commit()
        runCatching { sealer.delete() }
    }

    private companion object {
        const val KEY = "refresh_token"
    }
}

/** Seconds to wait before renewing a token that expires at [expiresAtSeconds]: renew a minute and a half early. */
internal fun renewalDelaySeconds(expiresAtSeconds: Long, nowSeconds: Long): Long =
    (expiresAtSeconds - nowSeconds - RENEW_MARGIN_SECONDS).coerceAtLeast(MIN_RENEW_DELAY_SECONDS)

private const val RENEW_MARGIN_SECONDS = 90L
private const val MIN_RENEW_DELAY_SECONDS = 15L

/** Account session of this app only: the access token lives in memory, the refresh token in sealed storage. */
internal object AccountSession {
    private const val KEY_ALIAS = "niknolig_defense_account_session_v1"

    private val lock = Any()
    private var generation = 0L
    private var logoutGeneration = 0L
    private var accessToken: String? = null
    private var restoreOperation: RestoreOperation? = null
    private var renewal: ScheduledFuture<*>? = null
    private val renewalBackoff = ReconnectBackoff(baseMillis = 5_000, maxMillis = 60_000)
    private val scheduler by lazy {
        Executors.newSingleThreadScheduledExecutor { Thread(it, "account-renewal").apply { isDaemon = true } }
    }

    private class RestoreOperation(val attempt: Long, val logoutGeneration: Long) {
        val completed = CountDownLatch(1)
        var started = false
        var result: AccountSignInResult = AccountSignInResult.Failed
    }

    fun token(): String? = synchronized(lock) {
        accessToken?.takeIf(::isValidSessionToken) ?: run {
            accessToken = null
            null
        }
    }

    fun hasStoredSession(context: Context): Boolean = synchronized(lock) {
        RefreshTokenStore(context, KEY_ALIAS).load() != null
    }

    fun signIn(): AccountSignIn = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY)

    fun beginAuthentication(): Long = synchronized(lock) { ++generation }

    fun beginRestore(): Long = synchronized(lock) {
        restoreOperation?.takeIf { it.attempt == generation }?.let { return@synchronized it.attempt }
        val attempt = ++generation
        restoreOperation = RestoreOperation(attempt, logoutGeneration)
        attempt
    }

    /** Keeps the token for this process and stores the refresh token so the next start stays signed in. */
    fun establish(
        context: Context,
        result: AccountSignInResult.Success,
        attempt: Long,
        revokeOnRejection: Boolean = true,
    ): Boolean {
        if (!isValidSessionToken(result.accessToken)) {
            if (revokeOnRejection) signIn().signOut(result.accessToken)
            return false
        }
        val published = synchronized(lock) {
            if (attempt != generation) {
                false
            } else {
                val store = RefreshTokenStore(context, KEY_ALIAS)
                result.refreshToken?.let { runCatching { store.save(it) } } ?: store.clear()
                accessToken = result.accessToken
                if (result.refreshToken != null) scheduleRenewal(context.applicationContext, result.accessToken)
                true
            }
        }
        if (!published && revokeOnRejection) signIn().signOut(result.accessToken)
        return published
    }

    /**
     * Restores the stored session with a blocking network call (run off the main thread). A rejected refresh token
     * ends the stored session; transport and server failures keep it so a later start can retry.
     */
    fun restore(context: Context, attempt: Long): AccountSignInResult {
        val operation = synchronized(lock) {
            restoreOperation?.takeIf { it.attempt == attempt && attempt == generation }
                ?: return AccountSignInResult.Failed
        }
        val runRestore = synchronized(lock) {
            if (operation.started) false else {
                operation.started = true
                true
            }
        }
        if (!runRestore) {
            return try {
                operation.completed.await()
                operation.result
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                AccountSignInResult.Failed
            }
        }

        val result = runCatching { restoreOnce(context, operation) }
            .getOrDefault(AccountSignInResult.Failed)
        operation.result = result
        synchronized(lock) {
            if (restoreOperation === operation) restoreOperation = null
        }
        operation.completed.countDown()
        return result
    }

    private fun restoreOnce(context: Context, operation: RestoreOperation): AccountSignInResult {
        val attempt = operation.attempt
        if (synchronized(lock) { attempt != generation }) return AccountSignInResult.Failed
        token()?.let { return AccountSignInResult.Success(it) }
        val store = RefreshTokenStore(context, KEY_ALIAS)
        val stored = store.load() ?: return AccountSignInResult.InvalidCredentials
        val result = signIn().refresh(stored)
        when (result) {
            is AccountSignInResult.Success -> {
                if (!establish(context, result, attempt, revokeOnRejection = false)) {
                    if (synchronized(lock) {
                            attempt == generation || logoutGeneration != operation.logoutGeneration
                        }
                    ) {
                        signIn().signOut(result.accessToken)
                    }
                    clearIfCurrent(context, attempt)
                    return AccountSignInResult.Failed
                }
            }
            AccountSignInResult.InvalidCredentials -> clearIfCurrent(context, attempt)
            else -> Unit
        }
        return result
    }

    /**
     * Renews the access token shortly before it expires so open screens never fall back to the sign-in. A rejected
     * refresh token ends the stored session; transport and server failures retry with a growing delay.
     */
    private fun scheduleRenewal(context: Context, token: String, delaySeconds: Long? = null) = synchronized(lock) {
        renewal?.cancel(false)
        val delay = delaySeconds ?: runCatching {
            val payload = token.split('.')[1]
            val claims = Json.decodeObject(
                String(Base64.decode(payload, Base64.URL_SAFE or Base64.NO_WRAP), Charsets.UTF_8),
            )
            renewalDelaySeconds((claims["exp"] as Number).toLong(), System.currentTimeMillis() / 1000)
        }.getOrDefault(MIN_RENEW_DELAY_SECONDS)
        val scheduledGeneration = generation
        renewal = scheduler.schedule({ renew(context, scheduledGeneration) }, delay, TimeUnit.SECONDS)
    }

    private fun renew(context: Context, scheduledGeneration: Long) {
        var current: String? = null
        var attempt = 0L
        var logouts = 0L
        synchronized(lock) {
            if (scheduledGeneration != generation) return
            current = accessToken
            attempt = ++generation
            logouts = logoutGeneration
        }
        val token = current ?: return
        val stored = RefreshTokenStore(context, KEY_ALIAS).load() ?: return
        when (val result = signIn().refresh(stored)) {
            is AccountSignInResult.Success -> {
                renewalBackoff.reset()
                if (!establish(context, result, attempt, revokeOnRejection = false) &&
                    synchronized(lock) { logoutGeneration != logouts }
                ) {
                    signIn().signOut(result.accessToken)
                }
            }
            AccountSignInResult.InvalidCredentials -> clearIfCurrent(context, attempt)
            else -> synchronized(lock) {
                if (attempt == generation) {
                    scheduleRenewal(context, token, renewalBackoff.nextDelayMillis() / 1000)
                }
            }
        }
    }

    /** Forgets the session locally right away; the server-side revocation is best effort (run off the main thread). */
    fun end(context: Context) {
        val previous = synchronized(lock) {
            generation++
            logoutGeneration++
            renewal?.cancel(false)
            renewal = null
            accessToken.also {
                accessToken = null
                RefreshTokenStore(context, KEY_ALIAS).clear()
            }
        }
        LocalMessaging.clear(context)
        BackgroundServices.onSignedOut(context)
        runCatching { MemoryConsentStore(context).clear() }
        if (previous != null) signIn().signOut(previous)
    }

    /** Drops only the in-memory token, e.g. when the backend rejected it; the refresh token can renew it. */
    fun expire() = synchronized(lock) {
        generation++
        accessToken = null
    }

    private fun clearIfCurrent(context: Context, attempt: Long) = synchronized(lock) {
        if (attempt == generation) {
            accessToken = null
            RefreshTokenStore(context, KEY_ALIAS).clear()
        }
    }

    private fun isValidSessionToken(token: String): Boolean {
        return runCatching {
            val payload = token.split('.').getOrNull(1) ?: error("Missing JWT payload")
            val claims = Json.decodeObject(
                String(Base64.decode(payload, Base64.URL_SAFE or Base64.NO_WRAP), Charsets.UTF_8),
            )
            val expiresAt = (claims["exp"] as? Number)?.toLong() ?: error("Missing JWT expiry")
            if (expiresAt <= System.currentTimeMillis() / 1000) error("Expired JWT")
            AppAreaClaim.require(token, DeviceLinkProfile.APP_AREA, System.currentTimeMillis() / 1000)
            true
        }.getOrDefault(false)
    }
}

internal fun Activity.requireAccountSession(): Boolean {
    if (isFinishing || isDestroyed) return false
    if (AccountSession.token() != null) return true
    startActivity(
        Intent(this, LoginActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NEW_TASK),
    )
    finish()
    return false
}
