package fridge.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Button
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
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed) send(CaptureService.START) else status.text = "需要相机权限"
    }
    private val export = registerForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        val folder = exportSession
        if (uri != null && folder != null) {
            thread {
                val message = runCatching {
                    val stream = requireNotNull(contentResolver.openOutputStream(uri, "w"))
                    ZipOutputStream(stream).use { zip ->
                        folder.listFiles().orEmpty().filter { it.isFile }.sortedBy { it.name }.forEach { file ->
                            zip.putNextEntry(ZipEntry(file.name))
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
        button("开始分析与录像") {
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                send(CaptureService.START)
            } else permission.launch(Manifest.permission.CAMERA)
        }
        button("记录诊断事件与单帧裁图") { if (CaptureService.active) send(CaptureService.SAMPLE) }
        button("停止并保存") { if (CaptureService.active) send(CaptureService.STOP) }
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

    private fun send(action: String) {
        val intent = Intent(this, CaptureService::class.java).setAction(action)
        if (action == CaptureService.START) startForegroundService(intent) else startService(intent)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("exportSession", exportSession?.name)
        super.onSaveInstanceState(outState)
    }

    private val refresh = object : Runnable {
        override fun run() {
            status.text = CaptureService.status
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
