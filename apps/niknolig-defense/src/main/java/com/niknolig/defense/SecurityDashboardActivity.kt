package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Future
import org.elektroengel.core.AnalysisFailure
import org.niknolig.devicelink.HttpsTransport

class SecurityDashboardActivity : Activity() {
    private lateinit var factsView: TextView
    private lateinit var findingsView: TextView
    private lateinit var eventsView: TextView
    private lateinit var scanButton: Button
    private lateinit var progress: ProgressBar
    private lateinit var aiButton: Button
    private lateinit var aiProgress: ProgressBar
    private lateinit var aiAdviceView: TextView
    private var lastResult: Pair<SecurityFacts, List<SecurityFinding>>? = null
    private var aiGeneration = 0
    private lateinit var eventStore: SecurityEventStore
    private var scanTask: Future<*>? = null
    private var scanGeneration = 0
    private var isStarted = false
    private var isClearingEvents = false
    private var previousFindingsText: CharSequence? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(R.layout.activity_security_dashboard)
        factsView = findViewById(R.id.security_facts)
        findingsView = findViewById(R.id.security_findings)
        eventsView = findViewById(R.id.security_events)
        scanButton = findViewById(R.id.security_scan_button)
        progress = findViewById(R.id.security_scan_progress)
        eventStore = SecurityEventStore(this)
        aiButton = findViewById(R.id.security_ai_button)
        aiProgress = findViewById(R.id.security_ai_progress)
        aiAdviceView = findViewById(R.id.security_ai_advice)
        aiButton.setOnClickListener { requestAiAdvice() }

        findViewById<Button>(R.id.security_clear_events_button).setOnClickListener {
            AlertDialog.Builder(this)
                .setTitle(R.string.security_clear_events_title)
                .setMessage(R.string.security_clear_events_confirmation)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(R.string.security_clear_events_action) { _, _ ->
                    scanGeneration++
                    scanTask?.cancel(true)
                    scanTask = null
                    scanButton.isEnabled = true
                    progress.visibility = View.GONE
                    previousFindingsText?.let { findingsView.text = it }
                    previousFindingsText = null
                    isClearingEvents = true
                    showEvents(emptyList())
                    scanExecutor.submit {
                        eventStore.clear()
                        val events = eventStore.events()
                        runOnUiThread {
                            isClearingEvents = false
                            if (!isFinishing && !isDestroyed && isStarted) {
                                showEvents(events)
                            }
                        }
                    }
                }
                .show()
        }
        findViewById<Button>(R.id.security_activity_button).setOnClickListener {
            startActivity(android.content.Intent(this, NotificationsActivity::class.java))
        }
        findViewById<Button>(R.id.security_dashboard_close_button).setOnClickListener { finish() }
        scanButton.setOnClickListener { runScan() }
        showEvents(eventStore.events())
    }

    override fun onStart() {
        super.onStart()
        if (!requireAccountSession()) return
        isStarted = true
        if (!isClearingEvents) {
            showEvents(eventStore.events())
        }
    }

    override fun onStop() {
        isStarted = false
        scanGeneration++
        val hadPendingScan = scanTask != null
        scanTask?.cancel(true)
        scanTask = null
        if (hadPendingScan) {
            scanButton.isEnabled = true
            progress.visibility = View.GONE
            previousFindingsText?.let { findingsView.text = it }
            previousFindingsText = null
        }
        super.onStop()
    }

    override fun onDestroy() {
        aiGeneration++
        scanTask?.cancel(true)
        super.onDestroy()
    }

    private fun runScan() {
        val generation = ++scanGeneration
        previousFindingsText = findingsView.text
        scanButton.isEnabled = false
        progress.visibility = View.VISIBLE
        findingsView.setText(R.string.security_scan_loading)
        scanTask = scanExecutor.submit {
            val result = runCatching {
                val facts = AndroidSecurityDiagnostics.capture(this)
                if (Thread.currentThread().isInterrupted) return@submit
                val findings = SecurityAssessment.findings(facts)
                if (Thread.currentThread().isInterrupted) return@submit
                val events = eventStore.recordScan(findings)
                publishFindings(findings)
                Triple(facts, findings, events)
            }
            runOnUiThread {
                if (isFinishing || isDestroyed) {
                    return@runOnUiThread
                }
                if (!isStarted || generation != scanGeneration) {
                    if (isStarted && !isClearingEvents) {
                        showEvents(eventStore.events())
                    }
                    return@runOnUiThread
                }
                scanTask = null
                previousFindingsText = null
                scanButton.isEnabled = true
                progress.visibility = View.GONE
                result.onSuccess { (facts, findings, events) ->
                    factsView.text = getString(
                        R.string.security_facts_format,
                        facts.androidRelease ?: getString(R.string.security_unknown),
                        facts.sdkLevel?.toString() ?: getString(R.string.security_unknown),
                        facts.securityPatch ?: getString(R.string.security_unknown),
                        getString(if (facts.secureScreenLock == true) {
                            R.string.security_enabled
                        } else if (facts.secureScreenLock == false) {
                            R.string.security_disabled
                        } else {
                            R.string.security_unknown
                        }),
                        getString(if (facts.debuggableBuild == true) {
                            R.string.security_yes
                        } else if (facts.debuggableBuild == false) {
                            R.string.security_no
                        } else {
                            R.string.security_unknown
                        }),
                    )
                    lastResult = facts to findings
                    aiButton.isEnabled = true
                    findingsView.text = if (findings.isEmpty()) {
                        getString(R.string.security_no_findings)
                    } else {
                        findings.joinToString("\n") { getString(it.messageResource()) }
                    }
                    showEvents(events)
                }
                result.onFailure {
                    findingsView.setText(R.string.security_scan_failed)
                }
            }
        }
    }

    /** Queues concrete findings for this device's backend event log; delivery retries automatically when offline. */
    private fun publishFindings(findings: List<SecurityFinding>) {
        val app = applicationContext
        val ledger = LocalMessaging.ledger(app)
        val queued = findings.filterNot { it in UNCERTAIN_FINDINGS }
            .count { ledger.queueEvent("security_warning", app.getString(it.messageResource())) }
        if (queued > 0) Thread({ LocalMessaging.sync(app) }, "security-event-sync").start()
    }

    private fun requestAiAdvice() {
        val (facts, findings) = lastResult ?: return
        if (AccountSession.token() == null) {
            if (BuildConfig.ACCOUNT_AUTH_URL.isBlank() || BuildConfig.ACCOUNT_AUTH_KEY.isBlank()) {
                aiAdviceView.setText(R.string.assistant_signin_not_configured)
            } else {
                aiAdviceView.setText(R.string.assistant_signin_required)
                showSignIn { requestAiAdvice() }
            }
            return
        }
        val generation = ++aiGeneration
        aiButton.isEnabled = false
        aiProgress.visibility = View.VISIBLE
        aiAdviceView.setText(R.string.security_ai_loading)
        Thread({
            val outcome = runCatching {
                SecurityAiAnalysis(
                    HttpsTransport(BuildConfig.BACKEND_BASE_URL),
                    DeviceLinkProfile.APP_AREA,
                ) { AccountSession.token() }.analyze(facts, findings)
            }.getOrElse { SecurityAiOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE) }
            runOnUiThread {
                if (isFinishing || isDestroyed || generation != aiGeneration) return@runOnUiThread
                aiProgress.visibility = View.GONE
                aiButton.isEnabled = true
                if (outcome is SecurityAiOutcome.Failure && outcome.reason == AnalysisFailure.AUTH_REQUIRED) {
                    AccountSession.expire()
                }
                aiAdviceView.text = when (outcome) {
                    is SecurityAiOutcome.Success ->
                        outcome.advice + "\n\n" + getString(R.string.security_ai_disclaimer)
                    is SecurityAiOutcome.Failure -> getString(failureMessage(outcome.reason))
                }
            }
        }, "security-ai-analysis").start()
    }

    private fun failureMessage(failure: AnalysisFailure): Int = when (failure) {
        AnalysisFailure.EMPTY_INPUT, AnalysisFailure.INVALID_INPUT -> R.string.assistant_analysis_error_invalid
        AnalysisFailure.AI_DISABLED -> R.string.assistant_analysis_error_ai_disabled
        AnalysisFailure.AUTH_REQUIRED -> R.string.assistant_analysis_error_auth
        AnalysisFailure.FORBIDDEN -> R.string.assistant_analysis_error_forbidden
        AnalysisFailure.RATE_LIMITED -> R.string.assistant_analysis_error_rate_limited
        AnalysisFailure.TIMEOUT -> R.string.assistant_analysis_error_timeout
        AnalysisFailure.PROVIDER_UNAVAILABLE -> R.string.assistant_analysis_error_unavailable
    }

    private fun showSignIn(onSignedIn: () -> Unit) {
        val email = EditText(this).apply {
            hint = getString(R.string.assistant_signin_email)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
        }
        val passwordField = PasswordField(this, R.string.assistant_signin_password)
        val password = passwordField.input
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 16, 48, 0)
            addView(email)
            addView(passwordField)
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.assistant_signin_title)
            .setView(form)
            .setNegativeButton(R.string.assistant_signin_cancel, null)
            .setPositiveButton(R.string.assistant_signin_confirm) { _, _ ->
                val address = email.text.toString().trim()
                val secret = password.text.toString()
                aiAdviceView.setText(R.string.assistant_signin_running)
                val attemptId = AccountSession.beginAuthentication()
                Thread({
                    val attempt = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY)
                        .signIn(address, secret)
                    val result = if (attempt is AccountSignInResult.Success &&
                        !AccountSession.establish(applicationContext, attempt, attemptId)
                    ) {
                        AccountSignInResult.Failed
                    } else {
                        attempt
                    }
                    if (result is AccountSignInResult.Success) {
                        // Best effort: a failed registration stays visible as "device not registered" in the status.
                        runCatching { DeviceRegistration.ensureRegistered(applicationContext, result.accessToken) }
                    }
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        if (result is AccountSignInResult.Success) {
                            onSignedIn()
                        } else {
                            aiAdviceView.setText(result.messageResource())
                        }
                    }
                }, "security-sign-in").start()
            }
            .showSecure()
    }

    private companion object {
        val scanExecutor: ExecutorService = Executors.newSingleThreadExecutor()
        val UNCERTAIN_FINDINGS = setOf(
            SecurityFinding.SCREEN_LOCK_STATE_UNKNOWN,
            SecurityFinding.BUILD_STATE_UNKNOWN,
            SecurityFinding.SECURITY_PATCH_UNKNOWN,
        )
    }

    private fun showEvents(events: List<SecurityEvent>) {
        eventsView.text = if (events.isEmpty()) {
            getString(R.string.security_events_empty)
        } else {
            val dateFormatter = DateFormat.getDateTimeInstance()
            events.asReversed().joinToString("\n\n") { event ->
                val label = event.finding?.let { getString(it.messageResource()) }
                    ?: getString(R.string.security_scan_completed)
                getString(
                    R.string.security_event_row_format,
                    dateFormatter.format(Date(event.timestamp)),
                    label,
                )
            }
        }
    }

    private fun SecurityFinding.messageResource(): Int = when (this) {
        SecurityFinding.NO_SECURE_SCREEN_LOCK -> R.string.security_finding_no_lock
        SecurityFinding.SCREEN_LOCK_STATE_UNKNOWN -> R.string.security_finding_lock_unknown
        SecurityFinding.DEBUGGABLE_BUILD -> R.string.security_finding_debug_build
        SecurityFinding.BUILD_STATE_UNKNOWN -> R.string.security_finding_build_unknown
        SecurityFinding.SECURITY_PATCH_UNKNOWN -> R.string.security_finding_patch_unknown
        SecurityFinding.SECURITY_PATCH_OUTDATED -> R.string.security_finding_patch_outdated
        SecurityFinding.USB_DEBUGGING_ENABLED -> R.string.security_finding_usb_debugging
        SecurityFinding.TEST_KEYS_BUILD -> R.string.security_finding_test_keys
        SecurityFinding.SU_BINARY_PRESENT -> R.string.security_finding_su_binary
    }
}
