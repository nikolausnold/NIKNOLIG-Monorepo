package com.niknolig.defense

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.ActivityEntry
import org.niknolig.devicelink.ChatMessage
import org.niknolig.devicelink.MessageStatus

class BackgroundServicesTest {
    private fun entry(kind: String, time: Long) = ActivityEntry("k$time", kind, null, "peer", time)
    private fun message(time: Long, outgoing: Boolean = false) =
        ChatMessage("m$time", null, "peer", outgoing, "text", time, MessageStatus.RECEIVED)

    @Test
    fun plannerAnnouncesOnlyEventsNewerThanAnnouncementAndReadMark() {
        val plan = NotificationPlanner.plan(
            activity = listOf(entry("link_revoked", 50), entry("security_warning", 200), entry("link_activated", 300)),
            messages = listOf(message(120), message(400, outgoing = true), message(500)),
            notifiedUpToMillis = 100,
            readUpToMillis = 150,
        )
        assertEquals(listOf("security_warning"), plan.security.map { it.kind })
        assertEquals(listOf("link_activated"), plan.activity.map { it.kind })
        assertEquals(listOf(500L), plan.messages.map { it.timeMillis })
        assertEquals(500L, plan.newestMillis)
    }

    @Test
    fun plannerKeepsTheMarkWhenNothingIsNew() {
        val plan = NotificationPlanner.plan(emptyList(), emptyList(), 700, 0)
        assertTrue(plan.security.isEmpty() && plan.activity.isEmpty() && plan.messages.isEmpty())
        assertEquals(700L, plan.newestMillis)
    }

    @Test
    fun findingDiffAnnouncesOnlyNewFindings() {
        assertEquals(setOf("A", "B"), FindingDiff.newlyAppeared(setOf("A", "B"), null))
        assertEquals(setOf("B"), FindingDiff.newlyAppeared(setOf("A", "B"), setOf("A")))
        assertTrue(FindingDiff.newlyAppeared(setOf("A"), setOf("A", "B")).isEmpty())
    }

    @Test
    fun firebaseSettingsNameEveryMissingValue() {
        assertEquals(4, FirebaseSettings("", "", "", "").missing().size)
        assertFalse(FirebaseSettings("p", "", "k", "s").isConfigured)
        assertEquals(listOf("NIKNOLIG_DEFENSE_FIREBASE_APP_ID"), FirebaseSettings("p", "", "k", "s").missing())
        assertTrue(FirebaseSettings("p", "a", "k", "s").isConfigured)
    }

    @Test
    fun onlyTransientBackendResultsAreRetried() {
        assertTrue(BackendHealthResult.TimedOut.isTransientFailure())
        assertTrue(BackendHealthResult.HttpError(503).isTransientFailure())
        assertFalse(BackendHealthResult.HttpError(404).isTransientFailure())
        assertFalse(BackendHealthResult.Ready.isTransientFailure())
    }
}
