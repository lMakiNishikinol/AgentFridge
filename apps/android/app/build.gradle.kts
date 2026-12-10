plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
}

android {
    namespace = "fridge.android"
    compileSdk = 35
    defaultConfig {
        applicationId = "fridge.android"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1-m0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    // 调试构建用 BuildConfig.DEBUG 区分：测试后端只开 80 时允许明文 HTTP。
    buildFeatures { buildConfig = true }
}

dependencies {
    implementation(project(":edge-core"))
    implementation("androidx.activity:activity:1.10.1")
    implementation("androidx.lifecycle:lifecycle-service:2.8.7")
    implementation("androidx.camera:camera-camera2:1.4.2")
    implementation("androidx.camera:camera-lifecycle:1.4.2")
    implementation("androidx.camera:camera-video:1.4.2")
    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.21.0")
}
