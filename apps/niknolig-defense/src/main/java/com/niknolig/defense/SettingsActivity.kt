package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

/** Account, connection and device settings; every value shown comes from the account service or this device. */
class SettingsActivity : Activity() {
    private lateinit var accountView: TextView
    private lateinit var feedbackView: TextView
    private lateinit var resetButton: Button
    private lateinit var retryButton: Button
    private var email: String? = null
    private var loadGeneration = 0L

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

    override fun onDestroy() {
        loadGeneration++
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
        root.addView(action(R.string.account_sign_out_button) { confirmSignOut() })
        feedbackView = label("", 14f).apply { visibility = View.GONE }
        root.addView(feedbackView)

        root.addView(label(R.string.settings_devices_heading, 18f, bold = true))
        root.addView(action(R.string.settings_connection_button) {
            startActivity(Intent(this, DeviceStatusActivity::class.java))
        })
        root.addView(action(R.string.device_link_button) {
            startActivity(Intent(this, DeviceLinkActivity::class.java))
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
                } else {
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
            val result = AccountSession.signIn().recover(address)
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
