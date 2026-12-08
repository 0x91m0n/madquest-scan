package dev.madquest.scan

import android.content.ContentResolver
import android.net.Uri
import android.provider.DocumentsContract
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

internal interface ScanFolder {
    fun folder(name: String): ScanFolder
    fun write(name: String, mime: String, body: (OutputStream) -> Unit)
}

internal class DiskFolder(private val file: File) : ScanFolder {
    override fun folder(name: String): ScanFolder {
        val child = File(file, name)
        if (!child.mkdirs() && !child.isDirectory) throw IOException("Не удалось создать папку")
        return DiskFolder(child)
    }

    override fun write(name: String, mime: String, body: (OutputStream) -> Unit) {
        val destination = File(file, name)
        val partial = File(file, "$name.partial")
        try {
            partial.outputStream().use(body)
            if (!partial.renameTo(destination)) throw IOException("Не удалось сохранить $name")
        } finally {
            partial.delete()
        }
    }
}

internal class DocumentFolder(
    private val resolver: ContentResolver,
    private val uri: Uri,
) : ScanFolder {
    override fun folder(name: String) = DocumentFolder(resolver, create(name, DocumentsContract.Document.MIME_TYPE_DIR))

    override fun write(name: String, mime: String, body: (OutputStream) -> Unit) {
        val doc = create(name, mime)
        try {
            resolver.openOutputStream(doc, "w")?.use(body) ?: throw IOException("Диск недоступен")
        } catch (error: Exception) {
            runCatching { DocumentsContract.deleteDocument(resolver, doc) }
            throw error
        }
    }

    private fun create(name: String, mime: String) =
        DocumentsContract.createDocument(resolver, uri, mime, name)
            ?: throw IOException("Не удалось создать $name на выбранном диске")

    companion object {
        fun fromTree(resolver: ContentResolver, tree: Uri) =
            DocumentFolder(resolver, DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree)))
    }
}

internal class ScanStorage(root: ScanFolder, cameras: List<ScanCamera>, target: ScanTarget?) {
    val name = SimpleDateFormat("yyyyMMdd-HHmmss", Locale.ROOT).format(Date()) +
        "-" + UUID.randomUUID().toString().take(8)
    private val session = root.folder(name)
    private val pairs = session.folder("pairs")
    private var nextPair = 1
    var count = 0
        private set

    init {
        session.json("scan.json", JSONObject()
            .put("version", 1)
            .put("id", name)
            .put("position_unit", "m")
            .put("pose_space", "spatial_sdk_x_right_y_up_z_forward")
            .put("cameras", org.json.JSONArray(cameras.map { it.metadata() }))
            .put("mode", if (target == null) "room" else "object")
            .apply {
                if (target != null) put("object_target", JSONObject()
                    .put("center", org.json.JSONArray(listOf(target.center.x, target.center.y, target.center.z)))
                    .put("radius", target.radius))
            })
    }

    fun save(left: ScanFrame, right: ScanFrame) {
        val pair = pairs.folder("%06d".format(Locale.ROOT, nextPair++))
        pair.write("left.jpg", "image/jpeg") { left.writeJpeg(it) }
        pair.write("right.jpg", "image/jpeg") { right.writeJpeg(it) }
        // A pair is visible to the importer only once both full images have been written.
        pair.json("pair.json", JSONObject()
            .put("left", left.metadata()).put("right", right.metadata())
            .put("skew_ns", kotlin.math.abs(left.timestamp - right.timestamp)))
        count++
    }

    fun finish() = session.json("complete.json", JSONObject().put("pairs", count))
}

private fun ScanFolder.json(name: String, json: JSONObject) =
    write(name, "application/json") { it.write(json.toString().toByteArray(Charsets.UTF_8)) }
