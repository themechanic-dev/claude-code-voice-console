package store.themechanic.voiceconsole

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.content.IntentCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.webkit.WebViewAssetLoader
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/**
 * The app's one screen: a WebView showing the pages in assets/web/, and this shell around it for what a page cannot
 * do: the QR code scanner (Google Play's, which needs no camera permission), links that open the app
 * (voiceconsole://pair?…), which pair only after the person says yes, and the connection to the console, which lives
 * in [LinkService] so that it lasts with the screen off. While on screen, this binds to the service and shows what it
 * hears; opening the app connects. Files for a message come from Android's own pickers (photos, files) and the phone's
 * camera app, none of which needs a permission, or from another app's Share.
 */
class MainActivity : ComponentActivity(), LinkService.Screen, Dictation.Listener {

    private lateinit var web: WebView
    private lateinit var backdrop: Backdrop
    private var service: LinkService? = null
    private var pageReady = false
    private var status = ConsoleLink.Status.UNPAIRED
    private var detail = ""
    private var state: String? = null
    private var saying: String? = null
    private var waitingLink: PairingLink? = null  // from a link that opened the app, until the person says yes
    private var remotePortOpen: Boolean? = null  // port 5555, looked at off the main thread
    private lateinit var dictation: Dictation
    private var shared: List<Uri> = emptyList()  // files another app shared, until the service is there to take them
    private var sharedText: String? = null  // and words, for the message field once the page is ready
    private var showShared = false  // the page is yet to show what was shared
    private var photo: File? = null  // where the camera app is putting the photo it takes
    private lateinit var deviceWatch: DeviceWatch  // the phone's instruments, read while the full screen is open
    private var staged = false  // the page's full screen is open
    private var voiced = false  // the page shows a conversation, with the voice's bar under it
    // A code read while this screen had let go of the service (the scanner covers it, and a code works only once).
    private var readyToPair: PairingLink? = null

    private val bound = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            val linked = (binder as LinkService.Local).service
            service = linked
            linked.attach(this@MainActivity)
            linked.open()
            if (staged) linked.stage(true)  // back on screen with the full screen open
            if (voiced) linked.voices(true)  // or a conversation
            status = linked.status
            detail = linked.detail
            state = linked.state
            saying = linked.saying
            pushStatus()
            state?.let { send("state", it) }
            send("saying", saying ?: "")
            send("outbox", linked.outbox.json())
            pushMechanic(linked)
            readyToPair?.let {
                readyToPair = null
                linked.link.pair(it, deviceName())
            }
            takeShared()
        }

        override fun onServiceDisconnected(name: ComponentName) {
            service = null
        }
    }

    // Battery saver switched on or off: the page's animated background rests or plays.
    private val powerSaveChanged = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = pushStatus()
    }

    // Asked once, after the first connection: without it the notification that keeps the link up is not shown.
    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    // Files for the next message: Android's photo picker, its file picker, and the camera app. None needs a permission:
    // each gives this app the files the person chose, and only those.
    private val pickPhotos = registerForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(Outbox.MAX_FILES)) {
        if (it.isNotEmpty()) service?.outbox?.add(it)
    }
    private val pickFiles = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) {
        if (it.isNotEmpty()) service?.outbox?.add(it)
    }
    private val takePhoto = registerForActivityResult(ActivityResultContracts.TakePicture()) { taken ->
        val file = photo ?: return@registerForActivityResult
        photo = null
        val outbox = service?.outbox
        if (taken && file.length() > 0 && outbox != null) outbox.addPhoto(file) else file.delete()
    }

    // Asked at the first press of Voice: the microphone, for the phone's speech recognition.
    private val askMicrophone = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) startListening()
        else onDone("", "Voice Console needs the microphone to listen. Allow it in Android's settings for the app, " +
                        "or write the message instead.")
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        photo = savedInstanceState?.getString(PHOTO)?.let { File(it) }  // the camera app was open when Android let go
        val night = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK == Configuration.UI_MODE_NIGHT_YES
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = !night
            isAppearanceLightNavigationBars = !night
        }

        val loader = WebViewAssetLoader.Builder()
            .setDomain(DOMAIN)
            .addPathHandler("/", WebViewAssetLoader.AssetsPathHandler(this))
            .build()
        web = WebView(this).apply {
            layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            setBackgroundColor(Color.TRANSPARENT)  // the animated background, behind the page, shows through
            webViewClient = PagesOnly(loader)
            webChromeClient = object : WebChromeClient() {
                override fun onConsoleMessage(m: ConsoleMessage): Boolean {
                    Log.d(TAG, "page: ${m.message()} @${m.lineNumber()}")
                    return true
                }
            }
            addJavascriptInterface(Bridge(), "Android")
        }
        // The window reaches under the system bars (target SDK 36): the root, there from the start, takes their room
        // and keeps the page out of it. A listener on a view added later would never hear the insets. The animated
        // background lies under the root, across the whole screen, the system bars' room too.
        val root = FrameLayout(this)
        root.addView(web)
        backdrop = Backdrop(this)
        val screen = FrameLayout(this)
        screen.addView(backdrop.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                                                               ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER))
        screen.addView(root)
        screen.addOnLayoutChangeListener { view, _, _, _, _, _, _, _, _ -> backdrop.cover(view.width, view.height) }
        setContentView(screen)
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                web.evaluateJavascript("window.back && window.back()") { handled ->
                    if (handled != "true") {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                        isEnabled = true
                    }
                }
            }
        })

        dictation = Dictation(this, this)
        deviceWatch = DeviceWatch(this) { json -> send("device", json) }
        if (PairingStore.load(this) != null) status = ConsoleLink.Status.CONNECTING  // until the service says
        web.loadUrl("https://$DOMAIN/web/index.html")
        takeLink(intent)
        keepShared(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        takeLink(intent)
        keepShared(intent)
        takeShared()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        photo?.let { outState.putString(PHOTO, it.path) }
    }

    override fun onStart() {
        super.onStart()
        bindService(Intent(this, LinkService::class.java), bound, Context.BIND_AUTO_CREATE)
        ContextCompat.registerReceiver(this, powerSaveChanged, IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED),
                                       ContextCompat.RECEIVER_NOT_EXPORTED)
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
        backdrop.resume()
        if (staged) deviceWatch.start()
        checkRemotePort()
        pushStatus()  // back from the battery settings, say, with the answer
    }

    override fun onPause() {
        web.onPause()
        backdrop.pause()  // not seen: the animated background rests
        deviceWatch.stop()  // and the phone's instruments with it
        super.onPause()
    }

    override fun onDestroy() {
        backdrop.release()
        deviceWatch.stop()
        dictation.release()
        super.onDestroy()
    }

    override fun onStop() {
        if (dictation.listening) {
            dictation.stop()  // off screen: what was heard stays in the field
            service?.listening(false)  // now: its end comes once the service is let go, too late to unhush the voice
        }
        if (staged) service?.stage(false)  // not seen: the computer stops sending the full screen's news
        if (voiced) service?.voices(false)  // and the voices for the conversation's bar
        unregisterReceiver(powerSaveChanged)
        service?.detach(this)
        service = null
        unbindService(bound)
        super.onStop()
    }

    // What the console says, through the service

    override fun onStatus(status: ConsoleLink.Status, detail: String) {
        this.status = status
        this.detail = detail
        if (status == ConsoleLink.Status.UNPAIRED) state = null
        if (status == ConsoleLink.Status.CONNECTED) askForNotificationsOnce()
        pushStatus()
    }

    override fun onState(json: String) {
        state = json
        send("state", json)
    }

    override fun onPairingDone(consoleName: String) = send("paired", consoleName)

    override fun onPairingFailed(reason: String) = send("pairError", reason)

    override fun onAnswer(json: String) = send("answer", json)

    override fun onMessages(json: String) = send("messages", json)

    override fun onPicture(json: String) = send("picture", json)

    override fun onOutbox(json: String) = send("outbox", json)

    override fun onOutboxProblem(reason: String) = send("outboxProblem", reason)

    override fun onDownload(json: String) = send("download", json)

    override fun onMechanic(json: String) = send("mechanic", json)

    override fun onMechanicAsk(json: String?) = send("mechanicAsk", json ?: "")

    /** Claude Mechanic's section and the question open now, for a page that shows again. */
    private fun pushMechanic(linked: LinkService) {
        linked.mechanicState?.let { send("mechanic", it) }
        send("mechanicAsk", linked.mechanic.asking?.toString() ?: "")
    }

    /**
     * Android's page with the USB tethering switch: the page Samsung and Android call "Hotspot & tethering". Its name
     * differs between phones, so the way to it is tried in turn, down to the network settings.
     */
    private fun openTethering() {
        val ways = listOf(
            Intent("android.settings.TETHER_SETTINGS"),
            Intent().setClassName("com.android.settings", "com.android.settings.TetherSettings"),
            Intent().setClassName("com.android.settings", "com.android.settings.Settings\$TetherSettingsActivity"),
            Intent(Settings.ACTION_WIRELESS_SETTINGS))
        for (way in ways) {
            try {
                startActivity(way)
                return
            } catch (e: ActivityNotFoundException) {
                // the next way
            } catch (e: SecurityException) {
                // not open to other apps on this phone
            }
        }
    }

    /** A fetched file, opened with the phone's own app for its kind, which may only read it. */
    override fun onOpenFile(file: File, media: String) {
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, media).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        try {
            startActivity(view)
        } catch (e: ActivityNotFoundException) {
            send("download", JSONObject().put("id", "").put("name", file.name).put("state", "failed")
                .put("reason", "No app on this phone opens it. Save it instead.").toString())
        }
    }

    override fun onSaying(text: String?) {
        saying = text
        send("saying", text ?: "")
    }

    /** What is said on the computer and how the voices sound there, for the full screen while it is open, and the
     *  voices for a conversation's bar while one is shown. */
    override fun onStageNews(json: String) {
        if (staged || voiced) send("stage", json)
    }

    /** How loud Claude's voice plays on this phone, twenty times a second: for the full screen's graph and a
     *  conversation's bar only. */
    override fun onVoiceLevel(level: Float) {
        if (staged || voiced) send("voiceLevel", String.format(Locale.ROOT, "%.3f", level))
    }

    /** The page's full screen opened or closed: its instruments read, and the screen kept on, only while it is open. */
    private fun stage(on: Boolean) {
        staged = on
        service?.stage(on)
        // The system bars go too, as in any full screen; a swipe from the edge shows them for a moment.
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        if (on) {
            deviceWatch.start()
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            bars.hide(WindowInsetsCompat.Type.systemBars())
        } else {
            deviceWatch.stop()
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            bars.show(WindowInsetsCompat.Type.systemBars())
        }
    }

    // What the page asks the console for

    /**
     * A message for the chat on air ({"type": "send", "id", "text"}: with the files picked for it), a running chat to
     * put on air ({"type": "air", "id", "chat"}), or a chat that is not running to open on the computer ({"type":
     * "open", "id", "chat"}: the Claude app's id), passed on with those fields only. A message silences Claude's voice
     * first: the person is talking now. Picking a chat lets it say the sentence it is on to its end and drops the
     * rest, as the computer does. One that cannot go out is answered at once as failed.
     */
    private fun request(json: String) {
        val asked = try {
            JSONObject(json)
        } catch (e: JSONException) {
            return
        }
        val id = asked.optString("id")
        val kind = asked.optString("type")
        val message = when (kind) {
            "send" -> null
            "air" -> JSONObject().put("type", "air").put("chat", asked.optString("chat"))
            "open" -> JSONObject().put("type", "open").put("chat", asked.optString("chat"))
            else -> return
        }
        if (id.isEmpty()) return
        val linked = service
        if (kind == "send") linked?.stopVoice() else linked?.finishVoice()
        val went = when {
            linked == null -> false
            message == null -> linked.sendMessage(id, asked.optString("text"))
            else -> linked.link.request(message.put("id", id))
        }
        if (!went) {
            send("answer", JSONObject().put("type", "failed").put("id", id)
                .put("reason", "Not connected to the computer.").toString())
        }
    }

    // Files for the next message

    /** Photos (Android's photo picker), Camera (the phone's camera app) or Files (Android's file picker). */
    private fun pick(kind: String) {
        try {
            when (kind) {
                "photos" -> pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                "files" -> pickFiles.launch(arrayOf("*/*"))
                "camera" -> {
                    val folder = File(cacheDir, "camera").apply { mkdirs() }
                    val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.ROOT).format(Date())
                    val file = File(folder, "IMG_$stamp.jpg")
                    photo = file
                    takePhoto.launch(FileProvider.getUriForFile(this, "$packageName.files", file))
                }
            }
        } catch (e: Exception) {  // no camera app, say
            Log.w(TAG, "could not pick $kind", e)
            photo = null
            send("outboxProblem", if (kind == "camera") "This phone has no camera app to take a photo with."
                                  else "This phone could not open its picker.")
        }
    }

    /** Another app's Share: its files, and any words, kept until the service and the page are there to take them. */
    private fun keepShared(intent: Intent?) {
        val action = intent?.action
        if (action != Intent.ACTION_SEND && action != Intent.ACTION_SEND_MULTIPLE) return
        shared = shared + if (action == Intent.ACTION_SEND) {
            // IntentCompat: the typed getParcelable…Extra are Android 13's, and Share crashed on 11 and 12.
            listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
        } else {
            IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
        }
        intent.getStringExtra(Intent.EXTRA_TEXT)?.takeIf { it.isNotBlank() && shared.isEmpty() }?.let { sharedText = it }
        setIntent(Intent(this, MainActivity::class.java))  // a turned screen does not share them again
    }

    private fun takeShared() {
        val outbox = service?.outbox
        if (outbox != null && shared.isNotEmpty()) {
            outbox.add(shared)
            shared = emptyList()
            showShared = true
        }
        if (pageReady && (showShared || sharedText != null)) {
            send("shared", sharedText ?: "")  // the page opens the chat on air, with the words in its field
            showShared = false
            sharedText = null
        }
    }

    // Voice: the phone's speech recognition fills the message field

    private fun listen(on: Boolean) {
        if (!on) {
            dictation.stop()
            return
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) startListening()
        else askMicrophone.launch(Manifest.permission.RECORD_AUDIO)
    }

    private fun startListening() {
        service?.listening(true)  // the microphone would hear Claude's voice, and the person would talk over it
        dictation.start()
    }

    override fun onHeard(text: String) =
        send("listen", JSONObject().put("state", "listening").put("text", text).toString())

    override fun onLevel(level: Float) = send("level", String.format(java.util.Locale.ROOT, "%.3f", level))

    override fun onDone(text: String, problem: String?) {
        service?.listening(false)
        val data = JSONObject().put("state", if (problem == null) "done" else "error").put("text", text)
        if (problem != null) data.put("error", problem)
        send("listen", data.toString())
    }

    // Pairing

    private fun scan() {
        val options = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
        GmsBarcodeScanning.getClient(this, options).startScan()
            .addOnSuccessListener { code ->
                val parsed = PairingLink.parse(code.rawValue ?: "")
                if (parsed == null) send("pairError", "That is not a Voice Console code. Scan the code the computer shows.")
                else pairWith(parsed)
            }
            .addOnFailureListener { error ->
                Log.e(TAG, "the code scanner failed", error)
                send("pairError", "The code scanner could not start: ${error.message ?: "unknown error"}")
            }
    }

    private fun takeLink(intent: Intent?) {
        val text = intent?.takeIf { it.action == Intent.ACTION_VIEW }?.dataString ?: return
        val parsed = PairingLink.parse(text)
        if (parsed == null) {
            send("pairError", "That link is not a Voice Console pairing link.")
            return
        }
        waitingLink = parsed
        pushWaitingLink()
    }

    private fun pushWaitingLink() {
        val waiting = waitingLink ?: return
        send("confirmLink", JSONObject().put("consoleName", waiting.consoleName)
            .put("address", "${waiting.addresses.first()}:${waiting.port}").toString())
    }

    private fun pairWith(link: PairingLink) {
        val linked = service
        if (linked == null) readyToPair = link  // back from the scanner, before the service is: it waits for the service
        else linked.link.pair(link, deviceName())
    }

    private fun askForNotificationsOnce() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return
        val prefs = getSharedPreferences(UI_PREFS, MODE_PRIVATE)
        if (prefs.getBoolean(ASKED_NOTIFICATIONS, false)) return
        prefs.edit().putBoolean(ASKED_NOTIFICATIONS, true).apply()
        askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    /** Android's own question: may this app run in the background without battery saving cutting it off? */
    @SuppressLint("BatteryLife")  // the voice in a pocket is the point of the app
    private fun allowBackground() {
        try {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        } catch (e: Exception) {
            Log.w(TAG, "the battery question could not be asked", e)
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    /** Whether port 5555 answers, for the settings card; a network look, so not on the main thread. */
    private fun checkRemotePort() {
        Thread({
            val open = RemoteWork.portOpen()
            runOnUiThread {
                remotePortOpen = open
                pushStatus()
            }
        }, "port-check").start()
    }

    private fun openTailscale() {
        val launch = packageManager.getLaunchIntentForPackage(Tailscale.PACKAGE)
        val intent = launch ?: Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=${Tailscale.PACKAGE}"))
        try {
            startActivity(intent)
        } catch (e: Exception) {
            startActivity(Intent(Intent.ACTION_VIEW,
                                 Uri.parse("https://play.google.com/store/apps/details?id=${Tailscale.PACKAGE}")))
        }
    }

    private fun deviceName(): String =
        Settings.Global.getString(contentResolver, Settings.Global.DEVICE_NAME)?.takeIf { it.isNotBlank() }
            ?: Build.MODEL

    // To the page

    private fun pushStatus() {
        val pairing = PairingStore.load(this)
        val data = JSONObject().put("status", status.name.lowercase()).put("detail", detail)
            .put("stopped", pairing != null && service?.running == false)
            .put("background", service?.backgroundAllowed() ?: true)
            .put("powerSave", getSystemService(PowerManager::class.java).isPowerSaveMode)
            .put("tailscale", Tailscale.state(this).name.lowercase())
            .put("tailscaleAuto", Tailscale.auto(this))
            .put("remote", JSONObject().put("allowed", RemoteWork.allowed(this)).put("on", RemoteWork.on(this))
                .put("port", RemoteWork.PORT).put("portOpen", remotePortOpen ?: JSONObject.NULL))
        if (pairing != null) {
            data.put("consoleName", pairing.consoleName).put("port", pairing.port)
                .put("addresses", JSONArray(pairing.addresses)).put("deviceName", deviceName())
        }
        send("status", data.toString())
    }

    /** Sends an event to the page. The data goes as a JSON string, never as code. */
    private fun send(kind: String, data: String) {
        if (!pageReady) return
        web.post {
            web.evaluateJavascript(
                "window.fromAndroid && window.fromAndroid(${JSONObject.quote(kind)}, ${JSONObject.quote(data)})", null)
        }
    }

    /** What the page may ask for. Runs on the main thread. */
    inner class Bridge {
        @JavascriptInterface
        fun ready() = runOnUiThread {
            pageReady = true
            pushStatus()
            state?.let { send("state", it) }
            saying?.let { send("saying", it) }
            service?.let { send("outbox", it.outbox.json()) }
            service?.let { pushMechanic(it) }
            pushWaitingLink()
            takeShared()
        }

        @JavascriptInterface
        fun scan() = runOnUiThread { this@MainActivity.scan() }

        @JavascriptInterface
        fun answerLink(yes: Boolean) = runOnUiThread {
            val waiting = waitingLink
            waitingLink = null
            if (yes && waiting != null) pairWith(waiting)
        }

        @JavascriptInterface
        fun request(json: String) = runOnUiThread { this@MainActivity.request(json) }

        @JavascriptInterface
        fun connect() = runOnUiThread { service?.open() }

        /** The animated background the page wants: {"show", "kind", "dark", "still"}. */
        @JavascriptInterface
        fun setBackdrop(json: String) = runOnUiThread {
            val wish = try {
                JSONObject(json)
            } catch (e: JSONException) {
                return@runOnUiThread
            }
            val kind = wish.optString("kind", Backdrop.RAIN)
            backdrop.want(if (wish.optBoolean("show") && kind in Backdrop.KINDS)
                              Backdrop.Wanted(kind, wish.optBoolean("dark"), wish.optBoolean("still"))
                          else null)
        }

        @JavascriptInterface
        fun stopVoice() = runOnUiThread { service?.stopVoice() }

        /** The full screen opened (true) or closed (false). */
        @JavascriptInterface
        fun stage(on: Boolean) = runOnUiThread { this@MainActivity.stage(on) }

        /** A conversation is shown (true), with the voice's bar under it, or not any more (false). */
        @JavascriptInterface
        fun voices(on: Boolean) = runOnUiThread {
            voiced = on
            service?.voices(on)
        }

        /** Files for the next message: "photos", "camera" or "files". */
        @JavascriptInterface
        fun pick(kind: String) = runOnUiThread { this@MainActivity.pick(kind) }

        @JavascriptInterface
        fun removeAttachment(id: String) = runOnUiThread { service?.outbox?.remove(id) }

        /** A picture or file of the conversation: "open" with the phone's own app, or "save" in Downloads. */
        @JavascriptInterface
        fun fetch(id: String, then: String) = runOnUiThread { service?.fetch(id, then) }

        /** The message was discarded: its files too. */
        @JavascriptInterface
        fun clearAttachments() = runOnUiThread { service?.outbox?.clear() }

        /** Voice pressed (true) or pressed again (false): listening, which fills the message field. */
        @JavascriptInterface
        fun listen(on: Boolean) = runOnUiThread { this@MainActivity.listen(on) }

        /** A chat's conversation shown (its key from the console's list), or no longer. */
        @JavascriptInterface
        fun watch(chat: String) = runOnUiThread { service?.watch(chat) }

        @JavascriptInterface
        fun unwatch() = runOnUiThread { service?.unwatch() }

        @JavascriptInterface
        fun picture(id: String) = runOnUiThread { service?.picture(id) }

        @JavascriptInterface
        fun setRemoteWork(on: Boolean) = runOnUiThread {
            service?.setRemoteWork(on) ?: RemoteWork.set(this@MainActivity, on)
            checkRemotePort()
            pushStatus()
        }

        @JavascriptInterface
        fun setTailscaleAuto(on: Boolean) = runOnUiThread {
            Tailscale.setAuto(this@MainActivity, on)
            pushStatus()
        }

        /** The Tailscale app, to sign in or look at it; the Play Store page when it is not on the phone. */
        @JavascriptInterface
        fun openTailscale() = runOnUiThread { this@MainActivity.openTailscale() }

        @JavascriptInterface
        fun allowBackground() = runOnUiThread { this@MainActivity.allowBackground() }

        /** Claude Mechanic: End session, the "Ask me before each command" switch, an answer, USB tethering. */
        @JavascriptInterface
        fun mechanicEnd() = runOnUiThread { service?.mechanic?.end() }

        @JavascriptInterface
        fun mechanicAskEach(on: Boolean) = runOnUiThread { service?.mechanic?.setAskEach(on) }

        @JavascriptInterface
        fun mechanicAnswer(id: String, allow: Boolean) = runOnUiThread { service?.mechanic?.answer(id, allow) }

        @JavascriptInterface
        fun openTethering() = runOnUiThread { this@MainActivity.openTethering() }

        @JavascriptInterface
        fun unpair() = runOnUiThread {
            val told = service?.link?.forget() ?: run { PairingStore.clear(this@MainActivity); false }
            send("unpaired", if (told) "" else "The computer could not be told. Remove this phone there too: " +
                                                "Voice Console, Phone, Remove.")
        }
    }

    /** Serves the pages from the app's assets as https://voiceconsole.local/… and opens nothing else. */
    private class PagesOnly(private val loader: WebViewAssetLoader) : WebViewClient() {
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
            loader.shouldInterceptRequest(request.url)

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
            request.url.host != DOMAIN
    }

    companion object {
        const val DOMAIN = "voiceconsole.local"
        const val TAG = "voiceconsole"
        const val UI_PREFS = "screen"
        const val ASKED_NOTIFICATIONS = "askedNotifications"
        const val PHOTO = "photo"
    }
}
