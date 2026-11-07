package store.themechanic.voiceconsole

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaDataSource
import android.media.MediaPlayer
import android.media.audiofx.Visualizer
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import org.json.JSONException
import org.json.JSONObject

/**
 * Claude's voice on this phone: the sentences the console sends while the person last spoke or wrote from the phone,
 * each one clip (a line of JSON with the sentence, then its MP3), played in the order they came, into the headphones or
 * the phone's speaker at the media volume.
 *
 * It falls silent at once, dropping whatever waits, when told to stop (the console's stop, a message sent from here),
 * and when something else needs the sound to itself: the keyboard's microphone starting to listen, or a call. When the
 * air moves to another chat it says the sentence it is on to its end and drops the rest. Other sounds (music) get
 * quieter while it speaks. How loud it plays (onVoiceLevel, 0–1, twenty times a second) is measured on its own sound by
 * Android's Visualizer, which needs the microphone's permission (the app asks for it at the first Voice): without it the
 * level stays silent. All on the main thread.
 */
class VoicePlayer(private val context: Context, private val listener: Listener) {

    interface Listener {
        /** The sentence being said now; null when silent. */
        fun onSaying(text: String?)

        /** How loud the voice plays now, 0–1. */
        fun onVoiceLevel(level: Float) {}
    }

    private class Clip(val text: String, val audio: ByteArray)

    private val main = Handler(Looper.getMainLooper())
    private val audioManager = context.getSystemService(AudioManager::class.java)
    private val attributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(attributes)
        .setOnAudioFocusChangeListener({ change ->
            if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
                Log.d(MainActivity.TAG, "voice: the sound went to something else ($change)")
                stop()
            }
        }, main)
        .build()
    private val waiting = ArrayDeque<Clip>()
    private var player: MediaPlayer? = null
    private var hasFocus = false
    private var meter: Visualizer? = null
    private var hushed = false  // the person talks into the phone: nothing is played, what comes is dropped
    private val measured = Visualizer.MeasurementPeakRms()
    private val measure = object : Runnable {
        override fun run() {
            val now = meter ?: return
            try {
                now.getMeasurementPeakRms(measured)
                listener.onVoiceLevel(voiceLevel(measured.mRms))
            } catch (e: Exception) {
                stopMeter()
                return
            }
            main.postDelayed(this, LEVEL_MS)
        }
    }

    /** A clip as the console sends it; one that cannot be read is left out, and so is one that comes while the person
     *  talks into the phone (hush). */
    fun add(data: ByteArray) {
        if (hushed) return
        val (header, audio) = splitClip(data) ?: return
        val text = try {
            JSONObject(header).optString("text")
        } catch (e: JSONException) {
            return
        }
        waiting.addLast(Clip(text, audio))
        if (player == null) playNext()
    }

    /** The sentence playing is said to its end; what waits after it is dropped. */
    fun finish() {
        waiting.clear()
        if (player == null) letGo()
    }

    /**
     * The person talks into the phone (true) or has stopped (false): silent now, and the sentences still arriving are
     * dropped meanwhile; they played over the person before, one stop being followed by the next sentence (his report,
     * 2026-11-03).
     */
    fun hush(on: Boolean) {
        hushed = on
        if (on) stop()
    }

    /** Silence now; what waits is dropped. */
    fun stop() {
        waiting.clear()
        stopMeter()
        player?.release()
        player = null
        letGo()
    }

    private fun playNext() {
        val clip = waiting.removeFirstOrNull()
        if (clip == null) {
            letGo()
            return
        }
        if (!hasFocus) {
            hasFocus = audioManager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
            if (!hasFocus) {  // a call is on: nothing is said now, and what waits is not said later either
                waiting.clear()
                listener.onSaying(null)
                return
            }
        }
        val next = MediaPlayer()
        player = next
        next.setAudioAttributes(attributes)
        next.setWakeMode(context, PowerManager.PARTIAL_WAKE_LOCK)  // the screen may be off: keep going to the end
        next.setOnPreparedListener {
            if (player === it) {
                it.start()
                startMeter(it.audioSessionId)
            }
        }
        next.setOnCompletionListener { finished(it) }
        next.setOnErrorListener { failed, what, extra ->
            Log.w(MainActivity.TAG, "voice: a clip could not be played ($what, $extra)")
            finished(failed)
            true
        }
        try {
            next.setDataSource(InMemory(clip.audio))
            next.prepareAsync()
        } catch (e: Exception) {
            Log.w(MainActivity.TAG, "voice: a clip could not be read", e)
            next.release()
            player = null
            main.post { playNext() }
            return
        }
        listener.onSaying(clip.text)
    }

    private fun finished(done: MediaPlayer) {
        if (player !== done) return  // stopped meanwhile
        stopMeter()
        done.release()
        player = null
        playNext()
    }

    /** How loud this clip plays, measured on its own sound; nothing without the microphone's permission. */
    private fun startMeter(session: Int) {
        stopMeter()
        meter = try {
            Visualizer(session).apply {
                measurementMode = Visualizer.MEASUREMENT_MODE_PEAK_RMS
                enabled = true
            }
        } catch (e: Exception) {  // no permission, or no effect for this sound
            null
        }
        if (meter != null) main.post(measure)
    }

    private fun stopMeter() {
        main.removeCallbacks(measure)
        meter?.release()
        meter = null
        listener.onVoiceLevel(0f)
    }

    private fun letGo() {
        if (hasFocus) {
            audioManager.abandonAudioFocusRequest(focus)
            hasFocus = false
        }
        listener.onSaying(null)
    }

    private class InMemory(private val data: ByteArray) : MediaDataSource() {
        override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
            if (position >= data.size) return -1
            val count = minOf(size.toLong(), data.size - position).toInt()
            System.arraycopy(data, position.toInt(), buffer, offset, count)
            return count
        }

        override fun getSize(): Long = data.size.toLong()

        override fun close() {}
    }
}

private const val LEVEL_MS = 50L
private const val FLOOR_DB = -60.0  // as the console's graphs reckon it

/** The Visualizer's RMS (millibels, -9600 … 0) as a level, 0–1: -60 dB to 0 dB, as the console's graphs. */
fun voiceLevel(millibels: Int): Float = ((millibels / 100.0 - FLOOR_DB) / -FLOOR_DB).coerceIn(0.0, 1.0).toFloat()

/** A clip's two parts: its first line (JSON, UTF-8) and the sound after it. Null when there is no first line. */
fun splitClip(data: ByteArray): Pair<String, ByteArray>? {
    val newline = data.indexOf('\n'.code.toByte())
    if (newline <= 0) return null
    return String(data, 0, newline, Charsets.UTF_8) to data.copyOfRange(newline + 1, data.size)
}
