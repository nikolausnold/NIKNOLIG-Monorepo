package org.elektroengel.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

class ChatClientTest {
    private class Scripted(val steps: MutableList<() -> TransportResponse>) : DeviceLinkTransport {
        val bodies = mutableListOf<Map<String, Any?>?>()
        val paths = mutableListOf<String>()
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?): TransportResponse {
            paths += path; bodies += body
            return steps.removeAt(0)()
        }
    }

    private val reply = mapOf(
        "conversationId" to "c1",
        "assistantMessage" to mapOf("id" to "m2", "role" to "assistant", "content" to "Hallo", "createdAt" to 1.5),
        "warnings" to listOf(mapOf("code" to "SECRET_REDACTED", "severity" to "warning")),
        "usage" to mapOf("callsUsed" to 1L, "callsLimit" to 40L, "costUsedPercent" to 2L, "resetsInSeconds" to 100L, "plan" to "extended"),
        "replayed" to false,
    )

    private fun client(vararg steps: () -> TransportResponse, sleeps: MutableList<Long> = mutableListOf()) =
        ChatClient(Scripted(steps.toMutableList()), { "jwt" }, { sleeps += it }) to sleeps

    @Test
    fun sendsAndParsesReply() {
        val transport = Scripted(mutableListOf({ TransportResponse(200, reply) }))
        val outcome = ChatClient(transport, { "jwt" }, { }).send("c1", " Hi ", clientMessageId = "k1")
        val value = (outcome as ChatOutcome.Success).value
        assertEquals("Hallo", value.assistant.content)
        assertEquals("SECRET_REDACTED", value.warnings.single().code)
        assertEquals(40, value.usage!!.callsLimit)
        assertEquals("extended", value.usage!!.plan)
        assertEquals("Hi", transport.bodies.single()!!["message"])
        assertEquals("k1", transport.bodies.single()!!["clientMessageId"])
    }

    @Test
    fun retriesLostConnectionWithSameIds() {
        val (chat, sleeps) = client(
            { throw DeviceLinkNetworkException(true) },
            { TransportResponse(503, mapOf("error" to mapOf("code" to "PROVIDER_UNAVAILABLE"))) },
            { TransportResponse(200, reply) },
        )
        assertTrue(chat.send("c1", "Hi", clientMessageId = "k1") is ChatOutcome.Success)
        assertEquals(2, sleeps.size)
    }

    @Test
    fun givesUpAfterMaxAttemptsAsOffline() {
        val (chat, _) = client(
            { throw DeviceLinkNetworkException(false) },
            { throw DeviceLinkNetworkException(false) },
            { throw DeviceLinkNetworkException(false) },
        )
        assertEquals(ChatFailure.OFFLINE, (chat.send("c1", "Hi") as ChatOutcome.Failure).reason)
    }

    @Test
    fun limitsAreNotRetriedAndKeepServerHint() {
        val (chat, sleeps) = client({
            TransportResponse(429, mapOf("error" to mapOf("code" to "DAILY_LIMIT_REACHED", "retryAfterSeconds" to 600L)))
        })
        val failure = chat.send("c1", "Hi") as ChatOutcome.Failure
        assertEquals(ChatFailure.DAILY_LIMIT_REACHED, failure.reason)
        assertEquals(600L, failure.retryAfterSeconds)
        assertTrue(sleeps.isEmpty())
    }

    @Test
    fun mapsEntitlementAndAuthFailures() {
        val (chat, _) = client(
            { TransportResponse(402, mapOf("error" to mapOf("code" to "ENTITLEMENT_REQUIRED"))) },
            { TransportResponse(401, emptyMap()) },
        )
        assertEquals(ChatFailure.ENTITLEMENT_REQUIRED, (chat.send("c1", "Hi") as ChatOutcome.Failure).reason)
        assertEquals(ChatFailure.AUTH_REQUIRED, (chat.usage() as ChatOutcome.Failure).reason)
    }

    @Test
    fun invalidInputAndMissingTokenNeverReachTheNetwork() {
        val transport = Scripted(mutableListOf())
        val chat = ChatClient(transport, { null }, { })
        assertEquals(ChatFailure.AUTH_REQUIRED, (chat.send("c1", "Hi") as ChatOutcome.Failure).reason)
        val signed = ChatClient(transport, { "t" }, { })
        assertEquals(ChatFailure.INVALID_INPUT, (signed.send("c1", "  ") as ChatOutcome.Failure).reason)
        assertEquals(ChatFailure.INVALID_INPUT, (signed.send("c1", "x".repeat(2001)) as ChatOutcome.Failure).reason)
        assertTrue(transport.paths.isEmpty())
    }

    @Test
    fun restoresConversationsAndRejectsMalformedBodies() {
        val (chat, _) = client(
            { TransportResponse(200, mapOf("conversations" to listOf(mapOf("id" to "c1", "title" to "T", "messageCount" to 2L, "updatedAt" to 3.0)))) },
            { TransportResponse(200, mapOf("id" to "c1", "title" to "T", "messages" to listOf(mapOf("id" to "m1", "role" to "user", "content" to "a", "createdAt" to 1.0)))) },
            { TransportResponse(200, mapOf("messages" to listOf("kaputt"))) },
        )
        assertEquals("T", (chat.conversations() as ChatOutcome.Success).value.single().title)
        assertEquals("a", (chat.conversation("c1") as ChatOutcome.Success).value.messages.single().content)
        assertEquals(ChatFailure.UNAVAILABLE, (chat.conversation("c1") as ChatOutcome.Failure).reason)
    }

    @Test
    fun securityContextIsSentOnlyWhenProvided() {
        val transport = Scripted(mutableListOf({ TransportResponse(200, reply) }, { TransportResponse(200, reply) }))
        val chat = ChatClient(transport, { "t" }, { })
        chat.send("c1", "Hi")
        chat.send("c1", "Hi", ChatSecurityContext("14", 34, "2025-01-05", true, false, listOf("X")))
        assertNull(transport.bodies[0]!!["securityContext"])
        assertEquals(34L, (transport.bodies[1]!!["securityContext"] as Map<*, *>)["sdkLevel"])
    }
}
