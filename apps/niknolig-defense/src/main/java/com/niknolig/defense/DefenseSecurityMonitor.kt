package com.niknolig.defense

import android.content.Context
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/** Compares concrete on-device security findings with those already announced. */
internal object FindingDiff {
    fun newlyAppeared(current: Set<String>, announced: Set<String>?): Set<String> =
        if (announced == null) current else current - announced
}

/** On-device security checks that run while the app is closed and warn through a local notification. */
internal object DefenseSecurityMonitor {
    /** Blocking. Returns how many new findings were queued for the backend event log. */
    fun run(app: Context, announce: Boolean): Int {
        val prefs = BackgroundPrefs(app)
        val findings = SecurityAssessment.findings(AndroidSecurityDiagnostics.capture(app))
        val concrete = findings.filterNot { it in UNCERTAIN_FINDINGS }
        val fresh = FindingDiff.newlyAppeared(concrete.map { it.name }.toSet(), prefs.announcedFindings)
        val added = concrete.filter { it.name in fresh }
        SecurityEventStore(app).recordScan(concrete)
        prefs.lastSecurityCheckMillis = System.currentTimeMillis()
        prefs.announcedFindings = concrete.map { it.name }.toSet()
        if (added.isEmpty()) return 0
        val texts = added.map { app.getString(it.messageResource()) }
        if (announce) BackgroundNotifier.announceLocalFindings(app, texts)
        val ledger = LocalMessaging.ledger(app)
        return texts.count { ledger.queueEvent("security_warning", it) }
    }
}

/** Receives Firebase tokens and data-only wake-ups; message content is never read from the push payload. */
class PushMessagingService : FirebaseMessagingService() {
    override fun onNewToken(token: String) {
        if (!AccountSession.hasStoredSession(applicationContext)) return
        if (BackgroundPrefs(applicationContext).pushEnabled) BackgroundServices.syncNow(applicationContext)
    }

    override fun onMessageReceived(message: RemoteMessage) {
        val app = applicationContext
        if (message.data["type"] != "sync") return
        if (!AccountSession.hasStoredSession(app)) return
        val prefs = BackgroundPrefs(app)
        if (prefs.pushEnabled && prefs.syncEnabled) BackgroundServices.syncNow(app)
    }
}
