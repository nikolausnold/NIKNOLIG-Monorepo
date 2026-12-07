package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.os.Build
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.text.format.DateUtils
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import org.niknolig.devicelink.CachedPeer
import org.niknolig.devicelink.ChatMessage
import org.niknolig.devicelink.MessageStatus
import org.niknolig.devicelink.MessagingLedger
import org.niknolig.devicelink.QueueResult
import org.niknolig.devicelink.SyncResult

/**
 * Two-way messaging with linked devices. Messages are stored on this device, composed offline into an outbox
 * and delivered automatically: on opening, via "Synchronize" and by backoff retries while the screen is visible.
 */
class MessagesActivity : Activity() {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val retry = AutoRetry { synchronize() }
    private lateinit var statusView: TextView
    private lateinit var recipientButton: Button
    private lateinit var input: EditText
    private lateinit var listBox: LinearLayout
    private var selected: CachedPeer? = null
    private var requestedLinkId: String? = null
    private var generation = 0L

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        requestedLinkId = intent.getStringExtra(EXTRA_LINK_ID)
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
        root.addView(text(getString(R.string.messages_heading), 26f, primary = true, bold = true).also {
            if (Build.VERSION.SDK_INT >= 28) it.isAccessibilityHeading = true
        })
        statusView = text("", 15f).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        root.addView(statusView)
        recipientButton = Button(this).apply { setOnClickListener { chooseRecipient() } }
        root.addView(recipientButton)
        input = EditText(this).apply {
            setHint(R.string.messages_compose_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            filters = arrayOf(InputFilter.LengthFilter(MessagingLedger.MAX_TEXT_LENGTH))
            setTextColor(getColor(R.color.text_primary))
            setHintTextColor(getColor(R.color.text_secondary))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }
        root.addView(input)
        root.addView(Button(this).apply {
            setText(R.string.messages_send_button)
            setOnClickListener { send() }
        })
        root.addView(Button(this).apply {
            setText(R.string.messages_sync_button)
            setOnClickListener { retry.cancel(); synchronize(retryFailed = true) }
        })
        listBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(listBox)
        return ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        }
    }

    private fun chooseRecipient() {
        val peers = LocalMessaging.ledger(this).snapshot().peers
        if (peers.isEmpty()) {
            statusView.setText(R.string.messages_no_recipients)
            return
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.messages_recipient_title)
            .setItems(peers.map { it.name }.toTypedArray()) { _, index ->
                selected = peers[index]
                render()
            }
            .setNegativeButton(R.string.settings_close, null)
            .show()
    }

    private fun send() {
        val peers = LocalMessaging.ledger(this).snapshot().peers
        val peer = selected?.takeIf { chosen -> peers.any { it.linkId == chosen.linkId } } ?: peers.singleOrNull()
        if (peer == null) {
            statusView.setText(if (peers.isEmpty()) R.string.messages_no_recipients else R.string.messages_choose_first)
            return
        }
        when (LocalMessaging.ledger(this).queueMessage(peer.linkId, peer.name, input.text.toString())) {
            is QueueResult.Queued -> {
                input.setText("")
                selected = peer
                render()
                synchronize()
            }
            QueueResult.Empty -> statusView.setText(R.string.messages_empty_text)
            QueueResult.TooLong -> statusView.setText(R.string.messages_too_long)
            QueueResult.OutboxFull -> statusView.setText(R.string.messages_outbox_full)
        }
    }

    private fun synchronize(retryFailed: Boolean = false) {
        val current = ++generation
        statusView.setText(R.string.messages_syncing)
        executor.execute {
            if (retryFailed) LocalMessaging.ledger(applicationContext).retryFailed()
            val result = LocalMessaging.sync(applicationContext)
            runOnUiThread {
                if (isFinishing || isDestroyed || current != generation) return@runOnUiThread
                finished(result)
            }
        }
    }

    private fun finished(result: SyncResult) {
        render()
        val error = result.error
        if (error == null) {
            retry.succeeded()
            return
        }
        val queued = LocalMessaging.ledger(this).snapshot().queuedCount
        statusView.text = if (queued > 0) {
            getString(R.string.messages_offline_queued, queued)
        } else {
            getString(error.deviceLinkMessage())
        }
        if (error.isReconnectable()) retry.schedule()
    }

    private fun render() {
        val snapshot = LocalMessaging.ledger(this).snapshot()
        val peers = snapshot.peers
        requestedLinkId?.let { id ->
            peers.firstOrNull { it.linkId == id }?.let {
                selected = it
                requestedLinkId = null
            }
        }
        if (selected == null || peers.none { it.linkId == selected?.linkId }) selected = peers.singleOrNull()
        recipientButton.text = selected?.let { getString(R.string.messages_recipient_label, it.name) }
            ?: getString(R.string.messages_choose_recipient)
        val messages = snapshot.messages.sortedByDescending { it.timeMillis }
        if (statusView.text.isNullOrEmpty() || messages.isEmpty() || statusView.text.toString() == getString(R.string.messages_syncing)) {
            statusView.setText(if (messages.isEmpty()) R.string.messages_empty else R.string.messages_hint)
        }
        listBox.removeAllViews()
        val gap = (12 * resources.displayMetrics.density).toInt()
        messages.forEach { listBox.addView(card(it, gap)) }
    }

    private fun card(message: ChatMessage, gap: Int): View {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.card_surface)
            setPadding(gap, gap, gap, gap)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = gap }
        }
        val peer = message.peerName.ifEmpty { getString(R.string.messages_unknown_sender) }
        card.addView(
            text(
                getString(if (message.outgoing) R.string.messages_to else R.string.messages_from, peer),
                16f, primary = true, bold = true,
            ),
        )
        card.addView(text(message.text, 15f, primary = true))
        val time = DateUtils.formatDateTime(
            this, message.timeMillis,
            DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_MONTH,
        )
        val state = when (message.status) {
            MessageStatus.QUEUED -> getString(R.string.messages_status_queued)
            MessageStatus.SENT -> getString(R.string.messages_status_sent)
            MessageStatus.FAILED -> getString(R.string.messages_status_failed)
            MessageStatus.RECEIVED -> ""
        }
        card.addView(text(listOf(time, state).filter { it.isNotEmpty() }.joinToString(" · "), 12f))
        if (message.status == MessageStatus.QUEUED || message.status == MessageStatus.FAILED) {
            card.addView(Button(this).apply {
                setText(R.string.messages_discard_button)
                setOnClickListener {
                    LocalMessaging.ledger(context).discard(message.id)
                    render()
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

    companion object {
        const val EXTRA_LINK_ID = "messages_link_id"
    }
}
