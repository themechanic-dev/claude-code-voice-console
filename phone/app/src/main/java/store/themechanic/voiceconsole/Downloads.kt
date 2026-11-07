package store.themechanic.voiceconsole

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.util.Log
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.util.concurrent.Executors
import org.json.JSONObject

/**
 * The pictures and files of a conversation, fetched whole from the computer to open them with the phone's own apps or
 * to keep them in Downloads/Voice Console. The console sends a file in pieces after a line that names it; they are
 * written here in the order they come (one thread), and a file fetched once stays in the app's cache until the app
 * restarts, so Open and then Save fetch it only once. All on the main thread, but the writing.
 */
class Downloads(private val context: Context, private val link: ConsoleLink, private val listener: Listener) {

    interface Listener {
        /** How a fetch goes: {"id", "name", "state": "fetching" | "saved" | "open" | "failed", "received", "size",
         *  "reason"}. */
        fun onDownload(json: String)
        /** A fetched file to open with the phone's own app for it. */
        fun onOpenFile(file: File, media: String)
    }

    private class Fetch(val id: String, var then: String) {
        var name = "file"
        var media = "application/octet-stream"
        var size = 0L
        var received = 0L
        var file: File? = null
        var output: FileOutputStream? = null
        var failed = false
    }

    private val main = Handler(Looper.getMainLooper())
    private val writer = Executors.newSingleThreadExecutor()
    private val folder = File(context.cacheDir, "incoming")
    private val fetching = mutableMapOf<String, Fetch>()
    private val fetched = mutableMapOf<String, Triple<File, String, String>>()  // id → the file, its name, its media
    private var told = false

    init {
        folder.deleteRecursively()  // what an earlier run fetched
    }

    /** Open (the phone's own app for it) or save (Downloads/Voice Console): fetched first, unless it was already. */
    fun fetch(id: String, then: String) {
        fetched[id]?.let { (file, name, media) ->
            finish(id, file, name, media, then)
            return
        }
        fetching[id]?.let {
            it.then = then
            return
        }
        if (!link.connected) {
            tell(id, "", "failed", reason = "Not connected to the computer.")
            return
        }
        fetching[id] = Fetch(id, then)
        link.tell(JSONObject().put("type", "download").put("id", id))
        tell(id, "", "fetching")
    }

    /** The console about a fetch: its name and size as it begins, that it is all here, or why it cannot be. */
    fun onAnswer(message: JSONObject) {
        val fetch = fetching[message.optString("id")] ?: return
        when (message.optString("type")) {
            "download" -> {
                fetch.name = message.optString("name").ifBlank { "file" }
                fetch.media = message.optString("media").ifBlank { "application/octet-stream" }
                fetch.size = message.optLong("size")
                val file = File(File(folder, safe(fetch.id)), safe(fetch.name))
                fetch.file = file
                writer.execute {
                    try {
                        file.parentFile?.mkdirs()
                        fetch.output = FileOutputStream(file)
                    } catch (e: IOException) {
                        Log.w(MainActivity.TAG, "could not keep a fetched file", e)
                        fetch.failed = true
                    }
                }
            }
            "downloaded" -> writer.execute {
                try {
                    fetch.output?.close()
                } catch (e: IOException) {
                    fetch.failed = true
                }
                val file = fetch.file
                val whole = !fetch.failed && file != null && file.length() == fetch.size
                main.post {
                    fetching.remove(fetch.id)
                    if (whole && file != null) {
                        fetched[fetch.id] = Triple(file, fetch.name, fetch.media)
                        finish(fetch.id, file, fetch.name, fetch.media, fetch.then)
                    } else {
                        tell(fetch.id, fetch.name, "failed", reason = "This phone could not keep it.")
                    }
                }
            }
            "downloadFailed" -> {
                fetching.remove(fetch.id)
                closeQuietly(fetch)
                tell(fetch.id, fetch.name, "failed", reason = message.optString("reason"))
            }
        }
    }

    /** One piece of a file being fetched, in the order the console sent them. */
    fun onPiece(id: String, at: Long, data: ByteArray) {
        val fetch = fetching[id] ?: return
        fetch.received = at + data.size
        writer.execute {
            if (fetch.failed) return@execute
            try {
                fetch.output?.write(data)
            } catch (e: IOException) {
                Log.w(MainActivity.TAG, "could not write a fetched file", e)
                fetch.failed = true
            }
        }
        if (!told) {  // progress, a few times a second at most
            told = true
            main.postDelayed({
                told = false
                fetching[id]?.let { tell(it.id, it.name, "fetching", it.received, it.size) }
            }, PROGRESS_MS)
        }
    }

    /** The connection dropped: what was on its way stops; the person asks again. */
    fun connected(on: Boolean) {
        if (on) return
        for (fetch in fetching.values.toList()) {
            closeQuietly(fetch)
            tell(fetch.id, fetch.name, "failed", reason = "The connection to the computer dropped.")
        }
        fetching.clear()
    }

    private fun finish(id: String, file: File, name: String, media: String, then: String) {
        if (then == "open") {
            listener.onOpenFile(file, media)
            tell(id, name, "open")
            return
        }
        writer.execute {
            val saved = try {
                saveToDownloads(file, name, media)
            } catch (e: Exception) {
                Log.w(MainActivity.TAG, "could not save to Downloads", e)
                null
            }
            main.post {
                if (saved != null) tell(id, saved, "saved")
                else tell(id, name, "failed", reason = "It could not be saved in Downloads.")
            }
        }
    }

    /** Off the main thread: a copy in Downloads/Voice Console, where the phone's Files app finds it. Android names it
     *  "name (1)" when the name is taken. Returns the name it got. */
    private fun saveToDownloads(file: File, name: String, media: String): String {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.MIME_TYPE, media)
            put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER")
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("Downloads did not take it")
        try {
            resolver.openOutputStream(uri)?.use { out -> file.inputStream().use { it.copyTo(out) } }
                ?: throw IOException("Downloads could not be written")
            resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        resolver.query(uri, arrayOf(MediaStore.Downloads.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) return it.getString(0)
        }
        return name
    }

    private fun closeQuietly(fetch: Fetch) {
        writer.execute {
            try {
                fetch.output?.close()
            } catch (e: IOException) {
                // nothing to keep
            }
            fetch.file?.delete()
        }
    }

    private fun tell(id: String, name: String, state: String, received: Long = 0, size: Long = 0, reason: String? = null) {
        val data = JSONObject().put("id", id).put("name", name).put("state", state).put("received", received)
            .put("size", size)
        if (reason != null) data.put("reason", reason)
        listener.onDownload(data.toString())
    }

    /** A name safe for a file of the app's own: no folders. */
    private fun safe(name: String) = name.replace('/', '_').replace('\u0000', '_').ifBlank { "file" }.take(120)

    fun release() {
        writer.shutdownNow()
    }

    companion object {
        const val FOLDER = "Voice Console"
        const val PROGRESS_MS = 250L
    }
}
