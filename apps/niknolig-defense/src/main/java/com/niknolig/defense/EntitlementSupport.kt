package com.niknolig.defense

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.URL
import java.security.MessageDigest
import java.util.Base64
import javax.net.ssl.HttpsURLConnection
import org.niknolig.devicelink.Json

internal enum class EntitlementState { TRIAL_AVAILABLE, TRIAL, HARDSHIP, EXPIRED, PURCHASED }

internal data class EntitlementStatus(
    val state: EntitlementState,
    val remainingSeconds: Long,
    val purchaseRevoked: Boolean,
    val hardshipAvailable: Boolean = false,
)

internal sealed class EntitlementResult {
    data class Success(val status: EntitlementStatus) : EntitlementResult()
    data object NotConfigured : EntitlementResult()
    data object Unauthorized : EntitlementResult()
    data object PurchaseNotVerified : EntitlementResult()
    data object Conflict : EntitlementResult()
    data object RateLimited : EntitlementResult()
    data object TimedOut : EntitlementResult()
    data object NetworkError : EntitlementResult()
    data object Failed : EntitlementResult()
}

internal object EntitlementParser {
    fun parse(text: String): EntitlementStatus? {
        val body = runCatching { Json.decodeObject(text) }.getOrNull() ?: return null
        val state = when (body["state"]) {
            "trial_available" -> EntitlementState.TRIAL_AVAILABLE
            "trial" -> EntitlementState.TRIAL
            "hardship" -> EntitlementState.HARDSHIP
            "expired" -> EntitlementState.EXPIRED
            "purchased" -> EntitlementState.PURCHASED
            else -> return null
        }
        val remaining = (body["remainingSeconds"] as? Number)?.toLong() ?: 0L
        return EntitlementStatus(
            state, remaining.coerceAtLeast(0L), body["purchaseRevoked"] == true,
            hardshipAvailable = state == EntitlementState.EXPIRED && body["hardshipAvailable"] == true,
        )
    }

    /**
     * Billing account tag; must equal the server's account hash of the verified token subject.
     * The claims are read only to derive this tag, the server verifies the token itself.
     */
    fun accountTag(accessToken: String): String? {
        val parts = accessToken.split('.')
        if (parts.size != 3) return null
        val subject = runCatching {
            val payload = Base64.getUrlDecoder().decode(parts[1])
            Json.decodeObject(String(payload, Charsets.UTF_8))["sub"] as? String
        }.getOrNull()?.takeIf { it.isNotBlank() && it.length <= 256 } ?: return null
        return MessageDigest.getInstance("SHA-256").digest(subject.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }
}

/** Calls the backend entitlement API with a short-lived account token; nothing is persisted. */
internal class EntitlementClient(private val baseUrl: String) {
    fun status(token: String) = call("GET", "/v1/entitlements/defense", token, null)

    fun startTrial(token: String) = call("POST", "/v1/entitlements/defense/trial", token, "{}")

    fun startHardship(token: String) = call("POST", "/v1/entitlements/defense/hardship", token, "{}")

    fun redeemPurchase(token: String, productId: String, purchaseToken: String) = call(
        "POST", "/v1/entitlements/defense/purchase", token,
        Json.encode(mapOf("productId" to productId, "purchaseToken" to purchaseToken)),
    )

    private fun call(method: String, path: String, token: String, body: String?): EntitlementResult {
        val origin = baseUrl.trim().trimEnd('/')
        if (!origin.startsWith("https://", ignoreCase = true)) return EntitlementResult.NotConfigured
        var connection: HttpsURLConnection? = null
        return try {
            connection = URL(origin + path).openConnection() as HttpsURLConnection
            connection.connectTimeout = TIMEOUT_MILLIS
            connection.readTimeout = TIMEOUT_MILLIS
            connection.requestMethod = method
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Authorization", "Bearer $token")
            connection.setRequestProperty("Accept", "application/json")
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            when (connection.responseCode) {
                200 -> {
                    val status = EntitlementParser.parse(connection.inputStream.use { readBounded(it) })
                    if (status == null) EntitlementResult.Failed else EntitlementResult.Success(status)
                }
                401, 403 -> EntitlementResult.Unauthorized
                402 -> EntitlementResult.PurchaseNotVerified
                409 -> EntitlementResult.Conflict
                408, 429 -> EntitlementResult.RateLimited
                else -> EntitlementResult.Failed
            }
        } catch (_: SocketTimeoutException) {
            EntitlementResult.TimedOut
        } catch (_: IOException) {
            EntitlementResult.NetworkError
        } catch (_: IllegalArgumentException) {
            EntitlementResult.Failed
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
        const val TIMEOUT_MILLIS = 15_000
        const val MAX_RESPONSE_BYTES = 16_384
    }
}


/** The advertised one-time Defense unlock is exactly 4.99 EUR; anything else is never offered. */
object PriceCheck {
    const val EXPECTED_MICROS = 4_990_000L
    const val EXPECTED_CURRENCY = "EUR"

    fun isExpected(priceAmountMicros: Long, currencyCode: String): Boolean =
        priceAmountMicros == EXPECTED_MICROS && currencyCode == EXPECTED_CURRENCY
}
