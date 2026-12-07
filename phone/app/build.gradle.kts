import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The release key lives outside the project (~/.android-keys/), so it never travels with the files. Without it the
// release build is signed with the debug key: fine for trying, but it does not update an installed release.
val keyFile = File(System.getProperty("user.home"), ".android-keys/voiceconsole-keystore.properties")
val key = Properties().apply {
    if (keyFile.exists()) keyFile.inputStream().use { load(it) }
}

android {
    namespace = "store.themechanic.voiceconsole"
    compileSdk = 36
    buildToolsVersion = "37.0.0"

    defaultConfig {
        applicationId = "store.themechanic.voiceconsole"
        minSdk = 30
        targetSdk = 36
        versionCode = 48
        versionName = "0.25.5"
    }

    signingConfigs {
        create("release") {
            if (key.getProperty("storeFile") != null) {
                storeFile = File(key.getProperty("storeFile"))
                storePassword = key.getProperty("storePassword")
                keyAlias = key.getProperty("keyAlias")
                keyPassword = key.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            signingConfig = if (keyFile.exists()) signingConfigs.getByName("release") else signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // The screens live in assets/web/, uncompressed, so they load as they are.
    androidResources {
        noCompress += listOf("html", "js", "css", "mp4")
        localeFilters += listOf("en")
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity:1.9.3")
    // Named here because the code scanner's Play services bring Fragment 1.0.0, too old for registerForActivityResult:
    // a release build's lint stops on it.
    implementation("androidx.fragment:fragment:1.8.5")
    implementation("androidx.webkit:webkit:1.12.1")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    testImplementation("junit:junit:4.13.2")
}
