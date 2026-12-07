package com.niknolig.defense

import android.content.Context
import java.util.concurrent.CopyOnWriteArraySet

/** Result codes only; no URLs, tokens, payloads or other secrets are ever stored. */
internal enum class ConnectionCode { LIVE, READY, NOT_CONFIGURED, INVALID_RESPONSE, TIMED_OUT, NETWORK_ERROR, HTTP_ERROR }

internal data class ConnectionFailure(val timeMillis: Long, val code: ConnectionCode)

internal data class ConnectionState(
    val lastSuccessMillis: Long?,
    val failures: List<ConnectionFailure>,
    val historyComplete: Boolean = true,
)

/**
 * Records user-initiated backend health checks. Failures are bounded and contain
 * only a timestamp and a result code. "Not configured" is a setup state, not a
 * failed attempt, and is therefore never logged as a failure.
 */
internal class ConnectionLog(private val persistence: TextPersistence) {
    fun state(): ConnectionState = synchronized(operationLock) {
        runCatching {
            readState().also { if (!it.historyComplete) persistIncompleteMarker() }
        }.getOrElse {
            historyIncomplete = true
            historyComplete = false
            ConnectionState(null, emptyList(), false)
        }
    }

    private fun readState(): ConnectionState {
        val stored = persistence.read()
        if (stored == null) {
            historyComplete = !historyIncomplete
            return ConnectionState(null, emptyList(), historyComplete)
        }
        var success: Long? = null
        var storedCompleteness: Boolean? = null
        val failures = mutableListOf<ConnectionFailure>()
        stored.lineSequence().forEach { line ->
            val parts = line.split('|')
            when (parts.getOrNull(0)) {
                "I" -> storedCompleteness = when (parts.getOrNull(1)) {
                    "0" -> true
                    "1" -> false
                    else -> storedCompleteness
                }
                "S", "F" -> {
                    val time = parts.getOrNull(1)?.toLongOrNull() ?: return@forEach
                    if (parts[0] == "S") {
                        success = time
                    } else {
                        parts.getOrNull(2)?.let { name ->
                            ConnectionCode.values().firstOrNull { it.name == name }
                        }?.let { failures += ConnectionFailure(time, it) }
                    }
                }
            }
        }
        historyComplete = storedCompleteness == true && !historyIncomplete
        return ConnectionState(success, failures.takeLast(MAX_FAILURES), historyComplete)
    }

    private fun persistIncompleteMarker() {
        runCatching {
            val lines = persistence.read().orEmpty().lineSequence().filter(String::isNotEmpty).toList()
            if ("I|1" !in lines) {
                persistence.write((lines.filterNot { it.startsWith("I|") } + "I|1").joinToString("\n"))
            }
        }
    }

    fun record(code: ConnectionCode, nowMillis: Long): Boolean = synchronized(operationLock) {
        if (code == ConnectionCode.NOT_CONFIGURED || code == ConnectionCode.LIVE) return true
        val saved = runCatching {
            val current = readState()
            val lines = mutableListOf<String>()
            val success = if (code == ConnectionCode.READY) nowMillis else current.lastSuccessMillis
            success?.let { lines += "S|$it" }
            val failures = if (code == ConnectionCode.READY) current.failures
            else (current.failures + ConnectionFailure(nowMillis, code)).takeLast(MAX_FAILURES)
            failures.forEach { lines += "F|${it.timeMillis}|${it.code.name}" }
            lines += if (current.historyComplete) "I|0" else "I|1"
            persistence.write(lines.joinToString("\n"))
        }.getOrDefault(false)
        if (!saved) {
            historyIncomplete = true
            historyComplete = false
            persistIncompleteMarker()
        }
        notifyListeners()
        saved
    }

    fun clear(): Boolean = synchronized(operationLock) {
        historyIncomplete = false
        historyComplete = true
        val cleared = runCatching { persistence.write("I|0") }.getOrDefault(false)
        if (!cleared) {
            historyIncomplete = true
            historyComplete = false
            persistIncompleteMarker()
        }
        notifyListeners()
        cleared
    }

    fun addListener(listener: () -> Unit) { listeners += listener }
    fun removeListener(listener: () -> Unit) { listeners -= listener }

    private fun notifyListeners() { listeners.forEach { it() } }

    companion object {
        const val MAX_FAILURES = 20
        private val operationLock = Any()
        private val listeners = CopyOnWriteArraySet<() -> Unit>()
        @Volatile private var historyIncomplete = false
        @Volatile private var historyComplete = true
    }
}

internal data class ConnectionCheckState(
    val isChecking: Boolean = false,
    val result: BackendHealthResult? = null,
)

internal object ConnectionCheckCoordinator {
    private val lock = Any()
    private var current = ConnectionCheckState()
    private val observers = CopyOnWriteArraySet<(ConnectionCheckState) -> Unit>()

    fun observe(observer: (ConnectionCheckState) -> Unit) {
        observers += observer
        observer(synchronized(lock) { current })
    }

    fun remove(observer: (ConnectionCheckState) -> Unit) {
        observers -= observer
    }

    fun start(context: Context, url: String) {
        val started = synchronized(lock) {
            if (current.isChecking) return
            current = ConnectionCheckState(isChecking = true, result = current.result)
            current
        }
        publish(started)
        Thread({
            val result = runCatching { BackendHealthClient(url).check() }
                .getOrDefault(BackendHealthResult.NetworkError)
            runCatching {
                context.applicationContext.connectionLog().record(result.toConnectionCode(), System.currentTimeMillis())
            }
            val completed = synchronized(lock) {
                ConnectionCheckState(result = result)
                    .also { current = it }
            }
            publish(completed)
        }, "niknolig-device-status-check").start()
    }

    private fun publish(state: ConnectionCheckState) {
        observers.forEach { it(state) }
    }
}

internal enum class PairingBlocker {
    SECURITYCHAIN_P0_NOT_APPROVED,
    TRANSPORT_NOT_SELECTED,
    PEER_IDENTITY_NOT_APPROVED,
    CONSENT_AND_REVOCATION_NOT_APPROVED,
    AUDIT_POLICY_NOT_APPROVED,
    TWO_DEVICE_ACCEPTANCE_MISSING,
}

internal sealed class PairingGate {
    data object Open : PairingGate()
    data class Blocked(val blockers: List<PairingBlocker>) : PairingGate()

    companion object {
        /**
         * Approvals documented in docs/device-link-security-design.md and
         * docs/securitychain-p0-specification.md are all still open. A blocker is
         * cleared only by adding the written approval here; the default is fail closed.
         */
        val APPROVED: Set<PairingBlocker> = emptySet()

        fun evaluate(approved: Set<PairingBlocker> = APPROVED): PairingGate {
            val open = PairingBlocker.values().filterNot { it in approved }
            return if (open.isEmpty()) Open else Blocked(open)
        }
    }
}

internal data class SecurityCheck(val id: SecurityCheckId, val passed: Boolean)

internal enum class SecurityCheckId { BACKUP_FLAG_DISABLED, CLEARTEXT_BLOCKED, NOT_DEBUGGABLE, BACKEND_HTTPS, ONLY_INTERNET_PERMISSION }

internal data class SecurityOverview(
    val events: List<ConnectionFailure>,
    val failedChecks: List<SecurityCheckId>,
    val passedChecks: List<SecurityCheckId>,
    val blockers: List<PairingBlocker>,
) {
    companion object {
        fun build(checks: List<SecurityCheck>, state: ConnectionState, gate: PairingGate) = SecurityOverview(
            events = state.failures.asReversed(),
            failedChecks = checks.filterNot { it.passed }.map { it.id },
            passedChecks = checks.filter { it.passed }.map { it.id },
            blockers = (gate as? PairingGate.Blocked)?.blockers.orEmpty(),
        )
    }
}
