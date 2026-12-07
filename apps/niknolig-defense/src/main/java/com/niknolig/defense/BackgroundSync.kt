package com.niknolig.defense

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.ListenableWorker
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** Periodic and push-triggered background synchronisation through WorkManager (Doze- and battery-friendly). */
class SyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = BackgroundServices.runSync(applicationContext, runAttemptCount)
}

/** Local security checks; need no network and run on their own schedule. */
class SecurityCheckWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result = BackgroundServices.runSecurityCheck(applicationContext)
}

internal object BackgroundServices {
    private const val PERIODIC_SYNC = "niknolig-defense-periodic-sync"
    private const val SYNC_NOW = "niknolig-defense-sync-now"
    private const val PERIODIC_SECURITY = "niknolig-defense-security-check"
    private const val SYNC_INTERVAL_MINUTES = 60L
    private const val SECURITY_INTERVAL_MINUTES = 30L
    private const val RETRY_BACKOFF_SECONDS = 30L
    private const val MAX_ATTEMPTS = 6
    private val syncLock = Any()

    private val connected = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    /** Idempotent: aligns the scheduled work with the signed-in state and the user's switches. */
    fun schedule(context: Context) {
        val app = context.applicationContext
        val prefs = BackgroundPrefs(app)
        val work = WorkManager.getInstance(app)
        if (!AccountSession.hasStoredSession(app)) {
            cancelScheduled(app)
            return
        }
        BackgroundNotifier.ensureChannels(app)
        // Events that happened before the services were first scheduled are not announced retroactively.
        if (prefs.notifiedUpToMillis < 0) prefs.notifiedUpToMillis = System.currentTimeMillis()
        if (prefs.syncEnabled) {
            work.enqueueUniquePeriodicWork(
                PERIODIC_SYNC,
                ExistingPeriodicWorkPolicy.UPDATE,
                PeriodicWorkRequest.Builder(SyncWorker::class.java, SYNC_INTERVAL_MINUTES, TimeUnit.MINUTES)
                    .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).setRequiresBatteryNotLow(true).build())
                    .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, RETRY_BACKOFF_SECONDS, TimeUnit.SECONDS)
                    .build(),
            )
        } else {
            work.cancelUniqueWork(PERIODIC_SYNC)
        }
        if (prefs.securityChecksEnabled) {
            work.enqueueUniquePeriodicWork(
                PERIODIC_SECURITY,
                ExistingPeriodicWorkPolicy.UPDATE,
                PeriodicWorkRequest.Builder(SecurityCheckWorker::class.java, SECURITY_INTERVAL_MINUTES, TimeUnit.MINUTES)
                    .setConstraints(Constraints.Builder().setRequiresBatteryNotLow(true).build())
                    .build(),
            )
        } else {
            work.cancelUniqueWork(PERIODIC_SECURITY)
        }
    }

    /**
     * Runs one synchronisation as soon as a network is available; failures retry with exponential backoff, which is
     * the automatic reconnect. Safe to call repeatedly: a run that is already queued or running is followed by one more.
     */
    fun syncNow(context: Context) {
        val app = context.applicationContext
        WorkManager.getInstance(app).enqueueUniqueWork(
            SYNC_NOW,
            ExistingWorkPolicy.APPEND_OR_REPLACE,
            OneTimeWorkRequest.Builder(SyncWorker::class.java)
                .setConstraints(connected)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, RETRY_BACKOFF_SECONDS, TimeUnit.SECONDS)
                .setInputData(Data.Builder().build())
                .build(),
        )
    }

    private fun cancelScheduled(app: Context) {
        val work = WorkManager.getInstance(app)
        work.cancelUniqueWork(PERIODIC_SYNC)
        work.cancelUniqueWork(SYNC_NOW)
        work.cancelUniqueWork(PERIODIC_SECURITY)
    }

    /** Blocking; call off the main thread. Stops all background work and forgets account-bound state. */
    fun onSignedOut(context: Context) {
        val app = context.applicationContext
        cancelScheduled(app)
        runCatching { PushRegistration.release(app) }
        BackgroundNotifier.cancelAll(app)
        BackgroundPrefs(app).clearRuntimeState()
    }

    fun runSync(app: Context, attempt: Int): ListenableWorker.Result = synchronized(syncLock) {
        val prefs = BackgroundPrefs(app)
        if (!AccountSession.hasStoredSession(app)) {
            prefs.syncStatus = SyncStatus.SIGNED_OUT
            return ListenableWorker.Result.success()
        }
        val now = System.currentTimeMillis()
        val health = runCatching { BackendHealthClient(BuildConfig.BACKEND_BASE_URL).check() }
            .getOrDefault(BackendHealthResult.NetworkError)
        runCatching { app.connectionLog().record(health.toConnectionCode(), now) }
        var retry = false
        if (health.isTransientFailure()) {
            prefs.syncStatus = SyncStatus.OFFLINE
            retry = true
        } else {
            if (PushRegistration.ensure(app) == PushStatus.OFFLINE) retry = true
            val status = synchronise(app)
            prefs.syncStatus = status
            if (status == SyncStatus.OFFLINE) retry = true
            if (status == SyncStatus.OK) {
                prefs.lastSyncMillis = now
                announceNew(app, prefs)
            }
        }
        if (retry && attempt < MAX_ATTEMPTS) ListenableWorker.Result.retry() else ListenableWorker.Result.success()
    }

    private fun synchronise(app: Context): SyncStatus = when (openLinkAccess(app)) {
        LinkAccess.GateClosed, LinkAccess.BackendMissing -> SyncStatus.GATE_CLOSED
        LinkAccess.Unsupported -> SyncStatus.UNSUPPORTED_ANDROID
        // Registering a device needs the account password, so it only ever happens while the user is in the app.
        LinkAccess.NotRegistered -> SyncStatus.NOT_REGISTERED
        LinkAccess.KeyUnavailable -> SyncStatus.FAILED
        is LinkAccess.Ready -> {
            val error = LocalMessaging.sync(app).error
            when {
                error == null -> SyncStatus.OK
                error.isReconnectable() -> SyncStatus.OFFLINE
                else -> SyncStatus.FAILED
            }
        }
    }

    private fun announceNew(app: Context, prefs: BackgroundPrefs) {
        val snapshot = LocalMessaging.ledger(app).snapshot()
        val mark = prefs.notifiedUpToMillis.takeIf { it >= 0 } ?: System.currentTimeMillis()
        val plan = NotificationPlanner.plan(snapshot.activity, snapshot.messages, mark, snapshot.readUpToMillis)
        if (!BackgroundNotifier.isAppInForeground()) BackgroundNotifier.announce(app, plan)
        prefs.notifiedUpToMillis = plan.newestMillis
    }

    fun runSecurityCheck(app: Context): ListenableWorker.Result {
        val prefs = BackgroundPrefs(app)
        if (!prefs.securityChecksEnabled || !AccountSession.hasStoredSession(app)) {
            return ListenableWorker.Result.success()
        }
        val queued = runCatching {
            DefenseSecurityMonitor.run(app, announce = !BackgroundNotifier.isAppInForeground())
        }.getOrDefault(0)
        if (queued > 0 && prefs.syncEnabled) syncNow(app)
        return ListenableWorker.Result.success()
    }
}

internal fun BackendHealthResult.isTransientFailure(): Boolean = when (this) {
    BackendHealthResult.TimedOut, BackendHealthResult.NetworkError -> true
    is BackendHealthResult.HttpError -> statusCode in 500..599
    else -> false
}
