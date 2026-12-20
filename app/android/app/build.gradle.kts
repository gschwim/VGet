import java.io.FileInputStream
import java.util.Properties
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val keystoreProperties = Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
if (keystorePropertiesFile.exists()) {
    FileInputStream(keystorePropertiesFile).use { keystoreProperties.load(it) }
}

fun nonBlank(value: String?): String? = value?.trim()?.takeIf { it.isNotEmpty() }

fun envOrProperty(envName: String, propertyName: String): String? {
    return nonBlank(System.getenv(envName)) ?: nonBlank(keystoreProperties.getProperty(propertyName))
}

val releaseStoreFilePath = envOrProperty("ANDROID_KEYSTORE_PATH", "storeFile")
val releaseStorePassword = envOrProperty("ANDROID_KEYSTORE_PASSWORD", "storePassword")
val releaseKeyAlias = envOrProperty("ANDROID_KEY_ALIAS", "keyAlias")
val releaseKeyPassword = envOrProperty("ANDROID_KEY_PASSWORD", "keyPassword")

val releaseSigningValues = listOf(
    releaseStoreFilePath,
    releaseStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
)
val releaseSigningProvidedCount = releaseSigningValues.count { it != null }
val hasReleaseSigning = releaseSigningProvidedCount == releaseSigningValues.size

if (releaseSigningProvidedCount in 1 until releaseSigningValues.size) {
    throw GradleException(
        "Incomplete Android release signing credentials. Provide ANDROID_KEYSTORE_PATH, " +
            "ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS, and ANDROID_KEY_PASSWORD, or a complete " +
            "app/android/key.properties with storeFile, storePassword, keyAlias, and keyPassword.",
    )
}

android {
    namespace = "co.vget.vget"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        // TODO: Specify your own unique Application ID (https://developer.android.com/studio/build/application-id.html).
        applicationId = "co.vget.vget"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                // PKCS12 (.p12) keystores are handled natively by Gradle/Java.
                storeFile = file(releaseStoreFilePath!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        release {
            signingConfig = if (hasReleaseSigning) {
                signingConfigs.getByName("release")
            } else {
                // Keep `flutter run --release` working when no release credentials are configured.
                signingConfigs.getByName("debug")
            }
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
