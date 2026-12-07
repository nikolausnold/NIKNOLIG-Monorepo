package com.niknolig.defense

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView

/** Launcher screen: restores the stored session or signs in against this app's own Supabase project. */
class LoginActivity : Activity() {
    private lateinit var email: EditText
    private lateinit var password: PasswordField
    private lateinit var submit: Button
    private lateinit var status: TextView
    private lateinit var progress: ProgressBar
    private var busy = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        buildContent()
        when {
            AccountSession.token() != null -> openMain()
            AccountSession.hasStoredSession(this) -> restoreSession()
            else -> setBusy(false)
        }
    }

    private fun buildContent() {
        val pad = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val primary = getColor(R.color.text_primary)
        val title = TextView(this).apply {
            setText(R.string.app_name)
            setTextColor(getColor(R.color.gold))
            textSize = 24f
        }
        email = EditText(this).apply {
            id = R.id.login_email
            setHint(R.string.assistant_signin_email)
            setSingleLine()
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
            setImeOptions(EditorInfo.IME_ACTION_NEXT)
            setAutofillHints(View.AUTOFILL_HINT_EMAIL_ADDRESS)
            setTextColor(primary)
            setHintTextColor(getColor(R.color.text_secondary))
        }
        password = PasswordField(this, R.string.assistant_signin_password) {
            it.id = R.id.login_password
            it.setTextColor(primary)
            it.setHintTextColor(getColor(R.color.text_secondary))
            it.imeOptions = EditorInfo.IME_ACTION_DONE
            it.setOnEditorActionListener { _, action, _ ->
                (action == EditorInfo.IME_ACTION_DONE).also { done -> if (done) submit() }
            }
        }
        submit = Button(this).apply {
            id = R.id.login_submit
            setText(R.string.assistant_signin_confirm)
            setOnClickListener { submit() }
        }
        val offlineTasks = Button(this).apply {
            setText(R.string.login_offline_tasks)
            setOnClickListener { startActivity(Intent(this@LoginActivity, TasksActivity::class.java)) }
        }
        progress = ProgressBar(this).apply { isIndeterminate = true }
        status = TextView(this).apply {
            id = R.id.login_status
            setTextColor(getColor(R.color.text_secondary))
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad * 2, pad, pad)
            addView(title)
            addView(email, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(password)
            addView(submit, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(offlineTasks, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(progress)
            addView(status, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
        }
        setContentView(ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(form)
        })
    }

    private fun setBusy(value: Boolean) {
        busy = value
        progress.visibility = if (value) View.VISIBLE else View.GONE
        submit.isEnabled = !value
        email.isEnabled = !value
        password.input.isEnabled = !value
    }

    private fun restoreSession() {
        setBusy(true)
        status.setText(R.string.login_restoring)
        val attemptId = AccountSession.beginRestore()
        Thread({
            val result = AccountSession.restore(applicationContext, attemptId)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (result is AccountSignInResult.Success) {
                    openMain()
                } else {
                    setBusy(false)
                    status.setText(
                        if (result == AccountSignInResult.InvalidCredentials) R.string.login_session_expired
                        else result.messageResource(),
                    )
                }
            }
        }, "account-restore").start()
    }

    private fun submit() {
        if (busy) return
        val address = email.text.toString().trim()
        val secret = password.input.text.toString()
        if (address.isEmpty() || secret.isEmpty()) {
            status.setText(R.string.device_link_error_credentials_missing)
            return
        }
        val attemptId = AccountSession.beginAuthentication()
        setBusy(true)
        status.setText(R.string.assistant_signin_running)
        Thread({
            val attempt = AccountSession.signIn().signIn(address, secret)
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
                    password.input.setText("")
                    openMain()
                } else {
                    setBusy(false)
                    status.setText(result.messageResource())
                }
            }
        }, "account-sign-in").start()
    }

    private fun openMain() {
        if (isFinishing || isDestroyed) return
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
