package org.niknolig.devicelink

import java.time.OffsetDateTime

/** Where the ledger keeps its serialized state; Android implementations must encrypt it at rest. */
interface LedgerStorage {
    fun read(): String?
    fun write(text: String)
    fun clear()
}

enum class MessageStatus { QUEUED, SENT, FAILED, RECEIVED }

/** A chat message to or from a linked device. Delivered text is kept locally; the backend stores no content. */
data class ChatMessage(
    val id: String,
    val linkId: String?,
    val peerName: String,
    val outgoing: Boolean,
    val text: String,
    val timeMillis: Long,
    val status: MessageStatus,
)

/** An entry of the device event log (pairing, grants, status and security events). */
data class ActivityEntry(
    val key: String,
    val kind: String,
    val detail: String?,
    val peerName: String,
    val timeMillis: Long,
)

/** A security event of this device waiting to be written to its own backend event log. */
data class PendingEvent(val id: String, val kind: String, val detail: String, val timeMillis: Long)

/** An active link as last seen online, so recipients stay selectable while offline. */
data class CachedPeer(val linkId: String, val name: String)

data class LedgerSnapshot(
    val messages: List<ChatMessage>,
    val activity: List<ActivityEntry>,
    val pendingEvents: List<PendingEvent>,
    val readUpToMillis: Long,
    val lastSyncMillis: Long?,
    val peers: List<CachedPeer> = emptyList(),
) {
    val unreadCount: Int
        get() = messages.count { !it.outgoing && it.timeMillis > readUpToMillis } +
            activity.count { it.timeMillis > readUpToMillis }

    val queuedCount: Int
        get() = messages.count { it.status == MessageStatus.QUEUED } + pendingEvents.size
}

sealed class QueueResult {
    data class Queued(val message: ChatMessage) : QueueResult()
    data object Empty : QueueResult()
    data object TooLong : QueueResult()
    data object OutboxFull : QueueResult()
}

/**
 * Local, offline-capable store for messages and the activity feed. Outgoing entries are queued first and sent by
 * [MessageSync]; received entries are merged from the device event log and deduplicated by their backend id.
 */
class MessagingLedger(
    private val storage: LedgerStorage,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val lock = Any()
    private var state: LedgerSnapshot? = null
    private var counter = 0L

    fun snapshot(): LedgerSnapshot = synchronized(lock) { load() }

    fun queueMessage(linkId: String, peerName: String, rawText: String): QueueResult = synchronized(lock) {
        val text = sanitize(rawText)
        if (text.isEmpty()) return QueueResult.Empty
        if (text.length > MAX_TEXT_LENGTH) return QueueResult.TooLong
        val current = load()
        if (current.messages.count { it.status == MessageStatus.QUEUED } >= MAX_QUEUED) return QueueResult.OutboxFull
        val message = ChatMessage(nextId("m"), linkId, peerName, true, text, clock(), MessageStatus.QUEUED)
        save(current.copy(messages = trim(current.messages + message)))
        QueueResult.Queued(message)
    }

    /** Queues a security finding for this device's own event log; identical pending entries are collapsed. */
    fun queueEvent(kind: String, rawDetail: String): Boolean = synchronized(lock) {
        val detail = sanitize(rawDetail).take(MAX_TEXT_LENGTH)
        if (detail.isEmpty()) return false
        val current = load()
        if (current.pendingEvents.any { it.kind == kind && it.detail == detail }) return false
        if (current.pendingEvents.size >= MAX_QUEUED) return false
        save(current.copy(pendingEvents = current.pendingEvents + PendingEvent(nextId("p"), kind, detail, clock())))
        true
    }

    fun markSent(id: String) = update { current ->
        current.copy(
            messages = current.messages.map { if (it.id == id) it.copy(status = MessageStatus.SENT) else it },
            pendingEvents = current.pendingEvents.filterNot { it.id == id },
        )
    }

    fun markFailed(id: String) = update { current ->
        current.copy(messages = current.messages.map {
            if (it.id == id && it.status == MessageStatus.QUEUED) it.copy(status = MessageStatus.FAILED) else it
        })
    }

    fun dropPendingEvent(id: String) = update { it.copy(pendingEvents = it.pendingEvents.filterNot { e -> e.id == id }) }

    /** Puts failed messages back into the queue, e.g. after the recipient renewed the permission. */
    fun retryFailed() = update { current ->
        current.copy(messages = current.messages.map {
            if (it.status == MessageStatus.FAILED) it.copy(status = MessageStatus.QUEUED) else it
        })
    }

    fun discard(id: String) = update { current ->
        current.copy(messages = current.messages.filterNot { it.id == id && it.status != MessageStatus.RECEIVED })
    }

    fun savePeers(links: List<LinkInfo>) = update { current ->
        current.copy(peers = links.filter { it.state == "active" }.map { CachedPeer(it.linkId, it.peer.displayName) })
    }

    fun markAllRead() = update { it.copy(readUpToMillis = clock()) }

    fun clear() = synchronized(lock) {
        state = EMPTY
        storage.clear()
    }

    /** Merges the device event log; [peerNames] maps linked device ids to their display names. */
    fun merge(events: List<DeviceEvent>, peerNames: Map<String, String>, ownDeviceId: String?) = update { current ->
        val knownMessages = current.messages.map { it.id }.toHashSet()
        val knownActivity = current.activity.map { it.key }.toHashSet()
        val messages = current.messages.toMutableList()
        val activity = current.activity.toMutableList()
        for (event in events) {
            val key = eventKey(event)
            val time = parseMillis(event.createdAt) ?: clock()
            val peer = event.sourceDeviceId?.let { peerNames[it] }.orEmpty()
            val received = event.sourceDeviceId != null && event.sourceDeviceId != ownDeviceId
            when {
                event.kind == MESSAGE_KIND && received -> if (knownMessages.add(key)) {
                    val text = sanitize(event.detail.orEmpty())
                    if (text.isNotEmpty()) {
                        messages += ChatMessage(key, event.linkId, peer, false, text, time, MessageStatus.RECEIVED)
                    }
                }
                event.kind == MESSAGE_KIND -> Unit
                event.kind == "alert_sent" && event.detail == MESSAGE_KIND -> Unit
                else -> if (knownActivity.add(key)) {
                    activity += ActivityEntry(key, event.kind, event.detail?.let(::sanitize), peer, time)
                }
            }
        }
        current.copy(
            messages = trim(messages),
            activity = activity.sortedByDescending { it.timeMillis }.take(MAX_ACTIVITY),
            lastSyncMillis = clock(),
        )
    }

    private fun update(change: (LedgerSnapshot) -> LedgerSnapshot) = synchronized(lock) {
        save(change(load()))
    }

    private fun trim(messages: List<ChatMessage>): List<ChatMessage> =
        messages.sortedBy { it.timeMillis }.takeLast(MAX_MESSAGES)

    private fun nextId(prefix: String) = "$prefix${clock()}-${counter++}"

    private fun load(): LedgerSnapshot {
        state?.let { return it }
        val parsed = storage.read()?.let { runCatching { decode(it) }.getOrNull() } ?: EMPTY
        state = parsed
        return parsed
    }

    private fun save(next: LedgerSnapshot) {
        state = next
        storage.write(encode(next))
    }

    companion object {
        const val MESSAGE_KIND = "message"
        const val MAX_TEXT_LENGTH = 200
        const val MAX_QUEUED = 50
        const val MAX_MESSAGES = 500
        const val MAX_ACTIVITY = 200
        private val EMPTY = LedgerSnapshot(emptyList(), emptyList(), emptyList(), 0, null)

        fun sanitize(value: String): String = value.filter { it >= ' ' && it != '\u007f' }.trim()

        fun parseMillis(value: String?): Long? =
            value?.let { runCatching { OffsetDateTime.parse(it).toInstant().toEpochMilli() }.getOrNull() }

        private fun eventKey(event: DeviceEvent): String =
            if (event.id > 0) "e${event.id}"
            else "h${listOf(event.kind, event.detail, event.createdAt, event.sourceDeviceId).hashCode()}"

        internal fun encode(snapshot: LedgerSnapshot): String = Json.encode(
            mapOf(
                "v" to 1L,
                "read" to snapshot.readUpToMillis,
                "sync" to snapshot.lastSyncMillis,
                "peers" to snapshot.peers.map { mapOf("link" to it.linkId, "name" to it.name) },
                "messages" to snapshot.messages.map {
                    mapOf(
                        "id" to it.id, "link" to it.linkId, "peer" to it.peerName, "out" to it.outgoing,
                        "text" to it.text, "time" to it.timeMillis, "status" to it.status.name,
                    )
                },
                "activity" to snapshot.activity.map {
                    mapOf("key" to it.key, "kind" to it.kind, "detail" to it.detail, "peer" to it.peerName, "time" to it.timeMillis)
                },
                "pending" to snapshot.pendingEvents.map {
                    mapOf("id" to it.id, "kind" to it.kind, "detail" to it.detail, "time" to it.timeMillis)
                },
            ),
        )

        @Suppress("UNCHECKED_CAST")
        internal fun decode(text: String): LedgerSnapshot {
            val root = Json.decodeObject(text)
            fun list(key: String) = (root[key] as? List<*>).orEmpty().mapNotNull { it as? Map<String, Any?> }
            return LedgerSnapshot(
                messages = list("messages").map {
                    ChatMessage(
                        it["id"] as String, it["link"] as? String, it["peer"] as String, it["out"] as Boolean,
                        it["text"] as String, (it["time"] as Number).toLong(), MessageStatus.valueOf(it["status"] as String),
                    )
                },
                activity = list("activity").map {
                    ActivityEntry(
                        it["key"] as String, it["kind"] as String, it["detail"] as? String,
                        it["peer"] as String, (it["time"] as Number).toLong(),
                    )
                },
                pendingEvents = list("pending").map {
                    PendingEvent(it["id"] as String, it["kind"] as String, it["detail"] as String, (it["time"] as Number).toLong())
                },
                peers = list("peers").map { CachedPeer(it["link"] as String, it["name"] as String) },
                readUpToMillis = (root["read"] as? Number)?.toLong() ?: 0,
                lastSyncMillis = (root["sync"] as? Number)?.toLong(),
            )
        }
    }
}

/** What the sync needs from the backend; [DeviceLinkService] provides it through [asMessagingRemote]. */
interface MessagingRemote {
    val deviceId: String?
    fun sendMessage(linkId: String, text: String)
    fun recordEvent(kind: String, detail: String)
    fun links(): List<LinkInfo>
    fun events(limit: Int): List<DeviceEvent>
}

fun DeviceLinkService.asMessagingRemote(ownDeviceId: String?) = object : MessagingRemote {
    override val deviceId = ownDeviceId
    override fun sendMessage(linkId: String, text: String) = sendAlert(linkId, MessagingLedger.MESSAGE_KIND, text)
    override fun recordEvent(kind: String, detail: String) = this@asMessagingRemote.recordEvent(kind, detail)
    override fun links() = this@asMessagingRemote.links()
    override fun events(limit: Int) = this@asMessagingRemote.events(limit)
}

data class SyncResult(val delivered: Int, val failed: Int, val error: Throwable?) {
    val complete: Boolean get() = error == null
}

object MessageSync {
    private const val EVENT_LIMIT = 100

    /**
     * Sends queued entries in order, then merges the event log. A transient failure stops the run and leaves the
     * remaining entries queued; a definitive rejection (no permission, link gone) marks only that message failed.
     */
    fun run(ledger: MessagingLedger, remote: MessagingRemote): SyncResult {
        var delivered = 0
        var failed = 0
        val snapshot = ledger.snapshot()
        try {
            for (message in snapshot.messages.filter { it.status == MessageStatus.QUEUED && it.linkId != null }) {
                try {
                    remote.sendMessage(message.linkId!!, message.text)
                    ledger.markSent(message.id)
                    delivered++
                } catch (error: DeviceLinkException) {
                    if (!isDefinitiveRejection(error)) throw error
                    ledger.markFailed(message.id)
                    failed++
                }
            }
            for (event in snapshot.pendingEvents) {
                try {
                    remote.recordEvent(event.kind, event.detail)
                    ledger.markSent(event.id)
                    delivered++
                } catch (error: DeviceLinkException) {
                    if (!isDefinitiveRejection(error)) throw error
                    ledger.dropPendingEvent(event.id)
                    failed++
                }
            }
            val links = remote.links()
            ledger.savePeers(links)
            ledger.merge(remote.events(EVENT_LIMIT), links.associate { it.peer.id to it.peer.displayName }, remote.deviceId)
            return SyncResult(delivered, failed, null)
        } catch (error: Exception) {
            return SyncResult(delivered, failed, error)
        }
    }

    private fun isDefinitiveRejection(error: DeviceLinkException) = error.statusCode in setOf(400, 403, 404, 409)
}
