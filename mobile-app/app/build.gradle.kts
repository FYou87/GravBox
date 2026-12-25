plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

fun computeSemverCode(versionName: String): Int {
    val clean = versionName.trim().removePrefix("v").removePrefix("V").substringBefore('-')
    val parts = clean.split('.').mapNotNull { it.takeWhile(Char::isDigit).toIntOrNull() }
    val major = parts.getOrElse(0) { 1 }.coerceIn(0, 99)
    val minor = parts.getOrElse(1) { 0 }.coerceIn(0, 99)
    val patch = parts.getOrElse(2) { 0 }.coerceIn(0, 99)
    return (major * 10000 + minor * 100 + patch).coerceAtLeast(3)
}

val resolvedVersionName = providers.gradleProperty("appVersionName")
    .map { it.trim().ifBlank { "1.1.0" } }
    .getOrElse("1.1.0")

val resolvedVersionCode = providers.gradleProperty("appVersionCode")
    .map { it.trim().toIntOrNull() ?: computeSemverCode(resolvedVersionName) }
    .getOrElse(computeSemverCode(resolvedVersionName))

val persistentKeystorePath = System.getenv("ANDROID_KEYSTORE_PATH")?.trim().orEmpty()
val persistentStorePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")?.trim().orEmpty()
val persistentKeyAlias = System.getenv("ANDROID_KEY_ALIAS")?.trim().orEmpty().ifBlank { "gravbox" }
val persistentKeyPassword = System.getenv("ANDROID_KEY_PASSWORD")?.trim().orEmpty()
    .ifBlank { persistentStorePassword }
val hasPersistentSigning = persistentKeystorePath.isNotEmpty() &&
    persistentStorePassword.isNotEmpty() &&
    file(persistentKeystorePath).isFile

android {
    namespace = "com.gravbox.mobile"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.gravbox.mobile"
        minSdk = 26
        targetSdk = 35
        versionCode = resolvedVersionCode
        versionName = resolvedVersionName

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    signingConfigs {
        if (hasPersistentSigning) {
            create("persistent") {
                storeFile = file(persistentKeystorePath)
                storePassword = persistentStorePassword
                keyAlias = persistentKeyAlias
                keyPassword = persistentKeyPassword
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            if (hasPersistentSigning) {
                signingConfig = signingConfigs.getByName("persistent")
            }
        }
        debug {
            isMinifyEnabled = false
            if (hasPersistentSigning) {
                signingConfig = signingConfigs.getByName("persistent")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        buildConfig = true
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

dependencies {
    implementation(project(":liquidglass"))

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")

    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
