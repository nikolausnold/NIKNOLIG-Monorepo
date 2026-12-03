package com.niknolig.defense

import android.content.Context
import android.util.Base64

/** Persists only the refresh token, AES-GCM sealed under a non-exportable Keystore key private to this app. */
internal class RefreshTokenStore(context: Context, alias: String) {
    private val prefs = context.applicationContext.getSharedPreferences("account_session", Context.MODE_PRIVATE)
    private val sealer = KeystoreSealer(alias)

    fun load(): String? {
        val sealed = prefs.getString(KEY, null) ?: return null
        return runCatching {
            String(sealer.open(Base64.decode(sealed, Base64.NO_WRAP)), Charsets.UTF_8)
        }.getOrNull()?.takeIf { it.isNotBlank() }
    }

    fun save(refreshToken: String) {
        val sealed = sealer.seal(refreshToken.toByteArray(Charsets.UTF_8))
        prefs.edit().putString(KEY, Base64.encodeToString(sealed, Base64.NO_WRAP)).commit()
    }

    fun clear() {
        prefs.edit().remove(KEY).commit()
        runCatching { sealer.delete() }
    }

    private companion object {
        const val KEY = "refresh_token"
    }
}

/** Account session of this app only: the access token lives in memory, the refresh token in sealed storage. */
internal object AccountSession {
    private const val KEY_ALIAS = "niknolig_defense_account_session_v1"

    @Volatile
    private var accessToken: String? = null

    fun token(): String? = accessToken

    fun hasStoredSession(context: Context): Boolean = RefreshTokenStore(context, KEY_ALIAS).load() != null

    fun signIn(): AccountSignIn = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY)

    /** Keeps the token for this process and stores the refresh token so the next start stays signed in. */
    fun establish(context: Context, result: AccountSignInResult.Success) {
        accessToken = result.accessToken
        val store = RefreshTokenStore(context, KEY_ALIAS)
        result.refreshToken?.let { runCatching { store.save(it) } } ?: store.clear()
    }

    /**
     * Restores the stored session with a blocking network call (run off the main thread). A rejected refresh token
     * ends the stored session; transport and server failures keep it so a later start can retry.
     */
    fun restore(context: Context): AccountSignInResult {
        token()?.let { return AccountSignInResult.Success(it) }
        val store = RefreshTokenStore(context, KEY_ALIAS)
        val stored = store.load() ?: return AccountSignInResult.InvalidCredentials
        val result = signIn().refresh(stored)
        when (result) {
            is AccountSignInResult.Success -> establish(context, result)
            AccountSignInResult.InvalidCredentials -> store.clear()
            else -> Unit
        }
        return result
    }

    /** Forgets the session locally right away; the server-side revocation is best effort (run off the main thread). */
    fun end(context: Context) {
        val previous = accessToken
        accessToken = null
        RefreshTokenStore(context, KEY_ALIAS).clear()
        if (previous != null) signIn().signOut(previous)
    }

    /** Drops only the in-memory token, e.g. when the backend rejected it; the refresh token can renew it. */
    fun expire() {
        accessToken = null
    }
}
