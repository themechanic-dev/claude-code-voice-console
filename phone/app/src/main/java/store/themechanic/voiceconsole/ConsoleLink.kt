package store.themechanic.voiceconsole

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Handler
import android.os.Looper
import android.util.Log
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.encodeUtf8
import okio.ByteString.Companion.toByteString
import org.json.JSONException
import org.json.JSONObject

/**
 * The connection to the console. Pairing happens once, with the QR code's one-time secret; after that the phone says
 * hello with the key the console gave it. A dropped connection is tried again 2, 4, 8… up to 30 seconds apart, and at
 * once when the phone gets a network, for as long as the link is started. Everything the listener hears, it hears on
 * the main thread.
 */
class ConsoleLink(private val context: Context, private val listener: Listener) {

    interface Listener {
        fun onStatus(status: Status, detail: String)
        fun onState(json: String)
        fun onPairingDone(consoleName: String)
        fun onPairingFailed(reason: String)
        /** How a request went: {"type": "done", "id"} or {"type": "failed", "id", "reason"}. */
        fun onAnswer(json: String)
        /** One sentence of Claude's voice: a line of JSON, then its MP3. */
        fun onVoice(clip: ByteArray)
        /** Claude's voice is to fall silent now. */
        fun onVoiceStop()
        /** Claude's voice is to say the sentence it is on to its end, and nothing more of what came (another chat). */
        fun onVoiceFinish()
        /** None of the computer's addresses answered (it may be away from this network). */
        fun onUnreachable() {}
        /** A Wi-Fi came, or went. */
        fun onWifiChanged(gone: Boolean) {}
        /** Messages of the chat whose conversation is shown: {"type": "messages", "chat", "items", "replace"}. */
        fun onMessages(json: String) {}
        /** One of its pictures: {"type": "picture", "id", "media", "data"}, or "missing". */
        fun onPicture(json: String) {}
        /** For the full screen, while it is open: {"type": "said", "text", "ms"} (a sentence starting on the computer)
         *  or {"type": "live", "claude", "you"} (how the voices sound, ten times a second). */
        fun onStageNews(json: String) {}
        /** How a file this phone sends is coming on: "upload", "uploading", "uploaded" or "uploadFailed" (Outbox). */
        fun onUpload(message: JSONObject) {}
        /** About a file fetched from the computer: "download" (its name and size), "downloaded", "downloadFailed". */
        fun onDownloadAnswer(message: JSONObject) {}
        /** One piece of a file fetched from the computer (Downloads). */
        fun onDownloadPiece(id: String, at: Long, data: ByteArray) {}
        /** Claude Mechanic's messages ("mechState", "mechFiles", "mechAsk", "mechAskDone", "mech") ([Mechanic]). */
        fun onMechanic(message: JSONObject) {}
        /** Bytes for a helper on the cable ([Mechanic]): heard on the link's own thread, not the main one, in order. */
        fun onMechanicData(stream: Int, data: ByteArray) {}
    }

    enum class Status { UNPAIRED, CONNECTING, CONNECTED, OFFLINE }

    private val main = Handler(Looper.getMainLooper())
    private var socket: WebSocket? = null
    private var generation = 0  // a socket's events count only while it is the current one
    private var running = false
    /** Whether the console said welcome (or paired) on the connection now open. Read from other threads too. */
    @Volatile var connected = false
        private set
    private var retryDelay = FIRST_RETRY_MS
    private val retry = Runnable { connect() }
    private var client: Pair<String, OkHttpClient>? = null  // fingerprint → its client
    /** The address of the computer that answered, while connected. */
    var address: String? = null
        private set

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            main.post {
                if (running && socket == null) {
                    main.removeCallbacks(retry)
                    retryDelay = FIRST_RETRY_MS
                    connect()
                }
            }
        }
    }

    // A Wi-Fi came up: back home, maybe, while still talking to the computer through Tailscale.
    private val wifi = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            main.postDelayed({ checkHome() }, HOME_CHECK_DELAY_MS)  // the Wi-Fi's own address and routes settle first
            main.post { listener.onWifiChanged(gone = false) }
        }

        override fun onLost(network: Network) {
            main.post {
                listener.onWifiChanged(gone = true)
                leaveHome()
            }
        }
    }

    fun start() {
        if (running) return
        running = true
        context.getSystemService(ConnectivityManager::class.java)?.apply {
            registerDefaultNetworkCallback(network)
            registerNetworkCallback(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(),
                                    wifi)
        }
        connect()
    }

    fun stop() {
        if (!running) return
        running = false
        main.removeCallbacks(retry)
        for (callback in listOf(network, wifi)) {
            try {
                context.getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(callback)
            } catch (e: IllegalArgumentException) {
                // was not registered
            }
        }
        main.removeCallbacksAndMessages(null)
        close()
    }

    /**
     * On a Wi-Fi now, but talking to the computer through Tailscale: if the computer answers at one of its home
     * addresses, the link moves there (the service then turns off a Tailscale this app turned on). Looked at off the
     * main thread; a TCP connection that only opens and closes, nothing sent.
     */
    private fun checkHome() {
        val through = address ?: return
        if (!running || !connected || !isTailscaleAddress(through)) return
        val pairing = PairingStore.load(context) ?: return
        val home = pairing.addresses.filter { !isTailscaleAddress(it) }
        if (home.isEmpty()) return
        Thread({
            val reachable = home.firstOrNull { answers(it, pairing.port) } ?: return@Thread
            main.post {
                if (running && connected && address == through) {
                    Log.d(MainActivity.TAG, "the computer answers at home ($reachable): leaving Tailscale")
                    close()
                    connect()
                }
            }
        }, "home-check").start()
    }

    /**
     * A Wi-Fi went while talking to the computer at a home address: that connection is gone, though nothing says so for
     * half a minute (measured 2026-11-06). The link moves now, Tailscale's address first.
     */
    private fun leaveHome() {
        val through = address ?: return
        if (!running || isTailscaleAddress(through)) return
        Log.d(MainActivity.TAG, "the Wi-Fi went: leaving $through")
        close()
        main.removeCallbacks(retry)
        retryDelay = FIRST_RETRY_MS
        connect(offWifi = true)
    }

    private fun answers(host: String, port: Int): Boolean = try {
        Socket().use { it.connect(InetSocketAddress(host, port), HOME_CHECK_TIMEOUT_MS) }
        true
    } catch (e: IOException) {
        false
    }

    /** Pairs with the console of a scanned code. The answer comes as onPairingDone or onPairingFailed. */
    fun pair(link: PairingLink, deviceName: String) {
        main.removeCallbacks(retry)
        close()
        val first = JSONObject().put("type", "pair").put("secret", link.secret).put("device", deviceName)
        listener.onStatus(Status.CONNECTING, "Pairing with ${link.consoleName}…")
        open(link.addresses, link.port, clientFor(link.fingerprint), first, link, 0)
    }

    /**
     * Unpairs this phone. Returns whether the console heard it (then it forgets the phone too); if it did not, the
     * phone has to be removed on the computer as well.
     */
    fun forget(): Boolean {
        val told = connected && socket?.send(JSONObject().put("type", "forget").toString()) == true
        close()  // OkHttp sends what is queued before it closes
        PairingStore.clear(context)
        listener.onStatus(Status.UNPAIRED, "")
        return told
    }

    /**
     * Sends a request to the console: a message for the chat on air, or a chat to put on air. Returns false when not
     * connected; otherwise its answer comes as onAnswer, or never if the connection drops first.
     */
    fun request(message: JSONObject): Boolean = connected && socket?.send(message.toString()) == true

    /** Tells the console something that needs no answer, while connected. */
    fun tell(message: JSONObject) {
        if (connected) socket?.send(message.toString())
    }

    /** A piece of a file this phone sends (Outbox), or of a helper's connection (Mechanic); false when it cannot go
     *  now. Safe from any thread. */
    fun sendBytes(data: ByteArray): Boolean = connected && socket?.send(data.toByteString()) == true

    /** Bytes sent and not yet on their way: OkHttp closes the link when this passes 16 MB. */
    fun queueSize(): Long = socket?.queueSize() ?: 0L

    /** `offWifi`: known to be off the Wi-Fi, which a VPN over it can go on claiming for a moment. */
    private fun connect(offWifi: Boolean = false) {
        if (!running || socket != null) return
        val pairing = PairingStore.load(context)
        if (pairing == null) {
            listener.onStatus(Status.UNPAIRED, "")
            return
        }
        listener.onStatus(Status.CONNECTING, "Connecting to ${pairing.consoleName}…")
        val hello = JSONObject().put("type", "hello").put("deviceId", pairing.deviceId).put("token", pairing.token)
        val addresses = orderForNetwork(pairing.addresses, !offWifi && Tailscale.onLocalNetwork(context))
        open(addresses, pairing.port, clientFor(pairing.fingerprint), hello, null, 0)
    }

    private fun clientFor(fingerprint: String): OkHttpClient {
        client?.let { (pinned, made) -> if (pinned == fingerprint) return made }
        return pinnedClient(fingerprint).also { client = fingerprint to it }
    }

    private fun close() {
        generation += 1
        connected = false
        address = null
        socket?.close(1000, null)
        socket = null
    }

    /** Tries the addresses in order; `pairing` is the scanned code while pairing, null when saying hello. */
    private fun open(addresses: List<String>, port: Int, client: OkHttpClient, first: JSONObject,
                     pairing: PairingLink?, index: Int) {
        val current = ++generation
        val address = addresses[index]
        val opened = AtomicBoolean(false)
        val request = Request.Builder().url("wss://$address:$port/").build()
        socket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                opened.set(true)
                webSocket.send(first.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                main.post { if (current == generation) received(text, pairing, address) }
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                val mechanic = mechanicPiece(bytes)
                if (mechanic != null) {  // written to the helper here, in order: not through the main thread
                    if (current == generation && connected) listener.onMechanicData(mechanic.first, mechanic.second)
                    return
                }
                val piece = downloadPiece(bytes)
                if (piece != null) {
                    val (id, at, data) = piece
                    main.post { if (current == generation && connected) listener.onDownloadPiece(id, at, data) }
                    return
                }
                val clip = bytes.toByteArray()
                main.post { if (current == generation && connected) listener.onVoice(clip) }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                main.post { if (current == generation) closed(code, pairing) }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                main.post {
                    if (current != generation) return@post
                    socket = null
                    connected = false
                    when {
                        !opened.get() && index + 1 < addresses.size ->
                            open(addresses, port, client, first, pairing, index + 1)
                        pairing != null -> failedPairing(unreachable(pairing.consoleName))
                        else -> {
                            listener.onUnreachable()
                            dropped(unreachable(PairingStore.load(context)?.consoleName ?: "your computer"))
                        }
                    }
                }
            }
        })
    }

    private fun received(text: String, pairing: PairingLink?, address: String) {
        val message = try {
            JSONObject(text)
        } catch (e: JSONException) {
            return
        }
        when (message.optString("type")) {
            "paired" -> {
                if (pairing == null) return
                val saved = Pairing(message.getString("deviceId"), message.getString("token"),
                                    firstOf(pairing.addresses, address), pairing.port, pairing.fingerprint,
                                    pairing.consoleName)
                PairingStore.save(context, saved)
                becameConnected(saved.consoleName, address)
                listener.onPairingDone(saved.consoleName)
            }
            "welcome" -> {
                val pairing = PairingStore.load(context) ?: return
                if (pairing.addresses.first() != address) {  // the address that answered is tried first next time
                    PairingStore.save(context, pairing.copy(addresses = firstOf(pairing.addresses, address)))
                }
                becameConnected(pairing.consoleName, address)
            }
            "addresses" -> {  // where the computer can be reached now: a new Tailscale address, say
                val saved = PairingStore.load(context) ?: return
                val list = message.optJSONArray("addresses") ?: return
                val console = (0 until list.length()).map { list.optString(it) }.filter { it.isNotBlank() }
                val port = message.optInt("port").takeIf { it in 1..65535 } ?: saved.port
                if (console.isNotEmpty()) {
                    PairingStore.save(context, saved.copy(addresses = mergeAddresses(console, address), port = port))
                }
            }
            "state" -> listener.onState(text)
            "done", "failed" -> listener.onAnswer(text)
            "messages" -> listener.onMessages(text)
            "picture" -> listener.onPicture(text)
            "said", "live" -> listener.onStageNews(text)
            "voiceStop" -> listener.onVoiceStop()
            "voiceFinish" -> listener.onVoiceFinish()
            "upload", "uploading", "uploaded", "uploadFailed" -> listener.onUpload(message)
            "download", "downloaded", "downloadFailed" -> listener.onDownloadAnswer(message)
            "mechState", "mechFiles", "mechAsk", "mechAskDone", "mech" -> listener.onMechanic(message)
        }
    }

    private fun becameConnected(name: String, through: String) {
        connected = true
        address = through
        retryDelay = FIRST_RETRY_MS
        listener.onStatus(Status.CONNECTED, if (isTailscaleAddress(through)) "Connected to $name through Tailscale"
                                            else "Connected to $name")
    }

    private fun closed(code: Int, pairing: PairingLink?) {
        socket = null
        connected = false
        val name = PairingStore.load(context)?.consoleName ?: "your computer"
        when {
            pairing != null && code == BAD_PAIRING ->
                failedPairing("The code did not work: it ran out or was already used. Press Pair a phone on the " +
                              "computer for a new one.")
            pairing != null -> failedPairing("${pairing.consoleName} closed the connection before pairing finished.")
            code == NOT_PAIRED -> {
                PairingStore.clear(context)
                listener.onStatus(Status.UNPAIRED, "This phone was removed on $name. Pair it again.")
            }
            code == GOING_AWAY -> dropped("The Phone switch on $name is off.")
            else -> dropped("The connection to $name dropped.")
        }
    }

    private fun failedPairing(reason: String) {
        listener.onPairingFailed(reason)
        if (PairingStore.load(context) != null) connect()  // a phone paired before goes back to its own console
        else listener.onStatus(Status.UNPAIRED, "")
    }

    private fun dropped(reason: String) {
        if (!running) return
        val seconds = retryDelay / 1000
        listener.onStatus(Status.OFFLINE, "$reason Trying again in $seconds s.")
        main.postDelayed(retry, retryDelay)
        retryDelay = minOf(retryDelay * 2, MAX_RETRY_MS)
    }

    private fun unreachable(name: String) =
        "Cannot reach $name. Is the phone on the same Wi-Fi, and the Phone switch on the computer on?"

    private fun firstOf(addresses: List<String>, address: String) = listOf(address) + addresses.filter { it != address }

    /** A binary message that is a piece of a fetched file (its line of JSON names it, {"download": id, "at"}), not a
     *  sentence of Claude's voice: the file's id, where the piece starts, and its bytes. */
    private fun downloadPiece(bytes: ByteString): Triple<String, Long, ByteArray>? {
        val newline = bytes.indexOf(NEWLINE)
        if (newline <= 0) return null
        val header = bytes.substring(0, newline).utf8()
        if (!header.contains("\"download\"")) return null
        val json = try {
            JSONObject(header)
        } catch (e: JSONException) {
            return null
        }
        val id = json.optString("download").takeIf { it.isNotEmpty() } ?: return null
        return Triple(id, json.optLong("at"), bytes.substring(newline + 1).toByteArray())
    }

    /** A binary message of a helper's connection ({"mech": stream}, then its bytes): the stream and the bytes. */
    private fun mechanicPiece(bytes: ByteString): Pair<Int, ByteArray>? {
        if (!bytes.startsWith(MECH_PREFIX)) return null
        val newline = bytes.indexOf(NEWLINE)
        if (newline <= 0 || newline > 32) return null
        val stream = bytes.substring(MECH_PREFIX.size, newline).utf8().trimEnd('}').trim().toIntOrNull() ?: return null
        return stream to bytes.substring(newline + 1).toByteArray()
    }

    companion object {
        private val NEWLINE = "\n".encodeUtf8()
        private val MECH_PREFIX = "{\"mech\": ".encodeUtf8()
        const val FIRST_RETRY_MS = 2_000L
        const val HOME_CHECK_DELAY_MS = 3_000L
        const val HOME_CHECK_TIMEOUT_MS = 1_500
        const val MAX_RETRY_MS = 30_000L
        const val GOING_AWAY = 1001
        const val NOT_PAIRED = 4401
        const val BAD_PAIRING = 4403
    }
}
