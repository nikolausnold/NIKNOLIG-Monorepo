package com.niknolig.defense

import android.app.AlertDialog
import android.content.Context
import android.os.Build
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import org.niknolig.devicelink.AppAreaClaim
import org.niknolig.devicelink.AppAreaClaimException
import org.niknolig.devicelink.DeviceLinkService
import org.niknolig.devicelink.HttpsTransport

/** Password input that is masked by default, with an eye button that reveals or hides the text. */
internal class PasswordField(
    context: Context,
    hintRes: Int,
    style: (EditText) -> Unit = {},
) : LinearLayout(context) {
    val input: EditText = EditText(context)
    private val toggle = ImageButton(context)
    private var visibleText = false

    init {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        input.apply {
            setHint(hintRes)
            setSingleLine()
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            style(this)
        }
        toggle.apply {
            id = R.id.login_password_toggle
            background = null
            setOnClickListener { setRevealed(!visibleText) }
        }
        addView(input, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(toggle, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        setRevealed(false)
    }

    fun setRevealed(revealed: Boolean) {
        visibleText = revealed
        val selection = input.selectionEnd
        input.inputType = InputType.TYPE_CLASS_TEXT or
            if (revealed) InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD else InputType.TYPE_TEXT_VARIATION_PASSWORD
        input.setSelection(selection.coerceIn(0, input.text.length))
        toggle.setImageResource(if (revealed) R.drawable.ic_visibility_off else R.drawable.ic_visibility)
        toggle.contentDescription = context.getString(
            if (revealed) R.string.password_hide else R.string.password_show,
        )
    }

    override fun onDetachedFromWindow() {
        setRevealed(false)
        super.onDetachedFromWindow()
    }
}

/** Dialog windows are separate from the activity window, so the screenshot protection is set on them too. */
internal fun AlertDialog.Builder.showSecure(): AlertDialog = create().also {
    it.window?.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
    it.show()
}

/** One mapping from sign-in outcome to the message shown; server answers and real connectivity loss stay apart. */
internal fun AccountSignInResult.messageResource(): Int = when (this) {
    is AccountSignInResult.Success -> R.string.account_signin_success
    AccountSignInResult.NotConfigured -> R.string.device_link_error_account_not_configured
    AccountSignInResult.InvalidCredentials -> R.string.device_link_error_credentials
    AccountSignInResult.EmailNotConfirmed -> R.string.account_error_email_unconfirmed
    AccountSignInResult.RateLimited -> R.string.device_link_error_rate_limited
    AccountSignInResult.ServerError -> R.string.account_error_server
    AccountSignInResult.TlsError -> R.string.account_error_tls
    AccountSignInResult.TimedOut -> R.string.device_link_error_timeout
    AccountSignInResult.NetworkError -> R.string.device_link_error_offline
    AccountSignInResult.Failed -> R.string.device_link_error_generic
    AccountSignInResult.SignedUp -> R.string.login_register_done
    AccountSignInResult.ConfirmationResent -> R.string.login_resend_done
    AccountSignInResult.RecoverySent -> R.string.login_recover_done
    AccountSignInResult.WeakPassword -> R.string.account_error_weak_password
    AccountSignInResult.InvalidEmail -> R.string.account_error_invalid_email
    AccountSignInResult.AlreadyRegistered -> R.string.account_error_already_registered
    AccountSignInResult.EmailChangeRequested -> R.string.account_email_change_requested
    AccountSignInResult.PasswordChanged -> R.string.account_password_changed
    AccountSignInResult.SamePassword -> R.string.account_error_same_password
    AccountSignInResult.ConfigRejected -> R.string.account_error_config_rejected
}

/**
 * Why a freshly issued token cannot be used by this app (account of the other project, missing app_area claim),
 * or null when it is usable. Lets the sign-in say what is wrong instead of a generic failure.
 */
internal fun accountTokenRejection(token: String, nowSeconds: Long = System.currentTimeMillis() / 1000): Int? =
    try {
        AppAreaClaim.require(token, DeviceLinkProfile.APP_AREA, nowSeconds)
        null
    } catch (error: AppAreaClaimException) {
        error.deviceLinkMessage()
    } catch (_: RuntimeException) {
        R.string.device_link_error_generic
    }

internal const val MIN_PASSWORD_LENGTH = 8

/** Client-side registration checks that save a round trip; the account service stays authoritative. */
internal fun registrationInputError(email: String, password: String, confirmation: String): Int? = when {
    email.isBlank() || password.isEmpty() -> R.string.device_link_error_credentials_missing
    !email.trim().matches(Regex("[^@\\s]+@[^@\\s]+\\.[^@\\s]+")) -> R.string.account_error_invalid_email
    password.length < MIN_PASSWORD_LENGTH -> R.string.login_password_too_short
    password != confirmation -> R.string.login_password_mismatch
    else -> null
}

internal object DeviceRegistration {
    /**
     * Registers this installation with the backend after a successful sign-in. The token is used once and never
     * stored; exceptions surface through [deviceLinkMessage].
     */
    fun ensureRegistered(context: Context, token: String): Boolean {
        val backend = BuildConfig.BACKEND_BASE_URL
        if (!deviceLinkGate().isOpen || !backend.startsWith("https://", ignoreCase = true)) return false
        val store = PrefsLinkStateStore(context, DeviceLinkProfile.STATE_KEY_ALIAS)
        val service = DeviceLinkService(
            deviceLinkGate(),
            HttpsTransport(backend),
            DeviceKeys.open(context, DeviceLinkProfile.DEVICE_KEY_ALIAS),
            store,
        )
        if (service.isRegistered) return true
        AppAreaClaim.require(token, DeviceLinkProfile.APP_AREA, System.currentTimeMillis() / 1000)
        service.register(token, DeviceLinkProfile.APP_AREA, store.installationId(), deviceName())
        return true
    }

    private fun deviceName(): String =
        "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(64).filter { it >= ' ' && it != '\u007f' }.ifEmpty { "Android" }
}
