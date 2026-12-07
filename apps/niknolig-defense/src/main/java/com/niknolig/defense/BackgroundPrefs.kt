package com.niknolig.defense

import android.content.Context
import android.content.SharedPreferences

internal enum class PushStatus {
    UNKNOWN,
    NOT_CONFIGURED,
    DISABLED,
    GATE_CLOSED,
    UNSUPPORTED_ANDROID,
    NOT_REGISTERED,
    TOKEN_UNAVAILABLE,
    BACKEND_PUSH_UNAVAILABLE,
    OFFLINE,
    FAILED,
    REGISTERED,
}

internal enum class SyncStatus {
    NEVER,
    OK,
    SIGNED_OUT,
    DISABLED,
    GATE_CLOSED,
    UNSUPPORTED_ANDROID,
    NOT_REGISTERED,
    OFFLINE,
    FAILED,
}

/** User choices and last-known states of the background services; contains no message content or secrets. */
internal class BackgroundPrefs(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("background_services", Context.MODE_PRIVATE)

    var pushEnabled: Boolean
        get() = prefs.getBoolean(PUSH_ENABLED, true)
        set(value) { prefs.edit().putBoolean(PUSH_ENABLED, value).apply() }

    var syncEnabled: Boolean
        get() = prefs.getBoolean(SYNC_ENABLED, true)
        set(value) { prefs.edit().putBoolean(SYNC_ENABLED, value).apply() }

    var securityChecksEnabled: Boolean
        get() = prefs.getBoolean(SECURITY_CHECKS_ENABLED, true)
        set(value) { prefs.edit().putBoolean(SECURITY_CHECKS_ENABLED, value).apply() }

    var registeredToken: String?
        get() = prefs.getString(REGISTERED_TOKEN, null)
        set(value) { prefs.edit().putString(REGISTERED_TOKEN, value).apply() }

    var registeredAtMillis: Long
        get() = prefs.getLong(REGISTERED_AT, 0)
        set(value) { prefs.edit().putLong(REGISTERED_AT, value).apply() }

    var pushStatus: PushStatus
        get() = prefs.getString(PUSH_STATUS, null)?.let { runCatching { PushStatus.valueOf(it) }.getOrNull() }
            ?: PushStatus.UNKNOWN
        set(value) { prefs.edit().putString(PUSH_STATUS, value.name).apply() }

    var syncStatus: SyncStatus
        get() = prefs.getString(SYNC_STATUS, null)?.let { runCatching { SyncStatus.valueOf(it) }.getOrNull() }
            ?: SyncStatus.NEVER
        set(value) { prefs.edit().putString(SYNC_STATUS, value.name).apply() }

    var lastSyncMillis: Long
        get() = prefs.getLong(LAST_SYNC, 0)
        set(value) { prefs.edit().putLong(LAST_SYNC, value).apply() }

    /** Events newer than this have already been announced; -1 until the services were first scheduled. */
    var notifiedUpToMillis: Long
        get() = prefs.getLong(NOTIFIED_UP_TO, -1)
        set(value) { prefs.edit().putLong(NOTIFIED_UP_TO, value).apply() }

    /** Concrete local findings announced by the last background check; null before the first check. */
    var announcedFindings: Set<String>?
        get() = prefs.getStringSet(ANNOUNCED_FINDINGS, null)?.toSet()
        set(value) {
            val editor = prefs.edit()
            if (value == null) editor.remove(ANNOUNCED_FINDINGS) else editor.putStringSet(ANNOUNCED_FINDINGS, value)
            editor.apply()
        }

    var lastSecurityCheckMillis: Long
        get() = prefs.getLong(LAST_SECURITY_CHECK, 0)
        set(value) { prefs.edit().putLong(LAST_SECURITY_CHECK, value).apply() }

    /** Android stops showing the permission dialog after repeated denials; then only the system settings help. */
    var notificationPromptShown: Boolean
        get() = prefs.getBoolean(PROMPT_SHOWN, false)
        set(value) { prefs.edit().putBoolean(PROMPT_SHOWN, value).apply() }

    /** Forgets everything tied to an account or installation; the user's switches are kept. */
    fun clearRuntimeState() {
        prefs.edit()
            .remove(REGISTERED_TOKEN).remove(REGISTERED_AT).remove(PUSH_STATUS).remove(SYNC_STATUS)
            .remove(LAST_SYNC).remove(NOTIFIED_UP_TO).remove(ANNOUNCED_FINDINGS).remove(LAST_SECURITY_CHECK)
            .commit()
    }

    private companion object {
        const val PUSH_ENABLED = "push_enabled"
        const val SYNC_ENABLED = "sync_enabled"
        const val SECURITY_CHECKS_ENABLED = "security_checks_enabled"
        const val REGISTERED_TOKEN = "registered_token"
        const val REGISTERED_AT = "registered_at"
        const val PUSH_STATUS = "push_status"
        const val SYNC_STATUS = "sync_status"
        const val LAST_SYNC = "last_sync"
        const val NOTIFIED_UP_TO = "notified_up_to"
        const val ANNOUNCED_FINDINGS = "announced_findings"
        const val LAST_SECURITY_CHECK = "last_security_check"
        const val PROMPT_SHOWN = "notification_prompt_shown"
    }
}
