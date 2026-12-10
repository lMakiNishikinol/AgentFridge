package fridge.android

import android.Manifest
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.AtomicFile
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.concurrent.thread

class MainActivity : ComponentActivity() {
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var status: TextView
    private var exportSession: File? = null
    private var recordVideo = true
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed) send(CaptureService.START) else status.text = "需要相机权限"
    }
    private val importModel = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null && !CaptureService.active && !modelImporting) {
            modelImporting = true
            thread {
                val outcome = runCatching {
                    val destination = AtomicFile(File(filesDir, "edge-model.onnx"))
                    val output = destination.startWrite()
                    try {
                        requireNotNull(contentResolver.openInputStream(uri)).use { input ->
                            val buffer = ByteArray(32 * 1024)
                            var total = 0L
                            while (true) {
                                val count = input.read(buffer)
                                if (count < 0) break
                                total += count
                                require(total <= 64L * 1024 * 1024) { "模型超过 64 MiB" }
                                output.write(buffer, 0, count)
                            }
                            require(total > 0) { "模型文件为空" }
                        }
                        destination.finishWrite(output)
                    } catch (error: Exception) {
                        destination.failWrite(output)
                        throw error
                    }
                    "已导入模型"
                }.getOrElse { "导入失败：${it.message}" }
                runOnUiThread {
                    modelImporting = false
                    android.widget.Toast.makeText(this, outcome, android.widget.Toast.LENGTH_LONG).show()
                }
            }
        }
    }
    private var modelImporting = false
    private val export = registerForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        val folder = exportSession
        if (uri != null && folder != null) {
            thread {
                val message = runCatching {
                    val stream = requireNotNull(contentResolver.openOutputStream(uri, "w"))
                    ZipOutputStream(stream).use { zip ->
                        folder.walkTopDown().onEnter { !it.name.startsWith(".") }
                            .filter { it.isFile && !it.name.endsWith(".tmp") }.forEach { file ->
                            zip.putNextEntry(ZipEntry(file.relativeTo(folder).invariantSeparatorsPath))
                            file.inputStream().use { it.copyTo(zip) }
                            zip.closeEntry()
                        }
                    }
                    "已导出 ${folder.name}"
                }.getOrElse { "导出失败：${it.message}" }
                runOnUiThread { android.widget.Toast.makeText(this, message, android.widget.Toast.LENGTH_LONG).show() }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        installBundledModel()
        recordVideo = savedInstanceState?.getBoolean("recordVideo", true) ?: true
        exportSession = savedInstanceState?.getString("exportSession")?.let { File(filesDir, "sessions/$it") }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 48, 24, 24)
        }
        status = TextView(this)
        layout.addView(status)
        fun button(label: String, action: () -> Unit) {
            layout.addView(Button(this).apply { text = label; setOnClickListener { action() } })
        }
        button("导入 YOLOv8 ONNX 模型") {
            if (!CaptureService.active && !modelImporting) importModel.launch(arrayOf("*/*"))
        }
        button("设置门区") { if (!CaptureService.active) openCalibrationDialog() }
        fun startCapture(withVideo: Boolean) {
            if (modelImporting || CaptureService.active) return
            recordVideo = withVideo
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                send(CaptureService.START)
            } else permission.launch(Manifest.permission.CAMERA)
        }
        button("开始分析与录像") { startCapture(true) }
        button("开始日常分析") { startCapture(false) }
        button("记录诊断事件与单帧裁图") { if (CaptureService.active) send(CaptureService.SAMPLE) }
        button("停止并保存") { if (CaptureService.active) send(CaptureService.STOP) }
        button("发送待上传事件") { openDeliveryDialog() }
        button("关闭自动发送") { if (CaptureService.active) send(CaptureService.STOP_DELIVERY) }
        button("导出最近完整会话") {
            val folder = File(filesDir, "sessions").listFiles().orEmpty()
                .filter { File(it, "session.json").isFile }.maxByOrNull { File(it, "session.json").lastModified() }
            if (folder == null) {
                android.widget.Toast.makeText(this, "没有已封存会话", android.widget.Toast.LENGTH_SHORT).show()
            } else {
                exportSession = folder
                export.launch("${folder.name}.zip")
            }
        }
        setContentView(layout)
    }

    private fun openCalibrationDialog() {
        val saved = DoorCalibration.load(this)
        fun threshold(label: String, value: Float) = EditText(this).apply {
            hint = label
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText(value.toString())
        }
        val top = threshold("门区起点（0–1）", saved.top)
        val bottom = threshold("门区终点（0–1）", saved.bottom)
        val invert = CheckBox(this).apply { text = "反向纵坐标"; isChecked = saved.invert }
        val fields = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 8, 24, 0)
            addView(top)
            addView(bottom)
            addView(invert)
        }
        val dialog = AlertDialog.Builder(this).setTitle("门区设置")
            .setView(fields).setNegativeButton("取消", null).setPositiveButton("保存", null).create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val result = runCatching {
                    DoorCalibration(top.text.toString().toFloat(), bottom.text.toString().toFloat(),
                        invert.isChecked).save(this)
                }
                if (result.isSuccess) dialog.dismiss()
                else bottom.error = "请输入 0 < 起点 < 终点 < 1"
            }
        }
        dialog.show()
    }

    /**
     * 首次启动把随包分发的 YOLOv8 ONNX 拷进私有目录；已有模型（含手动导入的）不覆盖。
     */
    private fun installBundledModel() {
        val destination = File(filesDir, "edge-model.onnx")
        if (destination.isFile && destination.length() > 0) return
        runCatching {
            val atomic = AtomicFile(destination)
            val output = atomic.startWrite()
            try {
                assets.open("yolov8n.onnx").use { input -> input.copyTo(output) }
                atomic.finishWrite(output)
            } catch (error: Throwable) {
                atomic.failWrite(output)
                throw error
            }
        }
    }

    private fun openDeliveryDialog() {
        val endpoint = EditText(this).apply {
            hint = "https://设备后端/api/v1/food-events（也接受 http://）"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            if (BuildConfig.DEFAULT_ENDPOINT.isNotBlank()) setText(BuildConfig.DEFAULT_ENDPOINT)
        }
        val credential = EditText(this).apply {
            hint = "设备 Bearer 令牌"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            if (BuildConfig.DEFAULT_TOKEN.isNotBlank()) setText(BuildConfig.DEFAULT_TOKEN)
        }
        val fields = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 8, 24, 0)
            addView(endpoint)
            addView(credential)
        }
        fun submit(automatic: Boolean) {
            val address = endpoint.text.toString().trim()
            val token = credential.text.toString().trim()
            credential.text.clear()
            if (automatic) {
                if (CaptureService.active) {
                    startService(Intent(this, CaptureService::class.java)
                        .setAction(CaptureService.START_DELIVERY)
                        .putExtra(CaptureService.DELIVERY_ENDPOINT, address)
                        .putExtra(CaptureService.DELIVERY_TOKEN, token))
                }
            } else {
                thread {
                    val note = runCatching {
                        DeviceUploader.sendDue(applicationContext, DeviceUploader.Credentials(address, token)).message
                    }
                        .getOrElse { "发送失败，请检查地址、令牌和设备状态" }
                    runOnUiThread {
                        android.widget.Toast.makeText(this, note, android.widget.Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
        val dialog = AlertDialog.Builder(this).setTitle("发送待上传事件")
            .setView(fields).setNegativeButton("取消", null)
            .setPositiveButton("发送一次") { _, _ -> submit(false) }
        if (CaptureService.active) dialog.setNeutralButton("开启自动发送") { _, _ -> submit(true) }
        dialog.show()
    }

    private fun send(action: String) {
        val intent = Intent(this, CaptureService::class.java).setAction(action)
        if (action == CaptureService.START) {
            intent.putExtra(CaptureService.RECORD_VIDEO, recordVideo)
            startForegroundService(intent)
        } else startService(intent)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("exportSession", exportSession?.name)
        outState.putBoolean("recordVideo", recordVideo)
        super.onSaveInstanceState(outState)
    }

    private val refresh = object : Runnable {
        override fun run() {
            status.text = "${CaptureService.status}\n${CaptureService.deliveryStatus}"
            handler.postDelayed(this, 300)
        }
    }

    override fun onStart() {
        super.onStart()
        handler.post(refresh)
    }

    override fun onStop() {
        handler.removeCallbacks(refresh)
        super.onStop()
    }
}
