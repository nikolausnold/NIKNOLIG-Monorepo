package com.niknolig.defense

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import java.text.DateFormat
import java.util.Date

/** Background activity, push and notification settings; every status shown is read from this device's real state. */
class BackgroundSettingsActivity : Activity() {
    private lateinit var prefs: BackgroundPrefs
    private lateinit var firebaseView: TextView
    private lateinit var notificationView: TextView
    private lateinit var notificationButton: Button
    private lateinit var pushView: TextView
    private lateinit var syncView: TextView
    private lateinit var securityView: TextView
    private lateinit var pushSwitch: Switch
    private lateinit var syncSwitch: Switch
    private lateinit var securitySwitch: Switch
    private var binding = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = BackgroundPrefs(this)
        setContentView(buildLayout())
    }

    override fun onResume() {
        super.onResume()
        if (!AccountSession.hasStoredSession(this)) {
            startActivity(Intent(this, LoginActivity::class.java))
            finish()
            return
        }
        render()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        render()
        BackgroundServices.syncNow(this)
    }

    private fun buildLayout(): View {
        val padding = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
        }
        root.addView(label(getString(R.string.background_heading), 26f, bold = true).also {
            if (Build.VERSION.SDK_INT >= 28) it.isAccessibilityHeading = true
        })

        root.addView(label(getString(R.string.background_firebase_heading), 18f, bold = true))
        firebaseView = label("", 14f)
        root.addView(firebaseView)

        root.addView(label(getString(R.string.background_notifications_heading), 18f, bold = true))
        notificationView = label("", 14f)
        root.addView(notificationView)
        notificationButton = action(getString(R.string.background_notifications_allow)) { requestOrOpenSettings() }
        root.addView(notificationButton)

        root.addView(label(getString(R.string.background_push_heading), 18f, bold = true))
        pushSwitch = toggle(R.string.background_push_switch) { prefs.pushEnabled = it; applyChange() }
        root.addView(pushSwitch)
        pushView = label("", 14f)
        root.addView(pushView)

        root.addView(label(getString(R.string.background_sync_heading), 18f, bold = true))
        syncSwitch = toggle(R.string.background_sync_switch) { prefs.syncEnabled = it; applyChange() }
        root.addView(syncSwitch)
        syncView = label("", 14f)
        root.addView(syncView)
        root.addView(action(getString(R.string.background_sync_now)) {
            BackgroundServices.syncNow(this)
            render()
        })

        root.addView(label(getString(R.string.background_security_heading), 18f, bold = true))
        securitySwitch = toggle(R.string.background_security_switch) { prefs.securityChecksEnabled = it; applyChange() }
        root.addView(securitySwitch)
        securityView = label("", 14f)
        root.addView(securityView)

        root.addView(label(getString(R.string.background_limits_heading), 18f, bold = true))
        root.addView(label(getString(R.string.background_limits_text), 14f))
        root.addView(action(getString(R.string.background_app_settings)) {
            startActivity(
                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
                    .setData(android.net.Uri.fromParts("package", packageName, null)),
            )
        })
        return ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        }
    }

    private fun applyChange() {
        if (binding) return
        Thread({
            BackgroundServices.schedule(applicationContext)
            if (prefs.pushEnabled || prefs.registeredToken != null) {
                PushRegistration.ensure(applicationContext, force = false)
            }
            runOnUiThread { if (!isFinishing && !isDestroyed) render() }
        }, "background-settings").start()
    }

    private fun needsRuntimePermission() = Build.VERSION.SDK_INT >= 33 &&
        checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED

    private fun requestOrOpenSettings() {
        if (needsRuntimePermission() && shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS).not() &&
            prefs.notificationPromptShown
        ) {
            openNotificationSettings()
        } else if (needsRuntimePermission()) {
            prefs.notificationPromptShown = true
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
        } else {
            openNotificationSettings()
        }
    }

    private fun openNotificationSettings() {
        startActivity(
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName),
        )
    }

    private fun render() {
        binding = true
        pushSwitch.isChecked = prefs.pushEnabled
        syncSwitch.isChecked = prefs.syncEnabled
        securitySwitch.isChecked = prefs.securityChecksEnabled
        binding = false

        val missing = FirebaseSettings.fromBuild().missing()
        firebaseView.text = if (missing.isEmpty()) {
            getString(R.string.background_firebase_ok)
        } else {
            getString(R.string.background_firebase_missing, missing.joinToString(", "))
        }

        val allowed = BackgroundNotifier.canNotify(this)
        notificationView.setText(
            when {
                allowed -> R.string.background_notifications_on
                needsRuntimePermission() -> R.string.background_notifications_permission_needed
                else -> R.string.background_notifications_off
            },
        )
        notificationButton.visibility = if (allowed) View.GONE else View.VISIBLE

        pushView.setText(
            when (prefs.pushStatus) {
                PushStatus.UNKNOWN -> R.string.push_status_unknown
                PushStatus.NOT_CONFIGURED -> R.string.push_status_not_configured
                PushStatus.DISABLED -> R.string.push_status_disabled
                PushStatus.GATE_CLOSED -> R.string.status_gate_closed
                PushStatus.UNSUPPORTED_ANDROID -> R.string.status_unsupported_android
                PushStatus.NOT_REGISTERED -> R.string.status_not_registered
                PushStatus.TOKEN_UNAVAILABLE -> R.string.push_status_token_unavailable
                PushStatus.BACKEND_PUSH_UNAVAILABLE -> R.string.push_status_backend_unavailable
                PushStatus.OFFLINE -> R.string.status_offline
                PushStatus.FAILED -> R.string.status_failed
                PushStatus.REGISTERED -> R.string.push_status_registered
            },
        )

        val last = prefs.lastSyncMillis
        val lastText = if (last > 0) {
            getString(R.string.background_last_sync, DateFormat.getDateTimeInstance().format(Date(last)))
        } else {
            getString(R.string.background_never_synced)
        }
        val syncText = getString(
            when (prefs.syncStatus) {
                SyncStatus.NEVER -> R.string.sync_status_never
                SyncStatus.OK -> R.string.sync_status_ok
                SyncStatus.SIGNED_OUT -> R.string.sync_status_signed_out
                SyncStatus.DISABLED -> R.string.sync_status_disabled
                SyncStatus.GATE_CLOSED -> R.string.status_gate_closed
                SyncStatus.UNSUPPORTED_ANDROID -> R.string.status_unsupported_android
                SyncStatus.NOT_REGISTERED -> R.string.status_not_registered
                SyncStatus.OFFLINE -> R.string.status_offline
                SyncStatus.FAILED -> R.string.status_failed
            },
        )
        syncView.text = "$syncText\n$lastText"

        val checked = prefs.lastSecurityCheckMillis
        securityView.text = if (!prefs.securityChecksEnabled) {
            getString(R.string.security_checks_disabled)
        } else if (checked > 0) {
            getString(R.string.security_checks_last, DateFormat.getDateTimeInstance().format(Date(checked)))
        } else {
            getString(R.string.security_checks_pending)
        }
    }

    private fun toggle(text: Int, onChange: (Boolean) -> Unit) = Switch(this).apply {
        setText(text)
        setTextColor(getColor(R.color.text_primary))
        layoutParams = spacing(8)
        setOnCheckedChangeListener { _, checked -> if (!binding) onChange(checked) }
    }

    private fun label(value: String, size: Float, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(if (bold) R.color.text_primary else R.color.text_secondary))
        if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
        layoutParams = spacing(16)
    }

    private fun action(text: String, onClick: () -> Unit) = Button(this).apply {
        this.text = text
        setOnClickListener { onClick() }
        layoutParams = spacing(8)
    }

    private fun spacing(topDp: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = (topDp * resources.displayMetrics.density).toInt() }

    private companion object {
        const val REQUEST_NOTIFICATIONS = 4711
    }
}
