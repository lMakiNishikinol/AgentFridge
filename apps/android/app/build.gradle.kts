plugins {
    id("com.android.application") version "8.9.2"
    id("org.jetbrains.kotlin.android") version "2.1.20"
}

// 预填的服务端地址与设备令牌由构建参数注入，源码默认空值，避免把个人部署信息带进仓库：
//   gradle -PafDefaultEndpoint=http://<SERVER_HOST>/api/v1/food-events -PafDefaultToken=<TOKEN> :app:assembleDebug
val defaultEndpoint = (project.findProperty("afDefaultEndpoint") as String?) ?: ""
val defaultToken = (project.findProperty("afDefaultToken") as String?) ?: ""

android {
    namespace = "fridge.android"
    compileSdk = 35
    defaultConfig {
        applicationId = "fridge.android"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1-m0"
        buildConfigField("String", "DEFAULT_ENDPOINT", "\"$defaultEndpoint\"")
        buildConfigField("String", "DEFAULT_TOKEN", "\"$defaultToken\"")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    // 首次启动要把随包的 ONNX 模型捞出来，构建需要 BuildConfig。
    buildFeatures { buildConfig = true }
    // 调试构建允许明文 HTTP，方便对着只开 80 端口的测试后端联调；正式构建仍强制 HTTPS。
    buildTypes {
        debug { manifestPlaceholders["cleartextTraffic"] = "true" }
        release { manifestPlaceholders["cleartextTraffic"] = "false" }
    }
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
