package store.themechanic.voiceconsole

import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.media.ThumbnailUtils
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.util.Base64
import android.util.Log
import android.util.Size
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

/**
 * The files the person picked to send with the next message. Each is copied into the app's own folder at once (a
 * HEIF or AVIF picture, which Claude cannot read, as a JPEG), shown as a small card above the message field, and sent
 * to the console as soon as the phone is connected: in pieces, a little ahead of the console's answers, and on from
 * where it was after a dropped connection. Send waits for them all, then the message names them; once a chat took it,
 * they are let go of here. All on the main thread, but the copying.
 */
class Outbox(private val context: Context, private val link: ConsoleLink, private val listener: Listener) {

    interface Listener {
        /** What the page shows: {"items": [{"id", "name", "size", "picture", "thumb", "received", "done", "problem"}],
         *  "adding": how many are still being copied}. */
        fun onOutbox(json: String)
        /** A file that could not be added, in words. */
        fun onOutboxProblem(reason: String)
        /** A message that could not go: {"type": "failed", "id", "reason"}, as the console answers. */
        fun onSendFailed(json: String)
    }

    private class Item(val id: String, val name: String, val size: Long, val file: File, val picture: Boolean,
                       val thumb: String?) {
        var received = 0L  // what the console said it has
        var sent = 0L  // what was sent of it on this connection
        var done = false
        var problem: String? = null
    }

    private val main = Handler(Looper.getMainLooper())
    private val copier = Executors.newSingleThreadExecutor()
    private val folder = File(context.cacheDir, "outgoing")
    private val items = mutableListOf<Item>()
    private var adding = 0
    private var active: Item? = null  // the file on its way now
    private var begun = false  // and the console said where to go on from
    private var reader: RandomAccessFile? = null
    private var waitingSend: Pair<String, String>? = null  // a message (its id, its words) waiting for its files
    private var sentId: String? = null  // the message that went with them, until a chat took it
    private var told = false
    private var sequence = 0

    init {
        folder.deleteRecursively()  // what an earlier run left: its message was never sent
    }

    val isEmpty: Boolean get() = items.isEmpty() && adding == 0

    // What the person does

    /** Files picked or shared: copied here off the main thread, then sent on as soon as connected. */
    fun add(uris: List<Uri>) {
        val room = MAX_FILES - items.size - adding
        if (room <= 0) {
            listener.onOutboxProblem("$MAX_FILES files at most in one message.")
            return
        }
        if (uris.size > room) listener.onOutboxProblem("$MAX_FILES files at most in one message: the rest were left out.")
        for (uri in uris.take(room)) {
            adding += 1
            val id = newId()
            copier.execute {
                val item = try {
                    copy(id, uri)
                } catch (e: Exception) {
                    Log.w(MainActivity.TAG, "a file could not be added", e)
                    null to (e.message ?: "unknown error")
                }
                main.post { added(item.first, item.second) }
            }
        }
        changed()
    }

    /** A photo the camera took into the app's own folder: moved in with the others. */
    fun addPhoto(photo: File) {
        if (items.size + adding >= MAX_FILES) {
            photo.delete()
            listener.onOutboxProblem("$MAX_FILES files at most in one message.")
            return
        }
        adding += 1
        val id = newId()
        copier.execute {
            val item = try {
                folder.mkdirs()
                val file = File(folder, id)
                if (!photo.renameTo(file)) throw IOException("the photo could not be moved")
                Item(id, photo.name, file.length(), file, true, thumbnail(file, true, "image/jpeg")) to null
            } catch (e: Exception) {
                Log.w(MainActivity.TAG, "the photo could not be added", e)
                null to (e.message ?: "unknown error")
            }
            main.post { added(item.first, item.second) }
        }
        changed()
    }

    fun remove(id: String) {
        val item = items.firstOrNull { it.id == id } ?: return
        if (!item.done && (item === active || item.received > 0)) {
            link.tell(JSONObject().put("type", "cancelUpload").put("id", item.id))
        }
        if (item === active) letGoOfActive()
        items.remove(item)
        item.file.delete()
        changed()
        pump()
    }

    /** Every file let go of: the message was sent, or discarded. */
    fun clear() {
        for (item in items.toList()) remove(item.id)
        waitingSend = null
    }

    /**
     * A message for the chat on air, with these files: it goes once they are all on the computer. Returns false when
     * not connected (nothing goes); otherwise the answer comes as the console's, or as onSendFailed.
     */
    fun send(id: String, text: String): Boolean {
        if (!link.connected) return false
        waitingSend = id to text
        sendWhenReady()
        pump()
        return true
    }

    /** How a message went, as the console answered: the files of one a chat took are let go of. */
    fun answered(message: JSONObject) {
        if (message.optString("id") != sentId) return
        sentId = null
        if (message.optString("type") == "done") clear()
    }

    // The connection

    fun connected(on: Boolean) {
        if (on) {
            pump()
            return
        }
        if (active != null) letGoOfActive()
        for (item in items) item.sent = item.received
        waitingSend = null  // the page says the connection dropped; the person sends again
        sentId = null
        changed()
    }

    /** The console about a file: where to go on from, how much it has, that it has it all, or why it cannot. */
    fun onUpload(message: JSONObject) {
        val item = items.firstOrNull { it.id == message.optString("id") } ?: return
        when (message.optString("type")) {
            "upload" -> if (item === active && !begun) {
                begun = true
                item.received = message.optLong("received")
                item.sent = item.received
                fill(item)
            }
            "uploading" -> if (item === active && begun) {
                val received = message.optLong("received")
                if (received > item.received) {
                    item.received = received
                    fill(item)
                } else {
                    // A piece was not kept: asked again where to go on from; answers to pieces before it are let be.
                    begun = false
                    begin(item)
                }
                changedSoon()
            }
            "uploaded" -> {
                item.done = true
                item.received = item.size
                if (item === active) letGoOfActive()
                changed()
                sendWhenReady()
                pump()
            }
            "uploadFailed" -> {
                item.problem = message.optString("reason").ifEmpty { "The computer could not take it." }
                if (item === active) letGoOfActive()
                changed()
                failWaitingSend(item.problem!!)
                pump()
            }
        }
    }

    // Sending

    /** The next file not on the computer yet, when none is on its way. */
    private fun pump() {
        if (!link.connected || active != null) return
        val next = items.firstOrNull { !it.done && it.problem == null } ?: return
        active = next
        begin(next)
    }

    private fun begin(item: Item) {
        begun = false
        link.tell(JSONObject().put("type", "upload").put("id", item.id).put("name", item.name).put("size", item.size))
    }

    /** Sends pieces of the file on its way, up to WINDOW bytes ahead of what the console said it has. */
    private fun fill(item: Item) {
        try {
            val file = reader ?: RandomAccessFile(item.file, "r").also { reader = it }
            while (item.sent < item.size && item.sent - item.received < WINDOW) {
                val count = minOf(PIECE.toLong(), item.size - item.sent).toInt()
                val header = JSONObject().put("upload", item.id).put("at", item.sent).toString().toByteArray()
                val piece = ByteArray(header.size + 1 + count)
                System.arraycopy(header, 0, piece, 0, header.size)
                piece[header.size] = '\n'.code.toByte()
                file.seek(item.sent)
                file.readFully(piece, header.size + 1, count)
                if (!link.sendBytes(piece)) return  // the connection went: on from what the console has, later
                item.sent += count
            }
        } catch (e: IOException) {
            Log.w(MainActivity.TAG, "a file could not be read to send", e)
            link.tell(JSONObject().put("type", "cancelUpload").put("id", item.id))
            item.problem = "This phone could not read it any more."
            letGoOfActive()
            changed()
            failWaitingSend(item.problem!!)
            pump()
        }
    }

    private fun letGoOfActive() {
        active = null
        begun = false
        try {
            reader?.close()
        } catch (e: IOException) {
            // nothing to keep
        }
        reader = null
    }

    /** The message waiting for its files goes once they are all on the computer and none is still being copied. */
    private fun sendWhenReady() {
        val (id, text) = waitingSend ?: return
        items.firstOrNull { it.problem != null }?.let { failWaitingSend(it.problem!!); return }
        if (adding > 0 || items.any { !it.done }) return
        waitingSend = null
        val files = JSONArray(items.map { it.id })
        val message = JSONObject().put("type", "send").put("id", id).put("text", text).put("files", files)
        if (link.request(message)) sentId = id
        else listener.onSendFailed(failed(id, "Not connected to the computer."))
    }

    private fun failWaitingSend(reason: String) {
        val (id, _) = waitingSend ?: return
        waitingSend = null
        listener.onSendFailed(failed(id, "A file could not go: $reason"))
    }

    private fun failed(id: String, reason: String) =
        JSONObject().put("type", "failed").put("id", id).put("reason", reason).toString()

    // Copying in

    private fun added(item: Item?, problem: String?) {
        adding -= 1
        if (item != null) items.add(item)
        else listener.onOutboxProblem("A file could not be added: $problem")
        changed()
        sendWhenReady()
        pump()
    }

    /** Off the main thread: the picked file, copied here (a picture Claude cannot read, as a JPEG). */
    private fun copy(id: String, uri: Uri): Pair<Item?, String?> {
        val resolver = context.contentResolver
        var name: String? = null
        var size = -1L
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use {
            if (it.moveToFirst()) {
                name = it.getString(0)
                if (!it.isNull(1)) size = it.getLong(1)
            }
        }
        if (size > MAX_FILE) return null to "${name ?: "it"} is larger than ${MAX_FILE shr 20} MB."
        val type = resolver.getType(uri) ?: ""
        var shown = name?.takeIf { it.isNotBlank() } ?: (uri.lastPathSegment ?: "file")
        folder.mkdirs()
        val file = File(folder, id)
        if (type in UNREADABLE_PICTURES) {
            val bitmap = ImageDecoder.decodeBitmap(ImageDecoder.createSource(resolver, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val side = maxOf(info.size.width, info.size.height)
                if (side > CONVERTED_SIDE) {
                    decoder.setTargetSize(info.size.width * CONVERTED_SIDE / side, info.size.height * CONVERTED_SIDE / side)
                }
            }
            file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.JPEG, CONVERTED_QUALITY, it) }
            bitmap.recycle()
            shown = shown.substringBeforeLast('.', shown) + ".jpg"
        } else {
            val stream = resolver.openInputStream(uri) ?: return null to "it could not be opened."
            stream.use { input ->
                file.outputStream().use { output ->
                    val buffer = ByteArray(1 shl 16)
                    var total = 0L
                    while (true) {
                        val read = input.read(buffer)
                        if (read < 0) break
                        total += read
                        if (total > MAX_FILE) {
                            output.close()
                            file.delete()
                            return null to "$shown is larger than ${MAX_FILE shr 20} MB."
                        }
                        output.write(buffer, 0, read)
                    }
                }
            }
        }
        if (file.length() == 0L) {
            file.delete()
            return null to "$shown is empty."
        }
        val picture = type.startsWith("image/")
        return Item(id, shown, file.length(), file, picture, thumbnail(file, picture, type)) to null
    }

    /** A small picture for the card, as a data: link; none for a file that is neither a picture nor a video. */
    private fun thumbnail(file: File, picture: Boolean, type: String): String? = try {
        val small = when {
            picture -> ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val side = maxOf(info.size.width, info.size.height)
                if (side > THUMB_SIDE) {
                    decoder.setTargetSize(maxOf(1, info.size.width * THUMB_SIDE / side),
                                          maxOf(1, info.size.height * THUMB_SIDE / side))
                }
            }
            type.startsWith("video/") -> ThumbnailUtils.createVideoThumbnail(file, Size(THUMB_SIDE, THUMB_SIDE), null)
            else -> null
        }
        small?.let {
            val out = ByteArrayOutputStream()
            it.compress(Bitmap.CompressFormat.JPEG, 80, out)
            it.recycle()
            "data:image/jpeg;base64," + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
        }
    } catch (e: Exception) {
        null  // a card without a picture
    }

    // To the page

    fun json(): String {
        val list = JSONArray()
        for (item in items) {
            list.put(JSONObject().put("id", item.id).put("name", item.name).put("size", item.size)
                         .put("picture", item.picture).put("thumb", item.thumb ?: JSONObject.NULL)
                         .put("received", item.received).put("done", item.done)
                         .put("problem", item.problem ?: JSONObject.NULL))
        }
        return JSONObject().put("items", list).put("adding", adding).toString()
    }

    private fun changed() {
        told = false
        main.removeCallbacks(tell)
        listener.onOutbox(json())
    }

    /** Progress, a few times a second at most. */
    private fun changedSoon() {
        if (told) return
        told = true
        main.postDelayed(tell, PROGRESS_MS)
    }

    private val tell = Runnable {
        told = false
        listener.onOutbox(json())
    }

    private fun newId(): String {
        sequence += 1
        return "f${System.currentTimeMillis().toString(36)}-$sequence"
    }

    fun release() {
        copier.shutdownNow()
        letGoOfActive()
        main.removeCallbacks(tell)
    }

    companion object {
        const val MAX_FILES = 10
        const val MAX_FILE = 100L shl 20
        const val PIECE = 60 * 1024  // the console takes messages of 64 KB at most, the piece's line of JSON included
        const val WINDOW = 1L shl 20
        const val PROGRESS_MS = 250L
        const val THUMB_SIDE = 192
        const val CONVERTED_SIDE = 4096
        const val CONVERTED_QUALITY = 92
        val UNREADABLE_PICTURES = setOf("image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence",
                                        "image/avif")
    }
}
