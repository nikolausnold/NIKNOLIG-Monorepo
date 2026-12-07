package com.niknolig.defense

import android.app.Activity
import android.content.SharedPreferences
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast

class SecurityActivity : Activity() {
    private val log by lazy { connectionLog() }
    private val connectionPreferences by lazy {
        getSharedPreferences("connection_log", MODE_PRIVATE)
    }
    private val connectionListener = SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
        if (key == "events") runOnUiThread {
            if (!isFinishing && !isDestroyed) render()
        }
    }
    private val logListener = {
        runOnUiThread {
            if (!isFinishing && !isDestroyed) render()
        }
    }
    private lateinit var content: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(R.layout.activity_security)
        content = findViewById(R.id.security_content)
        findViewById<Button>(R.id.security_close_button).setOnClickListener { finish() }
        findViewById<Button>(R.id.security_clear_log_button).setOnClickListener {
            val cleared = runCatching { log.clear() }.getOrDefault(false)
            Toast.makeText(
                this,
                if (cleared) R.string.security_log_cleared else R.string.security_log_clear_failed,
                Toast.LENGTH_LONG,
            ).show()
            render()
        }
        render()
    }

    override fun onResume() {
        super.onResume()
        if (!requireAccountSession()) return
        connectionPreferences.registerOnSharedPreferenceChangeListener(connectionListener)
        log.addListener(logListener)
        render()
    }

    override fun onPause() {
        connectionPreferences.unregisterOnSharedPreferenceChangeListener(connectionListener)
        log.removeListener(logListener)
        super.onPause()
    }

    private fun render() {
        val connectionState = log.state()
        val overview = SecurityOverview.build(runtimeSecurityChecks(), connectionState, PairingGate.evaluate())
        content.removeAllViews()

        section(R.string.security_events_heading)
        if (!connectionState.historyComplete) body(getString(R.string.security_events_incomplete))
        if (overview.events.isEmpty()) {
            if (connectionState.historyComplete) body(getString(R.string.security_events_none))
        } else {
            overview.events.forEach {
                body(getString(R.string.security_event_line, formatTime(it.timeMillis), getString(it.code.labelRes())))
            }
        }

        section(R.string.security_checks_heading)
        overview.failedChecks.forEach {
            body(getString(R.string.security_check_failed, getString(it.failureRes())))
        }
        overview.passedChecks.forEach {
            body(getString(R.string.security_check_passed, getString(it.labelRes())))
        }

        section(R.string.security_blockers_heading)
        if (overview.blockers.isEmpty()) body(getString(R.string.security_blockers_none))
        overview.blockers.forEach { body("• " + getString(it.messageRes())) }

        section(R.string.security_hints_heading)
        body(getString(R.string.security_hint_no_monitoring))
        body(getString(R.string.security_hint_no_secrets))
        body(getString(R.string.security_hint_local))
    }

    private fun section(heading: Int) {
        content.addView(TextView(this).apply {
            setText(heading)
            if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
            setTextColor(getColor(R.color.gold))
            textSize = 14f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = params(resources.getDimensionPixelSize(R.dimen.space_large))
        })
    }

    private fun body(text: String): View = TextView(this).apply {
        this.text = text
        setTextColor(getColor(R.color.text_primary))
        textSize = 16f
        layoutParams = params(resources.getDimensionPixelSize(R.dimen.space_small))
    }.also { content.addView(it) }

    private fun params(topMargin: Int) = LinearLayout.LayoutParams(
        LinearLayout.LayoutParams.MATCH_PARENT,
        LinearLayout.LayoutParams.WRAP_CONTENT,
    ).apply { this.topMargin = topMargin }
}

private fun ConnectionCode.labelRes(): Int = when (this) {
    ConnectionCode.TIMED_OUT -> R.string.connection_code_timed_out
    ConnectionCode.NETWORK_ERROR -> R.string.connection_code_network_error
    ConnectionCode.INVALID_RESPONSE -> R.string.connection_code_invalid_response
    ConnectionCode.HTTP_ERROR -> R.string.connection_code_http_error
    ConnectionCode.LIVE, ConnectionCode.READY, ConnectionCode.NOT_CONFIGURED -> R.string.connection_code_other
}

private fun SecurityCheckId.labelRes(): Int = when (this) {
    SecurityCheckId.BACKUP_FLAG_DISABLED -> R.string.security_check_backup
    SecurityCheckId.CLEARTEXT_BLOCKED -> R.string.security_check_cleartext
    SecurityCheckId.NOT_DEBUGGABLE -> R.string.security_check_debuggable
    SecurityCheckId.BACKEND_HTTPS -> R.string.security_check_https
    SecurityCheckId.ONLY_INTERNET_PERMISSION -> R.string.security_check_permissions
}

private fun SecurityCheckId.failureRes(): Int = when (this) {
    SecurityCheckId.BACKUP_FLAG_DISABLED -> R.string.security_check_backup_failed
    SecurityCheckId.CLEARTEXT_BLOCKED -> R.string.security_check_cleartext_failed
    SecurityCheckId.NOT_DEBUGGABLE -> R.string.security_check_debuggable_failed
    SecurityCheckId.BACKEND_HTTPS -> R.string.security_check_https_failed
    SecurityCheckId.ONLY_INTERNET_PERMISSION -> R.string.security_check_permissions_failed
}
