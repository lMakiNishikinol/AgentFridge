package fridge.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.graphics.Bitmap
import android.hardware.camera2.CameraCharacteristics
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import androidx.camera.core.CameraSelector
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import fridge.edge.PassageTracker
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedWriter
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class CaptureService : LifecycleService() {
    companion object {
        const val START = "fridge.android.START"
        const val STOP = "fridge.android.STOP"
        const val SAMPLE = "fridge.android.SAMPLE"
        const val RECORD_VIDEO = "record_video"
        const val START_DELIVERY = "fridge.android.START_DELIVERY"
        const val STOP_DELIVERY = "fridge.android.STOP_DELIVERY"
        const val DELIVERY_ENDPOINT = "delivery_endpoint"
        const val DELIVERY_TOKEN = "delivery_token"
        private const val CHANNEL = "edge_capture"
        @Volatile var active = false
            private set
        @Volatile var status = "相机未启动"
            private set
        @Volatile var deliveryStatus = "自动发送未开启"
            private set
    }

    private val analysisWorker = Executors.newSingleThreadExecutor()
    private val deliveryWorker = Executors.newSingleThreadScheduledExecutor()
    @Volatile private var deliveryCredentials: DeviceUploader.Credentials? = null
    private var deliveryTask: ScheduledFuture<*>? = null
    private val samplePending = AtomicBoolean()
    private lateinit var folder: File
    private var provider: ProcessCameraProvider? = null
    private var recording: Recording? = null
    private var stopping = false
    @Volatile private var recordingLive = false
    private var received = 0L
    private var duringRecording = 0L
    private var firstTimestamp = -1L
    private var lastTimestamp = -1L
    private var maxGap = 0L
    private var invalidTimestamps = 0L
    private var sampleError: String? = null
    private var analysisLog: BufferedWriter? = null
    private var livePassages: LivePassages? = null
    private var outbox: EventOutbox? = null
    private var liveError: String? = null
    private var liveEventCount = 0
    private var inferenceAttempts = 0L
    private var inferenceFailures = 0L
    private var inferenceBudgetSkips = 0L
    private var inferenceThermalSkips = 0L
    private var inferenceCostNs = 0L
    private var inferencePeakNs = 0L
    private var lastInferenceNs = 0L
    private var lastThermalReadNs = -1L
    private var thermalStatus = 0
    private var peakThermalStatus = 0
    private var liveRate = "正常频率"
    private var liveInitAttempted = false
    private var clockOffsetNs = 0L
    private lateinit var calibration: DoorCalibration
    private var recordVideo = true
    private val recordingClock = JSONArray()
    private var previousClockSample = -1L
    private var cameraTimestampSource: String? = null
    private var startingBattery: Int? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        when (intent?.action) {
            START -> if (!active) runCatching {
                recordVideo = intent?.getBooleanExtra(RECORD_VIDEO, true) ?: true
                begin()
            }.onFailure { fail("无法启动相机服务：${it.message}") }
            SAMPLE -> if (active && !stopping) samplePending.set(true)
            STOP -> if (active) stopCapture()
            START_DELIVERY -> if (active && !stopping) {
                val endpoint = intent?.getStringExtra(DELIVERY_ENDPOINT).orEmpty()
                val token = intent?.getStringExtra(DELIVERY_TOKEN).orEmpty()
                runCatching { startDelivery(DeviceUploader.Credentials(endpoint, token)) }
                    .onFailure { deliveryStatus = "请检查 HTTPS 地址与设备令牌格式" }
            }
            STOP_DELIVERY -> stopDelivery()
        }
        if (!active) stopSelf(startId)
        return START_NOT_STICKY
    }

    private fun startDelivery(credentials: DeviceUploader.Credentials) {
        stopDelivery()
        deliveryCredentials = credentials
        deliveryStatus = "自动发送已开启"
        var firstAttempt = true
        deliveryTask = deliveryWorker.scheduleWithFixedDelay({
            if (deliveryCredentials !== credentials) return@scheduleWithFixedDelay
            val outcome = runCatching {
                DeviceUploader.sendDue(this, credentials, resumeAuthorization = firstAttempt) {
                    deliveryCredentials === credentials
                }
            }.getOrElse { DeviceUploader.Delivery("自动发送已暂停，请检查设备状态", paused = true) }
            if (deliveryCredentials === credentials) {
                deliveryStatus = outcome.message
                if (!outcome.busy) firstAttempt = false
                if (outcome.paused) {
                    ContextCompat.getMainExecutor(this).execute {
                        if (deliveryCredentials === credentials) stopDelivery(outcome.message)
                    }
                }
            }
        }, 0, 5, TimeUnit.SECONDS)
    }

    private fun stopDelivery(message: String = "自动发送未开启") {
        deliveryCredentials = null
        deliveryTask?.cancel(false)
        deliveryTask = null
        deliveryStatus = message
    }

    @androidx.annotation.OptIn(ExperimentalCamera2Interop::class)
    private fun begin() {
        val manager = requireNotNull(getSystemService(NotificationManager::class.java))
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "门区相机", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        startForeground(1, Notification.Builder(this, CHANNEL)
            .setContentTitle(if (recordVideo) "AgentFridge 正在分析与录像" else "AgentFridge 正在分析")
            .setSmallIcon(android.R.drawable.ic_menu_camera).setContentIntent(open).build())
        active = true
        calibration = DoorCalibration.load(this)
        startingBattery = batteryPercent()
        status = "正在打开后置相机"
        folder = File(filesDir, "sessions/${UUID.randomUUID()}")
        if (!folder.mkdirs()) {
            fail("无法建立会话目录")
            return
        }
        val main = ContextCompat.getMainExecutor(this)
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            if (!stopping) runCatching {
                analysisLog = File(folder, "analysis-frames.csv").bufferedWriter().apply {
                    write("frame,camera_timestamp_ns,during_recording,width,height,rotation_degrees\n")
                }
                val camera = future.get()
                provider = camera
                val analysis = ImageAnalysis.Builder().setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .build().also { it.setAnalyzer(analysisWorker, ::analyze) }
                if (!recordVideo) {
                    camera.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, analysis)
                    return@runCatching
                }
                // 模拟器/部分外接相机的流配置里没有 SD(720x480)，QualitySelector.from(SD) 会直接抛
                // "Unable to find supported quality"。按 SD→HD→FHD 顺序取第一个受支持的档位。
                val quality = QualitySelector.fromOrderedList(
                    listOf(Quality.SD, Quality.HD, Quality.FHD),
                    FallbackStrategy.lowerQualityOrHigherThan(Quality.SD),
                )
                val recorder = Recorder.Builder().setQualitySelector(quality).build()
                val capture = VideoCapture.withOutput(recorder)
                val bound = camera.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, analysis, capture)
                val timestampSource = Camera2CameraInfo.from(bound.cameraInfo)
                    .getCameraCharacteristic(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE)
                cameraTimestampSource = when (timestampSource) {
                    CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME -> "elapsed_realtime"
                    CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_UNKNOWN -> "unknown"
                    else -> null
                }
                val options = FileOutputOptions.Builder(File(folder, "camera.mp4")).build()
                recording = recorder.prepareRecording(this, options).start(main, ::onVideoEvent)
            }.onFailure { fail("相机或并行会话启动失败：${it.message}") }
        }, main)
    }

    private fun analyze(image: ImageProxy) {
        try {
            val time = image.imageInfo.timestamp
            received++
            if (time <= lastTimestamp) {
                invalidTimestamps++
                return
            }
            if (firstTimestamp < 0) firstTimestamp = time
            if (lastTimestamp >= 0) maxGap = maxOf(maxGap, time - lastTimestamp)
            lastTimestamp = time
            val whileRecording = recordingLive
            analysisLog?.write("$received,$time,$whileRecording,${image.width},${image.height},${image.imageInfo.rotationDegrees}\n")
            if (whileRecording) {
                duringRecording++
                if (duringRecording % 15L == 1L) {
                    status = "录像中 · 分析帧 $duringRecording · 推理 $inferenceAttempts · 入队 $liveEventCount · $liveRate" +
                        (liveError?.let { " · $it" } ?: "")
                }
            }
            if (!recordVideo && received % 15L == 1L) {
                status = "日常分析 · 分析帧 $received · 推理 $inferenceAttempts · 入队 $liveEventCount · $liveRate" +
                    (liveError?.let { " · $it" } ?: "")
            }
            if (samplePending.getAndSet(false)) saveDiagnosticSample(image)
            observeLive(image, time)
        } catch (error: Exception) {
            sampleError = error.message ?: error.javaClass.simpleName
        } finally {
            image.close()
        }
    }

    private fun observeLive(image: ImageProxy, time: Long) {
        if (!liveInitAttempted) {
            liveInitAttempted = true
            val model = File(filesDir, "edge-model.onnx")
            if (!model.isFile) {
                liveError = "请先导入 ONNX 模型"
            } else {
                runCatching {
                    val queue = EventOutbox(this).also { outbox = it }
                    livePassages = LivePassages(model, queue, folder, calibration)
                    clockOffsetNs = System.currentTimeMillis() * 1_000_000L - time
                }.onFailure { liveError = "模型加载失败：${it.message}" }
            }
        }
        val live = livePassages ?: return
        if (lastThermalReadNs < 0 || time - lastThermalReadNs >= 1_000_000_000L) {
            lastThermalReadNs = time
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                thermalStatus = getSystemService(PowerManager::class.java)?.currentThermalStatus ?: 0
                peakThermalStatus = maxOf(peakThermalStatus, thermalStatus)
            }
        }
        if (thermalStatus >= PowerManager.THERMAL_STATUS_CRITICAL) {
            liveRate = "高温暂停推理"
            inferenceThermalSkips++
            return
        }
        val thermalInterval = when {
            thermalStatus >= PowerManager.THERMAL_STATUS_SEVERE -> 400_000_000L
            thermalStatus >= PowerManager.THERMAL_STATUS_MODERATE -> 250_000_000L
            else -> 160_000_000L
        }
        val interval = maxOf(thermalInterval, lastInferenceNs + 25_000_000L)
        liveRate = when {
            thermalInterval > 160_000_000L -> "温控降频"
            interval > thermalInterval -> "耗时降频"
            else -> "正常频率"
        }
        if (live.lastFrameTimestamp >= 0 && time - live.lastFrameTimestamp < interval) {
            inferenceBudgetSkips++
            return
        }
        inferenceAttempts++
        val started = SystemClock.elapsedRealtimeNanos()
        runCatching {
            val bitmap = image.toBitmap()
            try {
                val capturedAt = java.time.Instant.ofEpochMilli((time + clockOffsetNs) / 1_000_000L)
                liveEventCount += live.sample(bitmap, received, time, capturedAt)
            } finally {
                bitmap.recycle()
            }
        }.onSuccess { liveError = null }
            .onFailure {
                inferenceFailures++
                liveError = "实时检测或入队失败：${it.message}"
            }
        lastInferenceNs = SystemClock.elapsedRealtimeNanos() - started
        inferenceCostNs += lastInferenceNs
        inferencePeakNs = maxOf(inferencePeakNs, lastInferenceNs)
    }

    private fun saveDiagnosticSample(image: ImageProxy) {
        val tracker = PassageTracker(250_000_000)
        tracker.observe("diagnostic", PassageTracker.Zone.OUTSIDE, 0, 0)
        tracker.observe("diagnostic", PassageTracker.Zone.GATE, 1, 100_000_000)
        val passage = requireNotNull(tracker.observe("diagnostic", PassageTracker.Zone.INSIDE, 2, 200_000_000))
        val id = UUID.randomUUID().toString()
        val bitmap = image.toBitmap()
        try {
            val width = (bitmap.width / 2).coerceAtLeast(1)
            val height = (bitmap.height / 2).coerceAtLeast(1)
            val left = (bitmap.width - width) / 2
            val top = (bitmap.height - height) / 2
            val crop = Bitmap.createBitmap(bitmap, left, top, width, height)
            val file = File(folder, "$id.jpg")
            try {
                file.outputStream().use { check(crop.compress(Bitmap.CompressFormat.JPEG, 88, it)) }
            } finally {
                if (crop !== bitmap) crop.recycle()
            }
            val digest = MessageDigest.getInstance("SHA-256").digest(file.readBytes())
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
            writeJson("$id.json", JSONObject()
                .put("event_id", id).put("source", "diagnostic_fixture")
                .put("direction", passage.direction().name.lowercase())
                .put("live_crossing_verified", false).put("frame_number", received)
                .put("camera_timestamp_ns", image.imageInfo.timestamp)
                .put("rotation_degrees", image.imageInfo.rotationDegrees)
                .put("crop", file.name).put("crop_sha256", digest)
                .put("crop_xyxy", org.json.JSONArray(listOf(left, top, left + width, top + height))))
        } finally {
            bitmap.recycle()
        }
    }

    private fun onVideoEvent(event: VideoRecordEvent) {
        when (event) {
            is VideoRecordEvent.Start -> {
                recordingLive = true
                recordClock(event, "start")
            }
            is VideoRecordEvent.Status -> {
                if (SystemClock.elapsedRealtimeNanos() - previousClockSample >= 1_000_000_000L) {
                    recordClock(event, "status")
                }
            }
            is VideoRecordEvent.Finalize -> {
                recordClock(event, "finalize")
                sealSession(event)
            }
        }
    }

    private fun recordClock(event: VideoRecordEvent, state: String) {
        previousClockSample = SystemClock.elapsedRealtimeNanos()
        recordingClock.put(JSONObject()
            .put("state", state)
            .put("callback_elapsed_ns", previousClockSample)
            .put("recorded_duration_ns", event.recordingStats.recordedDurationNanos))
    }

    private fun batteryPercent(): Int? = getSystemService(BatteryManager::class.java)
        ?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)?.takeIf { it in 0..100 }

    private fun sealSession(event: VideoRecordEvent.Finalize?) {
        if (!active || analysisWorker.isShutdown) return
        stopDelivery()
        recordingLive = false
        stopping = true
        recording = null
        provider?.unbindAll()
        val endedBattery = batteryPercent()
        analysisWorker.execute {
            val outcome = runCatching {
                closeLog()
                if (recordVideo) {
                    writeJson("recording-clock.json", JSONObject()
                        .put("camera_timestamp_source", cameraTimestampSource ?: JSONObject.NULL)
                        .put("recording_callbacks", recordingClock))
                }
                writeJson("session.json", JSONObject()
                    .put("session_format", "agentfridge-android-session-1")
                    .put("session_id", folder.name)
                    .put("capture", if (recordVideo) "analysis_and_recording_m0" else "analysis_only")
                    .put("device", android.os.Build.MODEL).put("api_level", android.os.Build.VERSION.SDK_INT)
                    .put("video", if (recordVideo) "camera.mp4" else JSONObject.NULL)
                    .put("video_finalize_error", event?.error ?: JSONObject.NULL)
                    .put("video_sha256", File(folder, "camera.mp4").takeIf { it.isFile }?.let(::videoDigest)
                        ?: JSONObject.NULL)
                    .put("video_duration_ns", event?.recordingStats?.recordedDurationNanos ?: JSONObject.NULL)
                    .put("analysis_frames", received).put("analysis_frames_while_recording", duringRecording)
                    .put("live_inference", JSONObject()
                        .put("model_sha256", livePassages?.modelDigest ?: JSONObject.NULL)
                        .put("attempts", inferenceAttempts).put("failures", inferenceFailures)
                        .put("budget_skips", inferenceBudgetSkips).put("thermal_skips", inferenceThermalSkips)
                        .put("average_ns", if (inferenceAttempts == 0L) JSONObject.NULL else inferenceCostNs / inferenceAttempts)
                        .put("peak_ns", inferencePeakNs)
                        .put("peak_thermal_status", if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) peakThermalStatus else JSONObject.NULL))
                    .put("first_analysis_timestamp_ns", firstTimestamp.takeIf { it >= 0 } ?: JSONObject.NULL)
                    .put("last_analysis_timestamp_ns", lastTimestamp.takeIf { it >= 0 } ?: JSONObject.NULL)
                    .put("max_analysis_gap_ns", maxGap).put("invalid_timestamps", invalidTimestamps)
                    .put("sample_error", sampleError ?: JSONObject.NULL)
                    .put("pending_live_events", EventOutbox(this).use { it.pendingCount() })
                    .put("live_event_count", liveEventCount)
                    .put("live_error", liveError ?: JSONObject.NULL)
                    .put("battery_start_percent", startingBattery ?: JSONObject.NULL)
                    .put("battery_end_percent", endedBattery ?: JSONObject.NULL)
                    .put("camera_timestamp_source", cameraTimestampSource ?: JSONObject.NULL)
                    .put("door_calibration", JSONObject()
                        .put("top", calibration.top.toDouble()).put("bottom", calibration.bottom.toDouble())
                        .put("invert", calibration.invert))
                    .put("camera_to_video_pts_mapping", "unavailable"))
            }
            ContextCompat.getMainExecutor(this).execute {
                status = outcome.fold(
                    onSuccess = { "已封存 · 分析帧 $received · 实时入队 $liveEventCount" },
                    onFailure = { "封存失败：${it.message}" }
                )
                stopSelf()
            }
        }
    }

    private fun videoDigest(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }

    private fun writeJson(name: String, value: JSONObject) {
        val temporary = File(folder, "$name.tmp")
        temporary.writeText(value.toString(2))
        check(temporary.renameTo(File(folder, name))) { "无法保存 $name" }
    }

    private fun stopCapture() {
        if (stopping) return
        stopping = true
        stopDelivery()
        status = "正在封存会话"
        recording?.stop() ?: sealSession(null)
    }

    private fun fail(message: String) {
        status = message
        stopSelf()
    }

    override fun onDestroy() {
        active = false
        stopDelivery()
        deliveryWorker.shutdown()
        recordingLive = false
        recording?.close()
        provider?.unbindAll()
        analysisWorker.execute {
            runCatching { closeLog() }
            try {
                livePassages?.close()
            } finally {
                outbox?.close()
            }
        }
        analysisWorker.shutdown()
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private fun closeLog() {
        val log = analysisLog
        analysisLog = null
        log?.close()
    }
}
