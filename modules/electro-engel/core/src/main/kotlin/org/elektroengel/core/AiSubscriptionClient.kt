package org.elektroengel.core

import java.security.MessageDigest
import java.util.Base64
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkProtocolException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.Json

/** Server-verified state of the optional extended-AI subscription (`/v1/subscriptions/ai`). */
data class AiSubscriptionStatus(
    val active: Boolean,
    /** none, active, canceled (paid until [expiresAt]), grace, on_hold, expired or revoked. */
    val state: String,
    val autoRenewing: Boolean,
    val expiresAt: String?,
    val productId: String?,
    val manageUrl: String?,
    /** google_play or apple; an Apple subscription can only be managed in the Apple account, also from Android. */
    val store: String? = null,
) {
    val isApple: Boolean get() = store == "apple"

    /** A second subscription on the other store is refused by the server while this one may still renew or pay out. */
    val blocksNewPurchase: Boolean get() = state == "active" || state == "canceled" || state == "grace" || state == "on_hold"
}

enum class AiSubscriptionFailure { AUTH_REQUIRED, NOT_AVAILABLE, NOT_VERIFIED, CONFLICT, RATE_LIMITED, UNAVAILABLE, OFFLINE }

sealed class AiSubscriptionOutcome {
    data class Success(val status: AiSubscriptionStatus) : AiSubscriptionOutcome()
    data class Failure(val reason: AiSubscriptionFailure) : AiSubscriptionOutcome()
}

/** The advertised extended-AI subscription costs exactly 4.99 EUR per month; any other Play offer is never shown. */
object AiSubscriptionPrice {
    const val EXPECTED_MICROS = 4_990_000L
    const val EXPECTED_CURRENCY = "EUR"
    const val EXPECTED_PERIOD = "P1M"

    fun isExpected(priceAmountMicros: Long, currencyCode: String, billingPeriod: String): Boolean =
        priceAmountMicros == EXPECTED_MICROS && currencyCode == EXPECTED_CURRENCY && billingPeriod == EXPECTED_PERIOD

    /** Only the exact supported store management pages are ever opened. */
    fun safeManageUrl(url: String?): String? =
        url?.takeIf {
            it.startsWith("https://play.google.com/store/account/subscriptions") ||
                it == "https://apps.apple.com/account/subscriptions"
        }
}

/**
 * Play billing account tag; must equal the server's account hash of the verified token subject. The claims are read
 * only to derive this tag, the server verifies the token itself.
 */
fun billingAccountTag(accessToken: String): String? {
    val parts = accessToken.split('.')
    if (parts.size != 3) return null
    val subject = runCatching {
        val payload = Base64.getUrlDecoder().decode(parts[1])
        Json.decodeObject(String(payload, Charsets.UTF_8))["sub"] as? String
    }.getOrNull()?.takeIf { it.isNotBlank() && it.length <= 256 } ?: return null
    return MessageDigest.getInstance("SHA-256").digest(subject.toByteArray(Charsets.UTF_8))
        .joinToString("") { "%02x".format(it) }
}

class AiSubscriptionClient(
    private val transport: DeviceLinkTransport,
    private val bearer: () -> String?,
) {
    fun status(): AiSubscriptionOutcome = call("GET", "/v1/subscriptions/ai", null)

    /** Idempotent: the same token for the same account restores instead of buying twice. */
    fun redeem(productId: String, purchaseToken: String): AiSubscriptionOutcome = call(
        "POST", "/v1/subscriptions/ai/purchase",
        mapOf("productId" to productId, "purchaseToken" to purchaseToken),
    )

    private fun call(method: String, path: String, body: Map<String, Any?>?): AiSubscriptionOutcome {
        val token = bearer()?.takeIf { it.isNotBlank() }
            ?: return AiSubscriptionOutcome.Failure(AiSubscriptionFailure.AUTH_REQUIRED)
        val response = try {
            transport.request(method, path, token, body)
        } catch (_: DeviceLinkNetworkException) {
            return AiSubscriptionOutcome.Failure(AiSubscriptionFailure.OFFLINE)
        } catch (_: DeviceLinkProtocolException) {
            return AiSubscriptionOutcome.Failure(AiSubscriptionFailure.UNAVAILABLE)
        } catch (_: RuntimeException) {
            return AiSubscriptionOutcome.Failure(AiSubscriptionFailure.OFFLINE)
        }
        if (response.status == 200) {
            return parse(response.body)?.let { AiSubscriptionOutcome.Success(it) }
                ?: AiSubscriptionOutcome.Failure(AiSubscriptionFailure.UNAVAILABLE)
        }
        val reason = when (response.status) {
            401 -> AiSubscriptionFailure.AUTH_REQUIRED
            402 -> AiSubscriptionFailure.NOT_VERIFIED
            404 -> AiSubscriptionFailure.NOT_AVAILABLE
            409 -> AiSubscriptionFailure.CONFLICT
            429 -> AiSubscriptionFailure.RATE_LIMITED
            else -> AiSubscriptionFailure.UNAVAILABLE
        }
        return AiSubscriptionOutcome.Failure(reason)
    }

    private fun parse(map: Map<String, Any?>): AiSubscriptionStatus? = AiSubscriptionStatus(
        active = map["active"] as? Boolean ?: return null,
        state = map["state"] as? String ?: return null,
        autoRenewing = map["autoRenewing"] as? Boolean ?: false,
        expiresAt = map["expiresAt"] as? String,
        productId = map["productId"] as? String,
        manageUrl = AiSubscriptionPrice.safeManageUrl(map["manageUrl"] as? String),
        store = (map["store"] as? String)?.takeIf { it == "apple" || it == "google_play" },
    )
}
