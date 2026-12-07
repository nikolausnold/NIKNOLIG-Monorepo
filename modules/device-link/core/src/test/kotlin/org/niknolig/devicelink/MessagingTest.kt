package org.niknolig.devicelink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MessagingTest {
    private class MemoryStorage : LedgerStorage {
        var text: String? = null
        override fun read() = text
        override fun write(text: String) { this.text = text }
        override fun clear() { text = null }
    }

    private class FakeRemote(
        var events: List<DeviceEvent> = emptyList(),
        var failure: Exception? = null,
        val rejected: Set<String> = emptySet(),
    ) : MessagingRemote {
        override val deviceId = "me"
        val sent = mutableListOf<Pair<String, String>>()
        val recorded = mutableListOf<Pair<String, String>>()

        override fun sendMessage(linkId: String, text: String) {
            failure?.let { throw it }
            if (linkId in rejected) throw DeviceLinkException(403, 201, "/v1/events")
            sent += linkId to text
        }

        override fun recordEvent(kind: String, detail: String) {
            failure?.let { throw it }
            recorded += kind to detail
        }

        override fun links() = listOf(
            LinkInfo("l1", "active", "2030-01-01T00:00:00+00:00", PeerDevice("peer", "niknolig-defense", "Tablet", "abcd")),
        )

        override fun events(limit: Int) = events
    }

    private var now = 1_000L
    private val storage = MemoryStorage()
    private fun ledger() = MessagingLedger(storage) { now++ }

    @Test
    fun queuedMessagesSurviveRestartAndAreSentInOrder() {
        val first = ledger()
        assertTrue(first.queueMessage("l1", "Tablet", "  Hallo\u0000 ") is QueueResult.Queued)
        first.queueMessage("l1", "Tablet", "Zweite")
        val restarted = ledger()
        assertEquals(listOf("Hallo", "Zweite"), restarted.snapshot().messages.map { it.text })
        assertEquals(2, restarted.snapshot().queuedCount)

        val remote = FakeRemote()
        val result = MessageSync.run(restarted, remote)
        assertTrue(result.complete)
        assertEquals(2, result.delivered)
        assertEquals(listOf("l1" to "Hallo", "l1" to "Zweite"), remote.sent)
        assertEquals(0, restarted.snapshot().queuedCount)
        assertTrue(restarted.snapshot().messages.all { it.status == MessageStatus.SENT })
        assertEquals(listOf(CachedPeer("l1", "Tablet")), ledger().snapshot().peers)
    }

    @Test
    fun offlineKeepsMessagesQueuedAndLaterSyncDeliversThem() {
        val ledger = ledger()
        ledger.queueMessage("l1", "Tablet", "Hallo")
        val offline = FakeRemote(failure = DeviceLinkNetworkException(false))
        val result = MessageSync.run(ledger, offline)
        assertFalse(result.complete)
        assertEquals(1, ledger.snapshot().queuedCount)

        val online = FakeRemote()
        assertTrue(MessageSync.run(ledger, online).complete)
        assertEquals(1, online.sent.size)
        assertEquals(0, ledger.snapshot().queuedCount)
    }

    @Test
    fun definitiveRejectionFailsOnlyThatMessageAndCanBeRetried() {
        val ledger = ledger()
        ledger.queueMessage("denied", "A", "x")
        ledger.queueMessage("l1", "Tablet", "y")
        val remote = FakeRemote(rejected = setOf("denied"))
        val result = MessageSync.run(ledger, remote)
        assertEquals(1, result.failed)
        assertEquals(1, result.delivered)
        assertEquals(MessageStatus.FAILED, ledger.snapshot().messages.first { it.text == "x" }.status)

        ledger.retryFailed()
        assertEquals(MessageStatus.QUEUED, ledger.snapshot().messages.first { it.text == "x" }.status)
    }

    @Test
    fun receivedMessagesAndActivityAreMergedOnceAndCountAsUnread() {
        now = 4_000_000_000_000L
        val ledger = ledger()
        val events = listOf(
            DeviceEvent("message", "Hi", "2026-01-02T10:00:00+00:00", "l1", "peer", 7),
            DeviceEvent("security_warning", "Sperrbildschirm fehlt", "2026-01-02T10:01:00+00:00", "l1", "peer", 8),
            DeviceEvent("alert_sent", "message", "2026-01-02T10:02:00+00:00", "l1", "me", 9),
            DeviceEvent("link_created", null, "2026-01-02T10:03:00+00:00", "l1", null, 10),
        )
        val remote = FakeRemote(events = events)
        MessageSync.run(ledger, remote)
        MessageSync.run(ledger, remote)
        val snapshot = ledger.snapshot()
        assertEquals(listOf("Hi"), snapshot.messages.map { it.text })
        assertEquals("Tablet", snapshot.messages.single().peerName)
        assertEquals(MessageStatus.RECEIVED, snapshot.messages.single().status)
        assertEquals(listOf("link_created", "security_warning"), snapshot.activity.map { it.kind })
        assertEquals(3, snapshot.unreadCount)
        ledger.markAllRead()
        assertEquals(0, ledger.snapshot().unreadCount)
    }

    @Test
    fun securityEventsAreQueuedOnceAndWrittenToTheOwnLog() {
        val ledger = ledger()
        assertTrue(ledger.queueEvent("security_warning", "Lokale Diagnose: 2 Sicherheitshinweis(e)"))
        assertFalse(ledger.queueEvent("security_warning", "Lokale Diagnose: 2 Sicherheitshinweis(e)"))
        val remote = FakeRemote()
        MessageSync.run(ledger, remote)
        assertEquals(listOf("security_warning" to "Lokale Diagnose: 2 Sicherheitshinweis(e)"), remote.recorded)
        assertTrue(ledger.snapshot().pendingEvents.isEmpty())
    }

    @Test
    fun invalidInputIsRejectedAndClearRemovesEverything() {
        val ledger = ledger()
        assertEquals(QueueResult.Empty, ledger.queueMessage("l1", "T", " \u0001 "))
        assertEquals(QueueResult.TooLong, ledger.queueMessage("l1", "T", "x".repeat(201)))
        repeat(MessagingLedger.MAX_QUEUED) { ledger.queueMessage("l1", "T", "m$it") }
        assertEquals(QueueResult.OutboxFull, ledger.queueMessage("l1", "T", "more"))
        ledger.clear()
        assertNull(storage.text)
        assertTrue(ledger.snapshot().messages.isEmpty())
    }

    @Test
    fun corruptStorageStartsEmptyInsteadOfCrashing() {
        storage.text = "{not json"
        assertTrue(ledger().snapshot().messages.isEmpty())
    }
}
