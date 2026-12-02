package com.niknolig.defense

import java.util.Base64
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class EntitlementSupportTest {
    @Test
    fun parsesEveryServerState() {
        val trial = EntitlementParser.parse("""{"state":"trial","remainingSeconds":7200}""")!!
        assertEquals(EntitlementState.TRIAL, trial.state)
        assertEquals(7200L, trial.remainingSeconds)
        assertEquals(EntitlementState.TRIAL_AVAILABLE, EntitlementParser.parse("""{"state":"trial_available"}""")!!.state)
        assertEquals(EntitlementState.PURCHASED, EntitlementParser.parse("""{"state":"purchased"}""")!!.state)
        val revoked = EntitlementParser.parse("""{"state":"expired","purchaseRevoked":true}""")!!
        assertEquals(EntitlementState.EXPIRED, revoked.state)
        assertEquals(true, revoked.purchaseRevoked)
    }

    @Test
    fun rejectsUnknownOrMalformedResponses() {
        assertNull(EntitlementParser.parse("""{"state":"free_forever"}"""))
        assertNull(EntitlementParser.parse("not json"))
    }

    @Test
    fun accountTagMatchesBackendHashOfSubject() {
        fun part(json: String) = Base64.getUrlEncoder().withoutPadding().encodeToString(json.toByteArray())
        val token = "${part("""{"alg":"ES256"}""")}.${part("""{"sub":"user-1"}""")}.sig"
        assertEquals(
            "c6c289e49e9c05b2145860387b73bcb18df43fb09a1e4a4a9713c76c88bb541b",
            EntitlementParser.accountTag(token),
        )
        assertNull(EntitlementParser.accountTag("not-a-jwt"))
        assertNull(EntitlementParser.accountTag("a.${part("""{"x":1}""")}.c"))
    }

    @Test
    fun onlyExactlyEuroSeventyFiveCentIsOffered() {
        assertEquals(true, PriceCheck.isExpected(750_000L, "EUR"))
        assertEquals(false, PriceCheck.isExpected(990_000L, "EUR"))
        assertEquals(false, PriceCheck.isExpected(750_000L, "USD"))
    }

    @Test
    fun asynchronousStatusCompletionCannotReleaseAnActivePurchase() {
        val lock = PurchaseFlowLock()
        var busy = true

        assertEquals(true, lock.tryAcquire())
        busy = lock.preserveBusy(false)

        assertEquals(true, busy)
        assertEquals(true, lock.isHeld())
        assertEquals(false, lock.tryAcquire())
        lock.release()
        busy = lock.preserveBusy(false)
        assertEquals(false, busy)
        assertEquals(true, lock.tryAcquire())
    }
}
