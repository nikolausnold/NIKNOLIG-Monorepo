package com.niknolig.defense

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.Button
import android.widget.TextView
import android.widget.Toast

class MainActivity : Activity() {
    private val statusRetry = AutoRetry { refreshStatus() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        findViewById<Button>(R.id.support_contact_button).setOnClickListener {
            startActivity(Intent(this, SupportActivity::class.java))
        }

        findViewById<Button>(R.id.learning_profile_button).setOnClickListener {
            startActivity(Intent(this, LearningProfileActivity::class.java))
        }

        findViewById<Button>(R.id.assistant_button).setOnClickListener {
            startActivity(Intent(this, AssistantActivity::class.java))
        }

        mapOf(
            R.id.tasks_button to TasksActivity::class.java,
            R.id.device_status_button to DeviceStatusActivity::class.java,
            R.id.warnings_button to SecurityActivity::class.java,
        ).forEach { (id, screen) ->
            findViewById<Button>(id).setOnClickListener {
                startActivity(Intent(this, screen))
            }
        }

        findViewById<Button>(R.id.website_button).setOnClickListener {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(getString(R.string.official_website_url))))
            } catch (_: ActivityNotFoundException) {
                Toast.makeText(this, R.string.support_website_unavailable, Toast.LENGTH_LONG).show()
            } catch (_: SecurityException) {
                Toast.makeText(this, R.string.support_website_unavailable, Toast.LENGTH_LONG).show()
            }
        }

        findViewById<Button>(R.id.chat_button).setOnClickListener {
            openProtected(ChatActivity::class.java)
        }

        findViewById<Button>(R.id.ai_subscription_button).setOnClickListener {
            openProtected(AiSubscriptionActivity::class.java)
        }

        findViewById<Button>(R.id.security_dashboard_button).setOnClickListener {
            startActivity(Intent(this, SecurityDashboardActivity::class.java))
        }

        findViewById<Button>(R.id.device_link_button).setOnClickListener {
            openProtected(DeviceLinkActivity::class.java)
        }

        findViewById<Button>(R.id.defense_access_button).setOnClickListener {
            openProtected(EntitlementActivity::class.java)
        }

        findViewById<Button>(R.id.settings_button).setOnClickListener {
            openProtected(SettingsActivity::class.java)
        }

        findViewById<Button>(R.id.messages_button).setOnClickListener {
            openProtected(MessagesActivity::class.java)
        }

        findViewById<Button>(R.id.notifications_button).setOnClickListener {
            openProtected(NotificationsActivity::class.java)
        }

        findViewById<Button>(R.id.main_retry_button).setOnClickListener {
            statusRetry.cancel()
            refreshStatus()
        }

        findViewById<Button>(R.id.sign_out_button).setOnClickListener {
            if (AccountSession.token() == null) {
                openSignIn()
                return@setOnClickListener
            }
            it.isEnabled = false
            Thread({
                AccountSession.end(applicationContext)
                runOnUiThread {
                    Toast.makeText(this, R.string.account_signed_out, Toast.LENGTH_SHORT).show()
                    openLogin()
                }
            }, "account-sign-out").start()
        }
    }

    override fun onResume() {
        super.onResume()
        // Local features work without an account; protected ones ask for a session when opened.
        findViewById<Button>(R.id.sign_out_button).setText(
            if (AccountSession.token() != null) R.string.account_sign_out_button else R.string.main_sign_in_button,
        )
        refreshStatus()
        showUnread()
        syncMessages()
        Thread({ runCatching { BackgroundServices.schedule(applicationContext) } }, "background-schedule").start()
    }

    override fun onPause() {
        statusRetry.cancel()
        super.onPause()
    }

    /** Delivers the outbox and fetches new events in the background whenever the home screen is shown. */
    private fun syncMessages() {
        Thread({
            LocalMessaging.sync(applicationContext)
            runOnUiThread { if (!isFinishing && !isDestroyed) showUnread() }
        }, "main-sync").start()
    }

    private fun showUnread() {
        val unread = LocalMessaging.ledger(this).snapshot().unreadCount
        findViewById<Button>(R.id.notifications_button).text =
            if (unread > 0) getString(R.string.notifications_open_button_unread, unread) else getString(R.string.notifications_open_button)
    }

    /** Opens a feature that needs the account; without a session the sign-in opens first and returns here. */
    private fun openProtected(screen: Class<*>) {
        if (AccountSession.token() != null) {
            startActivity(Intent(this, screen))
        } else {
            Toast.makeText(this, R.string.main_sign_in_required, Toast.LENGTH_LONG).show()
            openSignIn()
        }
    }

    private fun openSignIn() {
        startActivity(Intent(this, LoginActivity::class.java).putExtra(LoginActivity.EXTRA_RETURN_TO_CALLER, true))
    }

    private fun openLogin() {
        startActivity(Intent(this, LoginActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK or Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }

    private fun refreshStatus() {
        val retry = findViewById<Button>(R.id.main_retry_button)
        retry.isEnabled = false
        Thread({
            val state = SystemState.probe(applicationContext)
            val diagnosis = DeviceLinkProfile.statusReport(applicationContext)?.second
            val token = AccountSession.token()
            val profile = token?.let { AccountSession.signIn().profile(it) }
            runOnUiThread {
                if (isFinishing) return@runOnUiThread
                retry.isEnabled = true
                if (token != null && profile == null) statusRetry.schedule() else statusRetry.succeeded()
                findViewById<TextView>(R.id.system_status_text).text = state.headline(this)
                findViewById<TextView>(R.id.account_profile_text).text = when {
                    token == null -> getString(R.string.main_offline_mode)
                    profile == null -> getString(R.string.account_profile_unavailable)
                    profile.emailVerified -> getString(R.string.account_profile_signed_in_as, profile.email)
                    else -> getString(R.string.account_profile_signed_in_as, profile.email) +
                        "\n" + getString(R.string.account_profile_unverified)
                }
                findViewById<TextView>(R.id.device_status_text).text =
                    listOfNotNull(state.statusText(this), diagnosis).joinToString("\n")
            }
        }, "main-status").start()
    }
}
