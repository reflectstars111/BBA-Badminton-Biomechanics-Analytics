buildscript {
    if (project.findProperty("android.experimental.enableScreenshotTest") == "true") {
        repositories {
            google()
            mavenCentral()
        }
        dependencies {
            classpath("com.android.compose.screenshot:com.android.compose.screenshot.gradle.plugin:0.0.1-alpha16")
        }
    }
}

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

val enablePreviews = providers.gradleProperty("android.experimental.enableScreenshotTest").orNull == "true"
if (enablePreviews) apply(plugin = "com.android.compose.screenshot")

abstract class PrepareDemoMedia : DefaultTask() {
    @get:InputFile
    abstract val media: RegularFileProperty

    @get:OutputDirectory
    abstract val assets: DirectoryProperty

    @TaskAction
    fun prepare() {
        media.get().asFile.copyTo(assets.file("report-demo/demo.mp4").get().asFile, overwrite = true)
    }
}

androidComponents.onVariants(androidComponents.selector().withBuildType("debug")) { variant ->
    val prepare = tasks.register<PrepareDemoMedia>("prepareDebugDemoMedia") {
        media.set(layout.projectDirectory.file("../../videos/demo.mp4"))
        assets.set(layout.buildDirectory.dir("generated/demoAssets/debug"))
    }
    variant.sources.assets?.addGeneratedSourceDirectory(prepare, PrepareDemoMedia::assets)
}

android {
    if (enablePreviews) experimentalProperties["android.experimental.enableScreenshotTest"] = true
    namespace = "app.bba.replay"
    compileSdk = 36
    defaultConfig {
        applicationId = "app.bba.replay"
        minSdk = 26
        targetSdk = 36
        versionCode = 22
        versionName = "0.9.4.1"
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
    if (enablePreviews) {
        add("screenshotTestImplementation", platform(libs.compose.bom))
        add("screenshotTestImplementation", "com.android.tools.screenshot:screenshot-validation-api:0.0.1-alpha16")
        add("screenshotTestImplementation", "androidx.compose.ui:ui-tooling")
    }
}

tasks.withType<Test>().configureEach {
    systemProperty("bba.fixtures", layout.projectDirectory.file("../../docs/mobile/fixtures.json").asFile.absolutePath)
}
