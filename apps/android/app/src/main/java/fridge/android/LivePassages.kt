package fridge.android

import android.graphics.Bitmap
import fridge.edge.PassageTracker
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest
import java.time.Instant
import java.util.UUID
import kotlin.math.ceil
import kotlin.math.floor

/** Associates current detector boxes and passes observed zones to the shared rules. */
internal class LivePassages(
    model: File, private val outbox: EventOutbox, private val session: File,
    private val calibration: DoorCalibration,
) : AutoCloseable {
    private data class Track(val id: String, var detection: Detection, var time: Long)

    private val modelDigest = model.inputStream().use { stream ->
        val hash = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(8192)
        while (true) {
            val count = stream.read(buffer)
            if (count < 0) break
            hash.update(buffer, 0, count)
        }
        hash.digest().toHex()
    }
    private val detector = YoloDetector(model)
    private val passages = PassageTracker(MAX_GAP)
    private val tracks = mutableListOf<Track>()
    private var sequence = 0L
    var lastFrameTimestamp = -1L
        private set

    fun sample(image: Bitmap, frame: Long, time: Long, capturedAt: Instant): Int {
        lastFrameTimestamp = time
        tracks.removeAll { time - it.time > MAX_GAP }
        val detections = detector.detect(image)
        val objects = detections.filter { it.classId != 0 }.take(32)
        val previous = tracks.toList()
        val candidates = objects.map { detection ->
            previous.mapNotNull { track ->
                val score = overlap(track.detection.box, detection.box)
                if (score >= 0.35f && (track.detection.classId == detection.classId || score >= 0.8f)) {
                    track to score
                } else null
            }.sortedByDescending { it.second }
        }
        val unique = candidates.map { ranked ->
            ranked.firstOrNull()?.takeIf { ranked.size == 1 || it.second - ranked[1].second >= 0.12f }?.first
        }
        var saved = 0
        for ((index, detection) in objects.withIndex()) {
            val match = unique[index]
            val track = if (match != null && candidates.count { ranked -> ranked.any { it.first === match } } == 1) {
                match.apply { this.detection = detection; this.time = time }
            } else {
                // Do not bridge a contested association using the new object's box.
                if (candidates[index].isNotEmpty() || tracks.size >= 100) continue
                Track("track-${++sequence}", detection, time).also(tracks::add)
            }
            val zone = calibration.zone(detection.box.centerY() / image.height)
            val passage = passages.observe(track.id, zone, frame, time) ?: continue
            save(image, detection, passage, capturedAt)
            saved++
        }
        return saved
    }

    private fun save(image: Bitmap, detection: Detection, passage: PassageTracker.Passage, capturedAt: Instant) {
        val box = detection.box
        val left = floor(box.left).toInt()
        val top = floor(box.top).toInt()
        val width = ceil(box.right).toInt() - left
        val height = ceil(box.bottom).toInt() - top
        val crop = Bitmap.createBitmap(image, left, top, width, height)
        val jpeg = try {
            ByteArrayOutputStream().use {
                check(crop.compress(Bitmap.CompressFormat.JPEG, 85, it)) { "裁图编码失败" }
                it.toByteArray()
            }
        } finally {
            if (crop !== image) crop.recycle()
        }
        val id = "event-" + UUID.randomUUID()
        val direction = passage.direction().name.lowercase()
        val zones = if (direction == "in") listOf("outside", "gate", "inside")
            else listOf("inside", "gate", "outside")
        val frame = JSONObject()
            .put("frame_id", "frame-${passage.endFrame()}-crop")
            .put("captured_at", capturedAt.toString())
            .put("width", width).put("height", height).put("media_type", "image/jpeg")
            .put("byte_size", jpeg.size)
            .put("sha256", MessageDigest.getInstance("SHA-256").digest(jpeg).toHex())
        val metadata = JSONObject()
            .put("contract_version", "vision-reservation-0.1")
            .put("event_id", id)
            .put("occurred_at", capturedAt.toString())
            .put("direction", direction).put("direction_state", "confirmed")
            .put("evidence", JSONObject()
                .put("motion_observed", true).put("zones", JSONArray(zones))
                .put("detector_version", "onnx-yolov8-$modelDigest").put("tracker_version", "iou-1"))
            .put("frames", JSONArray().put(frame))
        outbox.enqueue(id, metadata.toString(), jpeg, capturedAt.toEpochMilli())
        val events = File(session, "events").apply { mkdirs() }
        val staging = File(events, ".$id").apply { check(mkdir()) }
        File(staging, "metadata.json").writeText(metadata.toString())
        File(staging, "crop.jpg").writeBytes(jpeg)
        File(staging, "capture.json").writeText(JSONObject()
            .put("camera_frame_index", passage.endFrame())
            .put("track_id", passage.track())
            .put("video_frame_index", JSONObject.NULL)
            .toString())
        check(staging.renameTo(File(events, id))) { "无法发布会话事件证据" }
    }

    override fun close() {
        detector.close()
    }

    private fun ByteArray.toHex() = joinToString("") { "%02x".format(it.toInt() and 0xff) }

    companion object {
        private const val MAX_GAP = 700_000_000L
    }
}
