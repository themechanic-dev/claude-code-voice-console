package store.themechanic.voiceconsole

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.util.Log
import java.io.IOException
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONArray
import org.json.JSONObject

/**
 * Claude Mechanic on the phone. A friend's computer, on this phone's USB cable with USB tethering on, runs the helper,
 * which connects here, on [CABLE_PORT] of the cable's network (no other network is answered). Each of its connections
 * is passed on to the console byte for byte over the link ([ConsoleLink]): TLS between the helper and the console, which
 * this phone cannot read. This also keeps the helper the console sends in Download/Voice Console/Claude Mechanic (a new
 * one after every visit: a new key), tells the console the "Ask me before each command" switch, and carries the
 * person's answers and End session. The console's mechanic.py describes the messages.
 *
 * The listener hears everything on the main thread; the helper's bytes from the console come on the link's own
 * thread ([onData]), and are written to the helper there, in order.
 */
class Mechanic(private val context: Context, private val link: ConsoleLink, private val listener: Listener) {

    interface Listener {
        /** What the Claude Mechanic section shows: {"state", "computer", "system", "admin", "internet", "last",
         *  "askEach", "helper": the helper's file is in Download}. */
        fun onMechanic(json: String)
        /** A question for the person, {"id", "text"}; null once no question is open. */
        fun onMechanicAsk(json: String?)
    }

    private val main = Handler(Looper.getMainLooper())
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val streams = ConcurrentHashMap<Int, Socket>()
    private val nextStream = AtomicInteger(1)
    private val files = Executors.newSingleThreadExecutor()
    @Volatile private var server: ServerSocket? = null
    private var state = JSONObject().put("state", "waiting")
    private var helperKept = false
    /** The question open now, {"id", "text"}, until answered or closed by the console. */
    var asking: JSONObject? = null
        private set

    val askEach: Boolean get() = prefs.getBoolean(ASK_EACH, false)

    /** Listens on the cable's network, for as long as the link is meant to be up. */
    fun start() {
        if (server != null) return
        Thread({
            val opened = try {
                ServerSocket().apply {
                    reuseAddress = true
                    bind(InetSocketAddress(CABLE_PORT))
                }
            } catch (e: IOException) {
                Log.w(MainActivity.TAG, "Claude Mechanic could not listen on port $CABLE_PORT", e)
                return@Thread
            }
            server = opened
            accept(opened)
        }, "mechanic-listen").start()
    }

    fun stop() {
        server?.let {
            try {
                it.close()
            } catch (e: IOException) {
                // closed already
            }
        }
        server = null
        closeAll()
    }

    /** The link came up or went down. Up: the console hears the switch. Down: every helper's connection closes (the
     *  helper connects again by itself), and no question stays open. */
    fun connected(on: Boolean) {
        if (on) {
            tellSettings()
            return
        }
        closeAll()
        state = JSONObject().put("state", "offline")
        if (asking != null) {
            asking = null
            listener.onMechanicAsk(null)
        }
        show()
    }

    /** The console's messages about Claude Mechanic, on the main thread. */
    fun onConsole(message: JSONObject) {
        when (message.optString("type")) {
            "mechState" -> {
                state = message
                show()
            }
            "mechFiles" -> message.optJSONArray("files")?.let { keep(it) }
            "mechAsk" -> {
                asking = JSONObject().put("id", message.optString("id")).put("text", message.optString("text"))
                listener.onMechanicAsk(asking.toString())
            }
            "mechAskDone" -> if (asking?.optString("id") == message.optString("id")) {
                asking = null
                listener.onMechanicAsk(null)
            }
            "mech" -> if (message.optString("op") == "close") streams.remove(message.optInt("stream"))?.let { quietly(it) }
        }
    }

    /** Bytes for a helper, from the console: on the link's thread, written in order. */
    fun onData(stream: Int, data: ByteArray) {
        val socket = streams[stream] ?: return
        try {
            socket.getOutputStream().write(data)
        } catch (e: IOException) {
            if (streams.remove(stream, socket)) {
                link.tell(JSONObject().put("type", "mech").put("op", "close").put("stream", stream))
            }
            quietly(socket)
        }
    }

    fun setAskEach(on: Boolean) {
        prefs.edit().putBoolean(ASK_EACH, on).apply()
        tellSettings()
        show()
    }

    fun answer(id: String, allow: Boolean) {
        link.tell(JSONObject().put("type", "mechAnswer").put("id", id).put("allow", allow))
        if (asking?.optString("id") == id) {
            asking = null
            listener.onMechanicAsk(null)
        }
    }

    fun end() = link.tell(JSONObject().put("type", "mechEnd"))

    /** What the section shows now, as onMechanic. */
    fun show() {
        val shown = JSONObject(state.toString()).put("askEach", askEach).put("helper", helperKept)
        shown.remove("type")
        listener.onMechanic(shown.toString())
    }

    private fun tellSettings() = link.tell(JSONObject().put("type", "mechSettings").put("askEach", askEach))

    // The helpers' connections

    private fun accept(listening: ServerSocket) {
        while (!listening.isClosed) {
            val socket = try {
                listening.accept()
            } catch (e: IOException) {
                break
            }
            if (!onCable(socket) || !link.connected) {
                quietly(socket)
                continue
            }
            val stream = nextStream.getAndIncrement()
            streams[stream] = socket
            try {
                socket.tcpNoDelay = true
            } catch (e: SocketException) {
                // only slower
            }
            link.tell(JSONObject().put("type", "mech").put("op", "open").put("stream", stream))
            Thread({ pump(stream, socket) }, "mechanic-$stream").start()
        }
    }

    /** Only the cable: USB tethering's network (rndis, ncm or usb on Android), never the Wi-Fi or the mobile data. */
    private fun onCable(socket: Socket): Boolean {
        val name = try {
            NetworkInterface.getByInetAddress(socket.localAddress)?.name
        } catch (e: SocketException) {
            null
        } ?: return false
        return CABLE_INTERFACES.any { name.startsWith(it) }
    }

    /** The helper's bytes, to the console. The link's queue is kept short: OkHttp closes a link whose queue of
     *  unsent messages passes 16 MB, and a screenshot comes faster than the Wi-Fi takes it. */
    private fun pump(stream: Int, socket: Socket) {
        val header = "{\"mech\": $stream}\n".toByteArray()
        val buffer = ByteArray(PIECE)
        try {
            val input = socket.getInputStream()
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                while (link.queueSize() > MAX_QUEUE) Thread.sleep(QUEUE_WAIT_MS)
                if (!link.sendBytes(header + buffer.copyOf(count))) break
            }
        } catch (e: IOException) {
            // the helper went, or the link did
        } catch (e: InterruptedException) {
            // stopping
        } finally {
            if (streams.remove(stream, socket)) {
                link.tell(JSONObject().put("type", "mech").put("op", "close").put("stream", stream))
            }
            quietly(socket)
        }
    }

    private fun closeAll() {
        for (socket in streams.values) quietly(socket)
        streams.clear()
    }

    private fun quietly(socket: Socket) {
        try {
            socket.close()
        } catch (e: IOException) {
            // closed already
        }
    }

    // The helper, kept in Download/Voice Console/Claude Mechanic

    /** Writes the helper files the console sent, unless the same ones are there already (off the main thread). */
    private fun keep(list: JSONArray) {
        val wanted = (0 until list.length()).mapNotNull { list.optJSONObject(it) }
            .map { it.optString("name") to it.optString("text") }
            .filter { (name, text) -> name.isNotBlank() && !name.contains('/') && text.isNotEmpty() }
        if (wanted.isEmpty()) return
        val digest = MessageDigest.getInstance("SHA-256")
        for ((name, text) in wanted) {
            digest.update(name.toByteArray())
            digest.update(text.toByteArray())
        }
        val hash = digest.digest().joinToString("") { "%02x".format(it) }
        files.execute {
            val done = try {
                if (prefs.getString(KEPT, null) != hash || wanted.any { !there(it.first) }) {
                    for ((name, text) in wanted) write(name, text)
                    prefs.edit().putString(KEPT, hash).apply()
                }
                true
            } catch (e: Exception) {
                Log.w(MainActivity.TAG, "Claude Mechanic: the helper could not be kept in Download", e)
                false
            }
            main.post {
                helperKept = done
                show()
            }
        }
    }

    // This app's own copies of a file: under its name, or the name Android gives it ("Start Claude Mechanic (1).cmd")
    // when a file of that name is there already that this app may not change (one an earlier install of another
    // signing left). Asked for by its name alone, a renamed copy was never found, and every connection to the console
    // left one more: 64 files on a Galaxy S22 (2026-11-07). An app finds only its own files here.
    private fun ownCopies(name: String): Array<String> = arrayOf("$FOLDER/", name, *renamedPatterns(name))

    private fun there(name: String): Boolean =
        context.contentResolver.query(MediaStore.Downloads.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.MediaColumns._ID),
                                      WHERE_COPIES, ownCopies(name), null)?.use { it.count > 0 } ?: false

    /** Replaces this app's own copies of that file (Android lets an app change only its own files). */
    private fun write(name: String, text: String) {
        val resolver = context.contentResolver
        try {
            resolver.delete(MediaStore.Downloads.EXTERNAL_CONTENT_URI, WHERE_COPIES, ownCopies(name))
        } catch (e: SecurityException) {
            // one this app did not make: Android gives the new one another name
        }
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream")
            put(MediaStore.MediaColumns.RELATIVE_PATH, FOLDER)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("Download did not take $name")
        try {
            resolver.openOutputStream(uri)?.use { it.write(text.toByteArray()) } ?: throw IOException("not writable")
            resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
    }

    fun release() {
        stop()
        files.shutdownNow()
    }

    companion object {
        const val CABLE_PORT = 18766  // the console's mechanic.CABLE_PORT, written in the helper
        const val PIECE = 32 * 1024  // the console takes a message of 64 KB at most
        const val MAX_QUEUE = 1L shl 20
        const val QUEUE_WAIT_MS = 20L
        val CABLE_INTERFACES = listOf("rndis", "ncm", "usb")
        val FOLDER = "${Environment.DIRECTORY_DOWNLOADS}/${Downloads.FOLDER}/Claude Mechanic"
        const val WHERE_COPIES = "${MediaStore.MediaColumns.RELATIVE_PATH}=? AND " +
            "(${MediaStore.MediaColumns.DISPLAY_NAME}=? OR ${MediaStore.MediaColumns.DISPLAY_NAME} LIKE ? OR " +
            "${MediaStore.MediaColumns.DISPLAY_NAME} LIKE ?)"
        const val PREFS = "mechanic"
        const val ASK_EACH = "askEach"
        const val KEPT = "kept"
    }
}

/**
 * The names Android gives a copy of `name` it had to rename, as LIKE patterns: before the extension Android knows
 * ("Start Claude Mechanic (12).cmd") and after one it does not ("start-claude-mechanic.py (12)"), both seen 2026-11-07.
 */
fun renamedPatterns(name: String): Array<String> {
    val dot = name.lastIndexOf('.')
    val before = if (dot > 0) "${name.substring(0, dot)} (%)${name.substring(dot)}" else "$name (%)"
    return arrayOf(before, "$name (%)")
}
