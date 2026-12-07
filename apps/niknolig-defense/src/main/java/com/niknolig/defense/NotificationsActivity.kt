package com.niknolig.defense

import android.app.Activity
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.text.format.DateUtils
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import org.niknolig.devicelink.ActivityEntry

/**
 * Notification centre: the real system events of this device and its links (pairing, grants, status and
 * security events), stored locally so the list is available offline and refreshed automatically.
 */
class NotificationsActivity : Activity() {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val retry = AutoRetry { synchronize() }
    private lateinit var statusView: TextView
    private lateinit var listBox: LinearLayout
    private var generation = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(buildLayout())
    }

    override fun onStart() {
        super.onStart()
        if (!requireAccountSession()) return
        render()
        synchronize()
    }

    override fun onStop() {
        retry.cancel()
        generation++
        super.onStop()
    }

    override fun onDestroy() {
        executor.shutdown()
        super.onDestroy()
    }

    private fun buildLayout(): View {
        val padding = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
        }
        root.addView(text(getString(R.string.notifications_heading), 26f, primary = true, bold = true).also {
            if (Build.VERSION.SDK_INT >= 28) it.isAccessibilityHeading = true
        })
        statusView = text("", 15f).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        root.addView(statusView)
        root.addView(Button(this).apply {
            setText(R.string.notifications_refresh_button)
            setOnClickListener { retry.cancel(); synchronize() }
        })
        root.addView(Button(this).apply {
            setText(R.string.notifications_mark_read_button)
            setOnClickListener {
                LocalMessaging.ledger(context).markAllRead()
                render()
            }
        })
        listBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(listBox)
        root.addView(Button(this).apply {
            setText(R.string.settings_close)
            setOnClickListener { finish() }
        })
        return ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        }
    }

    private fun synchronize() {
        val current = ++generation
        statusView.setText(R.string.messages_syncing)
        executor.execute {
            val result = LocalMessaging.sync(applicationContext)
            runOnUiThread {
                if (isFinishing || isDestroyed || current != generation) return@runOnUiThread
                val error = result.error
                render()
                if (error == null) {
                    retry.succeeded()
                } else {
                    statusView.setText(getString(R.string.notifications_offline))
                    if (error.isReconnectable()) retry.schedule()
                }
            }
        }
    }

    private fun render() {
        val snapshot = LocalMessaging.ledger(this).snapshot()
        val pending = snapshot.pendingEvents.size
        if (statusView.text.isNullOrEmpty() || statusView.text.toString() == getString(R.string.messages_syncing)) {
            statusView.text = when {
                snapshot.activity.isEmpty() -> getString(R.string.notifications_empty)
                pending > 0 -> getString(R.string.notifications_pending, pending)
                else -> getString(R.string.notifications_unread, snapshot.unreadCount)
            }
        }
        listBox.removeAllViews()
        val gap = (12 * resources.displayMetrics.density).toInt()
        snapshot.activity.forEach { listBox.addView(card(it, it.timeMillis > snapshot.readUpToMillis, gap)) }
    }

    private fun card(entry: ActivityEntry, unread: Boolean, gap: Int): View {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.card_surface)
            setPadding(gap, gap, gap, gap)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = gap }
        }
        val title = getString(activityKindLabel(entry.kind))
        card.addView(text(if (unread) getString(R.string.notifications_new_prefix, title) else title, 16f, primary = true, bold = true))
        if (entry.peerName.isNotEmpty()) card.addView(text(entry.peerName, 14f))
        entry.detail?.takeIf { it.isNotBlank() && entry.kind != "alert_sent" }?.let { card.addView(text(it, 15f, primary = true)) }
        card.addView(
            text(
                DateUtils.formatDateTime(
                    this, entry.timeMillis,
                    DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_MONTH,
                ),
                12f,
            ),
        )
        if (entry.kind == "security_warning") {
            card.addView(Button(this).apply {
                setText(R.string.notifications_check_button)
                setOnClickListener {
                    startActivity(
                        Intent(context, AssistantActivity::class.java)
                            .putExtra(AssistantActivity.EXTRA_PREFILL, entry.detail.orEmpty()),
                    )
                }
            })
        }
        return card
    }

    private fun text(value: String, size: Float, primary: Boolean = false, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(if (primary) R.color.text_primary else R.color.text_secondary))
        if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = (8 * resources.displayMetrics.density).toInt() }
    }
}

internal fun activityKindLabel(kind: String): Int = when (kind) {
    "security_warning" -> R.string.device_link_event_security_warning
    "protection_applied" -> R.string.device_link_event_protection_applied
    "pairing_claimed" -> R.string.notifications_kind_pairing
    "link_activated" -> R.string.notifications_kind_link_activated
    "link_revoked" -> R.string.notifications_kind_link_revoked
    "grant_created" -> R.string.notifications_kind_grant_created
    "grant_received" -> R.string.notifications_kind_grant_received
    "grant_revoked" -> R.string.notifications_kind_grant_revoked
    "status_changed" -> R.string.notifications_kind_status
    "alert_sent" -> R.string.notifications_kind_alert_sent
    "device_renamed" -> R.string.notifications_kind_renamed
    "session_refresh_reuse_detected" -> R.string.notifications_kind_session_reuse
    else -> R.string.device_link_event_info
}
