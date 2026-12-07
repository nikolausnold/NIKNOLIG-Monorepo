package com.niknolig.defense

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView

/**
 * Target of the password-reset link. The one-time code is exchanged for a short-lived session that exists only in
 * memory, used once to set the new password and then revoked; the user signs in regularly afterwards.
 */
class PasswordRecoveryActivity : Activity() {
    private lateinit var heading: TextView
    private lateinit var status: TextView
    private lateinit var progress: ProgressBar
    private lateinit var password: PasswordField
    private lateinit var confirm: PasswordField
    private lateinit var submit: Button
    private lateinit var back: Button
    private var recoveryToken: String? = null
    private var busy = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        buildContent()
        handle(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handle(intent)
    }

    private fun buildContent() {
        val pad = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val primary = getColor(R.color.text_primary)
        heading = TextView(this).apply {
            setText(R.string.recovery_heading)
            setTextColor(getColor(R.color.gold))
            textSize = 22f
        }
        fun field(hint: Int, last: Boolean) = PasswordField(this, hint) {
            it.setTextColor(primary)
            it.setHintTextColor(getColor(R.color.text_secondary))
            it.imeOptions = if (last) EditorInfo.IME_ACTION_DONE else EditorInfo.IME_ACTION_NEXT
            if (last) it.setOnEditorActionListener { _, action, _ ->
                (action == EditorInfo.IME_ACTION_DONE).also { done -> if (done) submit() }
            }
        }
        password = field(R.string.recovery_new_password, false)
        confirm = field(R.string.login_password_confirm, true)
        submit = Button(this).apply {
            setText(R.string.recovery_submit)
            setOnClickListener { submit() }
        }
        back = Button(this).apply {
            setText(R.string.recovery_back_to_login)
            setOnClickListener { openLogin(null) }
        }
        progress = ProgressBar(this).apply { isIndeterminate = true }
        status = TextView(this).apply {
            setTextColor(getColor(R.color.text_secondary))
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad * 2, pad, pad)
            addView(heading)
            addView(password, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(confirm)
            addView(submit, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
            addView(back, LinearLayout.LayoutParams(-1, -2))
            addView(progress)
            addView(status, LinearLayout.LayoutParams(-1, -2).apply { topMargin = pad })
        }
        setContentView(ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(form)
        })
        showForm(false)
    }

    private fun showForm(visible: Boolean) {
        val mode = if (visible) View.VISIBLE else View.GONE
        password.visibility = mode
        confirm.visibility = mode
        submit.visibility = mode
        back.visibility = if (visible) View.GONE else View.VISIBLE
    }

    private fun setBusy(value: Boolean) {
        busy = value
        progress.visibility = if (value) View.VISIBLE else View.GONE
        submit.isEnabled = !value
        password.input.isEnabled = !value
        confirm.input.isEnabled = !value
    }

    private fun handle(intent: Intent) {
        val data = intent.data
        val link = if (data == null) RecoveryLink.Invalid else RecoveryLink.parse(data.encodedQuery, data.encodedFragment)
        intent.data = null
        recoveryToken = null
        showForm(false)
        when (link) {
            RecoveryLink.Expired -> showError(R.string.recovery_link_expired)
            RecoveryLink.Invalid -> showError(R.string.recovery_link_invalid)
            is RecoveryLink.Code -> exchange(link.value)
        }
    }

    private fun showError(message: Int) {
        setBusy(false)
        status.setText(message)
    }

    private fun exchange(code: String) {
        val store = RecoveryVerifierStore(this)
        val verifier = store.load()
        if (verifier == null) {
            showError(R.string.recovery_link_other_device)
            return
        }
        setBusy(true)
        status.setText(R.string.recovery_checking)
        Thread({
            val result = AccountSession.signIn().exchangeCode(code, verifier)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                setBusy(false)
                if (result is AccountSignInResult.Success) {
                    store.clear()
                    recoveryToken = result.accessToken
                    status.setText(R.string.recovery_enter_password)
                    showForm(true)
                } else {
                    // The code is single-use; only a transport problem leaves the verifier for another attempt.
                    val retryable = result == AccountSignInResult.NetworkError || result == AccountSignInResult.TimedOut ||
                        result == AccountSignInResult.ServerError || result == AccountSignInResult.RateLimited
                    if (!retryable) store.clear()
                    status.setText(
                        if (retryable || result == AccountSignInResult.NotConfigured ||
                            result == AccountSignInResult.ConfigRejected || result == AccountSignInResult.TlsError
                        ) result.messageResource() else R.string.recovery_link_invalid,
                    )
                }
            }
        }, "account-recovery-exchange").start()
    }

    private fun submit() {
        val token = recoveryToken
        if (busy || token == null) return
        val secret = password.input.text.toString()
        when {
            secret.length < MIN_PASSWORD_LENGTH -> status.setText(R.string.login_password_too_short)
            secret != confirm.input.text.toString() -> status.setText(R.string.login_password_mismatch)
            else -> {
                setBusy(true)
                status.setText(R.string.recovery_saving)
                Thread({
                    val signIn = AccountSession.signIn()
                    val result = signIn.changePassword(token, secret)
                    if (result == AccountSignInResult.PasswordChanged) signIn.signOut(token)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        if (result == AccountSignInResult.PasswordChanged) {
                            recoveryToken = null
                            password.input.setText("")
                            confirm.input.setText("")
                            openLogin(getString(R.string.recovery_done))
                        } else {
                            setBusy(false)
                            status.setText(result.messageResource())
                        }
                    }
                }, "account-recovery-save").start()
            }
        }
    }

    private fun openLogin(message: String?) {
        startActivity(
            Intent(this, LoginActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(LoginActivity.EXTRA_NOTICE, message),
        )
        finish()
    }
}
