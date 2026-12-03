package com.niknolig.defense

import android.content.Context
import org.elektroengel.core.AssistantTask
import org.elektroengel.core.TaskList

/** Supabase access token kept in memory only; it is never written to disk. */
internal object AccountSession {
    @Volatile
    private var accessToken: String? = null

    fun token(): String? = accessToken

    fun set(token: String?) {
        accessToken = token
    }
}

internal enum class SystemLevel { OPERATIONAL, NOT_CONFIGURED, BACKEND_UNREACHABLE, BACKEND_ERROR, DEVICE_NOT_REGISTERED }

/** Measured operating state; nothing here is assumed or simulated. */
internal data class SystemState(
    val backend: BackendHealthResult,
    val accountConfigured: Boolean,
    val signedIn: Boolean,
    val deviceRegistered: Boolean,
) {
    fun level(): SystemLevel = when {
        backend is BackendHealthResult.NotConfigured || !accountConfigured -> SystemLevel.NOT_CONFIGURED
        backend is BackendHealthResult.HttpError || backend is BackendHealthResult.InvalidResponse ->
            SystemLevel.BACKEND_ERROR
        backend !is BackendHealthResult.Ready -> SystemLevel.BACKEND_UNREACHABLE
        !deviceRegistered -> SystemLevel.DEVICE_NOT_REGISTERED
        else -> SystemLevel.OPERATIONAL
    }

    companion object {
        /** Blocking network call; run off the main thread. */
        fun probe(context: Context): SystemState {
            val store = PrefsLinkStateStore(context, DeviceLinkProfile.STATE_KEY_ALIAS)
            return SystemState(
                backend = BackendHealthClient(BuildConfig.BACKEND_BASE_URL).check(),
                accountConfigured = BuildConfig.ACCOUNT_AUTH_URL.startsWith("https://", ignoreCase = true) &&
                    BuildConfig.ACCOUNT_AUTH_KEY.isNotBlank(),
                signedIn = AccountSession.token() != null,
                deviceRegistered = store.deviceId() != null,
            )
        }
    }
}

internal class AssistantTaskStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("assistant_tasks", Context.MODE_PRIVATE)

    fun load(): List<AssistantTask> = TaskList.decode(prefs.getString(KEY, null))

    fun save(tasks: List<AssistantTask>) {
        prefs.edit().putString(KEY, TaskList.encode(tasks)).apply()
    }

    private companion object {
        const val KEY = "tasks"
    }
}

internal fun SystemState.statusText(context: Context): String = listOf(
    when (backend) {
        is BackendHealthResult.Ready -> context.getString(R.string.status_backend_ok)
        is BackendHealthResult.NotConfigured -> context.getString(R.string.status_backend_not_configured)
        is BackendHealthResult.HttpError -> context.getString(R.string.status_backend_error, backend.statusCode)
        is BackendHealthResult.InvalidResponse -> context.getString(R.string.status_backend_invalid)
        is BackendHealthResult.TimedOut -> context.getString(R.string.status_backend_timeout)
        is BackendHealthResult.NetworkError -> context.getString(R.string.status_backend_down)
    },
    context.getString(
        if (!accountConfigured) R.string.status_account_not_configured
        else if (signedIn) R.string.status_account_signed_in else R.string.status_account_signed_out,
    ),
    context.getString(if (deviceRegistered) R.string.status_device_registered else R.string.status_device_unregistered),
).joinToString("\n")

internal fun SystemState.warningText(context: Context): String = context.getString(
    when (level()) {
        SystemLevel.OPERATIONAL -> R.string.warning_none
        SystemLevel.NOT_CONFIGURED -> R.string.warning_not_configured
        SystemLevel.BACKEND_UNREACHABLE -> R.string.warning_backend
        SystemLevel.BACKEND_ERROR -> R.string.warning_backend_error
        SystemLevel.DEVICE_NOT_REGISTERED -> R.string.warning_device
    },
)

internal fun SystemState.headline(context: Context): String = context.getString(
    when (level()) {
        SystemLevel.OPERATIONAL -> R.string.system_status_operational
        SystemLevel.NOT_CONFIGURED -> R.string.system_status_not_configured
        SystemLevel.BACKEND_UNREACHABLE -> R.string.system_status_backend_unreachable
        SystemLevel.BACKEND_ERROR -> R.string.system_status_backend_error
        SystemLevel.DEVICE_NOT_REGISTERED -> R.string.system_status_device_missing
    },
)
