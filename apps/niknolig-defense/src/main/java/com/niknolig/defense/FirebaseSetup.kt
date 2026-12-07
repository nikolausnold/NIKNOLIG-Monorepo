package com.niknolig.defense

import android.content.Context
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions

/**
 * Public client identifiers of this app's own Firebase project, injected at build time. No google-services.json is
 * bundled, so a build without them stays fully functional and reports push as not configured.
 */
internal data class FirebaseSettings(
    val projectId: String,
    val appId: String,
    val apiKey: String,
    val senderId: String,
) {
    /** Names of the build settings that are still empty. */
    fun missing(): List<String> = buildList {
        if (projectId.isBlank()) add("NIKNOLIG_DEFENSE_FIREBASE_PROJECT_ID")
        if (appId.isBlank()) add("NIKNOLIG_DEFENSE_FIREBASE_APP_ID")
        if (apiKey.isBlank()) add("NIKNOLIG_DEFENSE_FIREBASE_API_KEY")
        if (senderId.isBlank()) add("NIKNOLIG_DEFENSE_FIREBASE_SENDER_ID")
    }

    val isConfigured: Boolean get() = missing().isEmpty()

    companion object {
        fun fromBuild() = FirebaseSettings(
            BuildConfig.FIREBASE_PROJECT_ID,
            BuildConfig.FIREBASE_APP_ID,
            BuildConfig.FIREBASE_API_KEY,
            BuildConfig.FIREBASE_SENDER_ID,
        )
    }
}

internal object FirebaseSetup {
    /** Initialises the default Firebase app of this process; false when not configured or rejected. */
    fun initialize(context: Context, settings: FirebaseSettings = FirebaseSettings.fromBuild()): Boolean {
        if (!settings.isConfigured) return false
        return runCatching {
            synchronized(this) {
                if (FirebaseApp.getApps(context).isEmpty()) {
                    FirebaseApp.initializeApp(
                        context.applicationContext,
                        FirebaseOptions.Builder()
                            .setProjectId(settings.projectId)
                            .setApplicationId(settings.appId)
                            .setApiKey(settings.apiKey)
                            .setGcmSenderId(settings.senderId)
                            .build(),
                    )
                }
            }
            true
        }.getOrDefault(false)
    }
}
