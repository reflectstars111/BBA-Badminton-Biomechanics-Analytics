plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "app.bba.replay"
    compileSdk = 36
    defaultConfig {
        applicationId = "app.bba.replay"
        minSdk = 26
        targetSdk = 36
        versionCode = 3
        versionName = "0.3.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    fun endpoint(property: String): String {
        val value = providers.gradleProperty(property).orElse("").get()
        require(value.isEmpty() || value.matches(Regex("""https://[A-Za-z0-9.-]+(?::[0-9]+)?/api/v1/"""))) {
            "$property must be an HTTPS URL ending in /api/v1/"
        }
        return "\"$value\""
    }
    buildTypes {
        release {
            buildConfigField("String", "REAL_API_URL", endpoint("bbaReleaseApiUrl"))
        }
        debug {
            applicationIdSuffix = ".debug"
            buildConfigField("String", "REAL_API_URL", endpoint("bbaTestApiUrl"))
            val host = providers.gradleProperty("bbaMockHost").orElse("127.0.0.1").get()
            require(host == "127.0.0.1" || host == "10.0.2.2")
            buildConfigField("String", "MOCK_API_URL", "\"http://$host:8787/api/v1/\"")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.material)
    implementation(libs.compose.icons)
    implementation(libs.compose.ui)
    implementation(libs.activity.compose)
    implementation(libs.lifecycle.runtime)
    implementation(libs.lifecycle.viewmodel)
    implementation(libs.navigation)
    implementation(libs.media.player)
    implementation(libs.media.view)
    implementation(libs.media.http)
    implementation(libs.retrofit)
    implementation(libs.converter)
    implementation(libs.moshi)
    implementation(libs.okhttp)
    testImplementation(libs.junit)
    testImplementation(libs.mockwebserver)
    androidTestImplementation(platform(libs.compose.bom))
    androidTestImplementation(libs.compose.test)
    androidTestImplementation(libs.test.junit)
    debugImplementation(libs.compose.test.manifest)
}

tasks.withType<Test>().configureEach {
    systemProperty("bba.fixtures", layout.projectDirectory.file("../../docs/mobile/fixtures.json").asFile.absolutePath)
}
