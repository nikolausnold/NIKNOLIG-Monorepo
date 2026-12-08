package org.elektroengel.core

import java.util.UUID
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkProtocolException
import org.niknolig.devicelink.DeviceLinkTransport

data class ChatMessage(val id: String, val role: String, val content: String, val createdAt: Double)

data class ChatWarning(val code: String, val severity: String)

data class ChatUsage(val callsUsed: Int, val callsLimit: Int, val costUsedPercent: Int, val resetsInSeconds: Long,
    /** "basic" (free) or "extended" (verified subscription); unknown values count as basic. */
    val plan: String = "basic",
)

data class ChatConversationSummary(val id: String, val title: String, val messageCount: Int, val updatedAt: Double)

data class ChatConversation(val id: String, val title: String, val messages: List<ChatMessage>)

data class ChatReply(
    val conversationId: String,
    val assistant: ChatMessage,
    val warnings: List<ChatWarning>,
    val usage: ChatUsage?,
    val replayed: Boolean,
)

/** Device facts the Defense app may attach so the backend analyst can reason about the real device state. */
data class ChatSecurityContext(
    val androidRelease: String?,
    val sdkLevel: Int?,
    val securityPatch: String?,
    val secureScreenLock: Boolean?,
    val debuggableBuild: Boolean?,
    val findings: List<String>,
)

enum class ChatFailure {
    AUTH_REQUIRED, ENTITLEMENT_REQUIRED, INVALID_INPUT, NOT_FOUND, CONVERSATION_FULL, RATE_LIMITED,
    DAILY_LIMIT_REACHED, COST_LIMIT_REACHED, BUDGET_EXHAUSTED, AI_DISABLED, UNAVAILABLE, OFFLINE,
}

sealed class ChatOutcome<out T> {
    data class Success<T>(val value: T) : ChatOutcome<T>()

    /** [retryAfterSeconds] is the server hint for limits; null when unknown. */
    data class Failure(val reason: ChatFailure, val retryAfterSeconds: Long? = null) : ChatOutcome<Nothing>()
}

/**
 * Client for the server-side chat (routes under `/v1/chat`). The backend derives the app area from the token, applies
 * limits and stores history; the app holds no provider credential. Sending is reconnect-safe: a retry
 * reuses the same ids, so a lost response yields the stored answer instead of a second charge.
 */
class ChatClient(
    private val transport: DeviceLinkTransport,
    private val bearer: () -> String?,
    private val sleep: (Long) -> Unit = { Thread.sleep(it) },
    private val newId: () -> String = { UUID.randomUUID().toString() },
    private val maxAttempts: Int = 3,
) {
    fun newConversationId(): String = newId()

    fun send(
        conversationId: String,
        text: String,
        securityContext: ChatSecurityContext? = null,
        clientMessageId: String = newId(),
    ): ChatOutcome<ChatReply> {
        val message = text.trim()
        if (message.isEmpty() || message.length > MAX_MESSAGE_CHARS ||
            message.any { it.isISOControl() && it != '\n' && it != '\r' && it != '\t' }
        ) {
            return ChatOutcome.Failure(ChatFailure.INVALID_INPUT)
        }
        val body = mutableMapOf<String, Any?>(
            "conversationId" to conversationId, "clientMessageId" to clientMessageId, "message" to message,
        )
        if (securityContext != null) {
            body["securityContext"] = mapOf(
                "androidRelease" to securityContext.androidRelease?.filter { it.isLetterOrDigit() && it.code < 128 || it in "._ -" }?.take(32),
                "sdkLevel" to securityContext.sdkLevel?.toLong(),
                "securityPatch" to securityContext.securityPatch?.takeIf { it.matches(Regex("\\d{4}-\\d{2}-\\d{2}")) },
                "secureScreenLock" to securityContext.secureScreenLock,
                "debuggableBuild" to securityContext.debuggableBuild,
                "findings" to securityContext.findings.take(16),
            )
        }
        return call("POST", "/v1/chat/messages", body) { parseReply(it) }
    }

    fun conversations(): ChatOutcome<List<ChatConversationSummary>> =
        call("GET", "/v1/chat/conversations", null) { body ->
            (body["conversations"] as? List<*>)?.map { item ->
                val map = item as? Map<*, *> ?: return@call null
                ChatConversationSummary(
                    id = map["id"] as? String ?: return@call null,
                    title = map["title"] as? String ?: "",
                    messageCount = (map["messageCount"] as? Number)?.toInt() ?: 0,
                    updatedAt = (map["updatedAt"] as? Number)?.toDouble() ?: 0.0,
                )
            }
        }

    fun conversation(id: String): ChatOutcome<ChatConversation> =
        call("GET", "/v1/chat/conversations/$id", null) { body ->
            val messages = (body["messages"] as? List<*>)?.map { parseMessage(it) ?: return@call null }
                ?: return@call null
            ChatConversation(body["id"] as? String ?: id, body["title"] as? String ?: "", messages)
        }

    fun delete(id: String): ChatOutcome<Unit> = call("DELETE", "/v1/chat/conversations/$id", null) { Unit }

    fun deleteAll(): ChatOutcome<Unit> = call("DELETE", "/v1/chat/conversations", null) { Unit }

    fun usage(): ChatOutcome<ChatUsage> = call("GET", "/v1/chat/usage", null) { parseUsage(it) }

    private fun <T> call(
        method: String,
        path: String,
        body: Map<String, Any?>?,
        parse: (Map<String, Any?>) -> T?,
    ): ChatOutcome<T> {
        val token = bearer()?.takeIf { it.isNotBlank() } ?: return ChatOutcome.Failure(ChatFailure.AUTH_REQUIRED)
        var attempt = 0
        while (true) {
            attempt++
            val response = try {
                transport.request(method, path, token, body)
            } catch (_: DeviceLinkNetworkException) {
                null
            } catch (_: DeviceLinkProtocolException) {
                null
            } catch (_: RuntimeException) {
                null
            }
            val outcome: ChatOutcome<T> = if (response == null) {
                ChatOutcome.Failure(ChatFailure.OFFLINE)
            } else if (response.status == 200) {
                val value = runCatching { parse(response.body) }.getOrNull()
                if (value == null) ChatOutcome.Failure(ChatFailure.UNAVAILABLE) else ChatOutcome.Success(value)
            } else {
                mapFailure(response.status, response.body)
            }
            val retryable = outcome is ChatOutcome.Failure &&
                (outcome.reason == ChatFailure.OFFLINE ||
                    (outcome.reason == ChatFailure.UNAVAILABLE && response != null && response.status in 500..599))
            if (!retryable || attempt >= maxAttempts) return outcome
            val hint = ((response?.body?.get("error") as? Map<*, *>)?.get("retryAfterSeconds") as? Number)?.toLong()
            sleep(((hint ?: (BASE_BACKOFF_MS * (1L shl (attempt - 1)) / 1000)).coerceIn(1, 8)) * 1000)
        }
    }

    private fun mapFailure(status: Int, body: Map<String, Any?>): ChatOutcome.Failure {
        val error = body["error"] as? Map<*, *>
        val retry = (error?.get("retryAfterSeconds") as? Number)?.toLong()
        val reason = when (error?.get("code") as? String) {
            "UNAUTHENTICATED" -> ChatFailure.AUTH_REQUIRED
            "ENTITLEMENT_REQUIRED" -> ChatFailure.ENTITLEMENT_REQUIRED
            "VALIDATION_FAILED" -> ChatFailure.INVALID_INPUT
            "NOT_FOUND" -> ChatFailure.NOT_FOUND
            "CONVERSATION_FULL" -> ChatFailure.CONVERSATION_FULL
            "RATE_LIMITED" -> ChatFailure.RATE_LIMITED
            "DAILY_LIMIT_REACHED" -> ChatFailure.DAILY_LIMIT_REACHED
            "COST_LIMIT_REACHED" -> ChatFailure.COST_LIMIT_REACHED
            "BUDGET_EXHAUSTED" -> ChatFailure.BUDGET_EXHAUSTED
            "AI_DISABLED" -> ChatFailure.AI_DISABLED
            else -> when (status) {
                400 -> ChatFailure.INVALID_INPUT
                401, 403 -> ChatFailure.AUTH_REQUIRED
                402 -> ChatFailure.ENTITLEMENT_REQUIRED
                404 -> ChatFailure.NOT_FOUND
                409 -> ChatFailure.CONVERSATION_FULL
                429 -> ChatFailure.RATE_LIMITED
                else -> ChatFailure.UNAVAILABLE
            }
        }
        return ChatOutcome.Failure(reason, retry)
    }

    private fun parseMessage(value: Any?): ChatMessage? {
        val map = value as? Map<*, *> ?: return null
        return ChatMessage(
            id = map["id"] as? String ?: return null,
            role = map["role"] as? String ?: return null,
            content = map["content"] as? String ?: return null,
            createdAt = (map["createdAt"] as? Number)?.toDouble() ?: 0.0,
        )
    }

    private fun parseUsage(map: Map<*, *>?): ChatUsage? {
        map ?: return null
        return ChatUsage(
            callsUsed = (map["callsUsed"] as? Number)?.toInt() ?: return null,
            callsLimit = (map["callsLimit"] as? Number)?.toInt() ?: return null,
            costUsedPercent = (map["costUsedPercent"] as? Number)?.toInt() ?: return null,
            resetsInSeconds = (map["resetsInSeconds"] as? Number)?.toLong() ?: return null,
            plan = (map["plan"] as? String)?.takeIf { it == "extended" } ?: "basic",
        )
    }

    private fun parseReply(body: Map<String, Any?>): ChatReply? = ChatReply(
        conversationId = body["conversationId"] as? String ?: return null,
        assistant = parseMessage(body["assistantMessage"]) ?: return null,
        warnings = (body["warnings"] as? List<*>)?.mapNotNull {
            val map = it as? Map<*, *> ?: return@mapNotNull null
            ChatWarning(map["code"] as? String ?: return@mapNotNull null, map["severity"] as? String ?: "info")
        }.orEmpty(),
        usage = parseUsage(body["usage"] as? Map<*, *>),
        replayed = body["replayed"] as? Boolean ?: false,
    )

    companion object {
        const val MAX_MESSAGE_CHARS = 2000
        private const val BASE_BACKOFF_MS = 1000L
    }
}
