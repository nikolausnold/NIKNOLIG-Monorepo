package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import org.niknolig.devicelink.AppAreaClaim
import org.niknolig.devicelink.DeviceLinkException
import org.niknolig.devicelink.DeviceLinkRecovery
import org.niknolig.devicelink.DeviceLinkScopes
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.DiscoveryAnnouncement
import org.niknolig.devicelink.GrantInfo
import org.niknolig.devicelink.HttpsTransport
import org.niknolig.devicelink.LinkInfo
import org.niknolig.devicelink.PairingOffer
import org.niknolig.devicelink.PairingQr
import org.niknolig.devicelink.PairingState
import org.niknolig.devicelink.QueueResult

/**
 * Real device pairing and link management against the backend device API.
 * Every state shown here comes from a backend response; nothing is simulated.
 */
class DeviceLinkActivity : Activity() {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val pollExecutor: ExecutorService = Executors.newSingleThreadExecutor()
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var store: PrefsLinkStateStore
    private lateinit var signer: DeviceKey
    private lateinit var nearby: NearbyPairing
    private var service: DeviceLinkService? = null
    private val reconnectBackoff = ReconnectBackoff()
    private var reconnect: Runnable? = null
    private var recovery: DeviceLinkRecovery? = null

    private lateinit var statusView: TextView
    private lateinit var signInBox: LinearLayout
    private lateinit var recoveryBox: LinearLayout
    private lateinit var connectedBox: LinearLayout
    private lateinit var pairingView: TextView
    private lateinit var linksBox: LinearLayout
    private lateinit var thisDeviceView: TextView
    private lateinit var qrView: ImageView
    private lateinit var nearbyView: TextView
    private lateinit var keyInfoView: TextView
    private lateinit var emailInput: EditText
    private lateinit var passwordInput: EditText
    private lateinit var codeInput: EditText

    private var activePairingId: String? = null
    private var confirmedPairingId: String? = null
    private var offeredCode: String? = null
    private var confirmDialog: AlertDialog? = null
    private var offerExpiry: Runnable? = null
    private var polling = false
    @Volatile private var started = false
    @Volatile private var lifecycleGeneration = 0L
    private var pendingScanCode: String? = null
    private var deviceKeyUnavailable = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        store = PrefsLinkStateStore(this, DeviceLinkProfile.STATE_KEY_ALIAS)
        // Pairing codes and QR codes must not end up in screenshots or the recents thumbnail.
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        nearby = NearbyPairing(this, DeviceLinkProfile.APP_AREA, deviceName()) { peers -> showNearby(peers) }
        val backend = BuildConfig.BACKEND_BASE_URL
        val gate = deviceLinkGate()
        if (gate.isOpen && backend.startsWith("https://", ignoreCase = true)) {
            val transport = HttpsTransport(backend)
            recovery = DeviceLinkRecovery(gate, transport, store)
            try {
                signer = DeviceKeys.open(this, DeviceLinkProfile.DEVICE_KEY_ALIAS)
                service = DeviceLinkService(
                    gate,
                    transport,
                    signer,
                    store,
                )
            } catch (_: Exception) {
                deviceKeyUnavailable = true
            }
        }
        buildLayout()
    }

    override fun onStart() {
        super.onStart()
        if (!requireAccountSession()) return
        started = true
        lifecycleGeneration++
        refresh()
        if (deviceLinkGate().isOpen && store.deviceId() != null) nearby.startDiscovery()
        pendingScanCode?.let {
            pendingScanCode = null
            claimWith(it)
        }
    }

    override fun onStop() {
        started = false
        lifecycleGeneration++
        polling = false
        stopReconnect()
        confirmDialog?.dismiss()
        confirmDialog = null
        abandonPairing()
        nearby.stop()
        super.onStop()
    }

    /** A pending pairing is cancelled when the screen is left; the one-time code is never kept around. */
    private fun abandonPairing() {
        val pairingId = activePairingId ?: return
        activePairingId = null
        confirmedPairingId = null
        offeredCode = null
        hideOffer()
        val svc = service
        if (svc != null && !executor.isShutdown) {
            executor.execute { runCatching { svc.cancelPairing(pairingId) } }
        }
        setPairingText(getString(R.string.device_link_no_pairing))
    }

    override fun onDestroy() {
        executor.shutdown()
        pollExecutor.shutdownNow()
        super.onDestroy()
    }

    private fun buildLayout() {
        val padding = resources.getDimensionPixelSize(R.dimen.screen_padding)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding, padding, padding)
        }
        root.addView(text(R.string.device_link_heading, 26f, R.color.text_primary, bold = true).also(::markHeading))
        root.addView(text(R.string.device_link_intro, 15f, R.color.text_secondary))
        statusView = text(R.string.device_link_status_checking, 16f, R.color.brand_accent, bold = true)
        root.addView(statusView)

        signInBox = box()
        signInBox.addView(text(R.string.device_link_signin_hint, 14f, R.color.text_secondary))
        emailInput = input(R.string.device_link_email, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS)
        val passwordField = passwordField()
        passwordInput = passwordField.input
        signInBox.addView(emailInput)
        signInBox.addView(passwordField)
        signInBox.addView(button(R.string.device_link_register_button) { register() })
        root.addView(signInBox)

        recoveryBox = box().apply {
            visibility = if (recovery != null && store.deviceId() != null) View.VISIBLE else View.GONE
            addView(text(R.string.device_link_recovery_hint, 14f, R.color.text_secondary))
            addView(button(R.string.device_link_recovery_button) { recoverDevice() })
        }
        root.addView(recoveryBox)

        connectedBox = box()
        connectedBox.addView(button(R.string.device_link_create_code_button) { startPairing() })
        codeInput = input(R.string.device_link_code_hint, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS)
        connectedBox.addView(codeInput)
        connectedBox.addView(button(R.string.device_link_claim_button) { claim() })
        connectedBox.addView(button(R.string.device_link_scan_button) { scanQr() })
        nearbyView = text("", 14f, R.color.brand_accent).apply { visibility = View.GONE }
        connectedBox.addView(nearbyView)
        pairingView = text(R.string.device_link_no_pairing, 15f, R.color.text_primary)
        connectedBox.addView(pairingView)
        qrView = ImageView(this).apply {
            visibility = View.GONE
            contentDescription = getString(R.string.device_link_qr_description)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            margin(this, 12)
        }
        connectedBox.addView(qrView)
        if (::signer.isInitialized) {
            keyInfoView = text(
                R.string.device_link_key_info_keystore,
                13f, R.color.text_secondary,
            )
            connectedBox.addView(keyInfoView)
        }
        thisDeviceView = text(getString(R.string.device_link_this_device, deviceName()), 15f, R.color.text_primary)
        connectedBox.addView(thisDeviceView)
        connectedBox.addView(button(R.string.device_link_rename_button) { renameDevice() })
        connectedBox.addView(text(R.string.device_link_links_heading, 18f, R.color.gold, bold = true).also(::markHeading))
        linksBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        connectedBox.addView(linksBox)
        connectedBox.addView(button(R.string.device_link_refresh_button) { refresh() })
        connectedBox.addView(button(R.string.device_link_revoke_device_button) { confirmRevokeDevice() })
        root.addView(connectedBox)

        setContentView(ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.dark_background))
            isFillViewport = true
            addView(root)
        })
    }

    // ---- actions ---------------------------------------------------------------------------------

    private fun refresh() {
        val svc = prerequisites() ?: return
        val generation = lifecycleGeneration
        background(onFailure = { error -> if (error.isReconnectable()) scheduleReconnect(generation) }) {
            if (!svc.isRegistered) {
                onUi {
                    if (!isCurrentLifecycle(generation)) return@onUi
                    signInBox.visibility = View.VISIBLE
                    connectedBox.visibility = View.GONE
                    setStatus(R.string.device_link_status_not_registered)
                }
                return@background
            }
            // The server lists expired links too; their grants are gone (404), so only active links count.
            val links = svc.links().filter { it.state == "active" }
            val ownName = svc.thisDevice().displayName
            val grants = links.associate { link ->
                link.linkId to try {
                    svc.grants(link.linkId)
                } catch (error: DeviceLinkException) {
                    if (error.statusCode != 404) throw error
                    emptyList()
                }
            }
            // Diagnostics leave the device only while an active outgoing status:read grant exists.
            val sharing = grants.values.any { list ->
                list.any { it.direction == "given" && it.scope == DeviceLinkScopes.STATUS_READ }
            }
            if (sharing) DeviceLinkProfile.statusReport(this)?.let { svc.reportStatus(it.first, it.second) }
            onUi {
                if (!isCurrentLifecycle(generation)) return@onUi
                stopReconnect()
                reconnectBackoff.reset()
                signInBox.visibility = View.GONE
                connectedBox.visibility = View.VISIBLE
                nearby.startDiscovery()
                thisDeviceView.text = getString(R.string.device_link_this_device, ownName)
                renderLinks(links, grants)
                setStatus(
                    if (links.isEmpty()) getString(R.string.device_link_status_registered)
                    else getString(R.string.device_link_status_linked, links.size),
                )
            }
        }
    }

    private fun register() {
        val svc = prerequisites() ?: return
        val email = emailInput.text.toString().trim()
        val password = passwordInput.text.toString()
        if (email.isEmpty() || password.isEmpty()) {
            setStatus(R.string.device_link_error_credentials_missing)
            return
        }
        setStatus(R.string.device_link_status_registering)
        val attempt = AccountSession.beginAuthentication()
        background {
            val result = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY).signIn(email, password)
            val signedIn = when (result) {
                is AccountSignInResult.Success -> result
                else -> {
                    setStatus(result.messageResource())
                    return@background
                }
            }
            if (!AccountSession.establish(applicationContext, signedIn, attempt)) {
                setStatus(R.string.device_link_error_generic)
                return@background
            }
            svc.register(signedIn.accessToken, DeviceLinkProfile.APP_AREA, store.installationId(), deviceName())
            onUi {
                passwordInput.setText("")
                recoveryBox.visibility =
                    if (recovery != null && store.deviceId() != null) View.VISIBLE else View.GONE
            }
            refresh()
        }
    }

    private fun startPairing() {
        val svc = prerequisites() ?: return
        if (!started) return
        val generation = lifecycleGeneration
        background {
            val offer = svc.createPairing()
            if (!isCurrentLifecycle(generation)) {
                runCatching { svc.cancelPairing(offer.pairingId) }
                return@background
            }
            activePairingId = offer.pairingId
            confirmedPairingId = null
            offeredCode = offer.code
            onUi {
                if (!isCurrentLifecycle(generation)) return@onUi
                pairingView.text = getString(R.string.device_link_code_shown, offer.code)
                showOffer(PairingQr(offer.code, DeviceLinkProfile.APP_AREA).encode())
                nearby.startAdvertising()
                scheduleOfferExpiry(offer, generation)
            }
            poll(svc, offer.pairingId)
        }
    }

    private fun claim() {
        val code = codeInput.text.toString().trim()
        if (code.isEmpty()) {
            setStatus(R.string.device_link_error_code_missing)
            return
        }
        claimWith(code)
    }

    private fun claimWith(code: String) {
        val svc = prerequisites() ?: return
        val generation = lifecycleGeneration
        background {
            val state = svc.claimPairing(code)
            val published = CountDownLatch(1)
            var adopted = false
            if (!ui.post {
                try {
                    if (isCurrentLifecycle(generation)) {
                        activePairingId = state.pairingId
                        confirmedPairingId = null
                        offeredCode = null
                        codeInput.setText("")
                        showPairing(svc, state)
                        adopted = true
                    }
                } finally {
                    published.countDown()
                }
            }) {
                runCatching { svc.cancelPairing(state.pairingId) }
                return@background
            }
            var interrupted = false
            while (true) {
                try {
                    published.await()
                    break
                } catch (_: InterruptedException) {
                    interrupted = true
                }
            }
            if (!adopted) {
                runCatching { svc.cancelPairing(state.pairingId) }
                if (interrupted) Thread.currentThread().interrupt()
                return@background
            }
            if (interrupted) Thread.currentThread().interrupt()
            poll(svc, state.pairingId)
        }
    }

    private fun poll(svc: DeviceLinkService, pairingId: String) {
        polling = true
        if (pollExecutor.isShutdown) return
        // A dedicated thread keeps confirm/cancel actions from queuing behind the polling loop.
        pollExecutor.execute {
            var failures = 0
            while (polling && started && activePairingId == pairingId) {
                try {
                    val state = svc.pairing(pairingId)
                    failures = 0
                    showPairing(svc, state)
                    if (state.state != "open" && state.state != "claimed") return@execute
                    Thread.sleep(POLL_INTERVAL_MILLIS)
                } catch (_: InterruptedException) {
                    return@execute
                } catch (error: Exception) {
                    onUi { setStatus(error.deviceLinkMessage()) }
                    if (++failures >= MAX_POLL_FAILURES) return@execute
                    try {
                        Thread.sleep(POLL_INTERVAL_MILLIS)
                    } catch (_: InterruptedException) {
                        return@execute
                    }
                }
            }
        }
    }

    private fun showPairing(svc: DeviceLinkService, state: PairingState) {
        onUi {
            if (!started || activePairingId != state.pairingId) return@onUi
            when (state.state) {
                "open" -> setPairingText(
                    offeredCode?.let { getString(R.string.device_link_code_shown, it) }
                        ?: getString(R.string.device_link_waiting_for_peer),
                )
                "claimed" -> {
                    offeredCode = null
                    hideOffer()
                    val peer = state.peer?.displayName.orEmpty()
                    setPairingText(getString(R.string.device_link_compare_codes, peer, state.shortAuthString.orEmpty()))
                    if (!state.confirmedByMe) {
                        askConfirmation(svc, state)
                    }
                }
                "confirmed" -> {
                    setPairingText(getString(R.string.device_link_pairing_done))
                    activePairingId = null
                    hideOffer()
                    refresh()
                }
                "expired" -> endPairing(R.string.device_link_pairing_expired)
                else -> endPairing(R.string.device_link_pairing_cancelled)
            }
        }
    }

    private fun askConfirmation(svc: DeviceLinkService, state: PairingState) {
        if (confirmedPairingId == state.pairingId) return
        confirmedPairingId = state.pairingId
        confirmDialog = AlertDialog.Builder(this)
            .setTitle(R.string.device_link_confirm_title)
            .setMessage(getString(R.string.device_link_confirm_message, state.peer?.displayName.orEmpty(), state.shortAuthString.orEmpty()))
            .setPositiveButton(R.string.device_link_confirm_yes) { _, _ ->
                background {
                    try {
                        showPairing(svc, svc.confirmPairing(state.pairingId))
                    } catch (error: Exception) {
                        confirmedPairingId = null // lets the next poll offer a retry
                        throw error
                    }
                }
            }
            .setNegativeButton(R.string.device_link_confirm_no) { _, _ ->
                background {
                    try {
                        svc.cancelPairing(state.pairingId)
                    } catch (error: Exception) {
                        confirmedPairingId = null
                        throw error
                    }
                    activePairingId = null
                    onUi { endPairing(R.string.device_link_pairing_cancelled) }
                }
            }
            .setCancelable(false)
            .show()
    }

    private fun scanQr() {
        if (prerequisites() == null) return
        PairingQrSupport.scan(
            this,
            onResult = { raw ->
                if (raw != null) {
                    val qr = PairingQr.parse(raw, DeviceLinkProfile.APP_AREA)
                    when {
                        qr == null -> setStatus(R.string.device_link_scan_invalid)
                        started -> claimWith(qr.code)
                        else -> pendingScanCode = qr.code // the scanner screen is still closing; claim in onStart
                    }
                }
            },
            onUnavailable = { setStatus(R.string.device_link_scan_unavailable) },
        )
    }

    private fun showOffer(payload: String) {
        val size = (240 * resources.displayMetrics.density).toInt()
        qrView.setImageBitmap(PairingQrSupport.render(payload, size))
        qrView.visibility = View.VISIBLE
    }

    private fun hideOffer() {
        offerExpiry?.let(ui::removeCallbacks)
        offerExpiry = null
        onUi {
            qrView.setImageDrawable(null)
            qrView.visibility = View.GONE
        }
        nearby.stopAdvertising()
    }

    private fun scheduleOfferExpiry(offer: PairingOffer, generation: Long) {
        val delayMillis = runCatching {
            (Instant.parse(offer.expiresAt).toEpochMilli() - System.currentTimeMillis()).coerceAtLeast(0L)
        }.getOrDefault(0L)
        offerExpiry = Runnable {
            if (isCurrentLifecycle(generation) && activePairingId == offer.pairingId && offeredCode == offer.code) {
                offeredCode = null
                hideOffer()
                setPairingText(getString(R.string.device_link_waiting_for_peer))
            }
        }.also { ui.postDelayed(it, delayMillis) }
    }

    private fun showNearby(peers: List<DiscoveryAnnouncement>) {
        if (peers.isEmpty()) {
            nearbyView.visibility = View.GONE
            return
        }
        nearbyView.text = getString(R.string.device_link_nearby, peers.joinToString { it.displayName })
        nearbyView.visibility = View.VISIBLE
    }

    private fun endPairing(message: Int) {
        activePairingId = null
        offeredCode = null
        confirmDialog?.dismiss()
        confirmDialog = null
        confirmedPairingId = null
        hideOffer()
        polling = false
        setPairingText(getString(message))
    }

    private fun renderLinks(links: List<LinkInfo>, grants: Map<String, List<GrantInfo>>) {
        linksBox.removeAllViews()
        if (links.isEmpty()) {
            linksBox.addView(text(R.string.device_link_no_links, 15f, R.color.text_secondary))
            return
        }
        for (link in links) {
            val card = box()
            card.addView(text(
                getString(R.string.device_link_link_title, link.peer.displayName, link.peer.fingerprint.take(8)),
                16f, R.color.text_primary, bold = true,
            ))
            card.addView(text(getString(R.string.device_link_link_connected), 14f, R.color.brand_accent))
            card.addView(text(getString(R.string.device_link_link_expires, link.expiresAt), 13f, R.color.text_secondary))
            for (grant in grants[link.linkId].orEmpty()) {
                val key = if (grant.direction == "given") R.string.device_link_grant_given else R.string.device_link_grant_received
                card.addView(text(getString(key, grant.scope, grant.expiresAt), 13f, R.color.text_secondary))
            }
            card.addView(button(R.string.device_link_message_send_button) { openMessages(link) })
            card.addView(button(R.string.device_link_peer_status_button) { showPeerStatus(link) })
            card.addView(button(R.string.device_link_grant_status_button) { grantStatus(link) })
            card.addView(button(R.string.device_link_events_grant_button) { grantEvents(link) })
            card.addView(button(R.string.device_link_alerts_grant_button) { grantAlerts(link) })
            card.addView(button(R.string.device_link_peer_events_button) { showPeerEvents(link) })
            card.addView(button(R.string.device_link_send_notice_button) { sendNotice(link) })
            for (grant in grants[link.linkId].orEmpty().filter { it.direction == "given" }) {
                card.addView(button(getString(R.string.device_link_revoke_grant_button, grant.scope)) {
                    val svc = prerequisites() ?: return@button
                    background { svc.revokeGrant(grant.grantId); refresh() }
                })
            }
            card.addView(button(R.string.device_link_disconnect_button) {
                val svc = prerequisites() ?: return@button
                background { svc.revokeLink(link.linkId); refresh() }
            })
            linksBox.addView(card)
        }
    }

    private fun showPeerStatus(link: LinkInfo) {
        val svc = prerequisites() ?: return
        background {
            val status = svc.peerStatus(link.linkId)
            onUi {
                setStatus(getString(R.string.device_link_peer_status, link.peer.displayName, status.state, status.detail.orEmpty()))
            }
        }
    }

    private fun grantStatus(link: LinkInfo) {
        val svc = prerequisites() ?: return
        background {
            svc.createGrant(link.linkId, DeviceLinkScopes.STATUS_READ, GRANT_SECONDS)
            refresh()
        }
    }

    private fun grantAlerts(link: LinkInfo) {
        val svc = prerequisites() ?: return
        background {
            svc.createGrant(link.linkId, DeviceLinkScopes.ALERTS_SEND, GRANT_SECONDS)
            refresh()
        }
    }

    private fun openMessages(link: LinkInfo) {
        startActivity(android.content.Intent(this, MessagesActivity::class.java).putExtra(MessagesActivity.EXTRA_LINK_ID, link.linkId))
    }

    private fun renameDevice() {
        val name = input(R.string.device_link_rename_hint, InputType.TYPE_CLASS_TEXT).apply {
            filters = arrayOf(android.text.InputFilter.LengthFilter(MAX_NAME_LENGTH))
            setText(deviceName())
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.device_link_rename_title)
            .setView(LinearLayout(this).apply {
                setPadding(24, 0, 24, 0)
                addView(name)
            })
            .setPositiveButton(R.string.settings_confirm) { _, _ ->
                val value = name.text.toString().filter { it >= ' ' && it != '\u007f' }.trim()
                if (value.isEmpty()) {
                    setStatus(R.string.device_link_rename_empty)
                    return@setPositiveButton
                }
                val svc = prerequisites() ?: return@setPositiveButton
                background {
                    svc.renameThisDevice(value)
                    setStatus(R.string.device_link_rename_done)
                    refresh()
                }
            }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun grantEvents(link: LinkInfo) {
        val svc = prerequisites() ?: return
        background {
            svc.createGrant(link.linkId, DeviceLinkScopes.EVENTS_READ, GRANT_SECONDS)
            refresh()
        }
    }

    private fun showPeerEvents(link: LinkInfo) {
        val svc = prerequisites() ?: return
        background {
            val events = svc.peerEvents(link.linkId, PEER_EVENT_LIMIT)
            onUi {
                val name = link.peer.displayName
                if (events.isEmpty()) {
                    setStatus(getString(R.string.device_link_peer_events_none, name))
                } else {
                    val lines = events.joinToString("\n") { event ->
                        listOfNotNull(
                            event.createdAt,
                            getString(eventLabel(event.kind)),
                            event.detail?.takeIf { it.isNotBlank() },
                        ).joinToString(" – ")
                    }
                    setStatus(getString(R.string.device_link_peer_events_title, name) + "\n" + lines)
                }
            }
        }
    }

    private fun eventLabel(kind: String): Int = when (kind) {
        "security_warning" -> R.string.device_link_event_security_warning
        "protection_applied" -> R.string.device_link_event_protection_applied
        else -> R.string.device_link_event_info
    }

    /** Queues the notice in the outbox, so it is delivered automatically even when the device is offline. */
    private fun sendNotice(link: LinkInfo) {
        val notice = input(R.string.device_link_send_notice_hint, InputType.TYPE_CLASS_TEXT).apply {
            filters = arrayOf(android.text.InputFilter.LengthFilter(MAX_NOTICE_LENGTH))
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.device_link_send_notice_title)
            .setView(LinearLayout(this).apply {
                setPadding(24, 0, 24, 0)
                addView(notice)
            })
            .setPositiveButton(R.string.device_link_send_notice_send) { _, _ ->
                val queued = LocalMessaging.ledger(this)
                    .queueMessage(link.linkId, link.peer.displayName, notice.text.toString())
                if (queued !is QueueResult.Queued) {
                    setStatus(R.string.device_link_send_notice_invalid)
                    return@setPositiveButton
                }
                setStatus(R.string.device_link_send_notice_done)
                background { LocalMessaging.sync(applicationContext) }
            }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun confirmRevokeDevice() {
        AlertDialog.Builder(this)
            .setTitle(R.string.device_link_revoke_device_title)
            .setMessage(R.string.device_link_revoke_device_message)
            .setPositiveButton(R.string.device_link_revoke_device_yes) { _, _ ->
                val svc = prerequisites() ?: return@setPositiveButton
                background {
                    svc.revokeThisDevice()
                    signer.deleteKey()
                    DeviceKeys.reset(this)
                    onUi {
                        Toast.makeText(this, R.string.device_link_status_revoked, Toast.LENGTH_LONG).show()
                        recreate() // reopens the activity with a fresh key and an unregistered state
                    }
                }
            }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .show()
    }

    private fun recoverDevice() {
        val recoveryService = recovery ?: return
        val fields = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 0, 24, 0)
        }
        val email = input(R.string.device_link_email, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS)
        val passwordField = passwordField()
        val password = passwordField.input
        fields.addView(email)
        fields.addView(passwordField)
        AlertDialog.Builder(this)
            .setTitle(R.string.device_link_recovery_title)
            .setMessage(R.string.device_link_recovery_message)
            .setView(fields)
            .setPositiveButton(R.string.device_link_recovery_button) { _, _ ->
                val address = email.text.toString().trim()
                val secret = password.text.toString()
                password.setText("")
                if (address.isEmpty() || secret.isEmpty()) {
                    setStatus(R.string.device_link_error_credentials_missing)
                    return@setPositiveButton
                }
                background {
                    val result = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY)
                        .signIn(address, secret)
                    val token = when (result) {
                        is AccountSignInResult.Success -> result.accessToken
                        else -> {
                            setStatus(result.messageResource())
                            return@background
                        }
                    }
                    AppAreaClaim.require(token, DeviceLinkProfile.APP_AREA, System.currentTimeMillis() / 1000)
                    recoveryService.recoverRevokedDevice(token) {
                        KeystoreDeviceSigner(DeviceLinkProfile.DEVICE_KEY_ALIAS).deleteKey()
                        DeviceKeys.reset(this)
                    }
                    onUi {
                        Toast.makeText(this, R.string.device_link_status_revoked, Toast.LENGTH_LONG).show()
                        recreate()
                    }
                }
            }
            .setNegativeButton(R.string.device_link_confirm_no, null)
            .showSecure()
    }

    // ---- helpers ---------------------------------------------------------------------------------

    /** Returns the service only when every precondition holds; otherwise shows the reason. */
    private fun prerequisites(): DeviceLinkService? {
        if (!deviceLinkGate().isOpen) {
            setStatus(R.string.device_link_error_blocked)
            hideActions()
            return null
        }
        if (deviceKeyUnavailable) {
            setStatus(R.string.device_link_error_key)
            hideActions()
            return null
        }
        val svc = service
        if (svc == null) {
            setStatus(R.string.device_link_error_backend_missing)
            hideActions()
            return null
        }
        return svc
    }

    private fun hideActions(): Unit = onUi {
        signInBox.visibility = View.GONE
        connectedBox.visibility = View.GONE
    }

    /** Re-runs [refresh] with exponential backoff after a transient failure while the screen is visible. */
    private fun scheduleReconnect(generation: Long): Unit = onUi {
        if (!isCurrentLifecycle(generation)) return@onUi
        reconnect?.let { ui.removeCallbacks(it) }
        reconnect = Runnable { refresh() }.also { ui.postDelayed(it, reconnectBackoff.nextDelayMillis()) }
    }

    private fun stopReconnect() {
        reconnect?.let { ui.removeCallbacks(it) }
        reconnect = null
    }

    private fun background(onFailure: (Exception) -> Unit = {}, block: () -> Unit) {
        if (executor.isShutdown) return
        executor.execute {
            try {
                block()
            } catch (error: Exception) {
                onUi { setStatus(error.deviceLinkMessage()) }
                onFailure(error)
            }
        }
    }

    private fun onUi(block: () -> Unit) {
        ui.post { if (!isFinishing && !isDestroyed) block() }
    }

    private fun isCurrentLifecycle(generation: Long): Boolean =
        started && lifecycleGeneration == generation

    private fun setStatus(resource: Int): Unit = setStatus(getString(resource))

    private fun setStatus(message: String): Unit = onUi { statusView.text = message }

    private fun setPairingText(message: String) {
        pairingView.text = message
    }

    private fun deviceName(): String =
        "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(64).filter { it >= ' ' && it != '\u007f' }.ifEmpty { "Android" }

    private fun markHeading(view: TextView) {
        if (Build.VERSION.SDK_INT >= 28) view.isAccessibilityHeading = true
    }

    private fun margin(view: View, top: Int = 8) {
        view.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = (top * resources.displayMetrics.density).toInt() }
    }

    private fun text(resource: Int, size: Float, color: Int, bold: Boolean = false): TextView =
        text(getString(resource), size, color, bold)

    private fun text(value: String, size: Float, color: Int, bold: Boolean = false): TextView = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(color))
        if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
        margin(this, 12)
    }

    private fun button(resource: Int, onClick: () -> Unit): Button = button(getString(resource), onClick)

    private fun button(label: String, onClick: () -> Unit): Button = Button(this).apply {
        text = label
        setOnClickListener { onClick() }
        margin(this)
    }

    private fun input(hint: Int, type: Int) = EditText(this).apply {
        setHint(hint)
        inputType = type
        setSingleLine()
        setTextColor(getColor(R.color.text_primary))
        setHintTextColor(getColor(R.color.text_secondary))
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        margin(this)
    }

    private fun passwordField() = PasswordField(this, R.string.device_link_password) {
        it.setTextColor(getColor(R.color.text_primary))
        it.setHintTextColor(getColor(R.color.text_secondary))
    }.also { margin(it) }

    private fun box() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        margin(this, 16)
    }

    private companion object {
        const val POLL_INTERVAL_MILLIS = 3_000L
        const val MAX_POLL_FAILURES = 5
        const val GRANT_SECONDS = 24L * 3600
        const val PEER_EVENT_LIMIT = 5
        const val MAX_NOTICE_LENGTH = 200
        const val MAX_NAME_LENGTH = 64
    }
}
