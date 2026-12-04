package com.niknolig.defense

import java.nio.charset.StandardCharsets
import org.elektroengel.core.AnalysisFailure
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkTransport

internal sealed interface SecurityAiOutcome {
    data class Success(val advice: String) : SecurityAiOutcome
    data class Failure(val reason: AnalysisFailure) : SecurityAiOutcome
}

/**
 * Explains local diagnosis results through the existing backend endpoint (`POST /v1/ai/support`, feature
 * `support`). Only the coarse device facts and findings are sent; the provider credential exists solely on
 * the server. The reply is untrusted model text, never a verified security result.
 */
internal class SecurityAiAnalysis(
    private val transport: DeviceLinkTransport,
    private val app: String,
    private val bearer: () -> String?,
) {
    fun analyze(facts: SecurityFacts, findings: List<SecurityFinding>): SecurityAiOutcome {
        val token = bearer()?.takeIf { it.isNotBlank() }
            ?: return SecurityAiOutcome.Failure(AnalysisFailure.AUTH_REQUIRED)
        val prompt = buildPrompt(facts, findings)
        if (prompt.toByteArray(StandardCharsets.UTF_8).size > MAX_PROMPT_BYTES) {
            return SecurityAiOutcome.Failure(AnalysisFailure.INVALID_INPUT)
        }
        val response = try {
            transport.request(
                "POST", "/v1/ai/support", token,
                mapOf("app" to app, "feature" to "support", "prompt" to prompt),
            )
        } catch (error: DeviceLinkNetworkException) {
            return SecurityAiOutcome.Failure(
                if (error.timedOut) AnalysisFailure.TIMEOUT else AnalysisFailure.PROVIDER_UNAVAILABLE,
            )
        } catch (_: RuntimeException) {
            return SecurityAiOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
        }
        return when (response.status) {
            200 -> {
                val answer = (response.body["text"] as? String)?.trim().orEmpty()
                if (answer.isEmpty()) SecurityAiOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
                else SecurityAiOutcome.Success(answer)
            }
            400, 413 -> SecurityAiOutcome.Failure(AnalysisFailure.INVALID_INPUT)
            401 -> SecurityAiOutcome.Failure(AnalysisFailure.AUTH_REQUIRED)
            403 -> SecurityAiOutcome.Failure(AnalysisFailure.FORBIDDEN)
            408 -> SecurityAiOutcome.Failure(AnalysisFailure.TIMEOUT)
            429 -> SecurityAiOutcome.Failure(AnalysisFailure.RATE_LIMITED)
            503 -> SecurityAiOutcome.Failure(
                if (errorCode(response.body) == "AI_DISABLED") AnalysisFailure.AI_DISABLED
                else AnalysisFailure.PROVIDER_UNAVAILABLE,
            )
            else -> SecurityAiOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE)
        }
    }

    private fun errorCode(body: Map<String, Any?>): String? =
        ((body["error"] as? Map<*, *>)?.get("code")) as? String

    companion object {
        const val MAX_PROMPT_BYTES = 2048

        fun buildPrompt(facts: SecurityFacts, findings: List<SecurityFinding>): String = buildString {
            append("Du bist ein Assistent für Android-Gerätesicherheit. Antworte auf Deutsch, in höchstens 6 kurzen ")
            append("Punkten, mit konkreten Handlungsempfehlungen in Android-Einstellungen. Nutze nur die folgenden ")
            append("Messwerte, erfinde keine weiteren Befunde und behaupte nicht, das Gerät sei sicher oder ")
            append("kompromittiert. Sage bei Unsicherheit, dass die Prüfung begrenzt ist.\n\n")
            append("Android-Version: ").append(facts.androidRelease ?: "unbekannt")
            append("\nSDK-Level: ").append(facts.sdkLevel?.toString() ?: "unbekannt")
            append("\nSicherheitspatch: ").append(facts.securityPatch ?: "unbekannt")
            append("\nSichere Displaysperre: ").append(tri(facts.secureScreenLock))
            append("\nDebug-Build der App: ").append(tri(facts.debuggableBuild))
            append("\nBefunde: ")
            append(if (findings.isEmpty()) "keine" else findings.joinToString(", ") { it.name })
        }

        private fun tri(value: Boolean?) = when (value) {
            true -> "ja"
            false -> "nein"
            null -> "unbekannt"
        }
    }
}
