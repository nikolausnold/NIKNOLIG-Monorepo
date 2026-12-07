package org.elektroengel.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

class MemoryClientTest {
    private class Recording(val respond: () -> TransportResponse) : DeviceLinkTransport {
        val calls = mutableListOf<Triple<String, String, Map<String, String>>>()
        var body: Map<String, Any?>? = null
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?) =
            request(method, path, bearer, body, emptyMap())

        override fun request(
            method: String, path: String, bearer: String?, body: Map<String, Any?>?, headers: Map<String, String>,
        ): TransportResponse {
            calls += Triple(method, path, headers)
            this.body = body
            return respond()
        }
    }

    private val id = "123e4567-e89b-42d3-a456-426614174000"
    private val entry = mapOf("id" to id, "kind" to "fact", "content" to "Ich mag Tee", "expiresAt" to "2027-01-01")

    @Test
    fun grantReturnsReceiptAndSendsExactConsentBody() {
        val transport = Recording { TransportResponse(201, mapOf("consentReceipt" to "r1")) }
        val outcome = MemoryClient(transport, { "jwt" }, { null }).grantConsent()
        assertEquals("r1", (outcome as MemoryOutcome.Success).value)
        assertEquals(
            mapOf("purpose" to "long-term-memory", "version" to "1", "accepted" to true),
            transport.body,
        )
    }

    @Test
    fun readsAndWritesPresentTheReceiptButWithoutOneNothingIsSent() {
        val transport = Recording { TransportResponse(200, mapOf("memories" to listOf(entry))) }
        val withReceipt = MemoryClient(transport, { "jwt" }, { "r1" }).list()
        assertEquals("Ich mag Tee", (withReceipt as MemoryOutcome.Success).value.single().content)
        assertEquals(mapOf("X-Memory-Consent" to "r1"), transport.calls.single().third)

        val untouched = Recording { error("must not be called") }
        val outcome = MemoryClient(untouched, { "jwt" }, { null }).remember("Hallo")
        assertEquals(MemoryFailure.CONSENT_REQUIRED, (outcome as MemoryOutcome.Failure).reason)
    }

    @Test
    fun rejectsInvalidInputBeforeSending() {
        val transport = Recording { error("must not be called") }
        val client = MemoryClient(transport, { "jwt" }, { "r1" })
        assertTrue(client.remember("  ") is MemoryOutcome.Failure)
        assertTrue(client.remember("x".repeat(501)) is MemoryOutcome.Failure)
        assertTrue(client.forget("../../v1/account") is MemoryOutcome.Failure)
        assertTrue(transport.calls.isEmpty())
    }

    @Test
    fun mapsServerAndNetworkFailures() {
        fun failure(status: Int, code: String?) = (MemoryClient(
            Recording { TransportResponse(status, code?.let { mapOf("error" to mapOf("code" to it)) } ?: emptyMap()) },
            { "jwt" }, { "r1" },
        ).forgetAll() as MemoryOutcome.Failure).reason
        assertEquals(MemoryFailure.CONSENT_REQUIRED, failure(403, "CONSENT_REQUIRED"))
        assertEquals(MemoryFailure.LIMIT_REACHED, failure(409, "QUOTA_EXCEEDED"))
        assertEquals(MemoryFailure.AUTH_REQUIRED, failure(401, "UNAUTHENTICATED"))
        assertEquals(MemoryFailure.UNAVAILABLE, failure(404, null))
        val offline = MemoryClient(Recording { throw DeviceLinkNetworkException(false) }, { "jwt" }, { "r1" })
        assertEquals(MemoryFailure.OFFLINE, (offline.list() as MemoryOutcome.Failure).reason)
        assertEquals(MemoryFailure.AUTH_REQUIRED, (MemoryClient(Recording { error("no") }, { null }, { "r1" }).list() as MemoryOutcome.Failure).reason)
    }
}
