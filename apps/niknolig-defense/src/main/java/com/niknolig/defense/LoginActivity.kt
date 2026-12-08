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

/**
 * Launcher screen: shows the server status, restores the stored session, signs in, registers a new account or
 * requests a password reset against this app's own Supabase project. The screen never blocks on the network.
 */
class LoginActivity : Activity() {
    private lateinit var email: EditText
    private lateinit var password: PasswordField
    private lateinit var submit: Button
    private lateinit var status: TextView
    private lateinit var progress: ProgressBar
    private lateinit var passwordConfirm: PasswordField
    private lateinit var createAccount: Button
    private lateinit var forgotPassword: Button
    private lateinit var resendConfirmation: Button
    private lateinit var serverStatus: TextView
    private lateinit var reconnect: Button
    private var busy = false
    private var registering = false
    private var serverProbeId = 0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        buildContent()
        checkServer()
        when {
            AccountSession.token() != null -> openMain()
            AccountSession.hasStoredSession(this) -> restoreSession()
            else -> setBusy(false)
        }
        showNotice(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        showNotice(intent)
    }

    /** Shows the result of a deep link (confirmed e-mail) or of a finished password reset. */
    private fun showNotice(source: Intent) {
        val data = source.data
        val notice = source.getStringExtra(EXTRA_NOTICE)
        when {
            notice != null -> status.text = notice
            data != null && data.path == "/confirmed" -> {
                status.setText(
                    when {
                        RecoveryLink.parse(data.encodedQuery, data.encodedFragment) == RecoveryLink.Expired ->
                            R.string.login_confirm_expired
                        RecoveryLink.hasError(data.encodedQuery, data.encodedFragment) -> R.string.login_confirm_failed
                        else -> R.string.login_email_confirmed
                    },
                )
            }
        }
        source.removeExtra(EXTRA_NOTICE)
        source.data = null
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
        passwordConfirm = PasswordField(this, R.string.login_password_confirm) {
            it.id = R.id.login_password_confirm
            it.setTextColor(primary)
            it.setHintTextColor(getColor(R.color.text_secondary))
            it.imeOptions = EditorInfo.IME_ACTION_DONE
            it.setOnEditorActionListener { _, action, _ ->
                (action == EditorInfo.IME_ACTION_DONE).also { done -> if (done) submit() }
            }
        }.apply { visibility = View.GONE }
        submit = Button(this).apply {
            id = R.id.login_submit
            setText(R.string.assistant_signin_confirm)
            setOnClickListener { submit() }
        }
        createAccount = Button(this).apply {
            id = R.id.login_create_account
            setText(R.string.login_create_account)
            setOnClickListener { setRegistering(!registering) }
        }
        forgotPassword = Button(this).apply {
            id = R.id.login_forgot_password
            setText(R.string.login_forgot_password)
            setOnClickListener { recover() }
        }
        resendConfirmation = Button(this).apply {
            id = R.id.login_resend_confirmation
            setText(R.string.login_resend_confirmation)
            visibility = View.GONE
            setOnClickListener { resend() }
        }
        serverStatus = TextView(this).apply {
            id = R.id.login_server_status
            setTextColor(getColor(R.color.text_secondary))
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setText(R.string.login_server_checking)
        }
        reconnect = Button(this).apply {
            id = R.id.login_reconnect
            setText(R.string.login_reconnect)
            setOnClickListener { checkServer() }
        }
        val offlineTasks = Button(this).apply {
            setText(R.string.login_offline_tasks)
            setOnClickListener { openMain() }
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
            addView(passwordConfirm)
            addView(submit, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(createAccount, LinearLayout.LayoutParams(-1, -2))
            addView(forgotPassword, LinearLayout.LayoutParams(-1, -2))
            addView(resendConfirmation, LinearLayout.LayoutParams(-1, -2))
            addView(offlineTasks, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(progress)
            addView(serverStatus, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(reconnect, LinearLayout.LayoutParams(-1, -2))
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
        createAccount.isEnabled = !value
        forgotPassword.isEnabled = !value
        resendConfirmation.isEnabled = !value
        email.isEnabled = !value
        password.input.isEnabled = !value
        passwordConfirm.input.isEnabled = !value
    }

    private fun setRegistering(value: Boolean) {
        registering = value
        passwordConfirm.visibility = if (value) View.VISIBLE else View.GONE
        passwordConfirm.input.setText("")
        password.input.imeOptions = if (value) EditorInfo.IME_ACTION_NEXT else EditorInfo.IME_ACTION_DONE
        submit.setText(if (value) R.string.login_register_submit else R.string.assistant_signin_confirm)
        createAccount.setText(if (value) R.string.login_back_to_signin else R.string.login_create_account)
        forgotPassword.visibility = if (value) View.GONE else View.VISIBLE
        resendConfirmation.visibility = View.GONE
        status.text = ""
    }

    /** Measures the real backend state off the main thread; a failure leaves the screen fully usable. */
    private fun checkServer() {
        val probe = ++serverProbeId
        serverStatus.setText(R.string.login_server_checking)
        reconnect.isEnabled = false
        Thread({
            val health = runCatching { BackendHealthClient(BuildConfig.BACKEND_BASE_URL).check() }
                .getOrDefault(BackendHealthResult.NetworkError)
            val authConfigured = BuildConfig.ACCOUNT_AUTH_URL.startsWith("https://", ignoreCase = true) &&
                BuildConfig.ACCOUNT_AUTH_KEY.isNotBlank()
            val headline = listOfNotNull(
                health.statusLine(this),
                getString(R.string.status_account_not_configured).takeIf { !authConfigured },
            ).joinToString("\n")
            runOnUiThread {
                if (isFinishing || isDestroyed || probe != serverProbeId) return@runOnUiThread
                serverStatus.text = headline
                reconnect.isEnabled = true
            }
        }, "login-server-status").start()
    }

    private fun recover() {
        if (busy) return
        val address = email.text.toString().trim()
        if (address.isEmpty()) {
            status.setText(R.string.login_recover_email_missing)
            return
        }
        setBusy(true)
        status.setText(R.string.login_recover_running)
        Thread({
            val result = requestPasswordReset(applicationContext, address)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                setBusy(false)
                status.setText(result.messageResource())
            }
        }, "account-recover").start()
    }

    private fun resend() {
        if (busy) return
        val address = email.text.toString().trim()
        registrationInputError(address, "x".repeat(MIN_PASSWORD_LENGTH), "x".repeat(MIN_PASSWORD_LENGTH))?.let {
            status.setText(it)
            return
        }
        setBusy(true)
        status.setText(R.string.login_resend_running)
        Thread({
            val result = AccountSession.signIn().resendConfirmation(address, AccountRedirects.confirmed)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                setBusy(false)
                status.setText(result.messageResource())
            }
        }, "account-resend").start()
    }

    private fun register() {
        val address = email.text.toString().trim()
        val secret = password.input.text.toString()
        registrationInputError(address, secret, passwordConfirm.input.text.toString())?.let {
            status.setText(it)
            return
        }
        setBusy(true)
        status.setText(R.string.login_register_running)
        Thread({
            val result = AccountSession.signIn().signUp(address, secret, AccountRedirects.confirmed)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                setBusy(false)
                if (result is AccountSignInResult.SignedUp) {
                    password.input.setText("")
                    setRegistering(false)
                    resendConfirmation.visibility = View.VISIBLE
                }
                status.setText(result.messageResource())
            }
        }, "account-sign-up").start()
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
        if (registering) return register()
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
            val tokenError = (attempt as? AccountSignInResult.Success)?.let { accountTokenRejection(it.accessToken) }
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
                    if (result == AccountSignInResult.EmailNotConfirmed) resendConfirmation.visibility = View.VISIBLE
                    status.setText(if (result == AccountSignInResult.Failed && tokenError != null) tokenError else result.messageResource())
                }
            }
        }, "account-sign-in").start()
    }

    private fun openMain() {
        if (isFinishing || isDestroyed) return
        if (!intent.getBooleanExtra(EXTRA_RETURN_TO_CALLER, false)) {
            startActivity(Intent(this, MainActivity::class.java))
        }
        finish()
    }

    companion object {
        /** Set when the main screen opened this sign-in; finishing returns there instead of stacking a second main screen. */
        const val EXTRA_RETURN_TO_CALLER = "return_to_caller"
        const val EXTRA_NOTICE = "notice"
    }
}
