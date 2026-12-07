package org.elektroengel.core

import java.nio.charset.StandardCharsets
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport
import org.niknolig.devicelink.TransportResponse

/**
 * Elektro-Engel analysis through the NIKNOLIG backend (`POST /v1/ai/support`, feature `electro-engel`).
 * The backend authenticates the Supabase access token, enforces the app area and quotas and talks to the AI
 * provider; no provider credential exists in the app. Answers are untrusted model output and never verified facts.
 */
class BackendAnalysisAdapter(
    private val transport: DeviceLinkTransport,
    private val app: String,
    /** Consent receipt of the long-term memory; when present the memory-aware route is tried first. */
    private val memoryConsent: () -> String? = { null },
    private val bearer: () -> String?,
) {
    fun analyze(request: AnalysisRequest): AnalysisOutcome {
        val text = request.text.trim()
        if (text.isEmpty()) return AnalysisOutcome.Failure(AnalysisFailure.EMPTY_INPUT)
        val prompt = buildPrompt(request.mode, text, request.refinement.trim())
        if (hasControlCharacters(request.text) || hasControlCharacters(request.refinement) ||
            prompt.toByteArray(StandardCharsets.UTF_8).size > MAX_PROMPT_BYTES
        ) {
            return AnalysisOutcome.Failure(AnalysisFailure.INVALID_INPUT)
        }
        val token = bearer()?.takeIf { it.isNotBlank() }
            ?: return AnalysisOutcome.Failure(AnalysisFailure.AUTH_REQUIRED)
        val response = try {
            requestAnswer(token, prompt)
        } catch (error: DeviceLinkNetworkException) {
            return AnalysisOutcome.Failure(
                if (error.timedOut) AnalysisFailure.TIMEOUT else AnalysisFailure.PROVIDER_UNAVAILABLE,
            )
        } catch (_: RuntimeException) {
            return AnalysisOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
        }
        return when (response.status) {
            200 -> {
                val answer = (response.body["text"] as? String)?.trim().orEmpty()
                if (answer.isEmpty()) {
                    AnalysisOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
                } else {
                    AnalysisOutcome.Success(
                        AnalysisResult(
                            mode = request.mode,
                            sections = listOf(AnalysisSection(modeHeading(request.mode), answer)),
                            uncertainty = "KI-generierte Antwort über das NIKNOLIG-Backend. Sie kann Fehler enthalten und ist nicht als Tatsache geprüft.",
                        ),
                    )
                }
            }
            400 -> AnalysisOutcome.Failure(AnalysisFailure.INVALID_INPUT)
            401 -> AnalysisOutcome.Failure(AnalysisFailure.AUTH_REQUIRED)
            403 -> AnalysisOutcome.Failure(AnalysisFailure.FORBIDDEN)
            408 -> AnalysisOutcome.Failure(AnalysisFailure.TIMEOUT)
            429 -> AnalysisOutcome.Failure(AnalysisFailure.RATE_LIMITED)
            503 -> AnalysisOutcome.Failure(
                if (errorCode(response.body) == "AI_DISABLED") AnalysisFailure.AI_DISABLED
                else AnalysisFailure.PROVIDER_UNAVAILABLE,
            )
            else -> AnalysisOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
        }
    }

    /** Memory use is optional: a missing route or a stale receipt falls back to the plain answer, never to an error. */
    private fun requestAnswer(token: String, prompt: String): TransportResponse {
        val receipt = memoryConsent()?.takeIf { it.isNotBlank() }
        if (receipt != null) {
            val answer = transport.request(
                "POST", "/v1/ai/memory-assist", token, mapOf("prompt" to prompt),
                mapOf(MemoryClient.CONSENT_HEADER to receipt),
            )
            val unusable = answer.status == 404 ||
                (answer.status == 403 && errorCode(answer.body) == "CONSENT_REQUIRED")
            if (!unusable) return answer
        }
        return transport.request(
            "POST", "/v1/ai/support", token,
            mapOf("app" to app, "feature" to "electro-engel", "prompt" to prompt),
        )
    }

    private fun errorCode(body: Map<String, Any?>): String? =
        ((body["error"] as? Map<*, *>)?.get("code")) as? String

    private fun hasControlCharacters(value: String) =
        value.any { it.isISOControl() && it != '\n' && it != '\r' && it != '\t' }

    private fun modeHeading(mode: AnalysisMode) = when (mode) {
        AnalysisMode.WORD_BREAKDOWN -> "Wortanalyse"
        AnalysisMode.CONVENTION_SCAN -> "Einordnung"
        AnalysisMode.PERSPECTIVE_SHIFT -> "Perspektiven"
        AnalysisMode.FACT_CHECK -> "Aussagenprüfung"
    }

    companion object {
        const val MAX_PROMPT_BYTES = 2048

        fun buildPrompt(mode: AnalysisMode, text: String, refinement: String): String {
            val task = when (mode) {
                AnalysisMode.WORD_BREAKDOWN ->
                    "Erkläre den Begriff knapp: Bedeutung, Herkunft nur wenn sicher, kulturelle Prägung."
                AnalysisMode.CONVENTION_SCAN ->
                    "Ordne die Aussage ein: empirisch, definitorisch, gesellschaftlich vereinbart, normativ oder persönlich."
                AnalysisMode.PERSPECTIVE_SHIFT ->
                    "Zeige knapp eine historische, kulturelle und philosophische Perspektive sowie ein Gegenargument."
                AnalysisMode.FACT_CHECK ->
                    "Trenne Tatsachenbehauptung, Meinung, Vermutung und Schlussfolgerung; nenne Denkfehler und was zu prüfen wäre. Erfinde keine Quellen."
            }
            return buildString {
                append("Antworte auf Deutsch, kurz und sage bei Unsicherheit ausdrücklich, dass du unsicher bist. ")
                append(task)
                append("\n\nText: ")
                append(text)
                if (refinement.isNotEmpty()) {
                    append("\n\nVertiefungsfrage: ")
                    append(refinement)
                }
            }
        }
    }
}
