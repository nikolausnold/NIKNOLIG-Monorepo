package com.niknolig.defense

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.Button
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
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import org.elektroengel.core.AiSubscriptionClient
import org.elektroengel.core.AiSubscriptionFailure
import org.elektroengel.core.AiSubscriptionOutcome
import org.elektroengel.core.AiSubscriptionPrice
import org.elektroengel.core.AiSubscriptionStatus
import org.elektroengel.core.billingAccountTag
import org.niknolig.devicelink.HttpsTransport

/**
 * Optional extended-AI subscription (4.99 EUR per month) through Google Play Billing. The free basic AI keeps
 * working without it. Every decision comes from the backend, which verifies the purchase with Google Play;
 * the app only starts the purchase, hands the Play purchase token to the backend and shows the server state.
 * Cancellation and refunds happen in Google Play and are picked up by the server's re-verification.
 */
class AiSubscriptionActivity : Activity(), PurchasesUpdatedListener {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private val client by lazy {
        AiSubscriptionClient(HttpsTransport(BuildConfig.BACKEND_BASE_URL)) { AccountSession.token() }
    }
    private var billing: BillingClient? = null
    private var status: AiSubscriptionStatus? = null
    private var busy = false
    private var pendingPurchase = false

    private lateinit var statusView: TextView
    private lateinit var messageView: TextView
    private lateinit var subscribeButton: Button
    private lateinit var restoreButton: Button
    private lateinit var manageButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!requireAccountSession()) return
        title = getString(R.string.ai_subscription_title)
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
        text(R.string.ai_subscription_intro)
        statusView = text(R.string.ai_subscription_status_loading, 18f)
        messageView = text(R.string.ai_subscription_message_none, 14f)
        subscribeButton = button(column, R.string.ai_subscription_subscribe) { subscribe() }
        restoreButton = button(column, R.string.ai_subscription_restore) { restore() }
        manageButton = button(column, R.string.ai_subscription_manage) { manage() }
        button(column, R.string.ai_subscription_refresh) { refresh() }
        text(R.string.ai_subscription_terms, 13f)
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
        // Reopening after a Play purchase, cancellation or refund must show the verified server state.
        if (!busy) refresh()
    }

    override fun onDestroy() {
        super.onDestroy()
        executor.shutdownNow()
        billing?.endConnection()
        billing = null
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
        busy = value
        render()
    }

    private fun message(res: Int) {
        messageView.setText(res)
    }

    private fun render() {
        val current = status
        val active = current?.active == true
        val apple = current?.isApple == true
        // An Apple subscription blocks a second Google Play one until it ends; it is managed in the Apple account.
        val blockedByApple = apple && current?.blocksNewPurchase == true
        subscribeButton.isEnabled = !busy && current != null && !active && !pendingPurchase &&
            current.productId != null && !blockedByApple
        subscribeButton.visibility = if (active || blockedByApple) View.GONE else View.VISIBLE
        restoreButton.isEnabled = !busy && current?.productId != null
        manageButton.visibility = if (current?.manageUrl != null && current.state != "none") View.VISIBLE else View.GONE
        manageButton.setText(if (apple) R.string.ai_subscription_manage_apple else R.string.ai_subscription_manage)
        statusView.text = when {
            current == null -> getString(R.string.ai_subscription_status_loading)
            active && current.autoRenewing -> getString(R.string.ai_subscription_status_active, dateOf(current))
            active -> getString(R.string.ai_subscription_status_canceled, dateOf(current))
            current.state == "on_hold" && apple -> getString(R.string.ai_subscription_status_on_hold_apple)
            current.state == "on_hold" -> getString(R.string.ai_subscription_status_on_hold)
            current.state == "expired" || current.state == "revoked" ->
                getString(R.string.ai_subscription_status_expired)
            else -> getString(R.string.ai_subscription_status_none)
        }
        if (pendingPurchase && !active) message(R.string.ai_subscription_message_pending)
        else if (blockedByApple) message(R.string.ai_subscription_message_apple)
    }

    private fun dateOf(value: AiSubscriptionStatus): String =
        value.expiresAt?.take(10).orEmpty()

    private fun failure(reason: AiSubscriptionFailure) {
        message(
            when (reason) {
                AiSubscriptionFailure.AUTH_REQUIRED -> R.string.ai_subscription_error_session
                AiSubscriptionFailure.NOT_AVAILABLE -> R.string.ai_subscription_error_not_available
                AiSubscriptionFailure.NOT_VERIFIED -> R.string.ai_subscription_error_not_verified
                AiSubscriptionFailure.CONFLICT -> R.string.ai_subscription_error_conflict
                AiSubscriptionFailure.RATE_LIMITED -> R.string.ai_subscription_error_rate_limited
                AiSubscriptionFailure.OFFLINE -> R.string.ai_subscription_error_offline
                AiSubscriptionFailure.UNAVAILABLE -> R.string.ai_subscription_error_generic
            },
        )
    }

    private fun applyOutcome(outcome: AiSubscriptionOutcome, success: Int = R.string.ai_subscription_message_none) {
        ui {
            setBusy(false)
            if (outcome is AiSubscriptionOutcome.Success) {
                status = outcome.status
                if (outcome.status.active) pendingPurchase = false
                message(success)
            } else if (outcome is AiSubscriptionOutcome.Failure) {
                failure(outcome.reason)
            }
            render()
        }
    }

    private fun refresh() {
        setBusy(true)
        background { applyOutcome(client.status()) }
    }

    private fun manage() {
        val url = status?.manageUrl ?: return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: ActivityNotFoundException) {
            message(R.string.ai_subscription_error_manage)
        }
    }

    private fun subscribe() {
        val current = status ?: return
        val productId = current.productId ?: return
        val token = AccountSession.token() ?: return failure(AiSubscriptionFailure.AUTH_REQUIRED)
        val tag = billingAccountTag(token) ?: return failure(AiSubscriptionFailure.AUTH_REQUIRED)
        if (busy || current.active || pendingPurchase) return
        setBusy(true)
        withBilling { billingClient ->
            // A subscription that already exists in Play (for example after reinstalling) is restored, never bought twice.
            queryOurPurchases(billingClient, productId) { purchases ->
                when {
                    purchases == null -> ui { message(R.string.ai_subscription_error_billing); setBusy(false) }
                    purchases.isNotEmpty() -> handlePurchases(purchases, productId)
                    else -> queryProduct(billingClient, productId, tag)
                }
            }
        }
    }

    private fun restore() {
        val productId = status?.productId ?: return
        if (busy) return
        setBusy(true)
        message(R.string.ai_subscription_message_restoring)
        withBilling { billingClient ->
            queryOurPurchases(billingClient, productId) { purchases ->
                when {
                    purchases == null -> ui { message(R.string.ai_subscription_error_billing); setBusy(false) }
                    purchases.isEmpty() -> background {
                        applyOutcome(client.status(), R.string.ai_subscription_message_nothing_to_restore)
                    }
                    else -> handlePurchases(purchases, productId)
                }
            }
        }
    }

    private fun queryOurPurchases(
        billingClient: BillingClient,
        productId: String,
        onResult: (List<Purchase>?) -> Unit,
    ) {
        billingClient.queryPurchasesAsync(
            QueryPurchasesParams.newBuilder().setProductType(BillingClient.ProductType.SUBS).build(),
        ) { result, purchases ->
            onResult(
                if (result.responseCode == BillingClient.BillingResponseCode.OK) {
                    purchases.filter { it.products.contains(productId) }
                } else {
                    null
                },
            )
        }
    }

    private fun queryProduct(billingClient: BillingClient, productId: String, tag: String) {
        val query = QueryProductDetailsParams.newBuilder().setProductList(
            listOf(
                QueryProductDetailsParams.Product.newBuilder()
                    .setProductId(productId)
                    .setProductType(BillingClient.ProductType.SUBS)
                    .build(),
            ),
        ).build()
        billingClient.queryProductDetailsAsync(query) { result, details ->
            val product: ProductDetails? = details.productDetailsList.firstOrNull()
            if (result.responseCode != BillingClient.BillingResponseCode.OK || product == null) {
                ui { message(R.string.ai_subscription_error_billing); setBusy(false) }
                return@queryProductDetailsAsync
            }
            // Only a plain offer with exactly one 4.99 EUR monthly phase is shown: no hidden trial or intro price.
            val offer = product.subscriptionOfferDetails.orEmpty().firstOrNull { candidate ->
                val phases = candidate.pricingPhases.pricingPhaseList
                phases.size == 1 && AiSubscriptionPrice.isExpected(
                    phases[0].priceAmountMicros, phases[0].priceCurrencyCode, phases[0].billingPeriod,
                )
            }
            if (offer == null) {
                ui { message(R.string.ai_subscription_error_price); setBusy(false) }
            } else {
                val price = offer.pricingPhases.pricingPhaseList[0].formattedPrice
                ui { confirmAndLaunch(billingClient, product, offer.offerToken, price, tag) }
            }
        }
    }

    private fun confirmAndLaunch(
        billingClient: BillingClient,
        product: ProductDetails,
        offerToken: String,
        formattedPrice: String,
        tag: String,
    ) {
        AlertDialog.Builder(this)
            .setTitle(R.string.ai_subscription_confirm_title)
            .setMessage(getString(R.string.ai_subscription_confirm_message, formattedPrice))
            .setPositiveButton(R.string.ai_subscription_confirm_ok) { _, _ ->
                val flow = BillingFlowParams.newBuilder()
                    .setProductDetailsParamsList(
                        listOf(
                            BillingFlowParams.ProductDetailsParams.newBuilder()
                                .setProductDetails(product)
                                .setOfferToken(offerToken)
                                .build(),
                        ),
                    )
                    .setObfuscatedAccountId(tag)
                    .build()
                if (billingClient.launchBillingFlow(this, flow).responseCode != BillingClient.BillingResponseCode.OK) {
                    message(R.string.ai_subscription_error_billing)
                    setBusy(false)
                }
            }
            .setNegativeButton(R.string.ai_subscription_confirm_cancel) { _, _ -> cancelled() }
            .setOnCancelListener { cancelled() }
            .show()
    }

    private fun cancelled() {
        message(R.string.ai_subscription_message_cancelled)
        setBusy(false)
    }

    override fun onPurchasesUpdated(result: BillingResult, purchases: MutableList<Purchase>?) {
        val productId = status?.productId
        when (result.responseCode) {
            BillingClient.BillingResponseCode.OK ->
                if (productId == null) ui { setBusy(false) } else handlePurchases(purchases.orEmpty(), productId)
            BillingClient.BillingResponseCode.USER_CANCELED -> ui { cancelled() }
            BillingClient.BillingResponseCode.ITEM_ALREADY_OWNED -> ui { setBusy(false); restore() }
            else -> ui { message(R.string.ai_subscription_error_billing); setBusy(false) }
        }
    }

    private fun handlePurchases(purchases: List<Purchase>, productId: String) {
        val ours = purchases.filter { it.products.contains(productId) }
        val paid = ours.firstOrNull { it.purchaseState == Purchase.PurchaseState.PURCHASED }
        if (paid == null) {
            val pending = ours.any { it.purchaseState == Purchase.PurchaseState.PENDING }
            ui { pendingPurchase = pending }
            background {
                applyOutcome(client.status(),
                    if (pending) R.string.ai_subscription_message_pending
                    else R.string.ai_subscription_message_nothing_to_restore,
                )
            }
            return
        }
        ui { pendingPurchase = false; setBusy(true) }
        // The backend verifies the token with Google Play and acknowledges it; redeeming again is idempotent.
        background { applyOutcome(client.redeem(productId, paid.purchaseToken), R.string.ai_subscription_message_activated) }
    }

    private fun withBilling(block: (BillingClient) -> Unit) {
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
                    ui { message(R.string.ai_subscription_error_billing); setBusy(false) }
                }
            }

            override fun onBillingServiceDisconnected() = Unit
        })
    }
}
