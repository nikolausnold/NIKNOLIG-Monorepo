package com.niknolig.defense

internal data class SecurityFacts(
    val androidRelease: String?,
    val sdkLevel: Int?,
    val securityPatch: String?,
    val secureScreenLock: Boolean?,
    val debuggableBuild: Boolean?,
    val securityPatchAgeDays: Long? = null,
    val adbEnabled: Boolean? = null,
    val testKeysBuild: Boolean? = null,
    val suBinaryPresent: Boolean? = null,
)

internal enum class SecurityFinding {
    NO_SECURE_SCREEN_LOCK,
    SCREEN_LOCK_STATE_UNKNOWN,
    DEBUGGABLE_BUILD,
    BUILD_STATE_UNKNOWN,
    SECURITY_PATCH_UNKNOWN,
    SECURITY_PATCH_OUTDATED,
    USB_DEBUGGING_ENABLED,
    TEST_KEYS_BUILD,
    SU_BINARY_PRESENT,
}

private const val MAX_PATCH_AGE_DAYS = 365L

internal object SecurityAssessment {
    fun findings(facts: SecurityFacts): List<SecurityFinding> = buildList {
        when (facts.secureScreenLock) {
            false -> add(SecurityFinding.NO_SECURE_SCREEN_LOCK)
            null -> add(SecurityFinding.SCREEN_LOCK_STATE_UNKNOWN)
            true -> Unit
        }
        when (facts.debuggableBuild) {
            true -> add(SecurityFinding.DEBUGGABLE_BUILD)
            null -> add(SecurityFinding.BUILD_STATE_UNKNOWN)
            false -> Unit
        }
        if (facts.securityPatch.isNullOrBlank()) {
            add(SecurityFinding.SECURITY_PATCH_UNKNOWN)
        } else if ((facts.securityPatchAgeDays ?: 0L) > MAX_PATCH_AGE_DAYS) {
            add(SecurityFinding.SECURITY_PATCH_OUTDATED)
        }
        if (facts.adbEnabled == true) add(SecurityFinding.USB_DEBUGGING_ENABLED)
        if (facts.testKeysBuild == true) add(SecurityFinding.TEST_KEYS_BUILD)
        if (facts.suBinaryPresent == true) add(SecurityFinding.SU_BINARY_PRESENT)
    }
}
