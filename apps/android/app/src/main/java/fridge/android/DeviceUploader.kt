package fridge.android

import android.content.Context
import org.json.JSONObject
import java.io.IOException
import java.net.URL
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.HttpsURLConnection

internal object DeviceUploader {
    private val running = AtomicBoolean()

    fun sendDue(context: Context, endpoint: String, bearer: String): String {
        val target = URL(endpoint)
        require(target.protocol == "https" && target.host.isNotEmpty() &&
            target.path == "/api/v1/food-events" && target.query == null &&
            target.userInfo == null && target.ref == null) { "需要 HTTPS 的 /api/v1/food-events 地址" }
        require(bearer.matches(Regex("[A-Za-z0-9_-]{32,128}"))) { "设备令牌格式无效" }
        if (!running.compareAndSet(false, true)) return "正在发送"
        try {
            EventOutbox(context).use { queue ->
                queue.setAuthorizationPaused(false)
                var sent = 0
                repeat(128) {
                    val item = queue.next(System.currentTimeMillis())
                        ?: return "已确认 $sent 件，仍待发送 ${queue.pendingCount()} 件"
                    val receipt = try {
                        post(target, bearer, item)
                    } catch (error: IOException) {
                        queue.defer(item, System.currentTimeMillis())
                        return "网络请求失败，已记录退避时间。已确认 $sent 件"
                    }
                    when (receipt.code) {
                        202 -> {
                            if (receipt.eventId != item.id) {
                                queue.defer(item, System.currentTimeMillis())
                                return "回执与原事件不匹配，事件仍在队列中"
                            }
                            queue.acknowledge(item.id, requireNotNull(receipt.eventId))
                            sent++
                        }
                        401, 403 -> {
                            queue.setAuthorizationPaused(true)
                            return "设备认证失败，队列已暂停"
                        }
                        else -> {
                            queue.defer(item, System.currentTimeMillis())
                            return "服务端返回 HTTP ${receipt.code}，事件仍在队列中"
                        }
                    }
                }
                return "已确认 $sent 件，仍待发送 ${queue.pendingCount()} 件"
            }
        } finally {
            running.set(false)
        }
    }

    private data class Receipt(val code: Int, val eventId: String? = null)

    private fun post(target: URL, bearer: String, item: EventOutbox.Pending): Receipt {
        val metadata = JSONObject(item.metadata)
        val frameId = metadata.getJSONArray("frames").getJSONObject(0).getString("frame_id")
        require(frameId.matches(Regex("[A-Za-z0-9_.:-]{1,64}")))
        val boundary = "AgentFridge-${UUID.randomUUID()}"
        val header = (
            "--$boundary\r\nContent-Disposition: form-data; name=\"metadata\"\r\n\r\n" +
                item.metadata +
                "\r\n--$boundary\r\nContent-Disposition: form-data; name=\"files\"; filename=\"$frameId\"\r\n" +
                "Content-Type: image/jpeg\r\n\r\n"
        ).toByteArray()
        val end = "\r\n--$boundary--\r\n".toByteArray()
        val connection = target.openConnection() as HttpsURLConnection
        try {
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 7_000
            connection.readTimeout = 15_000
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.setRequestProperty("Authorization", "Bearer $bearer")
            connection.setRequestProperty("Idempotency-Key", item.id)
            connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            connection.setFixedLengthStreamingMode(header.size + item.jpeg.size + end.size)
            connection.outputStream.use { stream ->
                stream.write(header)
                stream.write(item.jpeg)
                stream.write(end)
            }
            val code = connection.responseCode
            if (code != 202) return Receipt(code)
            val eventId = runCatching {
                val body = connection.inputStream.buffered().use { stream ->
                    val bytes = ByteArray(8193)
                    var length = 0
                    while (length < bytes.size) {
                        val count = stream.read(bytes, length, bytes.size - length)
                        if (count < 0) break
                        length += count
                    }
                    require(length < bytes.size) { "Unexpected receipt length" }
                    String(bytes, 0, length, Charsets.UTF_8)
                }
                val envelope = JSONObject(body)
                val accepted = envelope.getJSONObject("data")
                if (envelope.getBoolean("ok") && accepted.getString("state") == "queued" &&
                    accepted.getString("task_id").isNotBlank()) accepted.getString("event_id") else null
            }.getOrNull()
            return Receipt(code, eventId)
        } finally {
            connection.disconnect()
        }
    }
}
