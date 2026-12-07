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
import javax.net.ssl.SSLHandshakeException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AccountSignInTest {
    private fun signIn(connection: (URL) -> HttpsURLConnection) =
        AccountSignIn("https://project.example.test/", "public-key", connection).signIn("a@example.test", "secret")

    @Test
    fun postsPasswordGrantToTheConfiguredProjectAndReturnsTheAccessToken() {
        var fake: FakeConnection? = null
        val result = signIn { FakeConnection(it, 200, """{"access_token":"jwt-token","refresh_token":"r"}""").also { c -> fake = c } }

        assertEquals(AccountSignInResult.Success("jwt-token", "r"), result)
        assertEquals("https://project.example.test/auth/v1/token?grant_type=password", fake!!.url.toString())
        assertEquals("POST", fake!!.requestMethod)
        assertEquals("public-key", fake!!.getRequestProperty("apikey"))
        assertTrue(fake!!.sent.toString(Charsets.UTF_8).contains("a@example.test"))
    }

    @Test
    fun separatesServerAnswersFromRealConnectivityLoss() {
        assertEquals(AccountSignInResult.InvalidCredentials, signIn {
            FakeConnection(it, 400, """{"error_code":"invalid_credentials"}""")
        })
        assertEquals(AccountSignInResult.EmailNotConfirmed, signIn {
            FakeConnection(it, 400, """{"error_code":"email_not_confirmed"}""")
        })
        assertEquals(AccountSignInResult.RateLimited, signIn { FakeConnection(it, 429, "{}") })
        assertEquals(AccountSignInResult.ServerError, signIn { FakeConnection(it, 503, "") })
        assertEquals(AccountSignInResult.Failed, signIn { FakeConnection(it, 404, "") })
        assertEquals(AccountSignInResult.Failed, signIn { FakeConnection(it, 200, """{"no_token":true}""") })
        assertEquals(AccountSignInResult.TimedOut, signIn { FakeConnection(it, 0, "", SocketTimeoutException()) })
        assertEquals(AccountSignInResult.TlsError, signIn { FakeConnection(it, 0, "", SSLHandshakeException("x")) })
        assertEquals(AccountSignInResult.NetworkError, signIn { FakeConnection(it, 0, "", IOException("x")) })
    }

    @Test
    fun refreshUsesTheRefreshGrantAndTreatsARejectedTokenAsSignedOut() {
        var fake: FakeConnection? = null
        val ok = AccountSignIn("https://project.example.test", "public-key") {
            FakeConnection(it, 200, """{"access_token":"new","refresh_token":"rotated"}""").also { c -> fake = c }
        }.refresh("old")

        assertEquals(AccountSignInResult.Success("new", "rotated"), ok)
        assertEquals("https://project.example.test/auth/v1/token?grant_type=refresh_token", fake!!.url.toString())
        assertTrue(fake!!.sent.toString(Charsets.UTF_8).contains("old"))
        assertEquals(AccountSignInResult.InvalidCredentials, AccountSignIn("https://p.test", "k") {
            FakeConnection(it, 400, """{"error_code":"refresh_token_not_found"}""")
        }.refresh("old"))
        assertEquals(AccountSignInResult.NetworkError, AccountSignIn("https://p.test", "k") {
            FakeConnection(it, 0, "", IOException("x"))
        }.refresh("old"))
    }

    @Test
    fun signOutRevokesTheLocalSessionWithTheBearerToken() {
        var fake: FakeConnection? = null
        val revoked = AccountSignIn("https://project.example.test", "public-key") {
            FakeConnection(it, 204, "").also { c -> fake = c }
        }.signOut("jwt-token")

        assertTrue(revoked)
        assertEquals("https://project.example.test/auth/v1/logout?scope=local", fake!!.url.toString())
        assertEquals("Bearer jwt-token", fake!!.getRequestProperty("Authorization"))
        assertEquals(false, AccountSignIn("https://p.test", "k") { FakeConnection(it, 0, "", IOException("x")) }.signOut("t"))
    }

    @Test
    fun neverOpensAConnectionWithoutHttpsConfiguration() {
        var opened = false
        val factory: (URL) -> HttpsURLConnection = { opened = true; FakeConnection(it, 200, "{}") }

        assertEquals(AccountSignInResult.NotConfigured, AccountSignIn("", "key", factory).signIn("a", "b"))
        assertEquals(AccountSignInResult.NotConfigured, AccountSignIn("http://x.test", "key", factory).signIn("a", "b"))
        assertEquals(AccountSignInResult.NotConfigured, AccountSignIn("https://x.test", "", factory).signIn("a", "b"))
        assertEquals(false, opened)
    }

    @Test
    fun signUpCreatesTheAccountInTheConfiguredProjectAndMapsRejections() {
        var fake: FakeConnection? = null
        val client = { status: Int, body: String ->
            AccountSignIn("https://project.example.test/", "public-key") {
                FakeConnection(it, status, body).also { c -> fake = c }
            }.signUp("new@example.test", "long-enough-secret")
        }

        assertEquals(AccountSignInResult.SignedUp, client(200, """{"id":"u"}"""))
        assertEquals("https://project.example.test/auth/v1/signup", fake!!.url.toString())
        assertEquals("POST", fake!!.requestMethod)
        assertEquals("public-key", fake!!.getRequestProperty("apikey"))
        assertTrue(fake!!.sent.toString(Charsets.UTF_8).contains("new@example.test"))
        assertEquals(AccountSignInResult.WeakPassword, client(422, """{"error_code":"weak_password"}"""))
        assertEquals(AccountSignInResult.AlreadyRegistered, client(422, """{"error_code":"user_already_exists"}"""))
        assertEquals(AccountSignInResult.InvalidEmail, client(400, """{"error_code":"validation_failed"}"""))
        assertEquals(AccountSignInResult.RateLimited, client(429, "{}"))
        assertEquals(AccountSignInResult.ServerError, client(502, ""))
        assertEquals(AccountSignInResult.Failed, client(400, """{"error_code":"other"}"""))
    }

    @Test
    fun recoverRequestsAPasswordResetMail() {
        var fake: FakeConnection? = null
        val result = AccountSignIn("https://project.example.test", "public-key") {
            FakeConnection(it, 200, "{}").also { c -> fake = c }
        }.recover("a@example.test")

        assertEquals(AccountSignInResult.RecoverySent, result)
        assertEquals("https://project.example.test/auth/v1/recover", fake!!.url.toString())
        assertEquals(AccountSignInResult.NetworkError, AccountSignIn("https://p.test", "k") {
            FakeConnection(it, 0, "", IOException("x"))
        }.recover("a@example.test"))
    }

    @Test
    fun profileIsLoadedWithTheBearerToken() {
        var fake: FakeConnection? = null
        val profile = AccountSignIn("https://project.example.test", "public-key") {
            FakeConnection(it, 200, """{"id":"u1","email":"a@example.test","email_confirmed_at":"2026-01-01T00:00:00Z"}""")
                .also { c -> fake = c }
        }.profile("jwt-token")

        assertEquals(AccountProfile("u1", "a@example.test", true), profile)
        assertEquals("GET", fake!!.requestMethod)
        assertEquals("https://project.example.test/auth/v1/user", fake!!.url.toString())
        assertEquals("Bearer jwt-token", fake!!.getRequestProperty("Authorization"))
        assertEquals(null, AccountSignIn("https://p.test", "k") { FakeConnection(it, 401, "{}") }.profile("t"))
    }

    @Test
    fun registrationInputIsValidatedBeforeAnyRequest() {
        assertEquals(R.string.device_link_error_credentials_missing, registrationInputError("", "x", "x"))
        assertEquals(R.string.account_error_invalid_email, registrationInputError("nope", "password1", "password1"))
        assertEquals(R.string.login_password_too_short, registrationInputError("a@b.de", "short", "short"))
        assertEquals(R.string.login_password_mismatch, registrationInputError("a@b.de", "password1", "password2"))
        assertEquals(null, registrationInputError("a@b.de", "password1", "password1"))
    }

    private class FakeConnection(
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
