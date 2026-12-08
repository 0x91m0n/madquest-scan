package dev.madquest.scan

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.util.Log
import com.meta.spatial.core.Entity
import com.meta.spatial.core.Pose
import com.meta.spatial.core.Quaternion
import com.meta.spatial.core.Query
import com.meta.spatial.core.SpatialFeature
import com.meta.spatial.core.Vector3
import com.meta.spatial.toolkit.AppSystemActivity
import com.meta.spatial.toolkit.Controller
import com.meta.spatial.toolkit.ControllerType
import com.meta.spatial.runtime.ButtonBits
import com.meta.spatial.toolkit.DpPerMeterDisplayOptions
import com.meta.spatial.toolkit.Panel
import com.meta.spatial.toolkit.PanelRegistration
import com.meta.spatial.toolkit.PanelRenderMode
import com.meta.spatial.toolkit.QuadShapeOptions
import com.meta.spatial.toolkit.Transform
import com.meta.spatial.toolkit.UIPanelRenderOptions
import com.meta.spatial.toolkit.UIPanelSettings
import com.meta.spatial.toolkit.ViewPanelRegistration
import com.meta.spatial.toolkit.Visible
import com.meta.spatial.vr.LocomotionSystem
import com.meta.spatial.vr.VRFeature
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin

class ScanActivity : AppSystemActivity() {
    private val cameraPermission = "horizonos.permission.HEADSET_CAMERA"
    private val history = PoseHistory()
    private val guide = ScanGuide()
    private val slide = HeadPanelSlide()
    private lateinit var capture: StereoCapture
    private var scanPanel: Entity? = null
    private var targetPanel: Entity? = null
    private var targetVisible = false
    private var controls: ScanPanel? = null
    private var objectMode = false
    private var targetDistance = 1.5f
    private val targetSizes = floatArrayOf(.30f, .50f, .85f, 1.15f)
    private var sizeIndex = 2
    private var target: ScanTarget? = null
    private var resumed = false
    private var running = false
    private var openScan = false
    private var finalizing = false
    private var saved = false
    private var folderUri: Uri? = null
    private var frames = 0
    private var feedback: CaptureStatus? = null
    private var message = ""

    override fun registerFeatures(): List<SpatialFeature> = listOf(VRFeature(this))

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        folderUri = getPreferences(MODE_PRIVATE).getString("scan_folder", null)?.let(Uri::parse)
        capture = StereoCapture(this, history) { status ->
            runOnUiThread {
                if (isDestroyed || (!running && !(finalizing && status.failed))) return@runOnUiThread
                frames = status.count
                feedback = status
                message = status.message
                val position = status.position
                val view = status.view
                if (position != null && view != null) {
                    guide.record(direction(view), position)
                }
                if (status.failed) {
                    running = false
                    openScan = status.hasScan
                }
                refreshControls()
            }
        }
        refreshControls()
    }

    override fun registerPanels(): List<PanelRegistration> = listOf(
        ViewPanelRegistration(R.id.scan_panel, { _, context ->
            ScanPanel(context, { if (running) pause() else requestStart() }, ::finishScan, ::chooseFolder,
                ::selectMode, ::changeDistance, ::changeSize)
                .also { controls = it; refreshControls() }
        },
            { UIPanelSettings(shape = QuadShapeOptions(width = .99f, height = .57f),
                display = DpPerMeterDisplayOptions(dpPerMeter = 650f),
                rendering = UIPanelRenderOptions(PanelRenderMode.Layer())) },
            { view, _, _ -> view.post { Log.i("MadQuestScan", "Guided controls rendered at ${view.width}×${view.height}") } }),
        ViewPanelRegistration(R.id.target_panel, { _, context -> ScanReticle(context) },
            { UIPanelSettings(shape = QuadShapeOptions(width = .13f, height = .13f),
                display = DpPerMeterDisplayOptions(dpPerMeter = 450f),
                rendering = UIPanelRenderOptions(PanelRenderMode.Layer())) }),
    )

    override fun onSceneReady() {
        super.onSceneReady()
        scene.enablePassthrough(true)
        systemManager.tryFindSystem<LocomotionSystem>()?.enableLocomotion(false)
        slide.reset()
        scanPanel = Entity.create(listOf(
            Panel(R.id.scan_panel), Transform(panelPose(scene.getViewerPose(), 0f)), Visible(true)))
        targetPanel = Entity.create(listOf(Panel(R.id.target_panel), Transform(), Visible(false)))
    }

    override fun onSceneTick() {
        super.onSceneTick()
        val panel = scanPanel ?: return
        val pose = scene.getViewerPose()
        val now = System.nanoTime()
        history.add(now, pose)
        val controllers = if (resumed) {
            Query.where { has(Controller.id) }.eval().filter { it.isLocal() }
                .map { it.getComponent<Controller>() }
                .filter { it.isActive && it.type == ControllerType.CONTROLLER }
                .toList()
        } else emptyList()
        val left = controllers.any { it.isDown(ButtonBits.ButtonThumbLL or ButtonBits.ButtonThumbRL) }
        val right = controllers.any { it.isDown(ButtonBits.ButtonThumbLR or ButtonBits.ButtonThumbRR) }
        panel.setComponent(Transform(panelPose(pose, slide.update(now, left, right))))
        val aiming = objectMode && !openScan && !saved
        if (aiming != targetVisible) {
            targetVisible = aiming
            targetPanel?.setComponent(Visible(aiming))
        }
        if (aiming) targetPanel?.setComponent(Transform(pose * Pose(Vector3(0f, 0f, targetDistance))))
        if (openScan && !finalizing && controllers.any { it.isPressed(ButtonBits.ButtonB or ButtonBits.ButtonY) }) {
            runOnUiThread { finishScan() }
        }
    }

    private fun panelPose(head: Pose, angle: Float): Pose {
        val radians = Math.toRadians(angle.toDouble())
        val azimuth = Vector3(sin(radians).toFloat(), 0f, cos(radians).toFloat())
        val height = if (running || (objectMode && !openScan && !saved)) -.42f else -.12f
        return head * Pose(azimuth * 1.30f + Vector3(0f, height, 0f), Quaternion.lookRotation(azimuth))
    }

    override fun onResume() {
        super.onResume()
        resumed = true
    }

    override fun onPause() {
        resumed = false
        slide.reset()
        if (running) pause(keepCameras = false)
        else if (::capture.isInitialized) capture.pause(keepCameras = false)
        history.clear()
        super.onPause()
    }

    override fun onDestroy() {
        if (::capture.isInitialized) capture.dispose()
        super.onDestroy()
    }

    private fun refreshControls() {
        val panel = controls ?: return
        val where = if (folderUri == null) "Память Quest" else "Выбранная папка"
        val warning = feedback?.takeIf { running && it.rejected }
        val note = message.ifEmpty { if (openScan || saved) "" else "Удерживай стик вбок, чтобы убрать экран к краю." }
        val hint = when {
            finalizing -> ScanGuide.Hint("", "Сохраняю скан", "Подожди, пока запишутся последние кадры.")
            running && (feedback == null || feedback?.waitingForCameras == true) ->
                ScanGuide.Hint("", "Подключаю камеры", "Удерживай предмет или стену в кадре.")
            running -> guide.hint()
            openScan -> ScanGuide.Hint("", "Съёмка на паузе", "Продолжи с того же места или сохрани уже снятую часть.")
            saved -> ScanGuide.Hint("✓", "Скан сохранён",
                if (folderUri == null) "Подключи Quest к ПК и нажми «Забрать» в MadQuest Scan." else "Открой папку скана в программе на ПК.")
            objectMode -> ScanGuide.Hint("", "Наведи метку на середину предмета",
                "Подстрой дальность до предмета и выбери зону, в которую он помещается целиком.")
            else -> ScanGuide.Hint("", "Сканирование комнаты", "Плавно осмотрись. Можно стоять на месте или немного менять ракурс.")
        }
        val mode = if (objectMode) "Объект" else "Комната"
        val state = if (running) "идёт съёмка" else "пауза"
        panel.render(ScanPanel.State(
            hint, if (openScan) "$mode · $state" else where, note,
            if (openScan || saved) frames else null, guide.count, guide.size,
            when { running -> "Пауза"; openScan -> "Продолжить"; saved -> "Новый скан"
                objectMode -> "Зафиксировать и начать"; else -> "Начать съёмку" },
            openScan, !openScan && !finalizing, if (folderUri == null) "Папка записи" else "Память Quest", finalizing,
            warning != null || feedback?.failed == true,
            objectMode, !openScan && !saved, targetDistance, targetSizes[sizeIndex] * 2,
        ))
    }

    private fun selectMode(isObject: Boolean) {
        if (openScan || finalizing) return
        objectMode = isObject
        saved = false
        message = ""
        refreshControls()
    }

    private fun changeDistance(delta: Float) {
        targetDistance = (targetDistance + delta).coerceIn(.50f, 4f)
        refreshControls()
    }

    private fun changeSize() {
        sizeIndex = (sizeIndex + 1) % targetSizes.size
        refreshControls()
    }

    private fun requestStart() {
        if (saved) {
            saved = false
            message = ""
            refreshControls()
            return
        }
        if (checkSelfPermission(cameraPermission) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(cameraPermission), 10)
        } else {
            startScan()
        }
    }

    private fun startScan() {
        val root = if (openScan) null else {
            folderUri?.let { DocumentFolder.fromTree(contentResolver, it) }
                ?: getExternalFilesDir("scans")?.let(::DiskFolder)
        }
        if (!openScan && root == null) {
            message = "Хранилище недоступно"
            refreshControls()
            return
        }
        if (!openScan) {
            target = if (objectMode) {
                val head = scene.getViewerPose()
                ScanTarget((head * Pose(Vector3(0f, 0f, targetDistance))).t, targetSizes[sizeIndex])
            } else null
            guide.reset(target)
            frames = 0
        }
        saved = false
        feedback = null
        openScan = true
        running = true
        message = ""
        capture.start(root, target)
        refreshControls()
    }

    private fun pause(keepCameras: Boolean = true) {
        running = false
        feedback = null
        capture.pause(keepCameras)
        message = "Кадры не записываются."
        refreshControls()
    }

    private fun finishScan() {
        if (!openScan || finalizing) return
        running = false
        finalizing = true
        message = ""
        refreshControls()
        capture.finish { name ->
            runOnUiThread {
                finalizing = false
                if (name != null) {
                    openScan = false
                    saved = true
                    message = if (frames == 0) "Сохранённых кадров нет" else ""
                }
                refreshControls()
            }
        }
    }

    @Deprecated("Handled by the Android activity result callback")
    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code != 10) return
        if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) startScan()
        else {
            message = "Разреши доступ к камерам"
            refreshControls()
        }
    }
    @Suppress("DEPRECATION")
    private fun chooseFolder() {
        val selected = folderUri
        if (selected != null) {
            runCatching { contentResolver.releasePersistableUriPermission(selected,
                Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
            selectFolder(null)
            return
        }
        try {
            startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                .addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or
                    Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION), 20)
        } catch (_: android.content.ActivityNotFoundException) {
            message = "На шлеме недоступен выбор папки"
            refreshControls()
        }
    }

    @Deprecated("Handled by the Android activity result callback")
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        super.onActivityResult(code, result, data)
        if (code != 20 || result != Activity.RESULT_OK) return
        val uri = data?.data ?: return
        try {
            val flags = data.flags and (Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            if (flags and Intent.FLAG_GRANT_WRITE_URI_PERMISSION == 0) error("Папка доступна только для чтения")
            contentResolver.takePersistableUriPermission(uri, flags)
            selectFolder(uri)
        } catch (error: Exception) {
            message = error.message ?: "Папка недоступна для записи"
            refreshControls()
        }
    }

    private fun selectFolder(uri: Uri?) {
        folderUri = uri
        getPreferences(MODE_PRIVATE).edit().putString("scan_folder", uri?.toString()).apply()
        message = ""
        refreshControls()
    }

}

private fun direction(forward: Vector3): ScanGuide.Look {
    val flat = hypot(forward.x, forward.z)
    return ScanGuide.Look(Math.toDegrees(atan2(forward.x.toDouble(), forward.z.toDouble())),
        Math.toDegrees(atan2(forward.y.toDouble(), flat.toDouble())))
}
