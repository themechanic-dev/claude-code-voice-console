package store.themechanic.voiceconsole

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import java.io.File
import org.json.JSONException
import org.json.JSONObject

/**
 * Keeps the phone connected to the console while the app is off screen: the screen dark, the phone in a pocket,
 * Claude's voice in the headphones. Once the app opens with a paired phone, this runs as a foreground service with a
 * notification that says so ("Connected to <computer>", and a Disconnect button), until the person presses Disconnect
 * or unpairs; opening the app connects again. It connects again by itself, too, after Android ended the app's process
 * (it starts this again), after an update of the app or a restart of the phone ([StartAgain]), unless the person
 * left it disconnected. While the app is on screen, it binds here and shows what this hears.
 * The files picked for the next message live here too ([Outbox]), so they keep going to the computer off screen, and
 * so do the files fetched from the computer to open or keep ([Downloads]).
 */
class LinkService : Service(), ConsoleLink.Listener, VoicePlayer.Listener, Outbox.Listener, Downloads.Listener,
    Mechanic.Listener {

    /** What the app's screen hears while it is open. */
    interface Screen {
        fun onStatus(status: ConsoleLink.Status, detail: String)
        fun onState(json: String)
        fun onPairingDone(consoleName: String)
        fun onPairingFailed(reason: String)
        fun onAnswer(json: String)
        fun onSaying(text: String?)
        fun onVoiceLevel(level: Float) {}
        fun onStageNews(json: String) {}
        fun onMessages(json: String)
        fun onPicture(json: String)
        fun onOutbox(json: String)
        fun onOutboxProblem(reason: String)
        fun onDownload(json: String)
        fun onOpenFile(file: File, media: String)
        fun onMechanic(json: String)
        fun onMechanicAsk(json: String?)
    }

    inner class Local : Binder() {
        val service: LinkService get() = this@LinkService
    }

    lateinit var link: ConsoleLink
        private set
    lateinit var outbox: Outbox
        private set
    private lateinit var downloads: Downloads
    /** Claude Mechanic: a friend's computer on this phone's USB cable, passed on to the console. */
    lateinit var mechanic: Mechanic
        private set
    /** What its section shows, kept for a screen that opens later. */
    var mechanicState: String? = null
        private set
    private lateinit var voice: VoicePlayer
    private var screen: Screen? = null
    private var foreground = false
    private var tailscaleTriedAt = 0L

    var status = ConsoleLink.Status.UNPAIRED
        private set
    var detail = ""
        private set
    var state: String? = null
        private set
    var saying: String? = null
        private set
    /** Whether the link is meant to be up: false after Disconnect, until the app opens again. */
    var running = false
        private set
    /** The chat whose conversation the screen shows: asked for again whenever the connection comes back. */
    private var watching: String? = null
    private var staged = false  // the screen's full screen is open: the computer is told again after a new connection
    private var voices = false  // and a conversation with its voice bar, likewise

    override fun onCreate() {
        super.onCreate()
        link = ConsoleLink(applicationContext, this)
        outbox = Outbox(applicationContext, link, this)
        downloads = Downloads(applicationContext, link, this)
        mechanic = Mechanic(applicationContext, link, this)
        voice = VoicePlayer(applicationContext, this)
        val channel = NotificationChannel(CHANNEL, "Connection to the computer", NotificationManager.IMPORTANCE_LOW)
        channel.description = "Shown while this phone stays connected to Voice Console on the computer."
        channel.setShowBadge(false)
        val questions = NotificationChannel(MECHANIC_CHANNEL, "Claude Mechanic questions",
                                            NotificationManager.IMPORTANCE_HIGH)
        questions.description = "Claude asks before each command on a friend's computer, when you turned that on."
        getSystemService(NotificationManager::class.java).createNotificationChannels(listOf(channel, questions))
    }

    override fun onBind(intent: Intent): IBinder = Local()

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_DISCONNECT) {
            disconnect()
            return START_NOT_STICKY
        }
        // No intent: Android started this again after it ended the app's process. ACTION_CONNECT_AGAIN: the app was
        // updated or the phone started again. Either way with no screen: connect, unless the person said not to.
        val again = intent == null || intent.action == ACTION_CONNECT_AGAIN
        // Started to stay connected off screen: Android wants the notification up at once.
        try {
            startForeground(NOTIFICATION_ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
            foreground = true
        } catch (e: IllegalStateException) {  // ForegroundServiceStartNotAllowedException: not allowed from here now
            Log.w(MainActivity.TAG, "could not stay connected off screen", e)
            if (!running) stopSelf()
            return START_NOT_STICKY
        }
        if (again && !running) {
            if (PairingStore.load(this) == null || leftDisconnected(this)) {
                leaveForeground()
                return START_NOT_STICKY
            }
            open()
        }
        return START_STICKY  // ended with the app's process (memory, say): Android starts it again, as above
    }

    override fun onDestroy() {
        voice.stop()
        outbox.release()
        downloads.release()
        mechanic.release()
        link.stop()
        super.onDestroy()
    }

    // What the screen asks for

    /**
     * The screen shows again. What the console sent while it was away (the screen off, the app in the background)
     * never reached it, so the conversation it shows is asked for again, the last messages whole.
     */
    fun attach(screen: Screen) {
        this.screen = screen
        watching?.let { watch(it) }
    }

    /** The screen's full screen is open: the computer sends what is said there and how the voices sound meanwhile. */
    fun stage(on: Boolean) {
        staged = on
        link.tell(JSONObject().put("type", "stage").put("on", on))
    }

    /** A conversation is on the screen: the computer sends how the voices sound meanwhile, for its bar. */
    fun voices(on: Boolean) {
        voices = on
        link.tell(JSONObject().put("type", "voices").put("on", on))
    }

    fun detach(screen: Screen) {
        if (this.screen === screen) this.screen = null
    }

    /** The app opened (or Connect was pressed): connect, and stay connected off screen once paired. */
    fun open() {
        running = true
        remember(this, leftDisconnected = false)
        link.start()
        mechanic.start()
        if (PairingStore.load(this) != null) stayConnected()
    }

    /** The notification's Disconnect: no connection and no voice until the app opens again. */
    fun disconnect() {
        running = false
        remember(this, leftDisconnected = true)
        voice.stop()
        link.stop()
        mechanic.stop()
        outbox.connected(false)
        downloads.connected(false)
        mechanic.connected(false)
        Tailscale.turnOffIfOurs(this)
        leaveForeground()
        status = ConsoleLink.Status.OFFLINE
        detail = "Disconnected."
        screen?.onStatus(status, detail)
    }

    fun stopVoice() = voice.stop()

    /** The person talks into the phone (true) or has stopped (false): Claude's voice falls silent here and on the
     *  computer (which drops what it had yet to say), and nothing more plays here until the person has stopped. */
    fun listening(on: Boolean) {
        voice.hush(on)
        if (on) link.tell(JSONObject().put("type", "silence"))
    }

    /** A picture or file of the conversation, fetched whole: "open" with the phone's own app, or "save" in Downloads. */
    fun fetch(id: String, then: String) = downloads.fetch(id, then)

    /**
     * A message for the chat on air, with the files picked for it: they go to the computer first, then the message
     * names them. Returns false when not connected; otherwise the answer comes as onAnswer.
     */
    fun sendMessage(id: String, text: String): Boolean =
        if (outbox.isEmpty) link.request(JSONObject().put("type", "send").put("id", id).put("text", text))
        else outbox.send(id, text)

    fun finishVoice() = voice.finish()

    /** Shows a chat's conversation: its last messages, then each new one, as onMessages. */
    fun watch(chat: String) {
        watching = chat
        link.tell(JSONObject().put("type", "watch").put("chat", chat))
    }

    fun unwatch() {
        watching = null
        link.tell(JSONObject().put("type", "unwatch"))
    }

    /** One picture of the conversation shown, as it comes into view; it comes as onPicture. */
    fun picture(id: String) = link.tell(JSONObject().put("type", "picture").put("id", id))

    /** "Let Claude work on this phone" switched: Android's debugging on or off, and the console told. */
    fun setRemoteWork(on: Boolean): Boolean {
        val done = RemoteWork.set(this, on)
        tellRemoteWork()
        return done
    }

    private fun tellRemoteWork() {
        RemoteWork.keepWireless(this)  // first, so the console finds it when it looks
        link.tell(JSONObject().put("type", "remote").put("on", RemoteWork.on(this)))
    }

    /** Whether Android lets this app run in the background as long as it needs (no battery saving cuts it off). */
    fun backgroundAllowed(): Boolean =
        getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)

    private fun stayConnected() {
        if (foreground) return
        try {
            ContextCompat.startForegroundService(this, Intent(this, LinkService::class.java))
        } catch (e: IllegalStateException) {  // only allowed while the app is on screen
            Log.w(MainActivity.TAG, "could not stay connected off screen", e)
        }
    }

    private fun leaveForeground() {
        if (foreground) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            foreground = false
        }
        stopSelf()  // gone once the screen lets go too
    }

    // What the console says

    override fun onStatus(status: ConsoleLink.Status, detail: String) {
        this.status = status
        this.detail = detail
        outbox.connected(status == ConsoleLink.Status.CONNECTED)
        downloads.connected(status == ConsoleLink.Status.CONNECTED)
        mechanic.connected(status == ConsoleLink.Status.CONNECTED)
        if (status == ConsoleLink.Status.UNPAIRED) {
            state = null
            voice.stop()
            leaveForeground()
        } else if (foreground) {
            getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification())
        }
        // The console keeps the phone's port 5555 open at home while Claude may work on this phone.
        if (status == ConsoleLink.Status.CONNECTED) tellRemoteWork()
        // A new connection knows nothing of the conversation shown: asked for again.
        if (status == ConsoleLink.Status.CONNECTED) watching?.let { watch(it) }
        if (status == ConsoleLink.Status.CONNECTED && staged) stage(true)  // the full screen too
        if (status == ConsoleLink.Status.CONNECTED && voices) voices(true)  // and the conversation's bar
        // Back within reach without Tailscale (at home): if this app turned it on, it goes off again.
        val through = link.address
        if (status == ConsoleLink.Status.CONNECTED && through != null && !isTailscaleAddress(through)) {
            Tailscale.turnOffIfOurs(this)
        }
        screen?.onStatus(status, detail)
    }

    /**
     * The computer did not answer on this network: if it has a Tailscale address and Tailscale is off, it is turned on
     * (once a minute at most). When it comes up, the phone has a new network and tries again at once.
     */
    override fun onUnreachable() {
        if (!running || !Tailscale.auto(this) || !Tailscale.installed(this) || Tailscale.active(this)) return
        if (PairingStore.load(this)?.addresses?.any { isTailscaleAddress(it) } != true) return
        val now = System.currentTimeMillis()
        if (now - tailscaleTriedAt < TAILSCALE_RETRY_MS) return
        tailscaleTriedAt = now
        Tailscale.turnOn(this)
        Tailscale.watchNames(this)
    }

    override fun onWifiChanged(gone: Boolean) {
        if (!running) return
        if (gone && !Tailscale.onLocalNetwork(this)) onUnreachable()  // no need to wait for the connection to fail
        Tailscale.watchNames(this)
    }

    override fun onState(json: String) {
        state = json
        screen?.onState(json)
    }

    override fun onPairingDone(consoleName: String) {
        stayConnected()
        screen?.onPairingDone(consoleName)
    }

    override fun onPairingFailed(reason: String) {
        screen?.onPairingFailed(reason)
    }

    override fun onAnswer(json: String) {
        try {
            outbox.answered(JSONObject(json))
        } catch (e: JSONException) {
            // not one to look at
        }
        screen?.onAnswer(json)
    }

    override fun onUpload(message: JSONObject) = outbox.onUpload(message)

    override fun onDownloadAnswer(message: JSONObject) = downloads.onAnswer(message)

    override fun onDownloadPiece(id: String, at: Long, data: ByteArray) = downloads.onPiece(id, at, data)

    override fun onDownload(json: String) {
        screen?.onDownload(json)
    }

    override fun onOpenFile(file: File, media: String) {
        screen?.onOpenFile(file, media)
    }

    override fun onOutbox(json: String) {
        screen?.onOutbox(json)
    }

    override fun onOutboxProblem(reason: String) {
        screen?.onOutboxProblem(reason)
    }

    override fun onSendFailed(json: String) {
        screen?.onAnswer(json)
    }

    override fun onMessages(json: String) {
        screen?.onMessages(json)
    }

    override fun onPicture(json: String) {
        screen?.onPicture(json)
    }

    override fun onStageNews(json: String) {
        screen?.onStageNews(json)
    }

    override fun onMechanic(message: JSONObject) = mechanic.onConsole(message)

    override fun onMechanicData(stream: Int, data: ByteArray) = mechanic.onData(stream, data)

    override fun onMechanic(json: String) {
        mechanicState = json
        screen?.onMechanic(json)
    }

    /** A question for the person: on the screen when it is open, else a notification that opens it. */
    override fun onMechanicAsk(json: String?) {
        val notifications = getSystemService(NotificationManager::class.java)
        if (json == null) {
            notifications.cancel(MECHANIC_NOTIFICATION_ID)
            screen?.onMechanicAsk(null)
            return
        }
        screen?.onMechanicAsk(json)
        if (screen == null) {
            val open = PendingIntent.getActivity(this, 2, Intent(this, MainActivity::class.java),
                                                 PendingIntent.FLAG_IMMUTABLE)
            val text = try {
                JSONObject(json).optString("text")
            } catch (e: JSONException) {
                ""
            }
            notifications.notify(MECHANIC_NOTIFICATION_ID, Notification.Builder(this, MECHANIC_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("Claude Mechanic asks")
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setCategory(Notification.CATEGORY_REMINDER)
                .setAutoCancel(true)
                .setContentIntent(open)
                .build())
        }
    }

    override fun onVoice(clip: ByteArray) = voice.add(clip)

    override fun onVoiceStop() = voice.stop()

    override fun onVoiceFinish() = voice.finish()

    override fun onSaying(text: String?) {
        saying = text
        screen?.onSaying(text)
    }

    override fun onVoiceLevel(level: Float) {
        screen?.onVoiceLevel(level)
    }

    private fun notification(): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
                                             PendingIntent.FLAG_IMMUTABLE)
        val disconnect = PendingIntent.getService(this, 1, Intent(this, LinkService::class.java)
            .setAction(ACTION_DISCONNECT), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(detail.ifEmpty { "Connecting…" })
            .setOngoing(true)
            .setShowWhen(false)
            .setCategory(Notification.CATEGORY_SERVICE)
            .apply {
                // Android 12's: shown at once. Called on Android 11 (this app's oldest) it crashed the link's service.
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
                }
            }
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(Icon.createWithResource(this, R.drawable.ic_notification),
                                                   "Disconnect", disconnect).build())
            .build()
    }

    companion object {
        const val CHANNEL = "link"
        const val NOTIFICATION_ID = 1
        const val ACTION_DISCONNECT = "store.themechanic.voiceconsole.DISCONNECT"
        const val ACTION_CONNECT_AGAIN = "store.themechanic.voiceconsole.CONNECT_AGAIN"
        private const val STATE = "link"  // preferences: whether the person left it disconnected

        /** The notification's Disconnect was pressed and the app not opened since: nothing connects by itself. */
        fun leftDisconnected(context: Context): Boolean =
            context.getSharedPreferences(STATE, Context.MODE_PRIVATE).getBoolean("leftDisconnected", false)

        private fun remember(context: Context, leftDisconnected: Boolean) {
            context.getSharedPreferences(STATE, Context.MODE_PRIVATE)
                .edit { putBoolean("leftDisconnected", leftDisconnected) }
        }
        const val TAILSCALE_RETRY_MS = 60_000L
        const val MECHANIC_CHANNEL = "mechanic"
        const val MECHANIC_NOTIFICATION_ID = 2
    }
}
