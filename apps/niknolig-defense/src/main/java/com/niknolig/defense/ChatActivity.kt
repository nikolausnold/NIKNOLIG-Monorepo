package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import java.text.DateFormat
import java.util.Date
import org.elektroengel.core.ChatClient
import org.elektroengel.core.ChatConversationSummary
import org.elektroengel.core.ChatFailure
import org.elektroengel.core.ChatMessage
import org.elektroengel.core.ChatOutcome
import org.elektroengel.core.ChatUsage
import org.elektroengel.core.ChatWarning
import org.niknolig.devicelink.HttpsTransport
import org.elektroengel.core.ChatSecurityContext

/**
 * Server-side AI security analysis for NIKNOLIG Defense: warnings and protection recommendations based on the local device scan.
 * History, limits and the AI provider live on the backend; the app only shows server state. A send that
 * lost its connection is retried with the same ids, so the answer is never charged twice. Replies are
 * untrusted model output.
 */
class ChatActivity : Activity() {
    private val client by lazy {
        ChatClient(HttpsTransport(BuildConfig.BACKEND_BASE_URL), { AccountSession.token() })
    }
    private lateinit var messages: LinearLayout
    private lateinit var scroll: ScrollView
    private lateinit var input: EditText
    private lateinit var sendButton: Button
    private lateinit var status: TextView
    private lateinit var usage: TextView
    private lateinit var progress: ProgressBar
    private var conversationId: String? = null
    private var pendingMessageId: String? = null
    private var pendingText: String? = null
    private var generation = 0
    private var restored = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        setContentView(R.layout.activity_chat)
        messages = findViewById(R.id.chat_messages)
        scroll = findViewById(R.id.chat_scroll)
        input = findViewById(R.id.chat_input)
        sendButton = findViewById(R.id.chat_send_button)
        status = findViewById(R.id.chat_status)
        usage = findViewById(R.id.chat_usage)
        progress = findViewById(R.id.chat_progress)
        findViewById<Button>(R.id.chat_close_button).setOnClickListener { finish() }
        findViewById<Button>(R.id.chat_new_button).setOnClickListener { startNewConversation() }
        findViewById<Button>(R.id.chat_history_button).setOnClickListener { showHistory() }
        findViewById<Button>(R.id.chat_delete_button).setOnClickListener { confirmDelete() }
        sendButton.setOnClickListener { send() }

        conversationId = savedInstanceState?.getString(STATE_CONVERSATION)
        pendingMessageId = savedInstanceState?.getString(STATE_PENDING_ID)
        pendingText = savedInstanceState?.getString(STATE_PENDING_TEXT)
        if (savedInstanceState == null) input.setText("")
        pendingText?.let { input.setText(it) }
    }

    override fun onResume() {
        super.onResume()
        if (!requireAccountSession()) return
        if (!restored) {
            restored = true
            restoreLatest()
        }
        refreshUsage()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        conversationId?.let { outState.putString(STATE_CONVERSATION, it) }
        pendingMessageId?.let { outState.putString(STATE_PENDING_ID, it) }
        pendingText?.let { outState.putString(STATE_PENDING_TEXT, it) }
        super.onSaveInstanceState(outState)
    }

    override fun onDestroy() {
        generation++
        super.onDestroy()
    }

    private fun background(name: String, work: () -> Unit) {
        Thread({
            runCatching(work).onFailure {
                runOnUiThread { if (!isFinishing && !isDestroyed) setBusy(false, getString(R.string.chat_error_unavailable)) }
            }
        }, name).start()
    }

    private fun ui(token: Int, block: () -> Unit) = runOnUiThread {
        if (!isFinishing && !isDestroyed && token == generation) block()
    }

    private fun restoreLatest() {
        val token = ++generation
        setBusy(true, getString(R.string.chat_restoring))
        background("chat-restore") {
            val id = conversationId ?: when (val list = client.conversations()) {
                is ChatOutcome.Success -> list.value.firstOrNull()?.id
                is ChatOutcome.Failure -> { ui(token) { showFailure(list) }; return@background }
            }
            if (id == null) {
                ui(token) { setBusy(false, getString(R.string.chat_empty)) }
                return@background
            }
            when (val loaded = client.conversation(id)) {
                is ChatOutcome.Success -> ui(token) {
                    conversationId = loaded.value.id
                    renderAll(loaded.value.messages)
                    setBusy(false, if (pendingText != null) getString(R.string.chat_retry_pending) else "")
                }
                is ChatOutcome.Failure -> ui(token) {
                    if (loaded.reason == ChatFailure.NOT_FOUND) {
                        conversationId = null
                        setBusy(false, getString(R.string.chat_empty))
                    } else {
                        showFailure(loaded)
                    }
                }
            }
        }
    }

    private fun send() {
        val typed = input.text.toString().trim()
        if (typed.isNotEmpty() && typed != pendingText) {
            pendingMessageId = null
            pendingText = null
        }
        val text = pendingText ?: typed
        if (text.isEmpty()) {
            status.setText(R.string.chat_input_empty)
            return
        }
        if (text.length > ChatClient.MAX_MESSAGE_CHARS) {
            status.setText(R.string.chat_error_invalid)
            return
        }
        val conversation = conversationId ?: client.newConversationId().also { conversationId = it }
        // The same ids are reused until the exchange succeeded or the user edits the text.
        val messageId = pendingMessageId ?: client.newConversationId()
        pendingMessageId = messageId
        pendingText = text
        val token = ++generation
        addBubble("user", text)
        input.setText("")
        setBusy(true, getString(R.string.chat_sending))
        background("chat-send") {
            val context = runCatching {
                val facts = AndroidSecurityDiagnostics.capture(applicationContext)
                val findings = SecurityAssessment.findings(facts)
                ChatSecurityContext(
                    facts.androidRelease, facts.sdkLevel, facts.securityPatch, facts.secureScreenLock,
                    facts.debuggableBuild, findings.map { it.name },
                )
            }.getOrNull()
            when (val result = client.send(conversation, text, context, messageId)) {
                is ChatOutcome.Success -> ui(token) {
                    pendingMessageId = null
                    pendingText = null
                    conversationId = result.value.conversationId
                    addBubble("assistant", result.value.assistant.content)
                    showUsage(result.value.usage)
                    setBusy(false, warningText(result.value.warnings))
                }
                is ChatOutcome.Failure -> ui(token) {
                    // Keep ids and text so a retry after reconnecting does not duplicate or double-charge.
                    if (messages.childCount > 0) messages.removeViewAt(messages.childCount - 1)
                    input.setText(text)
                    input.setSelection(input.text.length)
                    showFailure(result)
                }
            }
        }
    }

    private fun startNewConversation() {
        generation++
        conversationId = null
        pendingMessageId = null
        pendingText = null
        messages.removeAllViews()
        input.setText("")
        setBusy(false, getString(R.string.chat_empty))
    }

    private fun showHistory() {
        val token = ++generation
        setBusy(true, getString(R.string.chat_restoring))
        background("chat-history") {
            when (val list = client.conversations()) {
                is ChatOutcome.Success -> ui(token) {
                    setBusy(false, "")
                    if (list.value.isEmpty()) {
                        status.setText(R.string.chat_empty)
                    } else {
                        pickConversation(list.value)
                    }
                }
                is ChatOutcome.Failure -> ui(token) { showFailure(list) }
            }
        }
    }

    private fun pickConversation(items: List<ChatConversationSummary>) {
        val format = DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
        val labels = items.map { "${it.title.ifBlank { getString(R.string.chat_untitled) }}\n" +
            format.format(Date((it.updatedAt * 1000).toLong())) }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle(R.string.chat_history_title)
            .setItems(labels) { _, index ->
                conversationId = items[index].id
                pendingMessageId = null
                pendingText = null
                restoreLatest()
            }
            .setNegativeButton(R.string.chat_cancel, null)
            .show()
    }

    private fun confirmDelete() {
        val id = conversationId
        AlertDialog.Builder(this)
            .setTitle(R.string.chat_delete_title)
            .setMessage(if (id == null) R.string.chat_delete_all_message else R.string.chat_delete_message)
            .setNegativeButton(R.string.chat_cancel, null)
            .setPositiveButton(R.string.chat_delete_confirm) { _, _ -> delete(id) }
            .show()
    }

    private fun delete(id: String?) {
        val token = ++generation
        setBusy(true, getString(R.string.chat_deleting))
        background("chat-delete") {
            val outcome = if (id == null) client.deleteAll() else client.delete(id)
            ui(token) {
                if (outcome is ChatOutcome.Failure && outcome.reason != ChatFailure.NOT_FOUND) {
                    showFailure(outcome)
                } else {
                    startNewConversation()
                    status.setText(R.string.chat_deleted)
                }
            }
        }
    }

    private fun refreshUsage() {
        val token = generation
        background("chat-usage") {
            val outcome = client.usage()
            if (outcome is ChatOutcome.Success) ui(token) { showUsage(outcome.value) }
        }
    }

    private fun showUsage(value: ChatUsage?) {
        value ?: return
        val plan = getString(if (value.plan == "extended") R.string.chat_plan_extended else R.string.chat_plan_basic)
        usage.text = getString(
            R.string.chat_usage_format, value.callsUsed, value.callsLimit, value.costUsedPercent, plan,
        )
    }

    private fun warningText(warnings: List<ChatWarning>): String = warnings.joinToString("\n") {
        getString(
            when (it.code) {
                "SECRET_REDACTED" -> R.string.chat_warning_secret
                "PHISHING_INDICATOR" -> R.string.chat_warning_phishing
                "CREDENTIAL_REQUEST" -> R.string.chat_warning_credentials
                "PROMPT_INJECTION" -> R.string.chat_warning_injection
                else -> R.string.chat_warning_generic
            },
        )
    }

    private fun showFailure(failure: ChatOutcome.Failure) {
        if (failure.reason == ChatFailure.AUTH_REQUIRED) {
            AccountSession.expire()
            requireAccountSession()
            return
        }
        val base = getString(
            when (failure.reason) {
                ChatFailure.ENTITLEMENT_REQUIRED -> R.string.chat_error_entitlement
                ChatFailure.INVALID_INPUT -> R.string.chat_error_invalid
                ChatFailure.NOT_FOUND -> R.string.chat_error_not_found
                ChatFailure.CONVERSATION_FULL -> R.string.chat_error_full
                ChatFailure.RATE_LIMITED -> R.string.chat_error_rate_limited
                ChatFailure.DAILY_LIMIT_REACHED -> R.string.chat_error_daily
                ChatFailure.COST_LIMIT_REACHED -> R.string.chat_error_cost
                ChatFailure.BUDGET_EXHAUSTED -> R.string.chat_error_budget
                ChatFailure.AI_DISABLED -> R.string.chat_error_ai_disabled
                ChatFailure.OFFLINE -> R.string.chat_error_offline
                else -> R.string.chat_error_unavailable
            },
        )
        val wait = failure.retryAfterSeconds
        setBusy(false, if (wait != null && wait > 0) base + " " + getString(R.string.chat_retry_after, formatWait(wait)) else base)
    }

    private fun formatWait(seconds: Long): String = when {
        seconds >= 3600 -> getString(R.string.chat_wait_hours, (seconds + 3599) / 3600)
        seconds >= 60 -> getString(R.string.chat_wait_minutes, (seconds + 59) / 60)
        else -> getString(R.string.chat_wait_seconds, seconds)
    }

    private fun setBusy(busy: Boolean, message: String) {
        progress.visibility = if (busy) View.VISIBLE else View.GONE
        sendButton.isEnabled = !busy
        status.text = message
    }

    private fun renderAll(items: List<ChatMessage>) {
        messages.removeAllViews()
        items.forEach { addBubble(it.role, it.content) }
    }

    private fun addBubble(role: String, text: String) {
        val mine = role == "user"
        val bubble = TextView(this).apply {
            this.text = text
            setTextColor(getColor(R.color.text_primary))
            textSize = 16f
            setBackgroundResource(R.drawable.card_surface)
            setPadding(24, 16, 24, 16)
            setTextIsSelectable(true)
            contentDescription = getString(if (mine) R.string.chat_you else R.string.chat_assistant) + ": " + text
        }
        val params = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply {
            topMargin = 12
            gravity = if (mine) Gravity.END else Gravity.START
            if (mine) marginStart = 96 else marginEnd = 96
        }
        messages.addView(bubble, params)
        scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
    }

    companion object {
        private const val STATE_CONVERSATION = "chat_conversation"
        private const val STATE_PENDING_ID = "chat_pending_id"
        private const val STATE_PENDING_TEXT = "chat_pending_text"
    }
}
