package com.niknolig.defense

import android.content.Context
import android.os.Handler
import android.os.Looper
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.URL
import java.time.OffsetDateTime
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLException
import org.niknolig.devicelink.Json

internal sealed class AccountBackendResult {
    data class Success(val body: Map<String, Any?>) : AccountBackendResult()
    data object NotConfigured : AccountBackendResult()
    data object Unauthorized : AccountBackendResult()
    data object Unavailable : AccountBackendResult()
    data object RateLimited : AccountBackendResult()
    data object ServerError : AccountBackendResult()
    data object TlsError : AccountBackendResult()
    data object TimedOut : AccountBackendResult()
    data object NetworkError : AccountBackendResult()
    data object Failed : AccountBackendResult()

    /** Transient outcomes where repeating the same request can succeed without any change by the user. */
    val isRetryable: Boolean
        get() = this == Unavailable || this == ServerError || this == TimedOut || this == NetworkError ||
            this == RateLimited
}

internal fun AccountBackendResult.messageResource(): Int = when (this) {
    is AccountBackendResult.Success -> R.string.account_backend_ok
    AccountBackendResult.NotConfigured -> R.string.device_link_error_blocked
    AccountBackendResult.Unauthorized -> R.string.device_link_error_session
    AccountBackendResult.Unavailable -> R.string.account_delete_unavailable
    AccountBackendResult.RateLimited -> R.string.device_link_error_rate_limited
    AccountBackendResult.ServerError -> R.string.device_link_error_server
    AccountBackendResult.TlsError -> R.string.account_error_tls
    AccountBackendResult.TimedOut -> R.string.device_link_error_timeout
    AccountBackendResult.NetworkError -> R.string.device_link_error_offline
    AccountBackendResult.Failed -> R.string.device_link_error_generic
}

/** The account routes of this app's backend: data export and account deletion, both authenticated by the account token. */
internal class AccountBackendClient(
    private val baseUrl: String,
    private val openConnection: (URL) -> HttpsURLConnection = { it.openConnection() as HttpsURLConnection },
) {
    fun export(accessToken: String): AccountBackendResult = call("GET", "/v1/account/export", accessToken, null)

    fun delete(accessToken: String): AccountBackendResult =
        call("DELETE", "/v1/account", accessToken, """{"confirm":"DELETE_ACCOUNT"}""")

    private fun call(method: String, path: String, accessToken: String, body: String?): AccountBackendResult {
        val origin = baseUrl.trim().trimEnd('/')
        if (!origin.startsWith("https://", ignoreCase = true)) return AccountBackendResult.NotConfigured
        var connection: HttpsURLConnection? = null
        return try {
            connection = openConnection(URL("$origin$path"))
            connection.connectTimeout = TIMEOUT_MILLIS
            connection.readTimeout = TIMEOUT_MILLIS
            connection.requestMethod = method
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            connection.setRequestProperty("Accept", "application/json")
            if (body != null) {
                val bytes = body.toByteArray(Charsets.UTF_8)
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            when (connection.responseCode) {
                200 -> AccountBackendResult.Success(
                    Json.decodeObject(connection.inputStream.use { readBounded(it) }),
                )
                401 -> AccountBackendResult.Unauthorized
                429 -> AccountBackendResult.RateLimited
                503 -> if (errorCode(connection) == "ACCOUNT_DELETION_UNAVAILABLE") {
                    AccountBackendResult.Unavailable
                } else {
                    AccountBackendResult.ServerError
                }
                in 500..599 -> AccountBackendResult.ServerError
                else -> AccountBackendResult.Failed
            }
        } catch (_: SocketTimeoutException) {
            AccountBackendResult.TimedOut
        } catch (_: SSLException) {
            AccountBackendResult.TlsError
        } catch (_: IOException) {
            AccountBackendResult.NetworkError
        } catch (_: IllegalArgumentException) {
            AccountBackendResult.Failed
        } finally {
            connection?.disconnect()
        }
    }

    private fun errorCode(connection: HttpsURLConnection): String? = runCatching {
        val error = Json.decodeObject(connection.errorStream?.use { readBounded(it) }.orEmpty())["error"]
        (error as? Map<*, *>)?.get("code") as? String
    }.getOrNull()

    private fun readBounded(input: java.io.InputStream): String {
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(8192)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            if (output.size() + count > MAX_RESPONSE_BYTES) throw IOException("Response too large")
            output.write(buffer, 0, count)
        }
        return output.toString(Charsets.UTF_8.name())
    }

    private companion object {
        const val TIMEOUT_MILLIS = 10_000
        const val MAX_RESPONSE_BYTES = 4 * 1024 * 1024
    }
}

/** One JSON document with the account record, the backend data of this app area and the metadata of the export. */
internal fun buildAccountExport(
    app: String,
    exportedAt: String,
    account: Map<String, Any?>,
    backend: Map<String, Any?>,
): String = Json.encode(
    linkedMapOf(
        "app" to app,
        "exportedAt" to exportedAt,
        "account" to account,
        "backend" to backend,
    ),
)

/**
 * Removes everything this installation stores locally after the account is gone: the sealed session, the device
 * link state and key, and every preference file (tasks, learning profile, support queue, connection log).
 */
internal fun wipeLocalAccountData(context: Context) {
    val app = context.applicationContext
    AccountSession.end(app)
    runCatching { PrefsLinkStateStore(app, DeviceLinkProfile.STATE_KEY_ALIAS).clear() }
    runCatching { KeystoreDeviceSigner(DeviceLinkProfile.DEVICE_KEY_ALIAS).deleteKey() }
    runCatching { DeviceKeys.reset(app) }
    val prefs = File(app.applicationInfo.dataDir, "shared_prefs")
    prefs.listFiles { file -> file.name.endsWith(".xml") }.orEmpty().forEach {
        app.deleteSharedPreferences(it.name.removeSuffix(".xml"))
    }
}

/** Retries a failed load with the reconnect backoff for as long as its screen is visible; cancelled on stop. */
internal class AutoRetry(
    private val backoff: ReconnectBackoff = ReconnectBackoff(),
    private val handler: Handler = Handler(Looper.getMainLooper()),
    private val action: () -> Unit,
) {
    private var pending: Runnable? = null

    /** Plans the next attempt after the current backoff delay; replaces an attempt that is still waiting. */
    fun schedule() {
        cancel()
        pending = Runnable {
            pending = null
            action()
        }.also { handler.postDelayed(it, backoff.nextDelayMillis()) }
    }

    fun succeeded() {
        backoff.reset()
        cancel()
    }

    fun cancel() {
        pending?.let { handler.removeCallbacks(it) }
        pending = null
    }
}

/** A message another linked device sent to this one, ready to be listed. */
internal data class DeviceMessage(
    val senderName: String,
    val kind: String,
    val detail: String?,
    val createdAt: String?,
    val sortKey: Long,
)

/** ISO-8601 instant in epoch milliseconds, or null when the server value cannot be read. */
internal fun parseEventMillis(value: String?): Long? =
    value?.let { runCatching { OffsetDateTime.parse(it).toInstant().toEpochMilli() }.getOrNull() }

/** Newest first; messages without a readable time follow in the order received. */
internal fun sortMessages(messages: List<DeviceMessage>): List<DeviceMessage> =
    messages.sortedByDescending { it.sortKey }

internal fun deviceMessageKindLabel(kind: String): Int = when (kind) {
    "security_warning" -> R.string.device_link_event_security_warning
    "protection_applied" -> R.string.device_link_event_protection_applied
    else -> R.string.device_link_event_info
}
