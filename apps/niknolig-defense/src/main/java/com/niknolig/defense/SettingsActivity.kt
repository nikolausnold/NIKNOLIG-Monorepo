package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import android.net.Uri
import java.time.Instant
import java.util.concurrent.Executors
import org.niknolig.devicelink.Json

/** Account, connection and device settings; every value shown comes from the account service or this device. */
class SettingsActivity : Activity() {
    private lateinit var accountView: TextView
    private lateinit var feedbackView: TextView
    private lateinit var resetButton: Button
    private lateinit var retryButton: Button
    private var email: String? = null
    private var loadGeneration = 0L
    private val worker = Executors.newSingleThreadExecutor()
    private val profileRetry = AutoRetry { loadProfile() }
    private val backend = AccountBackendClient(BuildConfig.BACKEND_BASE_URL)
    private var pendingExport: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(buildLayout())
    }

    override fun onResume() {
        super.onResume()
        if (!requireAccountSession()) return
        loadProfile()
    }

    override fun onStop() {
        profileRetry.cancel()
        super.onStop()
    }

    override fun onDestroy() {
        loadGeneration++
        worker.shutdown()
        super.onDestroy()
    }

    private fun buildLayout(): View {
        val padding = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
        }
        root.addView(label(R.string.settings_heading, 26f, bold = true).also {
            if (Build.VERSION.SDK_INT >= 28) it.isAccessibilityHeading = true
        })

        root.addView(label(R.string.settings_account_heading, 18f, bold = true))
        accountView = label(R.string.settings_account_loading, 15f)
        root.addView(accountView)
        retryButton = action(R.string.settings_retry_button) { loadProfile() }.apply { visibility = View.GONE }
        root.addView(retryButton)
        resetButton = action(R.string.settings_reset_password_button) { confirmPasswordReset() }.apply { isEnabled = false }
        root.addView(resetButton)
        root.addView(action(R.string.settings_change_email_button) { promptChangeEmail() })
        root.addView(action(R.string.settings_change_password_button) { promptChangePassword() })
        root.addView(action(R.string.account_sign_out_button) { confirmSignOut() })
        feedbackView = label("", 14f).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        root.addView(feedbackView)

        root.addView(label(R.string.settings_sessions_heading, 18f, bold = true))
        root.addView(label(R.string.settings_sessions_hint, 14f))
        root.addView(action(R.string.settings_sign_out_others_button) { confirmSignOutScope(SignOutScope.OTHERS) })
        root.addView(action(R.string.settings_sign_out_everywhere_button) { confirmSignOutScope(SignOutScope.GLOBAL) })

        root.addView(label(R.string.settings_data_heading, 18f, bold = true))
        root.addView(label(R.string.settings_data_hint, 14f))
        root.addView(action(R.string.settings_export_button) { startExport() })
        root.addView(action(R.string.settings_delete_account_button) { promptDeleteAccount() })

        root.addView(label(R.string.settings_devices_heading, 18f, bold = true))
        root.addView(action(R.string.settings_connection_button) {
            startActivity(Intent(this, DeviceStatusActivity::class.java))
        })
        root.addView(action(R.string.device_link_button) {
            startActivity(Intent(this, DeviceLinkActivity::class.java))
        })
        root.addView(action(R.string.messages_open_button) {
            startActivity(Intent(this, MessagesActivity::class.java))
        })
        root.addView(action(R.string.settings_background_button) {
            startActivity(Intent(this, BackgroundSettingsActivity::class.java))
        })

        root.addView(label(R.string.settings_about_heading, 18f, bold = true))
        root.addView(label(getString(R.string.settings_version, BuildConfig.VERSION_NAME), 14f))
        return ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        }
    }

    private fun loadProfile() {
        val generation = ++loadGeneration
        accountView.setText(R.string.settings_account_loading)
        retryButton.visibility = View.GONE
        Thread({
            val token = AccountSession.token()
            val profile = token?.let { AccountSession.signIn().profile(it) }
            runOnUiThread {
                if (isFinishing || isDestroyed || generation != loadGeneration) return@runOnUiThread
                if (profile == null) {
                    email = null
                    resetButton.isEnabled = false
                    retryButton.visibility = View.VISIBLE
                    accountView.setText(R.string.settings_account_unavailable)
                    profileRetry.schedule()
                } else {
                    profileRetry.succeeded()
                    email = profile.email
                    resetButton.isEnabled = true
                    accountView.text = getString(R.string.account_profile_signed_in_as, profile.email) +
                        if (profile.emailVerified) "" else "\n" + getString(R.string.account_profile_unverified)
                }
            }
        }, "settings-profile").start()
    }

    private fun confirmPasswordReset() {
        val address = email ?: return
        AlertDialog.Builder(this)
            .setTitle(R.string.settings_reset_password_button)
            .setMessage(getString(R.string.settings_reset_password_confirm, address))
            .setPositiveButton(R.string.settings_reset_password_send) { _, _ -> sendPasswordReset(address) }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun sendPasswordReset(address: String) {
        resetButton.isEnabled = false
        Thread({
            val result = requestPasswordReset(applicationContext, address)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                resetButton.isEnabled = true
                feedbackView.visibility = View.VISIBLE
                feedbackView.setText(result.messageResource())
            }
        }, "settings-recover").start()
    }

    private fun confirmSignOut() {
        AlertDialog.Builder(this)
            .setTitle(R.string.account_sign_out_button)
            .setMessage(R.string.settings_sign_out_confirm)
            .setPositiveButton(R.string.account_sign_out_button) { _, _ ->
                Thread({
                    AccountSession.end(applicationContext)
                    runOnUiThread {
                        Toast.makeText(this, R.string.account_signed_out, Toast.LENGTH_SHORT).show()
                        startActivity(
                            Intent(this, LoginActivity::class.java)
                                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NEW_TASK),
                        )
                        finish()
                    }
                }, "settings-sign-out").start()
            }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun showFeedback(resource: Int) {
        feedbackView.visibility = View.VISIBLE
        feedbackView.setText(resource)
    }

    private fun ui(block: () -> Unit) = runOnUiThread { if (!isFinishing && !isDestroyed) block() }

    private fun showFailure(message: Int, retry: (() -> Unit)?) {
        val dialog = AlertDialog.Builder(this).setMessage(message).setNegativeButton(R.string.settings_close, null)
        if (retry != null) dialog.setPositiveButton(R.string.settings_retry_button) { _, _ -> retry() }
        dialog.show()
    }

    private fun isTransient(result: AccountSignInResult) = result == AccountSignInResult.ServerError ||
        result == AccountSignInResult.TimedOut || result == AccountSignInResult.NetworkError ||
        result == AccountSignInResult.RateLimited

    private fun passwordPrompt(title: Int, fields: List<View>, extra: List<View> = emptyList(), onConfirm: () -> Unit) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = resources.getDimensionPixelSize(R.dimen.screen_padding)
            setPadding(pad, pad / 2, pad, 0)
            extra.forEach { addView(it) }
            fields.forEach { addView(it) }
        }
        AlertDialog.Builder(this)
            .setTitle(title)
            .setView(box)
            .setPositiveButton(R.string.settings_confirm) { _, _ -> onConfirm() }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun passwordField(hint: Int) = PasswordField(this, hint)

    /** Confirms the current password with a fresh sign-in, so a stolen unlocked phone cannot change credentials silently. */
    private fun reauthenticate(currentPassword: String, onResult: (String?, AccountSignInResult) -> Unit) {
        val address = email
        if (address == null) {
            onResult(null, AccountSignInResult.Failed)
            return
        }
        val attempt = AccountSession.beginAuthentication()
        worker.execute {
            val signIn = AccountSession.signIn().signIn(address, currentPassword)
            val result = if (signIn is AccountSignInResult.Success &&
                !AccountSession.establish(applicationContext, signIn, attempt)
            ) AccountSignInResult.Failed else signIn
            val token = (result as? AccountSignInResult.Success)?.accessToken
            ui { onResult(token, result) }
        }
    }

    private fun promptChangeEmail() {
        if (email == null) return showFeedback(R.string.settings_account_unavailable)
        val newEmail = EditText(this).apply {
            setHint(R.string.settings_new_email_hint)
            setSingleLine()
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }
        val current = passwordField(R.string.settings_current_password_hint)
        passwordPrompt(R.string.settings_change_email_button, listOf(newEmail, current)) {
            val address = newEmail.text.toString().trim()
            val secret = current.input.text.toString()
            current.input.text.clear()
            if (address.isEmpty() || secret.isEmpty()) return@passwordPrompt showFeedback(R.string.device_link_error_credentials_missing)
            submitEmail(address, secret)
        }
    }

    private fun submitEmail(address: String, secret: String) {
        reauthenticate(secret) { token, auth ->
            if (token == null) {
                showFailure(auth.messageResource(), null)
                return@reauthenticate
            }
            worker.execute {
                val result = AccountSession.signIn().changeEmail(token, address)
                ui {
                    if (result == AccountSignInResult.EmailChangeRequested) {
                        showFeedback(R.string.account_email_change_requested)
                    } else {
                        showFailure(result.messageResource(), if (isTransient(result)) ({ submitEmail(address, secret) }) else null)
                    }
                }
            }
        }
    }

    private fun promptChangePassword() {
        if (email == null) return showFeedback(R.string.settings_account_unavailable)
        val current = passwordField(R.string.settings_current_password_hint)
        val next = passwordField(R.string.assistant_signin_password)
        val repeat = passwordField(R.string.login_password_confirm)
        passwordPrompt(R.string.settings_change_password_button, listOf(current, next, repeat)) {
            val old = current.input.text.toString()
            val fresh = next.input.text.toString()
            val again = repeat.input.text.toString()
            current.input.text.clear(); next.input.text.clear(); repeat.input.text.clear()
            if (old.isEmpty()) return@passwordPrompt showFeedback(R.string.device_link_error_credentials_missing)
            val problem = registrationInputError(email.orEmpty(), fresh, again)
            if (problem != null) return@passwordPrompt showFeedback(problem)
            submitPassword(old, fresh)
        }
    }

    private fun submitPassword(old: String, fresh: String) {
        reauthenticate(old) { token, auth ->
            if (token == null) {
                showFailure(auth.messageResource(), null)
                return@reauthenticate
            }
            worker.execute {
                val result = AccountSession.signIn().changePassword(token, fresh)
                ui {
                    if (result == AccountSignInResult.PasswordChanged) {
                        showFeedback(R.string.account_password_changed)
                    } else {
                        showFailure(result.messageResource(), if (isTransient(result)) ({ submitPassword(old, fresh) }) else null)
                    }
                }
            }
        }
    }

    private fun confirmSignOutScope(scope: SignOutScope) {
        val global = scope == SignOutScope.GLOBAL
        AlertDialog.Builder(this)
            .setTitle(if (global) R.string.settings_sign_out_everywhere_button else R.string.settings_sign_out_others_button)
            .setMessage(if (global) R.string.settings_sign_out_everywhere_confirm else R.string.settings_sign_out_others_confirm)
            .setPositiveButton(R.string.settings_confirm) { _, _ -> signOutScope(scope) }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun signOutScope(scope: SignOutScope) {
        val token = AccountSession.token() ?: run {
            requireAccountSession()
            return
        }
        worker.execute {
            val done = AccountSession.signIn().signOut(token, scope)
            if (done && scope == SignOutScope.GLOBAL) AccountSession.end(applicationContext)
            ui {
                when {
                    !done -> showFailure(R.string.settings_sessions_failed) { signOutScope(scope) }
                    scope == SignOutScope.GLOBAL -> {
                        startActivity(
                            Intent(this, LoginActivity::class.java)
                                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NEW_TASK),
                        )
                        finish()
                    }
                    else -> showFeedback(R.string.settings_sign_out_others_done)
                }
            }
        }
    }

    private fun startExport() {
        val token = AccountSession.token() ?: run {
            requireAccountSession()
            return
        }
        showFeedback(R.string.settings_export_running)
        worker.execute {
            val result = backend.export(token)
            val record = if (result is AccountBackendResult.Success) AccountSession.signIn().userRecord(token) else null
            ui {
                if (result !is AccountBackendResult.Success) {
                    showFailure(result.messageResource(), if (result.isRetryable) ({ startExport() }) else null)
                } else {
                    pendingExport = buildAccountExport(
                        DeviceLinkProfile.APP_AREA,
                        Instant.now().toString(),
                        record ?: mapOf("email" to email),
                        result.body,
                    )
                    val create = Intent(Intent.ACTION_CREATE_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("application/json")
                        .putExtra(Intent.EXTRA_TITLE, "${DeviceLinkProfile.APP_AREA}-account-export.json")
                    startActivityForResult(create, REQUEST_EXPORT)
                }
            }
        }
    }

    @Deprecated("Kept for API 26 compatibility; the document picker returns through the classic result callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_EXPORT) return
        val content = pendingExport
        pendingExport = null
        val target: Uri? = data?.data?.takeIf { resultCode == RESULT_OK }
        if (content == null || target == null) return showFeedback(R.string.settings_export_cancelled)
        worker.execute {
            val saved = runCatching {
                contentResolver.openOutputStream(target, "wt")!!.use { it.write(content.toByteArray(Charsets.UTF_8)) }
            }.isSuccess
            ui {
                if (saved) showFeedback(R.string.settings_export_saved)
                else showFailure(R.string.settings_export_save_failed, null)
            }
        }
    }

    private fun promptDeleteAccount() {
        if (email == null) return showFeedback(R.string.settings_account_unavailable)
        val current = passwordField(R.string.settings_current_password_hint)
        val warning = label(R.string.settings_delete_account_warning, 14f)
        passwordPrompt(R.string.settings_delete_account_button, listOf(current), listOf(warning)) {
            val secret = current.input.text.toString()
            current.input.text.clear()
            if (secret.isEmpty()) return@passwordPrompt showFeedback(R.string.device_link_error_credentials_missing)
            reauthenticate(secret) { token, auth ->
                if (token == null) showFailure(auth.messageResource(), null) else deleteAccount()
            }
        }
    }

    private fun deleteAccount() {
        showFeedback(R.string.settings_delete_running)
        worker.execute {
            val token = AccountSession.token()
            val result = if (token == null) AccountBackendResult.Unauthorized else backend.delete(token)
            if (result is AccountBackendResult.Success) wipeLocalAccountData(applicationContext)
            ui {
                if (result is AccountBackendResult.Success) {
                    Toast.makeText(this, R.string.settings_delete_done, Toast.LENGTH_LONG).show()
                    startActivity(
                        Intent(this, LoginActivity::class.java)
                            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NEW_TASK),
                    )
                    finish()
                } else {
                    showFailure(result.messageResource(), if (result.isRetryable) ({ deleteAccount() }) else null)
                }
            }
        }
    }

    private companion object {
        const val REQUEST_EXPORT = 4711
    }

    private fun label(resource: Int, size: Float, bold: Boolean = false) = label(getString(resource), size, bold)

    private fun label(value: String, size: Float, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(if (bold) R.color.text_primary else R.color.text_secondary))
        if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
        layoutParams = spacing(16)
    }

    private fun action(resource: Int, onClick: () -> Unit) = Button(this).apply {
        setText(resource)
        setOnClickListener { onClick() }
        layoutParams = spacing(8)
    }

    private fun spacing(topDp: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = (topDp * resources.displayMetrics.density).toInt() }
}
