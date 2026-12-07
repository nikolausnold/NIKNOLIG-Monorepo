package com.niknolig.defense

import android.app.Activity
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
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.HttpsTransport

/**
 * Messages that linked devices sent to this device (notices and alerts), read from this device's own event log
 * on the backend. A failed load is retried automatically with backoff while the screen is visible.
 */
class MessagesActivity : Activity() {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val retry = AutoRetry { load() }
    private lateinit var statusView: TextView
    private lateinit var listBox: LinearLayout
    private lateinit var retryButton: Button
    private var generation = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(buildLayout())
    }

    override fun onStart() {
        super.onStart()
        if (!requireAccountSession()) return
        load()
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
        root.addView(text(getString(R.string.messages_heading), 26f, primary = true, bold = true).also {
            if (Build.VERSION.SDK_INT >= 28) it.isAccessibilityHeading = true
        })
        statusView = text(getString(R.string.messages_loading), 15f).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        root.addView(statusView)
        retryButton = Button(this).apply {
            setText(R.string.settings_retry_button)
            visibility = View.GONE
            setOnClickListener { retry.cancel(); load() }
        }
        root.addView(retryButton)
        listBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(listBox)
        return ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        }
    }

    private fun load() {
        val current = ++generation
        retryButton.visibility = View.GONE
        statusView.setText(R.string.messages_loading)
        executor.execute {
            val outcome = runCatching { fetch() }
            runOnUiThread {
                if (isFinishing || isDestroyed || current != generation) return@runOnUiThread
                outcome.onSuccess { messages ->
                    retry.succeeded()
                    show(messages)
                }.onFailure { error ->
                    statusView.setText(error.deviceLinkMessage())
                    retryButton.visibility = View.VISIBLE
                    if (error.isReconnectable()) retry.schedule()
                }
            }
        }
    }

    private fun fetch(): List<DeviceMessage> {
        val token = AccountSession.token()
        val gate = deviceLinkGate()
        val store = PrefsLinkStateStore(applicationContext, DeviceLinkProfile.STATE_KEY_ALIAS)
        val service = DeviceLinkService(
            gate,
            HttpsTransport(BuildConfig.BACKEND_BASE_URL),
            DeviceKeys.open(applicationContext, DeviceLinkProfile.DEVICE_KEY_ALIAS),
            store,
        )
        if (!service.isRegistered) {
            if (token == null) throw org.niknolig.devicelink.DeviceLinkNetworkException(false)
            DeviceRegistration.ensureRegistered(applicationContext, token)
        }
        val names = service.links().associate { it.peer.id to it.peer.displayName }
        val received = service.events(EVENT_LIMIT).filter { it.sourceDeviceId != null && it.kind != "alert_sent" }
        return sortMessages(received.map {
            val millis = parseEventMillis(it.createdAt)
            DeviceMessage(
                names[it.sourceDeviceId].orEmpty(),
                it.kind,
                it.detail,
                it.createdAt,
                millis ?: Long.MIN_VALUE,
            )
        })
    }

    private fun show(messages: List<DeviceMessage>) {
        listBox.removeAllViews()
        statusView.setText(if (messages.isEmpty()) R.string.messages_empty else R.string.messages_hint)
        val gap = (12 * resources.displayMetrics.density).toInt()
        messages.forEach { message ->
            val card = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundResource(R.drawable.card_surface)
                setPadding(gap, gap, gap, gap)
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = gap }
            }
            val sender = message.senderName.ifEmpty { getString(R.string.messages_unknown_sender) }
            card.addView(text(getString(deviceMessageKindLabel(message.kind)), 16f, primary = true, bold = true))
            card.addView(text(sender, 14f))
            message.detail?.takeIf { it.isNotBlank() }?.let { card.addView(text(it, 15f, primary = true)) }
            if (message.sortKey != Long.MIN_VALUE) {
                card.addView(
                    text(
                        DateUtils.formatDateTime(
                            this, message.sortKey,
                            DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_MONTH,
                        ),
                        12f,
                    ),
                )
            }
            listBox.addView(card)
        }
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

    private companion object {
        const val EVENT_LIMIT = 50
    }
}
