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
    fun parsesHardshipWindowAndOffersItOnlyAfterTheTrialExpired() {
        val active = EntitlementParser.parse("""{"state":"hardship","remainingSeconds":3600,"hardshipAvailable":true}""")!!
        assertEquals(EntitlementState.HARDSHIP, active.state)
        assertEquals(false, active.hardshipAvailable)
        val offer = EntitlementParser.parse("""{"state":"expired","hardshipAvailable":true}""")!!
        assertEquals(true, offer.hardshipAvailable)
        assertEquals(false, EntitlementParser.parse("""{"state":"expired","hardshipAvailable":false}""")!!.hardshipAvailable)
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
        assertEquals(true, PriceCheck.isExpected(4_990_000L, "EUR"))
        assertEquals(false, PriceCheck.isExpected(990_000L, "EUR"))
        assertEquals(false, PriceCheck.isExpected(4_990_000L, "USD"))
    }

    @Test
    fun asynchronousStatusCompletionCannotReleaseAnActivePurchase() {
        val lock = PurchaseFlowLock()
        val lease = lock.acquire()!!

        assertEquals(true, lock.preserveBusy(false))
        assertEquals(true, lock.isHeld())
        assertNull(lock.acquire())
        assertEquals(true, lock.release(lease))
        assertEquals(false, lock.preserveBusy(false))
    }

    @Test
    fun stalePurchaseCompletionCannotReleaseAnotherFlow() {
        val lock = PurchaseFlowLock()
        val previous = lock.acquire()!!
        assertEquals(true, lock.release(previous))

        val current = lock.acquire()!!
        assertEquals(false, lock.release(previous))
        assertEquals(true, lock.isHeld())
        assertEquals(true, lock.release(current))
        assertEquals(false, lock.isHeld())
    }

    @Test
    fun deferredPurchaseRetriesAreQueuedAndDeduplicated() {
        val retries = PurchaseRetryQueue<String>()
        retries.add("purchase", "pending")
        retries.add("purchase", "purchased")
        retries.add("other", "other-purchase")

        assertEquals("purchased", retries.removeNext())
        assertEquals("other-purchase", retries.removeNext())
        assertNull(retries.removeNext())
    }
}
