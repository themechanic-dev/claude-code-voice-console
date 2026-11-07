package store.themechanic.voiceconsole

import android.content.Context
import android.media.MediaPlayer
import android.os.PowerManager
import android.util.Log
import android.view.Gravity
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.widget.FrameLayout

/**
 * The animated background, played by the phone itself: the rain video (assets/web/rain-*.mp4, dark or light) or one of
 * the looping videos (assets/web/bg-*.mp4), in a SurfaceView behind the page, so the display lays it under the page as
 * a layer of its own instead of the page drawing every frame of it. The page says what it wants (which one, dark or
 * light, moving or still); this plays it while the app is on screen, and lets go of the player when it is not. The
 * video fills the screen, cut at the edges rather than stretched.
 *
 * It rests (a still frame) whenever Android says the phone is warm (its thermal status moderate or more), on every screen
 * of the app, and plays again once it has cooled: the full screen alone did so before, and the phone reached 40 °C on its
 * skin with the full screen closed and the video still playing (2026-11-03, his "everywhere").
 */
class Backdrop(private val context: Context) : SurfaceHolder.Callback {

    /** What the page wants shown: one of KINDS (the rain in the dark or the light theme's colours), moving or still. */
    data class Wanted(val kind: String, val dark: Boolean, val still: Boolean) {
        val asset: String
            get() = if (kind == RAIN) (if (dark) "web/rain-dark.mp4" else "web/rain-light.mp4") else "web/bg-$kind.mp4"
    }

    val view = SurfaceView(context)
    private var wanted: Wanted? = null
    private var resumed = false
    private var surfaceReady = false
    private var player: MediaPlayer? = null
    private var playerAsset: String? = null  // the video the player was made for
    private var prepared = false
    private var videoWidth = RAIN_WIDTH  // the video's own size, once the player has told it
    private var videoHeight = RAIN_HEIGHT
    private var parentWidth = 0
    private var parentHeight = 0
    private val power = context.getSystemService(PowerManager::class.java)
    private var hot = false  // Android says the phone is warm: the video rests
    private var hearingHeat = false
    private val heat = PowerManager.OnThermalStatusChangedListener { status -> heatIs(status) }

    init {
        view.holder.addCallback(this)
        view.visibility = View.GONE
    }

    /** The page's wish; null: no background. */
    fun want(w: Wanted?) {
        wanted = w
        view.visibility = if (w == null) View.GONE else View.VISIBLE
        refresh()
    }

    fun resume() {
        resumed = true
        if (!hearingHeat) {
            hearingHeat = true
            power.addThermalStatusListener(context.mainExecutor, heat)
        }
        hot = power.currentThermalStatus >= HOT
        refresh()
    }

    fun pause() {
        resumed = false
        if (hearingHeat) {
            hearingHeat = false
            power.removeThermalStatusListener(heat)
        }
        player?.takeIf { prepared && it.isPlaying }?.pause()
    }

    private fun heatIs(status: Int) {
        val now = status >= HOT
        if (now == hot) return
        hot = now
        Log.i(MainActivity.TAG, if (now) "background: the phone is warm ($status), the video rests"
                                else "background: the phone cooled ($status), the video plays again")
        apply()
    }

    fun release() {
        player?.release()
        player = null
        playerAsset = null
        prepared = false
    }

    /** Sizes the video to cover a parent of this size, keeping its shape: what does not fit is cut at the edges. */
    fun cover(width: Int, height: Int) {
        if (width <= 0 || height <= 0) return
        parentWidth = width
        parentHeight = height
        val scale = maxOf(width.toFloat() / videoWidth, height.toFloat() / videoHeight)
        val w = Math.round(videoWidth * scale)
        val h = Math.round(videoHeight * scale)
        val params = view.layoutParams as? FrameLayout.LayoutParams
        if (params == null || params.width != w || params.height != h) {
            view.layoutParams = FrameLayout.LayoutParams(w, h, Gravity.CENTER)
        }
    }

    override fun surfaceCreated(holder: SurfaceHolder) {
        surfaceReady = true
        refresh()
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {}

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        surfaceReady = false
        release()
    }

    private fun refresh() {
        val w = wanted
        if (w == null || !surfaceReady) {
            release()
            return
        }
        if (player == null || playerAsset != w.asset) {
            release()
            prepare(w.asset)
            return
        }
        apply()
    }

    private fun prepare(asset: String) {
        val made = MediaPlayer()
        player = made
        playerAsset = asset
        try {
            context.assets.openFd(asset).use { file ->
                made.setDataSource(file.fileDescriptor, file.startOffset, file.length)
            }
            made.setOnVideoSizeChangedListener { it, width, height ->
                if (player === it && width > 0 && height > 0 && (width != videoWidth || height != videoHeight)) {
                    videoWidth = width
                    videoHeight = height
                    cover(parentWidth, parentHeight)
                }
            }
            made.setSurface(view.holder.surface)
            made.isLooping = true
            made.setVolume(0f, 0f)
            made.setOnPreparedListener {
                if (player === it) {
                    prepared = true
                    it.seekTo(0)  // the first frame shows even while still
                    apply()
                }
            }
            made.setOnErrorListener { _, what, extra ->
                Log.w(MainActivity.TAG, "background: the video could not be played ($what, $extra)")
                true
            }
            made.prepareAsync()
        } catch (e: Exception) {
            Log.w(MainActivity.TAG, "background: the video could not be opened", e)
            release()
        }
    }

    private fun apply() {
        val p = player ?: return
        val w = wanted ?: return
        if (!prepared) return
        if (resumed && !w.still && !hot) {
            if (!p.isPlaying) p.start()
        } else if (p.isPlaying) {
            p.pause()
        }
    }

    companion object {
        const val HOT = PowerManager.THERMAL_STATUS_MODERATE  // from here on the video rests
        const val RAIN = "rain"
        /** What the page may ask for: the rain, and the looping videos (design/backgrounds/v2/make_assets.py). */
        val KINDS = setOf(RAIN, "core", "space", "space2", "network")
        // The size the rain videos are made at (design/rain-video/make_loop.py), until the player tells the real one.
        const val RAIN_WIDTH = 540
        const val RAIN_HEIGHT = 1158
    }
}
