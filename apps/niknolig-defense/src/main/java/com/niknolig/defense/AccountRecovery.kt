package com.niknolig.defense

import android.content.Context
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/**
 * Redirect targets of the account service e-mails. The recovery link carries only a single-use PKCE code that is useless
 * without this app's verifier. The confirmation link may carry session tokens, so it is an HTTPS page on the backend
 * host and never a custom URL scheme, which Android does not bind exclusively to one app.
 */
internal object AccountRedirects {
    const val CONFIRMED_PATH = "/account/confirmed"

    val recovery: String get() = "${BuildConfig.APPLICATION_ID}://auth/recovery"
    /** Empty when the backend origin is not a valid HTTPS origin, which the account client rejects. */
    val confirmed: String get() = confirmation(BuildConfig.BACKEND_BASE_URL).orEmpty()

    fun confirmation(backendBaseUrl: String): String? {
        val uri = runCatching { java.net.URI(backendBaseUrl.trim()) }.getOrNull() ?: return null
        val host = uri.host
        if (uri.scheme?.lowercase() != "https" || host.isNullOrEmpty() || uri.rawUserInfo != null) return null
        return java.net.URI("https", null, host.lowercase(), uri.port, CONFIRMED_PATH, null, null).toString()
    }

    fun isVerifiedHttps(value: String): Boolean {
        val uri = runCatching { java.net.URI(value) }.getOrNull() ?: return false
        return uri.scheme?.lowercase() == "https" && !uri.host.isNullOrEmpty() && uri.rawUserInfo == null &&
            uri.rawPath == CONFIRMED_PATH
    }
}

/** PKCE pair: only the challenge leaves the device with the reset request, the verifier stays app-private. */
internal class PkcePair(val verifier: String, val challenge: String) {
    companion object {
        fun create(random: SecureRandom = SecureRandom()): PkcePair {
            val bytes = ByteArray(48).also(random::nextBytes)
            val verifier = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
            return PkcePair(verifier, challengeFor(verifier))
        }

        fun challengeFor(verifier: String): String = Base64.getUrlEncoder().withoutPadding()
            .encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))
    }
}

/** Outcome of reading a recovery deep link; the code is single-use and exchanged together with the stored verifier. */
internal sealed class RecoveryLink {
    data class Code(val value: String) : RecoveryLink()
    data object Expired : RecoveryLink()
    data object Invalid : RecoveryLink()

    companion object {
        /** Errors may arrive in the query or the fragment depending on the account service version. */
        fun parse(encodedQuery: String?, encodedFragment: String?): RecoveryLink {
            val params = parameters(encodedQuery) + parameters(encodedFragment)
            val errorCode = params["error_code"]
            return when {
                errorCode == "otp_expired" || errorCode == "flow_state_expired" -> Expired
                params.containsKey("error") || params.containsKey("error_code") -> Invalid
                else -> params["code"]?.takeIf { it.isNotBlank() && it.length <= 512 }?.let(::Code) ?: Invalid
            }
        }

        fun hasError(encodedQuery: String?, encodedFragment: String?): Boolean =
            (parameters(encodedQuery) + parameters(encodedFragment)).let { it.containsKey("error") || it.containsKey("error_code") }

        private fun parameters(encoded: String?): Map<String, String> = encoded.orEmpty().split('&')
            .mapNotNull { pair ->
                val index = pair.indexOf('=')
                if (index <= 0) null else runCatching {
                    URLDecoder.decode(pair.substring(0, index), "UTF-8") to URLDecoder.decode(pair.substring(index + 1), "UTF-8")
                }.getOrNull()
            }.toMap()
    }
}

/** Keeps the PKCE verifier of the pending reset request in app-private storage for at most one hour. */
internal class RecoveryVerifierStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("account_recovery", Context.MODE_PRIVATE)

    fun save(verifier: String, nowMillis: Long = System.currentTimeMillis()) {
        prefs.edit().putString(KEY_VERIFIER, verifier).putLong(KEY_TIME, nowMillis).commit()
    }

    fun load(nowMillis: Long = System.currentTimeMillis()): String? {
        val savedAt = prefs.getLong(KEY_TIME, 0L)
        val verifier = prefs.getString(KEY_VERIFIER, null)
        if (verifier == null || nowMillis - savedAt !in 0..MAX_AGE_MILLIS) {
            clear()
            return null
        }
        return verifier
    }

    fun clear() {
        prefs.edit().remove(KEY_VERIFIER).remove(KEY_TIME).commit()
    }

    private companion object {
        const val KEY_VERIFIER = "verifier"
        const val KEY_TIME = "saved_at"
        const val MAX_AGE_MILLIS = 60L * 60L * 1000L
    }
}

/** Requests the reset mail; the link opens [PasswordRecoveryActivity] on this device. Blocking: call off the main thread. */
internal fun requestPasswordReset(context: Context, email: String): AccountSignInResult {
    val pair = PkcePair.create()
    val store = RecoveryVerifierStore(context)
    store.save(pair.verifier)
    val result = AccountSession.signIn().recover(email, AccountRedirects.recovery, pair.challenge)
    if (result != AccountSignInResult.RecoverySent) store.clear()
    return result
}
