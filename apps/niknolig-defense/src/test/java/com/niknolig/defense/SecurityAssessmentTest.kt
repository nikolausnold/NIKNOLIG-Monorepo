package com.niknolig.defense

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Test

class SecurityAssessmentTest {
    @Test
    fun reportsOnlyFindingsSupportedByDeviceFacts() {
        val facts = SecurityFacts(
            androidRelease = "15",
            sdkLevel = 35,
            securityPatch = "2026-10-05",
            secureScreenLock = false,
            debuggableBuild = true,
        )

        assertEquals(
            listOf(
                SecurityFinding.NO_SECURE_SCREEN_LOCK,
                SecurityFinding.DEBUGGABLE_BUILD,
            ),
            SecurityAssessment.findings(facts, LocalDate.parse("2026-10-05")),
        )
    }

    @Test
    fun representsMissingInformationAsUnknownRatherThanSafe() {
        val facts = SecurityFacts(
            androidRelease = null,
            sdkLevel = null,
            securityPatch = null,
            secureScreenLock = null,
            debuggableBuild = null,
        )

        assertEquals(
            listOf(
                SecurityFinding.SCREEN_LOCK_STATE_UNKNOWN,
                SecurityFinding.BUILD_STATE_UNKNOWN,
                SecurityFinding.SECURITY_PATCH_UNKNOWN,
            ),
            SecurityAssessment.findings(facts),
        )
    }

    @Test
    fun reportsNoFindingsOnlyWhenEachAvailableSignalHasNoFinding() {
        val facts = SecurityFacts(
            androidRelease = "15",
            sdkLevel = 35,
            securityPatch = "2026-10-05",
            secureScreenLock = true,
            debuggableBuild = false,
        )

        assertEquals(emptyList<SecurityFinding>(), SecurityAssessment.findings(facts, LocalDate.parse("2026-10-05")))
    }

    @Test
    fun reportsMeasuredDeviceRisksOnlyWhenPositivelyDetected() {
        val facts = SecurityFacts(
            androidRelease = "15",
            sdkLevel = 35,
            securityPatch = "2024-01-05",
            secureScreenLock = true,
            debuggableBuild = false,
            adbEnabled = true,
            testKeysBuild = false,
            suBinaryPresent = true,
        )

        assertEquals(
            listOf(
                SecurityFinding.SECURITY_PATCH_OUTDATED,
                SecurityFinding.USB_DEBUGGING_ENABLED,
                SecurityFinding.SU_BINARY_PRESENT,
            ),
            SecurityAssessment.findings(facts, LocalDate.parse("2026-10-05")),
        )
    }

    @Test
    fun reportsEachNewMeasuredRiskAsADeviceStatusWarning() {
        listOf(
            SecurityFinding.SECURITY_PATCH_OUTDATED,
            SecurityFinding.USB_DEBUGGING_ENABLED,
            SecurityFinding.TEST_KEYS_BUILD,
            SecurityFinding.SU_BINARY_PRESENT,
        ).forEach { finding ->
            assertEquals(
                "warning" to "Lokale Diagnose: 1 Sicherheitshinweis(e)",
                DeviceLinkProfile.statusReport(listOf(finding)),
            )
        }
    }

    @Test
    fun considersPatchAgeByCalendarMonthsAcrossLeapYear() {
        val facts = SecurityFacts(
            androidRelease = "15",
            sdkLevel = 35,
            securityPatch = "2023-03-05",
            secureScreenLock = true,
            debuggableBuild = false,
        )

        assertEquals(
            emptyList<SecurityFinding>(),
            SecurityAssessment.findings(facts, LocalDate.parse("2024-03-05")),
        )
        assertEquals(
            listOf(SecurityFinding.SECURITY_PATCH_OUTDATED),
            SecurityAssessment.findings(facts, LocalDate.parse("2024-03-06")),
        )
    }
}
