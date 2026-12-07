package com.niknolig.defense

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.SocketTimeoutException
import java.net.URL
import java.security.cert.Certificate
import javax.net.ssl.HttpsURLConnection
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AccountManagementTest {
    private fun client(status: Int, body: String = "{}", failure: IOException? = null, sink: (Fake) -> Unit = {}) =
        AccountBackendClient("https://api.example.test/") { Fake(it, status, body, failure).also(sink) }

    @Test
    fun exportIsAnAuthenticatedGetAndReturnsTheBackendDocument() {
        var fake: Fake? = null
        val result = client(200, """{"devices":[]}""") { fake = it }.export("jwt")

        assertEquals(AccountBackendResult.Success(mapOf("devices" to emptyList<Any>())), result)
        assertEquals("https://api.example.test/v1/account/export", fake!!.url.toString())
        assertEquals("GET", fake!!.requestMethod)
        assertEquals("Bearer jwt", fake!!.getRequestProperty("Authorization"))
    }

    @Test
    fun deletionSendsTheConfirmationBodyWithDelete() {
        var fake: Fake? = null
        client(200, """{"status":"deleted"}""") { fake = it }.delete("jwt")

        assertEquals("DELETE", fake!!.requestMethod)
        assertEquals("""{"confirm":"DELETE_ACCOUNT"}""", fake!!.sent.toString(Charsets.UTF_8))
    }

    @Test
    fun failuresAreTypedAndOnlyTransientOnesAreRetryable() {
        val unavailable = """{"error":{"code":"ACCOUNT_DELETION_UNAVAILABLE"}}"""
        assertEquals(AccountBackendResult.Unavailable, client(503, unavailable).delete("t"))
        assertEquals(AccountBackendResult.ServerError, client(503, "{}").delete("t"))
        assertEquals(AccountBackendResult.ServerError, client(502).delete("t"))
        assertEquals(AccountBackendResult.Unauthorized, client(401).delete("t"))
        assertEquals(AccountBackendResult.RateLimited, client(429).export("t"))
        assertEquals(AccountBackendResult.TimedOut, client(0, failure = SocketTimeoutException()).export("t"))
        assertEquals(AccountBackendResult.NetworkError, client(0, failure = IOException("x")).export("t"))
        assertEquals(AccountBackendResult.NotConfigured, AccountBackendClient("http://insecure.test").export("t"))
        assertTrue(AccountBackendResult.ServerError.isRetryable)
        assertTrue(AccountBackendResult.NetworkError.isRetryable)
        assertEquals(false, AccountBackendResult.Unauthorized.isRetryable)
        assertEquals(false, AccountBackendResult.Failed.isRetryable)
    }

    @Test
    fun credentialChangesAreAuthenticatedPutsAndSessionScopesReachTheServer() {
        var fake: Fake? = null
        val signIn = AccountSignIn("https://p.test", "k") { Fake(it, 200, "{}").also { c -> fake = c } }

        assertEquals(AccountSignInResult.EmailChangeRequested, signIn.changeEmail("jwt", "new@example.test"))
        assertEquals("PUT", fake!!.requestMethod)
        assertEquals("https://p.test/auth/v1/user", fake!!.url.toString())
        assertEquals("Bearer jwt", fake!!.getRequestProperty("Authorization"))
        assertTrue(fake!!.sent.toString(Charsets.UTF_8).contains("new@example.test"))

        assertEquals(AccountSignInResult.PasswordChanged, signIn.changePassword("jwt", "another-secret"))
        assertTrue(signIn.signOut("jwt", SignOutScope.OTHERS))
        assertEquals("https://p.test/auth/v1/logout?scope=others", fake!!.url.toString())
    }

    @Test
    fun samePasswordIsReportedSeparately() {
        val signIn = AccountSignIn("https://p.test", "k") {
            Fake(it, 422, """{"error_code":"same_password"}""")
        }
        assertEquals(AccountSignInResult.SamePassword, signIn.changePassword("jwt", "same"))
    }

    @Test
    fun renewalHappensEarlyButNeverInATightLoop() {
        assertEquals(3_510L, renewalDelaySeconds(expiresAtSeconds = 4_000, nowSeconds = 400))
        assertEquals(15L, renewalDelaySeconds(expiresAtSeconds = 400, nowSeconds = 400))
        assertEquals(15L, renewalDelaySeconds(expiresAtSeconds = 100, nowSeconds = 400))
    }

    @Test
    fun messagesAreListedNewestFirstAndUnreadableTimesComeLast() {
        val old = parseEventMillis("2025-01-01T10:00:00+00:00")!!
        val new = parseEventMillis("2025-01-02T10:00:00Z")!!
        assertEquals(null, parseEventMillis("yesterday"))
        val sorted = sortMessages(
            listOf(
                DeviceMessage("A", "info", null, null, Long.MIN_VALUE),
                DeviceMessage("B", "info", null, null, old),
                DeviceMessage("C", "security_warning", "x", null, new),
            ),
        )
        assertEquals(listOf("C", "B", "A"), sorted.map { it.senderName })
    }

    @Test
    fun exportBundlesAccountAndBackendDataWithItsOrigin() {
        val json = buildAccountExport("niknolig-defense", "2025-01-01T00:00:00Z", mapOf("email" to "a@b.de"), mapOf("devices" to emptyList<Any>()))
        assertTrue(json.contains("\"app\":\"niknolig-defense\""))
        assertTrue(json.contains("a@b.de"))
        assertTrue(json.contains("\"devices\":[]"))
    }

    private class Fake(
        url: URL,
        private val status: Int,
        private val body: String,
        private val failure: IOException? = null,
    ) : HttpsURLConnection(url) {
        val sent = ByteArrayOutputStream()

        override fun connect() = Unit
        override fun disconnect() = Unit
        override fun usingProxy() = false
        override fun getCipherSuite() = "TLS_TEST"
        override fun getLocalCertificates(): Array<Certificate>? = null
        override fun getServerCertificates(): Array<Certificate> = emptyArray()
        override fun getOutputStream(): OutputStream = failure?.let { throw it } ?: sent
        override fun getResponseCode(): Int = failure?.let { throw it } ?: status
        override fun getInputStream(): InputStream = ByteArrayInputStream(body.toByteArray())
        override fun getErrorStream(): InputStream = ByteArrayInputStream(body.toByteArray())
    }
}
