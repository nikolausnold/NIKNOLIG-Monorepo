package com.niknolig.defense

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.URL
import java.net.URLEncoder
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.UUID
import javax.crypto.Cipher
import javax.net.ssl.SSLException
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.net.ssl.HttpsURLConnection
import org.niknolig.devicelink.AppAreaClaimException
import org.niknolig.devicelink.DeviceLinkBlockedException
import org.niknolig.devicelink.DeviceLinkException
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkNotRegisteredException
import org.niknolig.devicelink.DeviceLinkProtocolException
import org.niknolig.devicelink.DeviceLinkGate
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.DeviceSession
import org.niknolig.devicelink.DeviceSigner
import org.niknolig.devicelink.HttpsTransport
import org.niknolig.devicelink.Json
import org.niknolig.devicelink.LinkStateStore

private const val ANDROID_KEYSTORE = "AndroidKeyStore"

internal fun deviceLinkPairingGate(): PairingGate {
    val securityGate = PairingGate.evaluate()
    return if (BuildConfig.DEVICE_LINK_P0_APPROVED) securityGate
    else PairingGate.Blocked(
        ((securityGate as? PairingGate.Blocked)?.blockers.orEmpty() +
            PairingBlocker.SECURITYCHAIN_P0_NOT_APPROVED).distinct(),
    )
}

internal fun deviceLinkGate() = DeviceLinkGate(deviceLinkPairingGate() == PairingGate.Open)

internal fun Context.activeDeviceLinkCount(): Int? = runCatching {
    val store = PrefsLinkStateStore(applicationContext, DeviceLinkProfile.STATE_KEY_ALIAS)
    if (store.deviceId() == null) return@runCatching 0
    val gate = deviceLinkGate()
    val signer = if (gate.isOpen) DeviceKeys.open(applicationContext, DeviceLinkProfile.DEVICE_KEY_ALIAS)
    else DeviceKeys.openExisting(applicationContext, DeviceLinkProfile.DEVICE_KEY_ALIAS)
    DeviceLinkService(
        gate,
        HttpsTransport(BuildConfig.BACKEND_BASE_URL),
        signer,
        store,
    ).links().count { it.state == "active" }
}.getOrNull()

/** Device identity key. Device keys must remain non-exportable in Android Keystore. */
internal interface DeviceKey : DeviceSigner {
    /** Removes the key material; the device identity must be registered again afterwards. */
    fun deleteKey()
}

/** Non-exportable Ed25519 device key in the Android Keystore (requires Android 13 / API 33). */
internal class KeystoreDeviceSigner(private val alias: String) : DeviceKey {
    private val keyStore: KeyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }

    override val publicKey: ByteArray
        get() {
            ensureKey()
            val encoded = keyStore.getCertificate(alias).publicKey.encoded
            check(encoded.size == ED25519_SPKI_BYTES) { "Unexpected Ed25519 key encoding" }
            return encoded.copyOfRange(encoded.size - 32, encoded.size)
        }

    override fun sign(message: ByteArray): ByteArray {
        ensureKey()
        val privateKey = keyStore.getKey(alias, null) as PrivateKey
        return Signature.getInstance("Ed25519").run {
            initSign(privateKey)
            update(message)
            sign()
        }
    }

    private fun ensureKey() {
        check(isSupported()) { "Ed25519 device keys need Android 13 or newer" }
        if (keyStore.containsAlias(alias)) return
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("ed25519"))
            .setDigests(KeyProperties.DIGEST_NONE)
            .build()
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE).run {
            initialize(spec)
            generateKeyPair()
        }
    }

    override fun deleteKey() {
        if (keyStore.containsAlias(alias)) keyStore.deleteEntry(alias)
    }

    fun exists(): Boolean = keyStore.containsAlias(alias)

    companion object {
        private const val ED25519_SPKI_BYTES = 44
        fun isSupported(): Boolean = Build.VERSION.SDK_INT >= 33
    }
}

/** AES-GCM sealing under a non-exportable Android Keystore key (Android 6+). Output is IV || ciphertext. */
internal class KeystoreSealer(private val alias: String) {
    private val keyStore: KeyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }

    fun seal(plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, secretKey())
        return cipher.iv + cipher.doFinal(plain)
    }

    fun open(sealed: ByteArray): ByteArray {
        require(sealed.size > IV_BYTES) { "Sealed data too short" }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, secretKey(), GCMParameterSpec(128, sealed, 0, IV_BYTES))
        return cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
    }

    fun delete() {
        if (keyStore.containsAlias(alias)) keyStore.deleteEntry(alias)
    }

    private fun secretKey(): SecretKey {
        (keyStore.getKey(alias, null) as? SecretKey)?.let { return it }
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE).run {
            init(spec)
            generateKey()
        }
    }

    private companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
    }
}

/** Uses only non-exportable Android Keystore Ed25519 keys; unsupported devices fail closed. */
internal object DeviceKeys {
    const val MODE_KEYSTORE = "keystore"
    const val MODE_SOFTWARE = "software"
    private const val PREFS = "device_link_key"
    private const val KEY_MODE = "mode"

    fun open(context: Context, deviceAlias: String): DeviceKey {
        val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        return when (prefs.getString(KEY_MODE, null)) {
            MODE_KEYSTORE -> KeystoreDeviceSigner(deviceAlias).also {
                check(it.exists()) { "The registered Android Keystore device key is missing." }
                it.sign(ByteArray(1))
            }
            MODE_SOFTWARE -> throw IllegalStateException("Software device keys are not supported.")
            else -> choose(deviceAlias, prefs)
        }
    }

    fun openExisting(context: Context, deviceAlias: String): DeviceKey {
        val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        check(prefs.getString(KEY_MODE, null) == MODE_KEYSTORE) {
            "The registered Android Keystore device key is unavailable."
        }
        return KeystoreDeviceSigner(deviceAlias).also {
            check(it.exists()) { "The registered Android Keystore device key is missing." }
            it.sign(ByteArray(1))
        }
    }

    private fun choose(deviceAlias: String, prefs: SharedPreferences): DeviceKey {
        val keystoreKey = KeystoreDeviceSigner(deviceAlias)
        check(KeystoreDeviceSigner.isSupported()) {
            "Non-exportable Ed25519 device keys need Android 13 or newer."
        }
        keystoreKey.sign(ByteArray(1))
        check(prefs.edit().putString(KEY_MODE, MODE_KEYSTORE).commit()) {
            "Could not persist device key mode."
        }
        return keystoreKey
    }

    /** Forgets the stored choice; call together with [DeviceKey.deleteKey]. */
    fun reset(context: Context) {
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(KEY_MODE).commit()
    }
}

/** Link state in app-private preferences; session tokens are AES-GCM encrypted with a Keystore key. */
internal class PrefsLinkStateStore(context: Context, private val keyAlias: String) : LinkStateStore {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("device_link_state", Context.MODE_PRIVATE)
    private val sealer = KeystoreSealer(keyAlias)

    fun installationId(): String = synchronized(this) {
        prefs.getString(KEY_INSTALLATION, null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString(KEY_INSTALLATION, it).apply()
        }
    }

    override fun deviceId(): String? = prefs.getString(KEY_DEVICE, null)

    override fun saveDeviceId(id: String) {
        prefs.edit().putString(KEY_DEVICE, id).apply()
    }

    override fun session(): DeviceSession? {
        val sealed = prefs.getString(KEY_SESSION, null) ?: return null
        return runCatching {
            val parts = String(sealer.open(Base64.decode(sealed, Base64.NO_WRAP)), Charsets.UTF_8).split('\n')
            DeviceSession(parts[0], parts[1])
        }.getOrNull()
    }

    override fun saveSession(session: DeviceSession) {
        val sealed = sealer.seal("${session.accessToken}\n${session.refreshToken}".toByteArray(Charsets.UTF_8))
        prefs.edit().putString(KEY_SESSION, Base64.encodeToString(sealed, Base64.NO_WRAP)).commit()
    }

    override fun clearSession() {
        prefs.edit().remove(KEY_SESSION).commit()
    }

    override fun clear() {
        // A revoked installation id is rejected by the backend, so re-registration needs a fresh one.
        prefs.edit().remove(KEY_SESSION).remove(KEY_DEVICE).remove(KEY_INSTALLATION).commit()
        sealer.delete()
    }

    private companion object {
        const val KEY_INSTALLATION = "installation_id"
        const val KEY_DEVICE = "device_id"
        const val KEY_SESSION = "session"
    }
}

internal sealed class AccountSignInResult {
    data class Success(val accessToken: String, val refreshToken: String? = null) : AccountSignInResult()
    data object NotConfigured : AccountSignInResult()
    data object InvalidCredentials : AccountSignInResult()
    data object EmailNotConfirmed : AccountSignInResult()
    data object RateLimited : AccountSignInResult()
    data object ServerError : AccountSignInResult()
    data object TlsError : AccountSignInResult()
    data object TimedOut : AccountSignInResult()
    data object NetworkError : AccountSignInResult()
    data object Failed : AccountSignInResult()
    data object SignedUp : AccountSignInResult()
    data object ConfirmationResent : AccountSignInResult()
    data object RecoverySent : AccountSignInResult()
    data object WeakPassword : AccountSignInResult()
    data object InvalidEmail : AccountSignInResult()
    data object AlreadyRegistered : AccountSignInResult()
    data object EmailChangeRequested : AccountSignInResult()
    data object PasswordChanged : AccountSignInResult()
    data object SamePassword : AccountSignInResult()
    /** The account service refused this app's own configuration (key, project or provider), not the user's input. */
    data object ConfigRejected : AccountSignInResult()
}

internal data class AccountProfile(val id: String, val email: String, val emailVerified: Boolean)

/** Supabase password sign-in, session refresh and logout. Passwords are used once and never persisted. */
internal class AccountSignIn(
    private val authUrl: String,
    private val publicKey: String,
    private val openConnection: (URL) -> HttpsURLConnection = { it.openConnection() as HttpsURLConnection },
) {
    /** Only an explicit credentials answer is reported as wrong credentials; other rejections keep their own result. */
    fun signIn(email: String, password: String): AccountSignInResult =
        tokenRequest("password", mapOf("email" to email, "password" to password), AccountSignInResult.Failed)

    /** A rejected refresh token maps to [AccountSignInResult.InvalidCredentials]; only real transport loss is offline. */
    fun refresh(refreshToken: String): AccountSignInResult =
        tokenRequest("refresh_token", mapOf("refresh_token" to refreshToken), AccountSignInResult.InvalidCredentials)

    /** Redeems the PKCE code from a recovery link; the verifier proves that this app instance asked for it. */
    fun exchangeCode(authCode: String, codeVerifier: String): AccountSignInResult =
        tokenRequest("pkce", mapOf("auth_code" to authCode, "code_verifier" to codeVerifier), AccountSignInResult.Failed)

    /** Creates the account in this app's Supabase project; the project sends the verification e-mail. */
    fun signUp(email: String, password: String, redirectTo: String? = null): AccountSignInResult =
        if (!isConfirmationRedirect(redirectTo)) {
            AccountSignInResult.NotConfigured
        } else {
            post(
                "/auth/v1/signup${redirectQuery(redirectTo)}",
                mapOf("email" to email, "password" to password),
                AccountSignInResult.Failed,
            ) { AccountSignInResult.SignedUp }
        }

    /** Confirmation mails may carry session tokens, so only the verified HTTPS page (or the service default) is allowed. */
    private fun isConfirmationRedirect(redirectTo: String?): Boolean =
        redirectTo == null || AccountRedirects.isVerifiedHttps(redirectTo)

    /** Asks Supabase to send the verification e-mail again; the answer never reveals whether the address exists. */
    fun resendConfirmation(email: String, redirectTo: String? = null): AccountSignInResult =
        if (!isConfirmationRedirect(redirectTo)) {
            AccountSignInResult.NotConfigured
        } else {
            post(
                "/auth/v1/resend${redirectQuery(redirectTo)}",
                mapOf("type" to "signup", "email" to email),
                AccountSignInResult.Failed,
            ) { AccountSignInResult.ConfirmationResent }
        }

    /** Asks Supabase to send the password-reset e-mail; the answer never reveals whether the address exists. */
    fun recover(email: String, redirectTo: String? = null, codeChallenge: String? = null): AccountSignInResult = post(
        "/auth/v1/recover${redirectQuery(redirectTo)}",
        if (codeChallenge == null) mapOf("email" to email)
        else mapOf("email" to email, "code_challenge" to codeChallenge, "code_challenge_method" to "s256"),
        AccountSignInResult.Failed,
    ) { AccountSignInResult.RecoverySent }

    /** Asks Supabase to change the address; it sends confirmation mails and keeps the old address until confirmed. */
    fun changeEmail(accessToken: String, newEmail: String): AccountSignInResult = post(
        "/auth/v1/user",
        mapOf("email" to newEmail),
        AccountSignInResult.Failed,
        method = "PUT",
        bearer = accessToken,
    ) { AccountSignInResult.EmailChangeRequested }

    fun changePassword(accessToken: String, newPassword: String): AccountSignInResult = post(
        "/auth/v1/user",
        mapOf("password" to newPassword),
        AccountSignInResult.Failed,
        method = "PUT",
        bearer = accessToken,
    ) { AccountSignInResult.PasswordChanged }

    /** The signed-in user's own account record as the account service holds it, for the data export. */
    fun userRecord(accessToken: String): Map<String, Any?>? {
        val origin = origin() ?: return null
        var connection: HttpsURLConnection? = null
        return try {
            connection = open("$origin/auth/v1/user", "GET")
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            if (connection.responseCode != 200) return null
            Json.decodeObject(connection.inputStream.use { readBounded(it) }).filterKeys { it in EXPORT_USER_FIELDS }
        } catch (_: IOException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        } finally {
            connection?.disconnect()
        }
    }

    /** Loads the signed-in user's profile from the account service; null when it cannot be read. */
    fun profile(accessToken: String): AccountProfile? {
        val origin = origin() ?: return null
        var connection: HttpsURLConnection? = null
        return try {
            connection = open("$origin/auth/v1/user", "GET")
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            if (connection.responseCode != 200) return null
            val json = Json.decodeObject(connection.inputStream.use { readBounded(it) })
            val id = json["id"] as? String ?: return null
            val email = json["email"] as? String ?: return null
            AccountProfile(id, email, !(json["email_confirmed_at"] as? String).isNullOrBlank())
        } catch (_: IOException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        } finally {
            connection?.disconnect()
        }
    }

    /** Revokes the session server-side; returns false when the server could not be reached or refused. */
    fun signOut(accessToken: String, scope: SignOutScope = SignOutScope.LOCAL): Boolean {
        val origin = origin() ?: return false
        var connection: HttpsURLConnection? = null
        return try {
            connection = open("$origin/auth/v1/logout?scope=${scope.value}")
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            connection.outputStream.use { it.write("{}".toByteArray(Charsets.UTF_8)) }
            connection.responseCode in 200..204
        } catch (_: IOException) {
            false
        } catch (_: IllegalArgumentException) {
            false
        } finally {
            connection?.disconnect()
        }
    }

    private fun redirectQuery(redirectTo: String?): String =
        if (redirectTo == null) "" else "?redirect_to=" + URLEncoder.encode(redirectTo, "UTF-8")

    private fun origin(): String? {
        val origin = authUrl.trim().trimEnd('/')
        return origin.takeIf { it.startsWith("https://", ignoreCase = true) && publicKey.isNotBlank() }
    }

    private fun open(url: String, method: String = "POST"): HttpsURLConnection {
        val connection = openConnection(URL(url))
        connection.connectTimeout = TIMEOUT_MILLIS
        connection.readTimeout = TIMEOUT_MILLIS
        connection.requestMethod = method
        connection.instanceFollowRedirects = false
        connection.useCaches = false
        connection.doOutput = method == "POST" || method == "PUT"
        connection.setRequestProperty("apikey", publicKey)
        connection.setRequestProperty("Content-Type", "application/json")
        return connection
    }

    private fun post(
        path: String,
        body: Map<String, String>,
        rejection: AccountSignInResult,
        method: String = "POST",
        bearer: String? = null,
        onSuccess: () -> AccountSignInResult,
    ): AccountSignInResult {
        val origin = origin() ?: return AccountSignInResult.NotConfigured
        var connection: HttpsURLConnection? = null
        return try {
            connection = open("$origin$path", method)
            if (bearer != null) connection.setRequestProperty("Authorization", "Bearer $bearer")
            connection.outputStream.use { it.write(Json.encode(body).toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            if (status == 200) onSuccess() else mapStatus(status, connection, rejection)
        } catch (_: SocketTimeoutException) {
            AccountSignInResult.TimedOut
        } catch (_: SSLException) {
            AccountSignInResult.TlsError
        } catch (_: IOException) {
            AccountSignInResult.NetworkError
        } catch (_: IllegalArgumentException) {
            AccountSignInResult.Failed
        } finally {
            connection?.disconnect()
        }
    }

    private fun mapStatus(status: Int, connection: HttpsURLConnection, rejection: AccountSignInResult): AccountSignInResult =
        when (status) {
            400, 401, 403, 422 -> classifyRejection(status, readError(connection), rejection, credentialsAnswer = false)
            429 -> AccountSignInResult.RateLimited
            in 500..599 -> AccountSignInResult.ServerError
            else -> AccountSignInResult.Failed
        }

    private fun readError(connection: HttpsURLConnection): Map<String, Any?> = runCatching {
        Json.decodeObject(connection.errorStream?.use { readBounded(it) }.orEmpty())
    }.getOrDefault(emptyMap())

    /**
     * Maps the account service's machine-readable error to one result. Wrong credentials are only reported when the
     * service says so; a rejected API key or disabled provider is a configuration problem, never a wrong password.
     */
    private fun classifyRejection(
        status: Int,
        error: Map<String, Any?>,
        fallback: AccountSignInResult,
        credentialsAnswer: Boolean,
    ): AccountSignInResult {
        val code = error["error_code"] as? String
        val message = listOf("msg", "message", "error_description").firstNotNullOfOrNull { error[it] as? String }.orEmpty()
        return when {
            code == "email_not_confirmed" || message.equals("Email not confirmed", ignoreCase = true) ->
                AccountSignInResult.EmailNotConfirmed
            code == "weak_password" -> AccountSignInResult.WeakPassword
            code == "user_already_exists" || code == "email_exists" -> AccountSignInResult.AlreadyRegistered
            code == "same_password" -> AccountSignInResult.SamePassword
            code == "validation_failed" || code == "email_address_invalid" -> AccountSignInResult.InvalidEmail
            code == "over_email_send_rate_limit" || code == "over_request_rate_limit" -> AccountSignInResult.RateLimited
            code in CONFIG_REJECTION_CODES || message.contains("api key", ignoreCase = true) ->
                AccountSignInResult.ConfigRejected
            credentialsAnswer && (code in CREDENTIAL_CODES || error["error"] == "invalid_grant") ->
                AccountSignInResult.InvalidCredentials
            code == null && status == 401 && fallback != AccountSignInResult.InvalidCredentials ->
                AccountSignInResult.ConfigRejected
            else -> fallback
        }
    }

    private fun tokenRequest(grant: String, body: Map<String, String>, unknownRejection: AccountSignInResult): AccountSignInResult {
        val origin = origin() ?: return AccountSignInResult.NotConfigured
        var connection: HttpsURLConnection? = null
        return try {
            connection = open("$origin/auth/v1/token?grant_type=$grant")
            connection.outputStream.use { it.write(Json.encode(body).toByteArray(Charsets.UTF_8)) }
            // Only a transport failure without any HTTP response is "offline"; every answer maps to its own result.
            when (val status = connection.responseCode) {
                200 -> {
                    val json = Json.decodeObject(connection.inputStream.use { readBounded(it) })
                    val token = json["access_token"] as? String
                    if (token.isNullOrBlank()) {
                        AccountSignInResult.Failed
                    } else {
                        AccountSignInResult.Success(token, (json["refresh_token"] as? String)?.takeIf { it.isNotBlank() })
                    }
                }
                400, 401, 403, 422 ->
                    classifyRejection(status, readError(connection), unknownRejection, credentialsAnswer = grant != "pkce")
                429 -> AccountSignInResult.RateLimited
                in 500..599 -> AccountSignInResult.ServerError
                else -> AccountSignInResult.Failed
            }
        } catch (_: SocketTimeoutException) {
            AccountSignInResult.TimedOut
        } catch (_: SSLException) {
            AccountSignInResult.TlsError
        } catch (_: IOException) {
            AccountSignInResult.NetworkError
        } catch (_: IllegalArgumentException) {
            AccountSignInResult.Failed
        } finally {
            connection?.disconnect()
        }
    }

    private fun readBounded(input: java.io.InputStream): String {
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(2048)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            if (output.size() + count > MAX_RESPONSE_BYTES) throw IOException("Response too large")
            output.write(buffer, 0, count)
        }
        return output.toString(Charsets.UTF_8.name())
    }

    private companion object {
        const val TIMEOUT_MILLIS = 8_000
        const val MAX_RESPONSE_BYTES = 32_768
        val CREDENTIAL_CODES = setOf(
            "invalid_credentials", "refresh_token_not_found", "refresh_token_already_used",
            "session_not_found", "session_expired", "bad_jwt", "user_not_found",
        )
        val CONFIG_REJECTION_CODES = setOf(
            "invalid_api_key", "no_authorization", "signup_disabled", "email_provider_disabled",
        )
        val EXPORT_USER_FIELDS = setOf(
            "id", "email", "phone", "created_at", "updated_at", "last_sign_in_at", "email_confirmed_at",
            "new_email", "app_metadata", "user_metadata",
        )
    }
}

/** Which of the account's sessions a sign-out ends: this one, every other one, or all of them. */
internal enum class SignOutScope(val value: String) { LOCAL("local"), OTHERS("others"), GLOBAL("global") }

/** Maps failures to the string resource shown to the user; no raw server or exception text is displayed. */
internal fun Throwable.deviceLinkMessage(): Int = when (this) {
    is DeviceLinkBlockedException -> R.string.device_link_error_blocked
    is AppAreaClaimException -> when (reason) {
        AppAreaClaimException.Reason.MISSING -> R.string.device_link_error_area_missing
        AppAreaClaimException.Reason.MISMATCH -> R.string.device_link_error_area_mismatch
        AppAreaClaimException.Reason.EXPIRED -> R.string.device_link_error_token_expired
    }
    is DeviceLinkNotRegisteredException -> R.string.device_link_error_not_registered
    is DeviceLinkNetworkException ->
        if (timedOut) R.string.device_link_error_timeout else R.string.device_link_error_offline
    is DeviceLinkException -> when (statusCode) {
        401 -> R.string.device_link_error_session
        403 -> R.string.device_link_error_forbidden
        404 -> R.string.device_link_error_not_found
        409 -> R.string.device_link_error_conflict
        408, 429 -> R.string.device_link_error_rate_limited
        in 500..599 -> R.string.device_link_error_server
        else -> R.string.device_link_error_generic
    }
    is DeviceLinkProtocolException -> R.string.device_link_error_protocol
    is IllegalStateException -> R.string.device_link_error_key
    else -> R.string.device_link_error_generic
}

/** Transient failures that a reconnect can resolve; everything else (auth, validation, revocation) needs the user. */
internal fun Throwable.isReconnectable(): Boolean = when (this) {
    is DeviceLinkNetworkException -> true
    is DeviceLinkException -> statusCode == 408 || statusCode == 429 || statusCode in 500..599
    is DeviceLinkProtocolException -> statusCode == 408 || statusCode == 429 || statusCode in 500..599
    else -> false
}

/** Exponential reconnect delays: 2 s doubling up to 60 s; reset after a successful refresh. */
internal class ReconnectBackoff(private val baseMillis: Long = 2_000, private val maxMillis: Long = 60_000) {
    private var attempt = 0

    fun nextDelayMillis(): Long {
        val delay = minOf(maxMillis, baseMillis shl minOf(attempt, 16))
        attempt++
        return delay
    }

    fun reset() {
        attempt = 0
    }
}
