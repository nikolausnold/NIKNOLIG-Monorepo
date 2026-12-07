package org.elektroengel.core

import java.util.UUID
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkProtocolException
import org.niknolig.devicelink.DeviceLinkTransport

data class MemoryEntry(val id: String, val kind: String, val content: String, val expiresAt: String)

enum class MemoryFailure { AUTH_REQUIRED, CONSENT_REQUIRED, INVALID_INPUT, NOT_FOUND, LIMIT_REACHED, UNAVAILABLE, OFFLINE }

sealed class MemoryOutcome<out T> {
    data class Success<T>(val value: T) : MemoryOutcome<T>()
    data class Failure(val reason: MemoryFailure) : MemoryOutcome<Nothing>()
}

/**
 * Client for the consent-gated long-term memory (routes under `/v1/memory`). The backend binds every record to the
 * app area and subject of the account token. Reading and writing additionally present the consent receipt that
 * the grant returned; without it the backend refuses, so withdrawing consent also ends access immediately.
 */
class MemoryClient(
    private val transport: DeviceLinkTransport,
    private val bearer: () -> String?,
    private val consentReceipt: () -> String?,
) {
    fun consentGranted(): MemoryOutcome<Boolean> =
        call("GET", "/v1/memory/consent", null, false) { it["granted"] as? Boolean }

    /** Records consent on the server; the returned receipt must be stored by the caller and is never shown. */
    fun grantConsent(): MemoryOutcome<String> = call(
        "PUT", "/v1/memory/consent",
        mapOf("purpose" to PURPOSE, "version" to CONSENT_VERSION, "accepted" to true), false,
    ) { (it["consentReceipt"] as? String)?.takeIf(String::isNotBlank) }

    /** Withdrawing also erases every stored memory on the server. */
    fun withdrawConsent(): MemoryOutcome<Unit> = call("DELETE", "/v1/memory/consent", null, false) { Unit }

    fun remember(content: String, kind: String = KIND_FACT): MemoryOutcome<MemoryEntry> {
        val text = content.trim()
        if (text.isEmpty() || text.length > MAX_CONTENT_CHARS ||
            text.any { it.isISOControl() && it != '\n' && it != '\t' }
        ) {
            return MemoryOutcome.Failure(MemoryFailure.INVALID_INPUT)
        }
        return call("POST", "/v1/memory", mapOf("content" to text, "kind" to kind), true) { parseEntry(it) }
    }

    fun list(): MemoryOutcome<List<MemoryEntry>> = call("GET", "/v1/memory", null, true) { body ->
        (body["memories"] as? List<*>)?.map { parseEntry(it as? Map<*, *>) ?: return@call null }
    }

    fun forget(id: String): MemoryOutcome<Unit> {
        if (runCatching { UUID.fromString(id).toString() }.getOrNull() != id) {
            return MemoryOutcome.Failure(MemoryFailure.INVALID_INPUT)
        }
        return call("DELETE", "/v1/memory/$id", null, false) { Unit }
    }

    fun forgetAll(): MemoryOutcome<Unit> = call("DELETE", "/v1/memory", null, false) { Unit }

    private fun <T> call(
        method: String,
        path: String,
        body: Map<String, Any?>?,
        needsReceipt: Boolean,
        parse: (Map<String, Any?>) -> T?,
    ): MemoryOutcome<T> {
        val token = bearer()?.takeIf { it.isNotBlank() } ?: return MemoryOutcome.Failure(MemoryFailure.AUTH_REQUIRED)
        val headers = if (needsReceipt) {
            val receipt = consentReceipt()?.takeIf { it.isNotBlank() }
                ?: return MemoryOutcome.Failure(MemoryFailure.CONSENT_REQUIRED)
            mapOf(CONSENT_HEADER to receipt)
        } else {
            emptyMap()
        }
        val response = try {
            transport.request(method, path, token, body, headers)
        } catch (_: DeviceLinkNetworkException) {
            return MemoryOutcome.Failure(MemoryFailure.OFFLINE)
        } catch (_: DeviceLinkProtocolException) {
            return MemoryOutcome.Failure(MemoryFailure.UNAVAILABLE)
        } catch (_: RuntimeException) {
            return MemoryOutcome.Failure(MemoryFailure.UNAVAILABLE)
        }
        if (response.status !in 200..299) return MemoryOutcome.Failure(failure(response.status, response.body))
        val value = runCatching { parse(response.body) }.getOrNull()
            ?: return MemoryOutcome.Failure(MemoryFailure.UNAVAILABLE)
        return MemoryOutcome.Success(value)
    }

    private fun failure(status: Int, body: Map<String, Any?>): MemoryFailure =
        when (((body["error"] as? Map<*, *>)?.get("code")) as? String) {
            "CONSENT_REQUIRED" -> MemoryFailure.CONSENT_REQUIRED
            "UNAUTHENTICATED", "AUTHORIZATION_DENIED" -> MemoryFailure.AUTH_REQUIRED
            "VALIDATION_FAILED" -> MemoryFailure.INVALID_INPUT
            "NOT_FOUND" -> MemoryFailure.NOT_FOUND
            "QUOTA_EXCEEDED" -> MemoryFailure.LIMIT_REACHED
            else -> if (status == 401) MemoryFailure.AUTH_REQUIRED else MemoryFailure.UNAVAILABLE
        }

    private fun parseEntry(map: Map<*, *>?): MemoryEntry? {
        map ?: return null
        return MemoryEntry(
            id = map["id"] as? String ?: return null,
            kind = map["kind"] as? String ?: return null,
            content = map["content"] as? String ?: return null,
            expiresAt = map["expiresAt"]?.toString().orEmpty(),
        )
    }

    companion object {
        const val CONSENT_HEADER = "X-Memory-Consent"
        const val PURPOSE = "long-term-memory"
        const val CONSENT_VERSION = "1"
        const val KIND_FACT = "fact"
        const val MAX_CONTENT_CHARS = 500
    }
}
