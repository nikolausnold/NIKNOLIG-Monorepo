import java.net.InetAddress
import java.net.URI
import java.util.Base64

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

dependencies {
    implementation(project(":electro-engel-core"))
    implementation(project(":support-core"))
    implementation(project(":device-link-core"))
    implementation("com.android.billingclient:billing:9.1.0")
    implementation("com.google.zxing:core:3.5.4")
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    implementation("com.google.firebase:firebase-messaging:26.0.2")
    implementation("androidx.work:work-runtime:2.10.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20260814")
}

// Existing production API origin; overridable for staging. Contains no secret.
val productionBackendUrl = "https://api.niknolig.com"

val backendBaseUrl = providers.gradleProperty("niknoligDefenseBackendUrl")
    .orElse(providers.environmentVariable("NIKNOLIG_DEFENSE_BACKEND_URL"))
    .orNull
    ?.trim()
    ?.takeIf { it.isNotEmpty() }
    ?: productionBackendUrl
val debugBackendBaseUrl = providers.gradleProperty("niknoligDefenseDebugBackendUrl")
    .orNull
    ?.trim()
    .orEmpty()

fun validateBackendBaseUrl(value: String, allowLoopback: Boolean = false) {
    if (value.isEmpty()) return
    val uri = runCatching { URI(value) }.getOrNull()
        ?: error("NIKNOLIG Defense backend URL must be an absolute HTTPS origin.")
    val host = uri.host?.lowercase()?.trimEnd('.')
        ?: error("NIKNOLIG Defense backend URL must include a hostname.")
    require(uri.scheme.equals("https", ignoreCase = true) &&
        uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
        uri.path in listOf("", "/") && (uri.port == -1 || uri.port in 1..65535)
    ) { "NIKNOLIG Defense backend URL must be an HTTPS origin without credentials, path, query, or fragment." }
    val validHost = if (allowLoopback) {
        host == "127.0.0.1"
    } else {
        host != "localhost" && !host.endsWith(".localhost") &&
            !isLoopbackOrUnspecifiedAddress(host)
    }
    require(validHost && host != "backend.invalid" && !host.endsWith(".invalid")) {
        "NIKNOLIG Defense backend URL must not use a placeholder or loopback host."
    }
}

fun isLoopbackOrUnspecifiedAddress(host: String): Boolean {
    if (!host.contains(':') && !host.matches(Regex("[0-9.]+"))) return false
    return runCatching {
        val address = InetAddress.getByName(host)
        address.isLoopbackAddress || address.isAnyLocalAddress
    }.getOrDefault(true)
}

validateBackendBaseUrl(backendBaseUrl)
validateBackendBaseUrl(debugBackendBaseUrl, allowLoopback = true)

// The device link is enabled by default; set deviceLinkP0Approved=false to build with it closed.
val deviceLinkP0Approved = (providers.gradleProperty("deviceLinkP0Approved")
    .orElse(providers.environmentVariable("NIKNOLIG_DEVICE_LINK_P0_APPROVED"))
    .orNull?.trim() != "false")

fun optionalSetting(property: String, environment: String): String =
    providers.gradleProperty(property).orElse(providers.environmentVariable(environment)).orNull?.trim().orEmpty()

val accountAuthUrl = optionalSetting("niknoligDefenseAccountAuthUrl", "NIKNOLIG_DEFENSE_ACCOUNT_AUTH_URL")
val accountAuthKey = optionalSetting("niknoligDefenseAccountAuthKey", "NIKNOLIG_DEFENSE_ACCOUNT_AUTH_KEY")
// Debug-only emulator smoke test: the fake account server runs on https://localhost:<port>. Never allowed for release.
val authEmulatorProbe = optionalSetting("niknoligAuthEmulatorProbe", "NIKNOLIG_AUTH_EMULATOR_PROBE") == "true"
val requireAuthConfig = optionalSetting("niknoligRequireAuthConfig", "NIKNOLIG_REQUIRE_AUTH_CONFIG") == "true"

/** Only the public client key of this app's own Supabase project may be embedded; administrative keys never. */
fun validatePublicAuthConfig(url: String, key: String, emulatorProbe: Boolean = false) {
    require(url.isEmpty() == key.isEmpty()) {
        "Account auth URL and key must be set together from the same project."
    }
    if (url.isEmpty()) return
    val uri = runCatching { URI(url) }.getOrNull() ?: error("Account auth URL must be an absolute HTTPS origin.")
    val host = uri.host?.lowercase()?.trimEnd('.')
    if (emulatorProbe) {
        require(uri.scheme.equals("https", ignoreCase = true) && host == "localhost" && uri.port in 1..65535 &&
            uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null && uri.path in listOf("", "/")
        ) { "The emulator probe auth URL must be https://localhost:<port> without credentials, path, query or fragment." }
        require(key.isNotEmpty() && key.none { it == '"' || it == '\\' || it.isWhitespace() || it.isISOControl() }) {
            "Invalid account auth key."
        }
        return
    }
    require(uri.scheme.equals("https", ignoreCase = true) && host != null && host.endsWith(".supabase.co") &&
        uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null &&
        uri.path in listOf("", "/") && uri.port == -1
    ) { "Account auth URL must be the https://<project>.supabase.co origin without credentials, path, query or fragment." }
    require(key.none { it == '"' || it == '\\' || it.isWhitespace() || it.isISOControl() }) { "Invalid account auth key." }
    val publicKey = key.startsWith("sb_publishable_") || run {
        val parts = key.split('.')
        parts.size == 3 && runCatching {
            val claims = String(Base64.getUrlDecoder().decode(parts[1]), Charsets.UTF_8)
            Regex("\"role\"\\s*:\\s*\"([^\"]+)\"").find(claims)?.groupValues?.get(1) == "anon"
        }.getOrDefault(false)
    }
    require(publicKey) {
        "Account auth key must be the public Supabase anon/publishable key; secret, service-role and provider keys must never be embedded."
    }
}

validatePublicAuthConfig(accountAuthUrl, accountAuthKey, authEmulatorProbe)

// Public client identifiers of this app's own Firebase project (never a service account). All four are set together
// or none; without them the app builds, shows "push not configured" and keeps working through periodic sync.
val firebaseProjectId = optionalSetting("niknoligDefenseFirebaseProjectId", "NIKNOLIG_DEFENSE_FIREBASE_PROJECT_ID")
val firebaseAppId = optionalSetting("niknoligDefenseFirebaseAppId", "NIKNOLIG_DEFENSE_FIREBASE_APP_ID")
val firebaseApiKey = optionalSetting("niknoligDefenseFirebaseApiKey", "NIKNOLIG_DEFENSE_FIREBASE_API_KEY")
val firebaseSenderId = optionalSetting("niknoligDefenseFirebaseSenderId", "NIKNOLIG_DEFENSE_FIREBASE_SENDER_ID")

fun validateFirebaseConfig(projectId: String, appId: String, apiKey: String, senderId: String, otherProjectId: String) {
    val values = listOf(projectId, appId, apiKey, senderId)
    if (values.all { it.isEmpty() }) return
    require(values.none { it.isEmpty() }) {
        "Firebase project id, app id, API key and sender id must be set together from the same project."
    }
    require(projectId.matches(Regex("[a-z][a-z0-9-]{3,28}[a-z0-9]"))) { "Invalid Firebase project id." }
    require(senderId.matches(Regex("[0-9]{6,20}"))) { "Invalid Firebase sender id." }
    require(appId.matches(Regex("1:$senderId:android:[0-9a-f]{8,64}"))) {
        "Firebase app id must be an Android app id of the same project (1:<sender id>:android:<hash>)."
    }
    require(apiKey.matches(Regex("AIza[0-9A-Za-z_-]{35}"))) {
        "Firebase API key must be the public Android API key; service accounts and private keys must never be embedded."
    }
    require(projectId != otherProjectId) { "NIKNOLIG and NIKNOLIG Defense must use separate Firebase projects." }
}

validateFirebaseConfig(
    firebaseProjectId, firebaseAppId, firebaseApiKey, firebaseSenderId,
    System.getenv("NIKNOLIG_FIREBASE_PROJECT_ID").orEmpty().trim(),
)

val playProductId = optionalSetting("niknoligDefensePlayProductId", "NIKNOLIG_DEFENSE_PLAY_PRODUCT_ID")
    .ifEmpty { "defense_unlock" }
require(playProductId.matches(Regex("[a-z0-9_.]{1,100}"))) { "Invalid Play product id." }

val updateVersionCode = providers.environmentVariable("NIKNOLIG_VERSION_CODE").orNull?.let {
    val code = requireNotNull(it.toIntOrNull()) { "Invalid NIKNOLIG_VERSION_CODE" }
    require(code in 2..2100000000) { "Invalid NIKNOLIG_VERSION_CODE" }
    code
}

val releaseStoreFile = System.getenv("NIKNOLIG_DEFENSE_RELEASE_STORE_FILE")
val releaseStorePassword = System.getenv("NIKNOLIG_DEFENSE_RELEASE_STORE_PASSWORD")
val releaseKeyAlias = System.getenv("NIKNOLIG_DEFENSE_RELEASE_KEY_ALIAS")
val releaseKeyPassword = System.getenv("NIKNOLIG_DEFENSE_RELEASE_KEY_PASSWORD")
val releaseSigningConfigured = listOf(
    releaseStoreFile,
    releaseStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
).all { !it.isNullOrBlank() }

android {
    namespace = "com.niknolig.defense"
    compileSdk = 37
    buildToolsVersion = "35.0.0"

    buildFeatures {
        buildConfig = true
    }

    signingConfigs {
        if (releaseSigningConfigured) {
            create("release") {
                storeFile = file(releaseStoreFile!!)
                storeType = "PKCS12"
                storePassword = releaseStorePassword!!
                keyAlias = releaseKeyAlias!!
                keyPassword = releaseKeyPassword!!
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.niknolig.defense"
        minSdk = 26
        targetSdk = 37
        versionCode = updateVersionCode ?: 1
        versionName = updateVersionCode?.let { "0.1.$it" } ?: "0.1.0"
        buildConfigField("String", "BACKEND_BASE_URL", "\"$backendBaseUrl\"")
        buildConfigField("boolean", "DEVICE_LINK_P0_APPROVED", deviceLinkP0Approved.toString())
        buildConfigField("String", "PLAY_PRODUCT_ID", "\"$playProductId\"")
        buildConfigField("String", "ACCOUNT_AUTH_URL", "\"$accountAuthUrl\"")
        buildConfigField("String", "ACCOUNT_AUTH_KEY", "\"$accountAuthKey\"")
        buildConfigField("String", "FIREBASE_PROJECT_ID", "\"$firebaseProjectId\"")
        buildConfigField("String", "FIREBASE_APP_ID", "\"$firebaseAppId\"")
        buildConfigField("String", "FIREBASE_API_KEY", "\"$firebaseApiKey\"")
        buildConfigField("String", "FIREBASE_SENDER_ID", "\"$firebaseSenderId\"")
    }

    buildTypes {
        getByName("debug") {
            if (debugBackendBaseUrl.isNotEmpty()) {
                buildConfigField("String", "BACKEND_BASE_URL", "\"$debugBackendBaseUrl\"")
            }
        }
        getByName("release") {
            if (releaseSigningConfigured) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }
}

val verifyReleaseBackendUrl = tasks.register("verifyReleaseBackendUrl") {
    doLast {
        require(backendBaseUrl.isNotEmpty()) {
            "Set NIKNOLIG_DEFENSE_BACKEND_URL or -PniknoligDefenseBackendUrl to the approved HTTPS backend origin before building a release."
        }
    }
}

// Release builds always need the account service; CI sets NIKNOLIG_REQUIRE_AUTH_CONFIG=true so debug APKs do too.
val verifyAuthConfig = tasks.register("verifyAuthConfig") {
    val configured = accountAuthUrl.isNotEmpty() && accountAuthKey.isNotEmpty()
    doLast {
        require(configured) {
            "Missing account configuration: set NIKNOLIG_DEFENSE_ACCOUNT_AUTH_URL and NIKNOLIG_DEFENSE_ACCOUNT_AUTH_KEY to this app's public Supabase URL and anon key; the APK would otherwise be unusable."
        }
    }
}

val verifyNoEmulatorProbe = tasks.register("verifyNoEmulatorProbe") {
    val probe = authEmulatorProbe
    doLast { require(!probe) { "niknoligAuthEmulatorProbe is for debug emulator builds only and must never reach a release." } }
}

tasks.configureEach {
    if (name in setOf("preReleaseBuild", "assembleRelease", "bundleRelease", "installRelease")) {
        dependsOn(verifyNoEmulatorProbe)
        dependsOn(verifyReleaseBackendUrl)
        dependsOn(verifyAuthConfig)
    }
    if (requireAuthConfig && name == "preDebugBuild") {
        dependsOn(verifyAuthConfig)
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}
