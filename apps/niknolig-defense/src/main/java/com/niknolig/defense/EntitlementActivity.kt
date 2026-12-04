package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.android.billingclient.api.BillingClient
import com.android.billingclient.api.BillingClientStateListener
import com.android.billingclient.api.BillingFlowParams
import com.android.billingclient.api.BillingResult
import com.android.billingclient.api.PendingPurchasesParams
import com.android.billingclient.api.ProductDetails
import com.android.billingclient.api.Purchase
import com.android.billingclient.api.PurchasesUpdatedListener
import com.android.billingclient.api.QueryProductDetailsParams
import com.android.billingclient.api.QueryPurchasesParams
import java.security.MessageDigest
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException

/**
 * Defense access: sign in, start the one-time five-day trial, buy the one-time 0.75 EUR unlock via
 * Google Play and restore it. All decisions come from the backend entitlement API; the password
 * and account token live only in memory.
 */
class EntitlementActivity : Activity(), PurchasesUpdatedListener {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val client = EntitlementClient(BuildConfig.BACKEND_BASE_URL)
    private var billing: BillingClient? = null
    private var accessToken: String? = null
    private var accountTag: String? = null
    private var status: EntitlementStatus? = null
    private var busy = false
    private var pendingPurchase = false
    private val purchaseFlowLock = PurchaseFlowLock()
    private var checkoutLease: PurchaseFlowLock.Lease? = null
    private val purchaseSyncLock = Any()
    private val syncingPurchases = mutableSetOf<String>()
    private val deferredPurchases = PurchaseRetryQueue<Purchase>()
    private val purchaseSyncPreferences by lazy {
        getSharedPreferences("entitlement_purchase_sync", MODE_PRIVATE)
    }

    private lateinit var email: EditText
    private lateinit var password: EditText
    private lateinit var signInButton: Button
    private lateinit var statusView: TextView
    private lateinit var messageView: TextView
    private lateinit var trialButton: Button
    private lateinit var hardshipButton: Button
    private lateinit var buyButton: Button
    private lateinit var restoreButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        title = getString(R.string.entitlement_title)
        // The sign-in form and account state must not end up in screenshots or the recents thumbnail.
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        val pad = resources.getDimensionPixelSize(R.dimen.card_padding)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        fun text(res: Int, size: Float = 16f) = TextView(this).apply {
            setText(res)
            textSize = size
            setTextColor(getColor(R.color.text_primary))
            column.addView(this)
        }
        text(R.string.entitlement_intro)
        email = EditText(this).apply {
            setHint(R.string.device_link_email)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            column.addView(this)
        }
        val passwordField = PasswordField(this, R.string.device_link_password)
        password = passwordField.input
        column.addView(passwordField)
        signInButton = button(column, R.string.entitlement_sign_in) { signIn() }
        statusView = text(R.string.entitlement_status_signed_out, 18f)
        messageView = text(R.string.entitlement_message_none, 14f)
        trialButton = button(column, R.string.entitlement_start_trial) { startTrial() }
        hardshipButton = button(column, R.string.entitlement_start_hardship) { startHardship() }
        buyButton = button(column, R.string.entitlement_buy) { buy() }
        restoreButton = button(column, R.string.entitlement_restore) { restore() }
        setContentView(ScrollView(this).apply { addView(column) })
        render()
    }

    private fun button(parent: LinearLayout, label: Int, action: () -> Unit) = Button(this).apply {
        setText(label)
        setOnClickListener { action() }
        parent.addView(this)
    }

    override fun onResume() {
        super.onResume()
        if (!requireAccountSession()) return
        // Reopening the screen must not bypass an outstanding payment.
        if (accessToken != null && !busy) reconcile()
    }

    override fun onDestroy() {
        super.onDestroy()
        executor.shutdownNow()
        billing?.endConnection()
        billing = null
        accessToken = null
    }

    private fun background(block: () -> Unit) {
        try {
            executor.execute(block)
        } catch (_: RejectedExecutionException) {
            // Activity is closing.
        }
    }

    private fun ui(block: () -> Unit) {
        runOnUiThread { if (!isDestroyed) block() }
    }

    private fun setBusy(value: Boolean) {
        busy = purchaseFlowLock.preserveBusy(value)
        render()
    }

    private fun message(res: Int) {
        messageView.setText(res)
    }

    private fun render() {
        val signedIn = accessToken != null
        val current = status
        signInButton.isEnabled = !busy && !signedIn
        email.isEnabled = !signedIn
        password.isEnabled = !signedIn
        val purchased = current?.state == EntitlementState.PURCHASED
        trialButton.isEnabled = !busy && current?.state == EntitlementState.TRIAL_AVAILABLE
        trialButton.visibility = if (signedIn && !purchased) View.VISIBLE else View.GONE
        hardshipButton.isEnabled = !busy && current?.hardshipAvailable == true
        hardshipButton.visibility =
            if (signedIn && !purchased && current?.hardshipAvailable == true) View.VISIBLE else View.GONE
        buyButton.isEnabled = !busy && !purchaseFlowLock.isHeld() &&
            signedIn && current != null && !purchased && !pendingPurchase
        buyButton.visibility = if (signedIn && !purchased) View.VISIBLE else View.GONE
        restoreButton.isEnabled = !busy && signedIn
        restoreButton.visibility = if (signedIn) View.VISIBLE else View.GONE
        statusView.text = when (current?.state) {
            null -> getString(
                if (signedIn) R.string.entitlement_status_loading else R.string.entitlement_status_signed_out,
            )
            EntitlementState.TRIAL_AVAILABLE -> getString(R.string.entitlement_status_trial_available)
            EntitlementState.TRIAL -> getString(
                R.string.entitlement_status_trial, ((current?.remainingSeconds ?: 0L) + 3599L) / 3600L,
            )
            EntitlementState.HARDSHIP -> getString(
                R.string.entitlement_status_hardship, ((current?.remainingSeconds ?: 0L) + 3599L) / 3600L,
            )
            EntitlementState.EXPIRED -> getString(
                if (current?.hardshipAvailable == true) R.string.entitlement_status_expired_hardship
                else R.string.entitlement_status_expired,
            )
            EntitlementState.PURCHASED -> getString(R.string.entitlement_status_purchased)
        }
        if (pendingPurchase && !purchased) {
            message(R.string.entitlement_message_pending)
        } else if (current?.purchaseRevoked == true && !purchased) {
            message(R.string.entitlement_message_revoked)
        }
    }

    private fun failure(result: EntitlementResult) {
        message(
            when (result) {
                EntitlementResult.NotConfigured -> R.string.entitlement_error_not_configured
                EntitlementResult.Unauthorized -> R.string.entitlement_error_session
                EntitlementResult.PurchaseNotVerified -> R.string.entitlement_error_not_verified
                EntitlementResult.Conflict -> R.string.entitlement_error_conflict
                EntitlementResult.RateLimited -> R.string.entitlement_error_rate_limited
                EntitlementResult.TimedOut -> R.string.entitlement_error_timeout
                EntitlementResult.NetworkError -> R.string.entitlement_error_offline
                else -> R.string.entitlement_error_generic
            },
        )
        if (result == EntitlementResult.Unauthorized) {
            accessToken = null
            accountTag = null
            status = null
        }
    }

    private fun applyResult(
        result: EntitlementResult,
        success: Int = R.string.entitlement_message_none,
        onComplete: (() -> Unit)? = null,
    ) {
        ui {
            setBusy(false)
            if (result is EntitlementResult.Success) {
                status = result.status
                message(success)
            } else {
                failure(result)
            }
            onComplete?.invoke()
            render()
        }
    }

    private fun signIn() {
        val mail = email.text.toString().trim()
        val secret = password.text.toString()
        if (mail.isEmpty() || secret.isEmpty()) {
            message(R.string.device_link_error_credentials_missing)
            return
        }
        setBusy(true)
        val attempt = AccountSession.beginAuthentication()
        background {
            val result = AccountSignIn(BuildConfig.ACCOUNT_AUTH_URL, BuildConfig.ACCOUNT_AUTH_KEY)
                .signIn(mail, secret)
            if (result !is AccountSignInResult.Success) {
                ui {
                    setBusy(false)
                    message(result.messageResource())
                }
                return@background
            }
            if (!AccountSession.establish(applicationContext, result, attempt)) {
                ui { setBusy(false); message(R.string.device_link_error_generic) }
                return@background
            }
            // Best effort: a failed registration stays visible as "device not registered" in the status.
            runCatching { DeviceRegistration.ensureRegistered(applicationContext, result.accessToken) }
            val tag = EntitlementParser.accountTag(result.accessToken)
            if (tag == null) {
                ui { setBusy(false); message(R.string.entitlement_error_generic) }
                return@background
            }
            val loaded = client.status(result.accessToken)
            ui {
                if (loaded is EntitlementResult.Success) {
                    accessToken = result.accessToken
                    accountTag = tag
                    password.text.clear()
                }
            }
            applyResult(loaded)
            if (loaded is EntitlementResult.Success) ui { reconcile() }
        }
    }

    private fun startTrial() {
        val token = accessToken ?: return
        setBusy(true)
        background { applyResult(client.startTrial(token), R.string.entitlement_message_trial_started) }
    }

    private fun startHardship() {
        val token = accessToken ?: return
        setBusy(true)
        background {
            val result = client.startHardship(token)
            if (result is EntitlementResult.Conflict) {
                ui {
                    setBusy(false)
                    message(R.string.entitlement_error_hardship_unavailable)
                    render()
                }
                reconcileSilently(token)
            } else {
                applyResult(result, R.string.entitlement_message_hardship_started)
            }
        }
    }

    private fun reconcileSilently(token: String) {
        val refreshed = client.status(token)
        if (refreshed is EntitlementResult.Success) ui { status = refreshed.status; render() }
    }

    private fun restore(onComplete: (() -> Unit)? = null) {
        setBusy(true)
        message(R.string.entitlement_message_restoring)
        queryOurPurchases { purchases ->
            if (purchases == null) {
                ui {
                    setBusy(false)
                    message(R.string.entitlement_error_billing)
                    onComplete?.invoke()
                }
            } else if (purchases.isEmpty()) {
                ui { pendingPurchase = false; render() }
                refreshStatus(R.string.entitlement_message_nothing_to_restore, onComplete)
            } else {
                handlePurchases(purchases, explicitRestore = true, onComplete = onComplete)
            }
        }
    }

    // Quietly syncs outstanding Play purchases: blocks Buy while one is pending and redeems a paid one.
    private fun reconcile() {
        withBilling(silent = true) { billingClient ->
            queryOurPurchases(billingClient) { purchases ->
                when {
                    purchases == null -> Unit
                    purchases.isNotEmpty() -> handlePurchases(purchases)
                    else -> {
                        ui { pendingPurchase = false; render() }
                        // An empty Play list must still refresh trial/purchase/revocation from the server.
                        refreshStatus(R.string.entitlement_message_none)
                    }
                }
            }
        }
    }

    private fun queryOurPurchases(onResult: (List<Purchase>?) -> Unit) =
        withBilling(onFailure = { onResult(null) }) { queryOurPurchases(it, onResult) }

    private fun queryOurPurchases(billingClient: BillingClient, onResult: (List<Purchase>?) -> Unit) {
        billingClient.queryPurchasesAsync(
            QueryPurchasesParams.newBuilder().setProductType(BillingClient.ProductType.INAPP).build(),
        ) { result, purchases ->
            onResult(
                if (result.responseCode == BillingClient.BillingResponseCode.OK) {
                    purchases.filter { it.isOurs() }
                } else {
                    null
                },
            )
        }
    }

    private fun refreshStatus(success: Int, onComplete: (() -> Unit)? = null) {
        val token = accessToken ?: return ui { setBusy(false); onComplete?.invoke() }
        background { applyResult(client.status(token), success, onComplete) }
    }

    private fun buy() {
        val tag = accountTag ?: return
        if (pendingPurchase) return
        val lease = purchaseFlowLock.acquire() ?: return
        checkoutLease = lease
        setBusy(true)
        withBilling(onFailure = { finishPurchaseFlow(lease) }) { billingClient ->
            queryOurPurchases(billingClient) { purchases ->
                when {
                    purchases == null -> ui {
                        message(R.string.entitlement_error_billing)
                        finishPurchaseFlow(lease)
                    }
                    purchases.isNotEmpty() -> handlePurchases(
                        purchases, onComplete = { finishPurchaseFlow(lease) },
                    )
                    else -> queryProduct(billingClient, tag) { finishPurchaseFlow(lease) }
                }
            }
        }
    }

    private fun finishPurchaseFlow(lease: PurchaseFlowLock.Lease) {
        if (!purchaseFlowLock.release(lease)) return
        if (checkoutLease === lease) checkoutLease = null
        val deferred = deferredPurchases.removeNext()
        if (deferred == null) {
            setBusy(false)
        } else {
            handlePurchases(listOf(deferred))
        }
    }

    private fun queryProduct(
        billingClient: BillingClient,
        tag: String,
        onComplete: (() -> Unit)? = null,
    ) {
        val query = QueryProductDetailsParams.newBuilder().setProductList(
            listOf(
                QueryProductDetailsParams.Product.newBuilder()
                    .setProductId(BuildConfig.PLAY_PRODUCT_ID)
                    .setProductType(BillingClient.ProductType.INAPP)
                    .build(),
            ),
        ).build()
        billingClient.queryProductDetailsAsync(query) { result, details ->
            val product: ProductDetails? = details.productDetailsList.firstOrNull()
            val offer = product?.oneTimePurchaseOfferDetails
            if (result.responseCode != BillingClient.BillingResponseCode.OK || product == null || offer == null) {
                ui {
                    message(R.string.entitlement_error_billing)
                    onComplete?.invoke()
                    setBusy(false)
                }
            } else if (!PriceCheck.isExpected(offer.priceAmountMicros, offer.priceCurrencyCode)) {
                ui {
                    message(R.string.entitlement_error_price)
                    onComplete?.invoke()
                    setBusy(false)
                }
            } else {
                ui { confirmAndLaunch(billingClient, product, offer.formattedPrice, tag, onComplete) }
            }
        }
    }

    private fun confirmAndLaunch(
        billingClient: BillingClient,
        product: ProductDetails,
        formattedPrice: String,
        tag: String,
        onComplete: (() -> Unit)? = null,
    ) {
        AlertDialog.Builder(this)
            .setTitle(R.string.entitlement_confirm_title)
            .setMessage(getString(R.string.entitlement_confirm_message, formattedPrice))
            .setPositiveButton(R.string.entitlement_confirm_ok) { _, _ ->
                val flow = BillingFlowParams.newBuilder()
                    .setProductDetailsParamsList(
                        listOf(
                            BillingFlowParams.ProductDetailsParams.newBuilder()
                                .setProductDetails(product)
                                .build(),
                        ),
                    )
                    .setObfuscatedAccountId(tag)
                    .build()
                val launched = billingClient.launchBillingFlow(this, flow)
                if (launched.responseCode != BillingClient.BillingResponseCode.OK) {
                    message(R.string.entitlement_error_billing)
                    onComplete?.invoke()
                    setBusy(false)
                }
            }
            .setNegativeButton(R.string.entitlement_confirm_cancel) { _, _ ->
                message(R.string.entitlement_message_cancelled)
                onComplete?.invoke()
                setBusy(false)
            }
            .setOnCancelListener {
                message(R.string.entitlement_message_cancelled)
                onComplete?.invoke()
                setBusy(false)
            }
            .show()
    }

    override fun onPurchasesUpdated(result: BillingResult, purchases: MutableList<Purchase>?) {
        val lease = checkoutLease
        checkoutLease = null
        val onComplete = lease?.let { { finishPurchaseFlow(it) } }
        when (result.responseCode) {
            BillingClient.BillingResponseCode.OK -> handlePurchases(
                purchases.orEmpty(), onComplete = onComplete,
            )
            BillingClient.BillingResponseCode.USER_CANCELED -> ui {
                message(R.string.entitlement_message_cancelled)
                onComplete?.invoke()
                setBusy(false)
            }
            BillingClient.BillingResponseCode.ITEM_ALREADY_OWNED -> restore(onComplete)
            else -> ui {
                message(R.string.entitlement_error_billing)
                onComplete?.invoke()
                setBusy(false)
            }
        }
    }

    private fun Purchase.isOurs() = products.contains(BuildConfig.PLAY_PRODUCT_ID)

    private fun handlePurchases(
        purchases: List<Purchase>,
        explicitRestore: Boolean = false,
        onComplete: (() -> Unit)? = null,
    ) {
        val ours = purchases.filter { it.isOurs() }
        val paid = ours.firstOrNull { it.purchaseState == Purchase.PurchaseState.PURCHASED }
        val token = accessToken
        val pending = paid == null && ours.any { it.purchaseState == Purchase.PurchaseState.PENDING }
        if (paid == null || token == null) {
            ui { pendingPurchase = pending; render() }
            refreshStatus(
                if (pending) R.string.entitlement_message_pending else R.string.entitlement_message_nothing_to_restore,
                onComplete,
            )
            return
        }
        val tag = accountTag
        val fingerprint = purchaseFingerprint(paid.purchaseToken)
        val syncKey = tag?.let { "$it:$fingerprint" }
        if (tag != null && syncKey != null) {
            val alreadySynced = purchaseSyncPreferences.getBoolean(syncKey, false)
            val shouldSync = synchronized(purchaseSyncLock) {
                if (syncKey in syncingPurchases || (!explicitRestore && alreadySynced)) {
                    false
                } else {
                    syncingPurchases.add(syncKey)
                    true
                }
            }
            if (!shouldSync) {
                ui { pendingPurchase = false; render() }
                if (!explicitRestore && alreadySynced) {
                    refreshStatus(R.string.entitlement_message_purchased, onComplete)
                } else {
                    ui { onComplete?.invoke() }
                }
                return
            }
        }
        val completion: (() -> Unit)? = onComplete ?: purchaseFlowLock.acquire()?.let { lease ->
            { finishPurchaseFlow(lease) }
        }
        if (completion == null) {
            if (syncKey != null) synchronized(purchaseSyncLock) { syncingPurchases.remove(syncKey) }
            deferredPurchases.add(syncKey ?: fingerprint, paid)
            return
        }
        ui { pendingPurchase = false; render() }
        background {
            val result = try {
                client.redeemPurchase(token, BuildConfig.PLAY_PRODUCT_ID, paid.purchaseToken).also {
                    if (it is EntitlementResult.Success && syncKey != null) {
                        purchaseSyncPreferences.edit().putBoolean(syncKey, true).commit()
                    }
                }
            } finally {
                if (syncKey != null) synchronized(purchaseSyncLock) { syncingPurchases.remove(syncKey) }
            }
            applyResult(result, R.string.entitlement_message_purchased, completion)
        }
    }

    private fun purchaseFingerprint(token: String): String =
        MessageDigest.getInstance("SHA-256").digest(token.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    private fun withBilling(
        silent: Boolean = false,
        onFailure: (() -> Unit)? = null,
        block: (BillingClient) -> Unit,
    ) {
        val existing = billing
        if (existing != null && existing.isReady) return block(existing)
        val created = existing ?: BillingClient.newBuilder(this)
            .setListener(this)
            .enablePendingPurchases(PendingPurchasesParams.newBuilder().enableOneTimeProducts().build())
            .build()
        billing = created
        created.startConnection(object : BillingClientStateListener {
            override fun onBillingSetupFinished(result: BillingResult) {
                if (result.responseCode == BillingClient.BillingResponseCode.OK) {
                    block(created)
                } else {
                    if (!silent) ui {
                        setBusy(false)
                        message(R.string.entitlement_error_billing)
                        onFailure?.invoke()
                    }
                }
            }

            override fun onBillingServiceDisconnected() = Unit
        })
    }
}

internal class PurchaseFlowLock {
    class Lease internal constructor()

    private var held = false
    private var owner: Lease? = null

    @Synchronized
    fun acquire(): Lease? {
        if (held) return null
        held = true
        return Lease().also { owner = it }
    }

    @Synchronized
    fun release(lease: Lease): Boolean {
        if (owner !== lease) return false
        held = false
        owner = null
        return true
    }

    @Synchronized
    fun isHeld() = held

    @Synchronized
    fun preserveBusy(requested: Boolean): Boolean = requested || held
}

internal class PurchaseRetryQueue<T> {
    private val purchases = LinkedHashMap<String, T>()

    @Synchronized
    fun add(key: String, purchase: T) {
        purchases[key] = purchase
    }

    @Synchronized
    fun removeNext(): T? {
        val key = purchases.keys.firstOrNull() ?: return null
        return purchases.remove(key)
    }
}
