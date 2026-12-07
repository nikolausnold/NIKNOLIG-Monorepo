package com.niknolig.defense

import android.app.Application

/** Starts Firebase (when configured for this app only) and re-establishes the background work after every process start. */
class DefenseApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        BackgroundNotifier.ensureChannels(this)
        if (FirebaseSettings.fromBuild().isConfigured) FirebaseSetup.initialize(this)
        Thread({ runCatching { BackgroundServices.schedule(this) } }, "background-schedule").start()
    }
}
