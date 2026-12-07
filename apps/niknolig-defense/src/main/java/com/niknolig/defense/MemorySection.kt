package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import org.elektroengel.core.MemoryClient
import org.elektroengel.core.MemoryEntry
import org.elektroengel.core.MemoryFailure
import org.elektroengel.core.MemoryOutcome
import org.niknolig.devicelink.HttpsTransport

/** Server-side long-term memory card: explicit consent, saved facts, per-item and complete deletion. */
internal class MemorySection(private val activity: Activity, private val container: ViewGroup) {
    private val store = MemoryConsentStore(activity)
    private val client = MemoryClient(HttpsTransport(BuildConfig.BACKEND_BASE_URL), { AccountSession.token() }, { store.load() })
    private val status = TextView(activity)
    private val consentButton = Button(activity)
    private val input = EditText(activity)
    private val saveButton = Button(activity)
    private val items = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private val clearButton = Button(activity)
    private var busy = false

    init {
        val title = TextView(activity).apply {
            setText(R.string.memory_heading)
            textSize = 14f
            setTextColor(activity.getColor(R.color.gold))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
        }
        val description = TextView(activity).apply {
            setText(R.string.memory_description)
            textSize = 14f
            setTextColor(activity.getColor(R.color.text_primary))
        }
        status.setTextColor(activity.getColor(R.color.text_secondary))
        input.setHint(R.string.memory_input_hint)
        input.setTextColor(activity.getColor(R.color.text_primary))
        input.setHintTextColor(activity.getColor(R.color.text_secondary))
        input.filters = arrayOf(android.text.InputFilter.LengthFilter(500))
        saveButton.setText(R.string.memory_save_button)
        clearButton.setText(R.string.memory_clear_button)
        consentButton.setOnClickListener { if (store.load() == null) confirmGrant() else confirmWithdraw() }
        saveButton.setOnClickListener { save() }
        clearButton.setOnClickListener { confirmClear() }
        listOf<View>(title, description, status, consentButton, input, saveButton, items, clearButton).forEach {
            container.addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = (8 * activity.resources.displayMetrics.density).toInt()
            })
        }
    }

    fun refresh() {
        if (AccountSession.token() == null) {
            show(R.string.memory_sign_in_required, granted = false, controls = false)
            items.removeAllViews()
            return
        }
        background {
            val consent = client.consentGranted()
            val receipt = store.load()
            val list = if (receipt != null) client.list() else null
            ui {
                if (consent is MemoryOutcome.Failure) {
                    show(message(consent.reason), receipt != null, false)
                    return@ui
                }
                val serverGranted = (consent as MemoryOutcome.Success).value
                when {
                    !serverGranted -> {
                        store.clear()
                        show(R.string.memory_consent_off, granted = false, controls = false)
                        items.removeAllViews()
                    }
                    receipt == null -> show(R.string.memory_receipt_missing, granted = false, controls = false)
                    list is MemoryOutcome.Success -> {
                        show(R.string.memory_consent_on, granted = true, controls = true)
                        render(list.value)
                    }
                    list is MemoryOutcome.Failure -> show(message(list.reason), true, false)
                }
            }
        }
    }

    private fun show(message: Int, granted: Boolean, controls: Boolean) {
        status.setText(message)
        val signedIn = AccountSession.token() != null
        consentButton.isEnabled = signedIn && !busy
        consentButton.setText(if (granted) R.string.memory_withdraw_button else R.string.memory_grant_button)
        listOf(input, saveButton, clearButton).forEach { it.isEnabled = controls && !busy }
    }

    private fun render(entries: List<MemoryEntry>) {
        items.removeAllViews()
        entries.forEach { entry ->
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            row.addView(TextView(activity).apply {
                text = entry.content
                textSize = 14f
                setTextColor(activity.getColor(R.color.text_primary))
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            row.addView(Button(activity).apply {
                setText(R.string.memory_delete_button)
                setOnClickListener { run({ client.forget(entry.id) }) }
            })
            items.addView(row)
        }
    }

    private fun save() {
        val text = input.text.toString().trim()
        if (text.isEmpty()) return
        run({ client.remember(text) }) { input.text.clear() }
    }

    private fun confirmGrant() = AlertDialog.Builder(activity)
        .setTitle(R.string.memory_grant_title)
        .setMessage(R.string.memory_grant_message)
        .setNegativeButton(android.R.string.cancel, null)
        .setPositiveButton(R.string.memory_grant_button) { _, _ ->
            run({ client.grantConsent().also { if (it is MemoryOutcome.Success) store.save(it.value) } })
        }
        .show().let { }

    private fun confirmWithdraw() = AlertDialog.Builder(activity)
        .setTitle(R.string.memory_withdraw_title)
        .setMessage(R.string.memory_withdraw_message)
        .setNegativeButton(android.R.string.cancel, null)
        .setPositiveButton(R.string.memory_withdraw_button) { _, _ ->
            run({ client.withdrawConsent().also { if (it is MemoryOutcome.Success) store.clear() } })
        }
        .show().let { }

    private fun confirmClear() = AlertDialog.Builder(activity)
        .setTitle(R.string.memory_clear_title)
        .setMessage(R.string.memory_clear_message)
        .setNegativeButton(android.R.string.cancel, null)
        .setPositiveButton(R.string.memory_clear_button) { _, _ -> run({ client.forgetAll() }) }
        .show().let { }

    private fun <T> run(action: () -> MemoryOutcome<T>, onSuccess: () -> Unit = {}) {
        if (busy) return
        busy = true
        listOf(consentButton, saveButton, clearButton, input).forEach { it.isEnabled = false }
        background {
            val outcome = runCatching(action).getOrElse { MemoryOutcome.Failure(MemoryFailure.UNAVAILABLE) }
            ui {
                busy = false
                if (outcome is MemoryOutcome.Failure) {
                    if (outcome.reason == MemoryFailure.AUTH_REQUIRED) AccountSession.expire()
                    status.setText(message(outcome.reason))
                } else {
                    onSuccess()
                }
                refresh()
            }
        }
    }

    private fun message(reason: MemoryFailure): Int = when (reason) {
        MemoryFailure.AUTH_REQUIRED -> R.string.memory_sign_in_required
        MemoryFailure.CONSENT_REQUIRED -> R.string.memory_receipt_missing
        MemoryFailure.LIMIT_REACHED -> R.string.memory_limit_reached
        MemoryFailure.OFFLINE -> R.string.memory_offline
        MemoryFailure.INVALID_INPUT, MemoryFailure.NOT_FOUND, MemoryFailure.UNAVAILABLE -> R.string.memory_unavailable
    }

    private fun background(block: () -> Unit) = Thread { block() }.start()

    private fun ui(block: () -> Unit) = activity.runOnUiThread {
        if (!activity.isFinishing && !activity.isDestroyed) block()
    }
}
