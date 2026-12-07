package com.niknolig.defense

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.niknolig.devicelink.DeviceLinkException
import org.niknolig.devicelink.DeviceLinkNetworkException
import org.niknolig.devicelink.DeviceLinkProtocolException

class ReconnectBackoffTest {
    @Test
    fun delaysDoubleUpToTheCapAndResetAfterSuccess() {
        val backoff = ReconnectBackoff()
        assertEquals(listOf(2_000L, 4_000L, 8_000L, 16_000L, 32_000L, 60_000L, 60_000L), List(7) { backoff.nextDelayMillis() })
        backoff.reset()
        assertEquals(2_000L, backoff.nextDelayMillis())
    }

    @Test
    fun onlyTransientFailuresAreReconnectable() {
        assertTrue(DeviceLinkNetworkException(timedOut = false).isReconnectable())
        assertTrue(DeviceLinkException(503, 200, "/v1/links").isReconnectable())
        assertTrue(DeviceLinkException(429, 200, "/v1/links").isReconnectable())
        assertTrue(DeviceLinkProtocolException(503, "body").isReconnectable())
        assertFalse(DeviceLinkException(403, 200, "/v1/links").isReconnectable())
        assertFalse(DeviceLinkException(401, 200, "/v1/links").isReconnectable())
        assertFalse(DeviceLinkProtocolException(200, "body").isReconnectable())
    }
}
