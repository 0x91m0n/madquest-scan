package dev.madquest.scan

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Log
import android.util.Size
import com.meta.spatial.core.Pose
import com.meta.spatial.core.Quaternion
import com.meta.spatial.core.Vector3
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.io.OutputStream
import kotlin.math.abs

internal data class ScanCamera(
    val id: String,
    val eye: Int,
    val size: Size,
    val sensor: Rect,
    val intrinsics: FloatArray,
    val distortion: FloatArray?,
    val distortionOff: Boolean,
    val translation: FloatArray,
    val rotation: FloatArray,
    val realtimeClock: Boolean,
) {
    val headFromCamera = Pose(
        Vector3(translation[0], translation[1], -translation[2]),
        Quaternion(rotation[3], -rotation[0], -rotation[1], rotation[2]).inverse() *
            Quaternion(180f, 0f, 0f),
    )

    fun metadata() = JSONObject()
        .put("eye", if (eye == 0) "left" else "right").put("camera_id", id)
        .put("width", size.width).put("height", size.height)
        .put("sensor_rect", JSONArray(listOf(sensor.left, sensor.top, sensor.right, sensor.bottom)))
        .put("intrinsics", JSONArray(intrinsics.toList()))
        .put("distortion", distortion?.let { JSONArray(it.toList()) } ?: JSONObject.NULL)
        .put("distortion_off", distortionOff)
        .put("android_lens_position", JSONArray(translation.toList()))
        .put("android_lens_rotation_xyzw", JSONArray(rotation.toList()))
        .put("head_from_camera", headFromCamera.json())
}

internal class PoseHistory {
    private data class Sample(val time: Long, val pose: Pose)
    private val samples = ArrayDeque<Sample>()

    @Synchronized fun add(time: Long, pose: Pose) {
        samples.addLast(Sample(time, pose.copy()))
        while (samples.size > 120) samples.removeFirst()
    }

    @Synchronized fun at(time: Long): Pose? {
        val before = samples.lastOrNull { it.time <= time }
        val after = samples.firstOrNull { it.time >= time }
        if (before != null && after != null && before.time != after.time && after.time - before.time <= 70_000_000L) {
            return before.pose.lerp(after.pose, (time - before.time).toFloat() / (after.time - before.time))
        }
        return listOfNotNull(before, after).minByOrNull { abs(it.time - time) }
            ?.takeIf { abs(it.time - time) <= 35_000_000L }?.pose
    }

    @Synchronized fun clear() = samples.clear()
}

internal data class ScanFrame(val timestamp: Long, val width: Int, val height: Int,
    val quality: FrameQuality, val pose: Pose?, val clock: String, val pixels: ByteArray) {
    fun writeJpeg(output: OutputStream) {
        if (!YuvImage(pixels, ImageFormat.NV21, width, height, null)
                .compressToJpeg(Rect(0, 0, width, height), 97, output)) {
            throw IOException("Ошибка кодирования JPEG")
        }
    }

    fun metadata() = JSONObject().put("sensor_timestamp_ns", timestamp)
        .put("clock", clock).put("sharpness", quality.sharpness).put("brightness", quality.brightness)
        .put("low_detail", quality.lowDetail)
        .put("world_from_camera", pose?.json() ?: JSONObject.NULL)
}

private fun Pose.json() = JSONObject()
    .put("position", JSONArray(listOf(t.x, t.y, t.z)))
    .put("rotation_xyzw", JSONArray(listOf(q.x, q.y, q.z, q.w)))

internal data class CaptureStatus(
    val message: String,
    val count: Int,
    val view: Vector3? = null,
    val position: Vector3? = null,
    val rejected: Boolean = false,
    val failed: Boolean = false,
    val waitingForCameras: Boolean = false,
    val hasScan: Boolean = true,
)

internal class StereoCapture(context: Context, private val poses: PoseHistory,
    private val status: (CaptureStatus) -> Unit) {
    private val manager = context.getSystemService(CameraManager::class.java)
    private val thread = HandlerThread("stereo-capture").apply { start() }
    private val handler = Handler(thread.looper)
    private var storage: ScanStorage? = null
    private var scanCameras = emptyList<ScanCamera>()
    private var active = false
    private var recording = false
    private var generation = 0
    private val readers = mutableListOf<ImageReader>()
    private val devices = mutableListOf<CameraDevice>()
    private val streams = mutableListOf<CameraCaptureSession>()
    private class Incoming(val camera: ScanCamera, val image: Image, val timestamp: Long = image.timestamp)
    private data class Timing(val sampleTime: Long, val head: Pose?, val useBoot: Boolean)
    private data class PreparedPair(val left: ScanFrame, val right: ScanFrame, val head: Pose?)

    private val pairs = StereoPairer<Incoming>({ it.timestamp }, { it.image.close() })
    private val lastArrival = LongArray(2)
    private var lastPairAt = 0L
    private var retried = false
    private var lastNotice = ""
    private var nextSample = 0L
    private var lastPose: Pose? = null
    private var lastSavedAt = 0L
    private var objectMode = false

    fun start(root: ScanFolder?, target: ScanTarget?) = handler.post {
        if (recording) return@post
        try {
            if (root != null) {
                closeCameras()
                scanCameras = cameras()
                storage = ScanStorage(root, scanCameras, target)
                objectMode = target != null
                lastPose = null
                lastSavedAt = 0L
            }
            checkNotNull(storage)
            recording = true
            retried = false
            lastNotice = ""
            if (active) {
                publish("Продолжаю съёмку…", waiting = true)
                monitor()
            } else {
                publish("Запускаю камеры…", waiting = true)
                startCameras()
            }
        } catch (error: Exception) {
            fail(error)
        }
    }

    fun pause(keepCameras: Boolean = true) = handler.post {
        stopRecording()
        if (!keepCameras) closeCameras()
    }

    fun finish(completed: (String?) -> Unit) = handler.post {
        stopRecording()
        closeCameras()
        try {
            val scan = storage
            scan?.finish()
            completed(scan?.name)
            storage = null
        } catch (error: Exception) {
            fail(error)
            completed(null)
        }
    }

    fun dispose() {
        handler.post {
            stopRecording()
            closeCameras()
        }
        thread.quitSafely()
    }

    private fun startCameras(delay: Long = 0L) {
        active = true
        val token = ++generation
        handler.postDelayed({
            if (token == generation) {
                try {
                    Log.i("MadQuestScan", "Opening stereo streams at ${scanCameras.map { it.size }}")
                    open(scanCameras[0], token) { open(scanCameras[1], token) {} }
                } catch (error: CameraAccessException) {
                    recover("Не удалось открыть камеры", error)
                } catch (error: Exception) {
                    fail(error)
                }
            }
        }, delay)
        if (recording) monitor()
    }

    private fun monitor() {
        val now = System.nanoTime()
        lastArrival.fill(0L)
        lastPairAt = now
        nextSample = now
        handler.removeCallbacks(watchdog)
        handler.postDelayed(watchdog, 500L)
    }

    private fun cameras(): List<ScanCamera> {
        val source = CameraCharacteristics.Key("com.meta.extra_metadata.camera_source", Int::class.java)
        val position = CameraCharacteristics.Key("com.meta.extra_metadata.position", Int::class.java)
        val candidates = manager.cameraIdList.mapNotNull { id ->
            val c = manager.getCameraCharacteristics(id)
            val eye = c[position]
            if (c[source] != 0 || eye !in listOf(0, 1)) return@mapNotNull null
            val sensor = checkNotNull(c[CameraCharacteristics.SENSOR_INFO_PRE_CORRECTION_ACTIVE_ARRAY_SIZE])
            val sizes = checkNotNull(c[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP])
                .getOutputSizes(ImageFormat.YUV_420_888)
            val size = sizes.firstOrNull { it.width == sensor.width() && it.height == sensor.height() }
                ?: error("Камера $id не выдаёт кадр в калиброванном разрешении")
            val modes = c[CameraCharacteristics.DISTORTION_CORRECTION_AVAILABLE_MODES]
            ScanCamera(id, checkNotNull(eye), size, sensor,
                checkNotNull(c[CameraCharacteristics.LENS_INTRINSIC_CALIBRATION]),
                c[CameraCharacteristics.LENS_DISTORTION],
                modes?.contains(CaptureRequest.DISTORTION_CORRECTION_MODE_OFF) == true,
                checkNotNull(c[CameraCharacteristics.LENS_POSE_TRANSLATION]),
                checkNotNull(c[CameraCharacteristics.LENS_POSE_ROTATION]),
                c[CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE] ==
                    CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME)
        }
        return (0..1).map { eye ->
            candidates.singleOrNull { it.eye == eye } ?: error("Не найдена камера " + if (eye == 0) "слева" else "справа")
        }
    }

    @SuppressLint("MissingPermission")
    private fun open(camera: ScanCamera, token: Int, opened: () -> Unit) {
        val reader = ImageReader.newInstance(camera.size.width, camera.size.height, ImageFormat.YUV_420_888, 4)
        readers += reader
        reader.setOnImageAvailableListener({ source ->
            if (token == generation) {
                try {
                    val image = source.acquireNextImage() ?: return@setOnImageAvailableListener
                    if (recording) handle(camera, image) else image.close()
                } catch (error: Exception) {
                    fail(error)
                }
            }
        }, handler)
        manager.openCamera(camera.id, object : CameraDevice.StateCallback() {
            override fun onOpened(device: CameraDevice) {
                if (token != generation) { device.close(); return }
                devices += device
                try {
                    configure(camera, device, reader, token, opened)
                } catch (error: Exception) {
                    recover("Не удалось настроить камеру ${camera.side}", error)
                }
            }
            override fun onDisconnected(device: CameraDevice) =
                cameraError(device, token, "Отключилась камера ${camera.side}")
            override fun onError(device: CameraDevice, error: Int) =
                cameraError(device, token, "Ошибка камеры ${camera.side} (код $error)")
        }, handler)
    }

    private fun cameraError(device: CameraDevice, token: Int, message: String) {
        device.close()
        if (token == generation) recover(message)
    }

    @Suppress("DEPRECATION")
    private fun configure(camera: ScanCamera, device: CameraDevice, reader: ImageReader, token: Int, opened: () -> Unit) {
        device.createCaptureSession(listOf(reader.surface), object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(session: CameraCaptureSession) {
                if (token != generation) { session.close(); return }
                streams += session
                try {
                    val request = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                        addTarget(reader.surface)
                        if (camera.distortionOff) {
                            set(CaptureRequest.DISTORTION_CORRECTION_MODE, CaptureRequest.DISTORTION_CORRECTION_MODE_OFF)
                        }
                    }.build()
                    session.setRepeatingRequest(request, null, handler)
                    opened()
                } catch (error: Exception) {
                    recover("Не запустилась камера ${camera.side}", error)
                }
            }
            override fun onConfigureFailed(session: CameraCaptureSession) {
                session.close()
                if (token == generation) recover("Не настроилась камера ${camera.side}")
            }
        }, handler)
    }

    private fun handle(camera: ScanCamera, image: Image) {
        val now = System.nanoTime()
        lastArrival[camera.eye] = now
        val (left, right) = pairs.offer(camera.eye, Incoming(camera, image)) ?: return
        lastPairAt = now
        retried = false
        val frames = left.image.use {
            right.image.use {
                if (now < nextSample) null else preparePair(left, right, now)
            }
        } ?: return
        val scan = checkNotNull(storage)
        scan.save(frames.left, frames.right)
        lastPose = frames.head
        lastSavedAt = System.nanoTime()
        if (scan.count == 1) Log.i("MadQuestScan",
            "First stereo pair saved: skew=${abs(left.timestamp - right.timestamp)} ns, " +
                "leftPose=${frames.left.pose != null}, rightPose=${frames.right.pose != null}")
        val view = lastPose?.forward()
        val message = when {
            view == null -> "Кадры сохранены. Для трекинга посмотри на освещённую стену."
            frames.left.quality.lowDetail || frames.right.quality.lowDetail ->
                "Потолок сохранён. Сними также стык со стеной."
            else -> "Кадры сохранены"
        }
        lastNotice = ""
        status(CaptureStatus(message, scan.count, view, lastPose?.t))
    }

    private fun timing(incoming: Incoming, now: Long): Timing {
        val stamp = incoming.timestamp
        val bootToMonotonic = SystemClock.elapsedRealtimeNanos() - now
        val bootStamp = stamp - bootToMonotonic
        val useBoot = incoming.camera.realtimeClock || abs(now - bootStamp) < abs(now - stamp)
        val sampleTime = if (useBoot) bootStamp else stamp
        val head = if (now - sampleTime in -10_000_000L..400_000_000L) poses.at(sampleTime) else null
        return Timing(sampleTime, head, useBoot)
    }

    private fun preparePair(left: Incoming, right: Incoming, now: Long): PreparedPair? {
        val leftTiming = timing(left, now)
        val rightTiming = timing(right, now)
        val reference = if (leftTiming.head != null) leftTiming else rightTiming
        val head = reference.head
        val previous = lastPose
        if (head != null && previous != null &&
            head.isWithinDistance(previous, if (objectMode) .025f else .04f) &&
            head.isWithinAngleDegrees(previous, if (objectMode) 3f else 4f)) {
            if (now - lastSavedAt > 1_000_000_000L) publish("Этот ракурс уже снят. Плавно переведи взгляд.")
            return null
        }
        nextSample = now + 240_000_000L
        val leftQuality = quality(left.image)
        val rightQuality = quality(right.image)
        val upward = !objectMode && head != null && head.forward().y > .38f
        val steady = upward && (leftQuality.lowDetail || rightQuality.lowDetail) &&
            heldStill(checkNotNull(head), reference.sampleTime)
        val problem = leftQuality.problem(upward, steady) ?: rightQuality.problem(upward, steady)
        if (problem != null) {
            publish(problem, rejected = true)
            return null
        }
        return PreparedPair(frame(left, leftTiming, leftQuality), frame(right, rightTiming, rightQuality), head)
    }

    private fun heldStill(head: Pose, sampleTime: Long): Boolean {
        val earlier = poses.at(sampleTime - 300_000_000L) ?: return false
        val midpoint = poses.at(sampleTime - 150_000_000L) ?: return false
        return head.isWithinDistance(earlier, .035f) && head.isWithinAngleDegrees(earlier, 1.7f) &&
            head.isWithinDistance(midpoint, .035f) && head.isWithinAngleDegrees(midpoint, 1.7f)
    }

    private fun quality(image: Image): FrameQuality {
        val luma = image.planes[0]
        return FrameQuality.measure(luma.buffer, luma.rowStride, luma.pixelStride, image.width, image.height)
    }

    private fun frame(incoming: Incoming, timing: Timing, quality: FrameQuality): ScanFrame {
        val image = incoming.image
        return ScanFrame(incoming.timestamp, image.width, image.height, quality,
            timing.head?.times(incoming.camera.headFromCamera),
            if (timing.useBoot) "boottime" else "monotonic", copyNv21(image))
    }

    private val watchdog = object : Runnable {
        override fun run() {
            if (!recording) return
            val now = System.nanoTime()
            if (now - lastPairAt < 3_000_000_000L) {
                handler.postDelayed(this, 500L)
                return
            }
            val leftMissing = lastArrival[0] == 0L || now - lastArrival[0] > 1_500_000_000L
            val rightMissing = lastArrival[1] == 0L || now - lastArrival[1] > 1_500_000_000L
            val reason = when {
                leftMissing && rightMissing -> "Обе камеры не присылают кадры"
                leftMissing -> "Левая камера не присылает кадры"
                rightMissing -> "Правая камера не присылает кадры"
                else -> "У камер не совпадают метки времени кадров"
            }
            recover(reason)
        }
    }

    private fun recover(reason: String, error: Exception? = null) {
        Log.w("MadQuestScan", reason, error)
        closeCameras()
        if (!recording) return
        if (retried) {
            fail(IOException("$reason. Нажми «Продолжить» или сохрани снятое.", error))
            return
        }
        retried = true
        publish("$reason. Перезапускаю камеры…", waiting = true)
        startCameras(delay = 600L)
    }

    private fun stopRecording() {
        recording = false
        handler.removeCallbacks(watchdog)
        pairs.clear()
    }

    private fun closeCameras() {
        ++generation
        active = false
        handler.removeCallbacks(watchdog)
        pairs.clear()
        streams.forEach { it.close() }
        devices.forEach { it.close() }
        readers.forEach { it.close() }
        streams.clear()
        devices.clear()
        readers.clear()
    }

    private fun publish(message: String, rejected: Boolean = false, waiting: Boolean = false) {
        if (lastNotice == message) return
        lastNotice = message
        status(CaptureStatus(message, storage?.count ?: 0, rejected = rejected, waitingForCameras = waiting))
    }

    private fun fail(error: Exception) {
        Log.e("MadQuestScan", "Capture stopped", error)
        stopRecording()
        closeCameras()
        status(CaptureStatus(error.message ?: "Ошибка сканирования", storage?.count ?: 0,
            failed = true, hasScan = storage != null))
    }

    private val ScanCamera.side get() = if (eye == 0) "слева" else "справа"
}

private fun copyNv21(image: Image): ByteArray {
    check(image.cropRect == Rect(0, 0, image.width, image.height)) { "Камера изменила область кадра" }
    val width = image.width
    val height = image.height
    val pixels = ByteArray(width * height * 3 / 2)
    val y = image.planes[0]
    val yBuffer = y.buffer
    val yBase = yBuffer.position()
    for (row in 0 until height) {
        if (y.pixelStride == 1) {
            yBuffer.position(yBase + row * y.rowStride)
            yBuffer.get(pixels, row * width, width)
        } else {
            for (x in 0 until width) pixels[row * width + x] = yBuffer.get(yBase + row * y.rowStride + x * y.pixelStride)
        }
    }
    val u = image.planes[1]
    val v = image.planes[2]
    val ub = u.buffer
    val vb = v.buffer
    val uBase = ub.position()
    val vBase = vb.position()
    var offset = width * height
    for (row in 0 until height / 2) for (x in 0 until width / 2) {
        pixels[offset++] = vb.get(vBase + row * v.rowStride + x * v.pixelStride)
        pixels[offset++] = ub.get(uBase + row * u.rowStride + x * u.pixelStride)
    }
    return pixels
}
