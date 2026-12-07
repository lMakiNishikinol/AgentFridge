package fridge.android

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import ai.onnxruntime.TensorInfo
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import java.io.File
import java.nio.FloatBuffer
import kotlin.math.min

internal data class Detection(val box: RectF, val score: Float, val classId: Int)

/** CPU inference for the project's raw COCO YOLOv8 ONNX export. */
internal class YoloDetector(model: File) : AutoCloseable {
    private val environment = OrtEnvironment.getEnvironment()
    private val session = OrtSession.SessionOptions().use { options ->
        options.setIntraOpNumThreads(2)
        environment.createSession(model.absolutePath, options)
    }
    private val inputName: String
    private val size: Int
    private val pixels: IntArray
    private val values: FloatArray
    private val inputImage: Bitmap

    init {
        try {
            inputName = session.inputNames.single()
            val shape = (session.inputInfo.getValue(inputName).info as TensorInfo).shape
            require(shape.size == 4 && shape[0] == 1L && shape[1] == 3L &&
                shape[2] in 64L..1280L && shape[2] == shape[3]) { "需要固定尺寸的 NCHW YOLOv8 模型" }
            size = shape[2].toInt()
            pixels = IntArray(size * size)
            values = FloatArray(3 * pixels.size)
            inputImage = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        } catch (error: Exception) {
            session.close()
            throw error
        }
    }

    fun detect(image: Bitmap): List<Detection> {
        val scale = min(size.toFloat() / image.width, size.toFloat() / image.height)
        val left = (size - image.width * scale) / 2
        val top = (size - image.height * scale) / 2
        Canvas(inputImage).apply {
            drawColor(Color.rgb(114, 114, 114))
            drawBitmap(image, null, RectF(left, top, left + image.width * scale, top + image.height * scale),
                Paint(Paint.FILTER_BITMAP_FLAG))
        }
        inputImage.getPixels(pixels, 0, size, 0, 0, size, size)
        for ((index, pixel) in pixels.withIndex()) {
            values[index] = Color.red(pixel) / 255f
            values[index + pixels.size] = Color.green(pixel) / 255f
            values[index + 2 * pixels.size] = Color.blue(pixel) / 255f
        }
        val dimensions = longArrayOf(1, 3, size.toLong(), size.toLong())
        return OnnxTensor.createTensor(environment, FloatBuffer.wrap(values), dimensions).use { tensor ->
            session.run(mapOf(inputName to tensor)).use { output ->
                val batch = (output[0].value as? Array<*>)?.singleOrNull() as? Array<*>
                    ?: error("不支持的 YOLOv8 输出形状")
                require(batch.size == 84) { "需要 84 通道的 COCO YOLOv8 原始输出" }
                val channels = batch.map { it as FloatArray }
                val detected = channels[0].indices.mapNotNull { index ->
                    val classChannel = (4 until 84).maxBy { channels[it][index] }
                    val score = channels[classChannel][index]
                    if (score !in 0.25f..1f) return@mapNotNull null
                    val x = channels[0][index]
                    val y = channels[1][index]
                    val halfWidth = channels[2][index] / 2
                    val halfHeight = channels[3][index] / 2
                    val box = RectF(
                        ((x - halfWidth - left) / scale).coerceIn(0f, image.width.toFloat()),
                        ((y - halfHeight - top) / scale).coerceIn(0f, image.height.toFloat()),
                        ((x + halfWidth - left) / scale).coerceIn(0f, image.width.toFloat()),
                        ((y + halfHeight - top) / scale).coerceIn(0f, image.height.toFloat()),
                    )
                    if (!(box.width() >= 3 && box.height() >= 3)) null
                    else Detection(box, score, classChannel - 4)
                }.sortedByDescending { it.score }.take(300)
                val kept = mutableListOf<Detection>()
                for (item in detected) {
                    if (kept.none { it.classId == item.classId && overlap(it.box, item.box) > 0.45f }) kept.add(item)
                }
                kept
            }
        }
    }

    override fun close() {
        inputImage.recycle()
        session.close()
    }
}

internal fun overlap(a: RectF, b: RectF): Float {
    val intersection = (min(a.right, b.right) - maxOf(a.left, b.left)).coerceAtLeast(0f) *
        (min(a.bottom, b.bottom) - maxOf(a.top, b.top)).coerceAtLeast(0f)
    return intersection / (a.width() * a.height() + b.width() * b.height() - intersection)
}
