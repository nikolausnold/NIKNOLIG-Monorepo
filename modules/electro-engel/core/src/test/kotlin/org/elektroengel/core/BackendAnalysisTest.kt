package org.elektroengel.core

import org.junit.Test
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

class BackendAnalysisTest {
    private class Recording(val respond: () -> TransportResponse) : DeviceLinkTransport {
        var path: String? = null
        var bearer: String? = null
        var body: Map<String, Any?>? = null
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?): TransportResponse {
            this.path = path; this.bearer = bearer; this.body = body
            return respond()
        }
    }

    private fun failure(outcome: AnalysisOutcome) = (outcome as AnalysisOutcome.Failure).reason

    private val request = AnalysisRequest(AnalysisMode.FACT_CHECK, "Alle Katzen sind grau.")

    @Test
    fun sendsAuthenticatedElectroEngelRequestAndReturnsBackendAnswer() {
        val transport = Recording { TransportResponse(200, mapOf("text" to " Antwort ")) }
        val outcome = BackendAnalysisAdapter(transport, "niknolig-defense") { "jwt" }.analyze(request)
        assertEquals("/v1/ai/support", transport.path)
        assertEquals("jwt", transport.bearer)
        assertEquals("electro-engel", transport.body!!["feature"])
        assertEquals("niknolig-defense", transport.body!!["app"])
        val result = (outcome as AnalysisOutcome.Success).result
        assertEquals("Antwort", result.sections.single().content)
    }

    @Test
    fun withoutTokenNothingIsSent() {
        val transport = Recording { error("must not be called") }
        assertEquals(AnalysisFailure.AUTH_REQUIRED, failure(BackendAnalysisAdapter(transport, "niknolig") { null }.analyze(request)))
        assertNull(transport.path)
    }

    @Test
    fun oversizedPromptIsRejectedLocally() {
        val transport = Recording { error("must not be called") }
        val long = AnalysisRequest(AnalysisMode.WORD_BREAKDOWN, "ä".repeat(1000))
        assertEquals(AnalysisFailure.INVALID_INPUT, failure(BackendAnalysisAdapter(transport, "niknolig") { "t" }.analyze(long)))
    }

    @Test
    fun mapsBackendStatusesWithoutExposingServerText() {
        fun outcome(status: Int, code: String?) = failure(
            BackendAnalysisAdapter(
                Recording { TransportResponse(status, code?.let { mapOf("error" to mapOf("code" to it)) } ?: emptyMap()) },
                "niknolig",
            ) { "t" }.analyze(request),
        )
        assertEquals(AnalysisFailure.AI_DISABLED, outcome(503, "AI_DISABLED"))
        assertEquals(AnalysisFailure.PROVIDER_UNAVAILABLE, outcome(503, "QUOTA_UNAVAILABLE"))
        assertEquals(AnalysisFailure.AUTH_REQUIRED, outcome(401, null))
        assertEquals(AnalysisFailure.FORBIDDEN, outcome(403, "APP_AREA_MISMATCH"))
        assertEquals(AnalysisFailure.RATE_LIMITED, outcome(429, "RATE_LIMITED"))
        assertEquals(AnalysisFailure.PROVIDER_UNAVAILABLE, outcome(200, null))
    }

    @Test
    fun networkFailuresAreMapped() {
        fun outcome(timedOut: Boolean) = failure(
            BackendAnalysisAdapter(Recording { throw DeviceLinkNetworkException(timedOut) }, "niknolig") { "t" }.analyze(request),
        )
        assertEquals(AnalysisFailure.TIMEOUT, outcome(true))
        assertEquals(AnalysisFailure.PROVIDER_UNAVAILABLE, outcome(false))
    }

    private class Headers(val respond: (String) -> TransportResponse) : DeviceLinkTransport {
        val calls = mutableListOf<Pair<String, Map<String, String>>>()
        var body: Map<String, Any?>? = null
        override fun request(method: String, path: String, bearer: String?, body: Map<String, Any?>?) =
            request(method, path, bearer, body, emptyMap())

        override fun request(
            method: String, path: String, bearer: String?, body: Map<String, Any?>?, headers: Map<String, String>,
        ): TransportResponse {
            calls += path to headers
            if (path == "/v1/ai/memory-assist") this.body = body
            return respond(path)
        }
    }

    @Test
    fun usesMemoryRouteWithConsentReceiptOnly() {
        val transport = Headers { TransportResponse(200, mapOf("text" to "Mit Gedächtnis")) }
        val outcome = BackendAnalysisAdapter(transport, "niknolig", { "receipt" }) { "jwt" }.analyze(request)
        assertEquals(listOf("/v1/ai/memory-assist" to mapOf("X-Memory-Consent" to "receipt")), transport.calls)
        assertEquals(setOf("prompt"), transport.body!!.keys)
        assertEquals("Mit Gedächtnis", (outcome as AnalysisOutcome.Success).result.sections.single().content)
    }

    @Test
    fun staleReceiptFallsBackToPlainAnswer() {
        val transport = Headers { path ->
            if (path == "/v1/ai/memory-assist") {
                TransportResponse(403, mapOf("error" to mapOf("code" to "CONSENT_REQUIRED")))
            } else {
                TransportResponse(200, mapOf("text" to "Ohne Gedächtnis"))
            }
        }
        val outcome = BackendAnalysisAdapter(transport, "niknolig", { "old" }) { "jwt" }.analyze(request)
        assertEquals(listOf("/v1/ai/memory-assist", "/v1/ai/support"), transport.calls.map { it.first })
        assertEquals("Ohne Gedächtnis", (outcome as AnalysisOutcome.Success).result.sections.single().content)
    }
}
