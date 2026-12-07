package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.Spinner
import android.widget.TextView
import org.elektroengel.core.AnalysisFailure
import org.elektroengel.core.AnalysisMode
import org.elektroengel.core.AnalysisOutcome
import org.elektroengel.core.AnalysisRequest
import org.elektroengel.core.AssistantTask
import org.elektroengel.core.BackendAnalysisAdapter
import org.elektroengel.core.TaskChange
import org.elektroengel.core.TaskList
import org.niknolig.devicelink.HttpsTransport

class AssistantActivity : Activity() {
    private var pendingAnalysis: AnalysisRequest? = null
    private var tasks: List<AssistantTask> = emptyList()
    private lateinit var taskStore: AssistantTaskStore
    private lateinit var requestStatus: TextView
    private lateinit var analyzeButton: Button
    private lateinit var refineButton: Button
    private lateinit var progress: ProgressBar

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(R.layout.activity_assistant)

        findViewById<Button>(R.id.assistant_close_button).setOnClickListener { finish() }
        findViewById<Button>(R.id.assistant_learning_profile_button).setOnClickListener {
            startActivity(Intent(this, LearningProfileActivity::class.java))
        }
        findViewById<Button>(R.id.assistant_support_button).setOnClickListener {
            startActivity(Intent(this, SupportActivity::class.java))
        }

        mapOf(
            R.id.assistant_open_tasks_button to TasksActivity::class.java,
            R.id.assistant_open_device_button to DeviceStatusActivity::class.java,
            R.id.assistant_open_security_button to SecurityActivity::class.java,
        ).forEach { (id, screen) ->
            findViewById<Button>(id).setOnClickListener { startActivity(Intent(this, screen)) }
        }

        val requestInput = findViewById<EditText>(R.id.assistant_request_input)
        val refinementInput = findViewById<EditText>(R.id.assistant_refinement_input)
        if (savedInstanceState == null) {
            intent.getStringExtra(EXTRA_PREFILL)?.take(MAX_PREFILL)?.let { requestInput.setText(it) }
        }
        val modeInput = findViewById<Spinner>(R.id.assistant_analysis_mode)
        requestStatus = findViewById(R.id.assistant_request_status)
        analyzeButton = findViewById(R.id.assistant_request_button)
        refineButton = findViewById(R.id.assistant_refine_button)
        progress = findViewById(R.id.assistant_analysis_progress)

        fun analyze() {
            val text = requestInput.text.toString()
            if (text.isBlank()) {
                requestStatus.text = getString(R.string.assistant_analysis_empty)
                return
            }
            val mode = AnalysisMode.values().getOrNull(modeInput.selectedItemPosition)
            if (mode == null) {
                requestStatus.text = getString(R.string.assistant_analysis_failed)
                return
            }
            startAnalysis(AnalysisRequest(mode, text, refinementInput.text.toString()))
        }
        analyzeButton.setOnClickListener { analyze() }
        refineButton.setOnClickListener { analyze() }

        taskStore = AssistantTaskStore(this)
        tasks = taskStore.load()
        val taskInput = findViewById<EditText>(R.id.assistant_task_input)
        findViewById<Button>(R.id.assistant_task_add_button).setOnClickListener {
            val taskStatus = findViewById<TextView>(R.id.assistant_task_status)
            when (val change = TaskList.add(tasks, taskInput.text.toString())) {
                is TaskChange.Updated -> {
                    if (updateTasks(change.tasks)) taskInput.text.clear()
                }
                TaskChange.Invalid -> taskStatus.text = getString(R.string.assistant_task_invalid)
                TaskChange.LimitReached -> taskStatus.text = getString(R.string.assistant_task_limit)
            }
        }
        renderTasks()

        savedInstanceState?.let { state ->
            val mode = AnalysisMode.values().getOrNull(state.getInt(STATE_ANALYSIS_MODE, -1))
            val text = state.getString(STATE_ANALYSIS_TEXT)
            if (mode != null && text != null) {
                startAnalysis(
                    AnalysisRequest(mode, text, state.getString(STATE_ANALYSIS_REFINEMENT).orEmpty()),
                )
            }
        }
    }

    override fun onResume() {
        super.onResume()
        if (!requireAccountSession()) return
        if (::taskStore.isInitialized) {
            tasks = taskStore.load()
            renderTasks()
        }
        Thread({
            val state = SystemState.probe(applicationContext)
            runOnUiThread {
                if (isFinishing) return@runOnUiThread
                findViewById<TextView>(R.id.assistant_device_status).text = state.statusText(this)
                findViewById<TextView>(R.id.assistant_warning_status).text = state.warningText(this)
            }
        }, "assistant-status").start()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        pendingAnalysis?.let { request ->
            outState.putInt(STATE_ANALYSIS_MODE, request.mode.ordinal)
            outState.putString(STATE_ANALYSIS_TEXT, request.text)
            outState.putString(STATE_ANALYSIS_REFINEMENT, request.refinement)
        }
        super.onSaveInstanceState(outState)
    }

    private fun startAnalysis(request: AnalysisRequest) {
        if (AccountSession.token() == null) {
            if (BuildConfig.ACCOUNT_AUTH_URL.isBlank() || BuildConfig.ACCOUNT_AUTH_KEY.isBlank()) {
                requestStatus.text = getString(R.string.assistant_signin_not_configured)
            } else {
                requestStatus.text = getString(R.string.assistant_signin_required)
                showSignIn { startAnalysis(request) }
            }
            return
        }
        pendingAnalysis = request
        analyzeButton.isEnabled = false
        refineButton.isEnabled = false
        progress.visibility = View.VISIBLE
        requestStatus.text = getString(R.string.assistant_analysis_loading)

        Thread({
            val outcome = runCatching {
                BackendAnalysisAdapter(
                    HttpsTransport(BuildConfig.BACKEND_BASE_URL),
                    DeviceLinkProfile.APP_AREA,
                ) { AccountSession.token() }.analyze(request)
            }.getOrElse { AnalysisOutcome.Failure(AnalysisFailure.PROVIDER_UNAVAILABLE) }
            runOnUiThread {
                pendingAnalysis = null
                if (isFinishing) return@runOnUiThread
                progress.visibility = View.GONE
                analyzeButton.isEnabled = true
                refineButton.isEnabled = true
                if (outcome is AnalysisOutcome.Failure && outcome.reason == AnalysisFailure.AUTH_REQUIRED) {
                    AccountSession.expire()
                }
                requestStatus.text = when (outcome) {
                    is AnalysisOutcome.Success -> buildString {
                        outcome.result.sections.forEach { section ->
                            append(section.heading).append("\n").append(section.content).append("\n\n")
                        }
                        append("Unsicherheit\n").append(outcome.result.uncertainty).append("\n\n")
                        append(getString(R.string.assistant_analysis_sources_unchecked))
                    }
                    is AnalysisOutcome.Failure -> failureMessage(outcome.reason)
                }
            }
        }, "electro-engel-backend-analysis").start()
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
                requestStatus.text = getString(R.string.assistant_signin_running)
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
                        if (isFinishing) return@runOnUiThread
                        if (result is AccountSignInResult.Success) {
                            onSignedIn()
                        } else {
                            requestStatus.text = getString(result.messageResource())
                        }
                    }
                }, "assistant-sign-in").start()
            }
            .showSecure()
    }

    private fun updateTasks(updated: List<AssistantTask>): Boolean {
        if (!taskStore.save(updated)) {
            tasks = taskStore.load()
            renderTasks()
            findViewById<TextView>(R.id.assistant_task_status).setText(R.string.task_storage_failed)
            return false
        }
        tasks = updated
        renderTasks()
        return true
    }

    private fun renderTasks() {
        val list = findViewById<LinearLayout>(R.id.assistant_task_list)
        list.removeAllViews()
        tasks.forEachIndexed { index, task ->
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            row.addView(
                CheckBox(this).apply {
                    text = task.text
                    isChecked = task.done
                    setTextColor(getColor(R.color.text_primary))
                    setOnClickListener { updateTasks(TaskList.toggle(tasks, index)) }
                },
                LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f),
            )
            row.addView(
                Button(this).apply {
                    setText(R.string.assistant_task_remove_button)
                    setOnClickListener { updateTasks(TaskList.remove(tasks, index)) }
                },
            )
            list.addView(row)
        }
        findViewById<TextView>(R.id.assistant_task_status).text =
            if (tasks.isEmpty()) getString(R.string.assistant_task_empty)
            else getString(R.string.assistant_task_count, tasks.size)
    }

    private fun failureMessage(failure: AnalysisFailure): String = getString(
        when (failure) {
            AnalysisFailure.EMPTY_INPUT -> R.string.assistant_analysis_empty
            AnalysisFailure.INVALID_INPUT -> R.string.assistant_analysis_error_invalid
            AnalysisFailure.AI_DISABLED -> R.string.assistant_analysis_error_ai_disabled
            AnalysisFailure.AUTH_REQUIRED -> R.string.assistant_analysis_error_auth
            AnalysisFailure.FORBIDDEN -> R.string.assistant_analysis_error_forbidden
            AnalysisFailure.RATE_LIMITED -> R.string.assistant_analysis_error_rate_limited
            AnalysisFailure.TIMEOUT -> R.string.assistant_analysis_error_timeout
            AnalysisFailure.PROVIDER_UNAVAILABLE -> R.string.assistant_analysis_error_unavailable
        },
    )

    companion object {
        const val EXTRA_PREFILL = "assistant_prefill"
        private const val MAX_PREFILL = 500
        private const val STATE_ANALYSIS_MODE = "assistant_analysis_mode"
        private const val STATE_ANALYSIS_TEXT = "assistant_analysis_text"
        private const val STATE_ANALYSIS_REFINEMENT = "assistant_analysis_refinement"
    }
}
