package com.niknolig.defense

import org.elektroengel.core.AnalysisFailure
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

class SecurityAiAnalysisTest {
    private val facts = SecurityFacts("15", 35, "2026-10-05", secureScreenLock = false, debuggableBuild = false)
    private val findings = listOf(SecurityFinding.NO_SECURE_SCREEN_LOCK)

    private class Recorder(private val reply: () -> TransportResponse) : DeviceLinkTransport {
        var path: String? = null
        var bearer: String? = null
        var body: Map<String, Any?>? = null
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?): TransportResponse {
            this.path = path
            this.bearer = bearer
            this.body = body
            return reply()
        }
    }

    private fun analyze(transport: DeviceLinkTransport, token: String? = "jwt") =
        SecurityAiAnalysis(transport, "niknolig-defense") { token }.analyze(facts, findings)

    @Test
    fun sendsOnlyFixedFieldsAndReturnsBackendText() {
        val transport = Recorder { TransportResponse(200, mapOf("text" to "  Displaysperre aktivieren.  ")) }

        val outcome = analyze(transport)

        assertEquals(SecurityAiOutcome.Success("Displaysperre aktivieren."), outcome)
        assertEquals("/v1/ai/support", transport.path)
        assertEquals("jwt", transport.bearer)
        assertEquals(setOf("app", "feature", "prompt"), transport.body!!.keys)
        assertEquals("niknolig-defense", transport.body!!["app"])
        assertEquals("support", transport.body!!["feature"])
        assertTrue((transport.body!!["prompt"] as String).contains("NO_SECURE_SCREEN_LOCK"))
    }

    @Test
    fun requiresSignInWithoutContactingBackend() {
        val transport = Recorder { error("must not be called") }

        assertEquals(SecurityAiOutcome.Failure(AnalysisFailure.AUTH_REQUIRED), analyze(transport, token = null))
        assertNull(transport.path)
    }

    @Test
    fun mapsBackendAndNetworkFailuresWithoutFabricatingAdvice() {
        val cases = mapOf(
            401 to AnalysisFailure.AUTH_REQUIRED,
            403 to AnalysisFailure.FORBIDDEN,
            429 to AnalysisFailure.RATE_LIMITED,
            500 to AnalysisFailure.PROVIDER_UNAVAILABLE,
        )
        cases.forEach { (status, failure) ->
            assertEquals(
                SecurityAiOutcome.Failure(failure),
                analyze(Recorder { TransportResponse(status, emptyMap()) }),
            )
        }
        assertEquals(
            SecurityAiOutcome.Failure(AnalysisFailure.AI_DISABLED),
            analyze(Recorder { TransportResponse(503, mapOf("error" to mapOf("code" to "AI_DISABLED"))) }),
        )
        assertEquals(
            SecurityAiOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE),
            analyze(Recorder { TransportResponse(200, mapOf("text" to "  ")) }),
        )
        assertEquals(
            SecurityAiOutcome.Failure(AnalysisFailure.TIMEOUT),
            analyze(Recorder { throw DeviceLinkNetworkException(timedOut = true) }),
        )
    }

    @Test
    fun promptStaysWithinBackendLimitForAllFindings() {
        val prompt = SecurityAiAnalysis.buildPrompt(facts, SecurityFinding.values().toList())

        assertTrue(prompt.toByteArray().size <= SecurityAiAnalysis.MAX_PROMPT_BYTES)
    }
}
