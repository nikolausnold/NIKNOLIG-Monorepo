package org.elektroengel.core

import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

class AiSubscriptionClientTest {
    private class Fake(val response: () -> TransportResponse) : DeviceLinkTransport {
        var path = ""
        var body: Map<String, Any?>? = null
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?): TransportResponse {
            this.path = path; this.body = body
            return response()
        }
    }

    private val active = mapOf(
        "active" to true, "state" to "canceled", "autoRenewing" to false, "expiresAt" to "2030-01-01T00:00:00+00:00",
        "productId" to "ai_extended_monthly",
        "manageUrl" to "https://play.google.com/store/account/subscriptions?sku=ai_extended_monthly&package=p",
    )

    @Test
    fun parsesStatusAndRedeemsToken() {
        val fake = Fake { TransportResponse(200, active) }
        val client = AiSubscriptionClient(fake) { "jwt" }
        val status = (client.redeem("ai_extended_monthly", "t".repeat(20)) as AiSubscriptionOutcome.Success).status
        assertEquals("/v1/subscriptions/ai/purchase", fake.path)
        assertEquals("ai_extended_monthly", fake.body!!["productId"])
        assertTrue(status.active)
        assertEquals("canceled", status.state)
        assertFalse(status.autoRenewing)
    }

    @Test
    fun ignoresForeignManageLinks() {
        val fake = Fake { TransportResponse(200, active + ("manageUrl" to "https://evil.example/")) }
        val status = (AiSubscriptionClient(fake) { "jwt" }.status() as AiSubscriptionOutcome.Success).status
        assertNull(status.manageUrl)
    }

    @Test
    fun appleSubscriptionIsRecognisedAndBlocksAnotherPurchaseWhileItCanStillPay() {
        val apple = "https://apps.apple.com/account/subscriptions"
        fun statusOf(extra: Map<String, Any?>) = (AiSubscriptionClient(Fake {
            TransportResponse(200, active + extra)
        }) { "jwt" }.status() as AiSubscriptionOutcome.Success).status

        val running = statusOf(mapOf("store" to "apple", "manageUrl" to apple))
        assertTrue(running.isApple)
        assertTrue(running.blocksNewPurchase)
        assertFalse(statusOf(mapOf("store" to "apple", "state" to "expired", "active" to false)).blocksNewPurchase)
        assertNull(statusOf(mapOf("store" to "other")).store)
    }

    @Test
    fun acceptsExactAppleSubscriptionManagementLink() {
        val apple = "https://apps.apple.com/account/subscriptions"
        val fake = Fake { TransportResponse(200, active + ("manageUrl" to apple)) }
        val status = (AiSubscriptionClient(fake) { "jwt" }.status() as AiSubscriptionOutcome.Success).status
        assertEquals(apple, status.manageUrl)

        for (foreign in listOf(
            "https://apps.apple.com/account/subscriptions.evil",
            "https://apps.apple.com.evil/account/subscriptions",
            "https://apps.apple.com/account/subscriptions?next=https://evil.example",
        )) {
            val hostile = Fake { TransportResponse(200, active + ("manageUrl" to foreign)) }
            val safe = (AiSubscriptionClient(hostile) { "jwt" }.status() as AiSubscriptionOutcome.Success).status
            assertNull(safe.manageUrl)
        }
    }

    @Test
    fun mapsFailures() {
        fun reason(response: () -> TransportResponse) =
            (AiSubscriptionClient(Fake(response)) { "jwt" }.status() as AiSubscriptionOutcome.Failure).reason
        assertEquals(AiSubscriptionFailure.NOT_AVAILABLE, reason { TransportResponse(404, emptyMap()) })
        assertEquals(AiSubscriptionFailure.NOT_VERIFIED, reason { TransportResponse(402, emptyMap()) })
        assertEquals(AiSubscriptionFailure.RATE_LIMITED, reason { TransportResponse(429, emptyMap()) })
        assertEquals(AiSubscriptionFailure.OFFLINE, reason { throw DeviceLinkNetworkException(false) })
        assertEquals(
            AiSubscriptionFailure.AUTH_REQUIRED,
            (AiSubscriptionClient(Fake { TransportResponse(200, active) }) { null }.status() as AiSubscriptionOutcome.Failure).reason,
        )
    }

    @Test
    fun priceMustBeExactlyFourNinetyNineEuroMonthly() {
        assertTrue(AiSubscriptionPrice.isExpected(4_990_000, "EUR", "P1M"))
        assertFalse(AiSubscriptionPrice.isExpected(750_000, "EUR", "P1M"))
        assertFalse(AiSubscriptionPrice.isExpected(4_990_000, "USD", "P1M"))
        assertFalse(AiSubscriptionPrice.isExpected(4_990_000, "EUR", "P1Y"))
    }

    @Test
    fun accountTagIsSha256OfSubject() {
        val payload = Base64.getUrlEncoder().withoutPadding().encodeToString("""{"sub":"abc"}""".toByteArray())
        assertEquals(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            billingAccountTag("h.$payload.s"),
        )
        assertNull(billingAccountTag("nope"))
    }
}
