package store.themechanic.voiceconsole

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import java.util.Locale

/**
 * The Voice button: the phone's own speech recognition (Google's, on most phones), in the phone's language, listening
 * from one tap to the next. On Android 13 and later it is one segmented session, a piece at each pause, so the
 * microphone stays open while the person thinks: started again at every pause, Google's recognizer gave up after a
 * second and a half of silence, again and again, each time with its beep (a Galaxy S22, 2026-11-07). Where a recognizer
 * still stops by itself, it starts once more while the person has not tapped again, and the pieces are joined. What is
 * heard so far comes as it is heard; when it ends, all of it comes once more as done, to fill the message field —
 * nothing is ever sent from here.
 */
class Dictation(private val context: Context, private val listener: Listener) : RecognitionListener {

    interface Listener {
        /** What was heard so far, while listening. */
        fun onHeard(text: String)
        /** How loud the voice is now, 0 to 1, as the recognizer measures it. */
        fun onLevel(level: Float)
        /** Listening ended: everything heard, and why it ended if not because the person tapped (null then). */
        fun onDone(text: String, problem: String?)
    }

    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private val heard = StringBuilder()  // the pieces already finished
    private var piece = ""  // the piece being heard now
    private var on = false  // between the person's two taps
    private var ending = false  // tapped again: the last piece's result is on its way
    private val giveUp = Runnable { finish(null) }  // that result never came

    val listening: Boolean get() = on || ending

    fun start() {
        if (listening) return
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            listener.onDone("", "This phone has no speech recognition. Write the message instead.")
            return
        }
        heard.clear()
        piece = ""
        on = true
        listenOnce()
        listener.onHeard("")
    }

    /** The person tapped again: what is being heard is finished, and all of it handed over. */
    fun stop() {
        if (!on) return
        on = false
        ending = true
        recognizer?.stopListening()
        main.postDelayed(giveUp, GIVE_UP_MS)
    }

    /** Gone from the screen: whatever was heard is kept, nothing more is listened to. */
    fun release() {
        if (listening) finish(null)
        recognizer?.destroy()
        recognizer = null
    }

    private fun listenOnce() {
        val recognizing = recognizer ?: SpeechRecognizer.createSpeechRecognizer(context).also {
            it.setRecognitionListener(this)
            recognizer = it
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            // Asked to wait longer before a pause ends it; recognizers may keep their own limit, and start again then.
            .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, PAUSE_MS)
            .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, PAUSE_MS)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            // One session until stopListening, a piece at each pause (onSegmentResults).
            intent.putExtra(RecognizerIntent.EXTRA_SEGMENTED_SESSION,
                            RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS)
        }
        recognizing.startListening(intent)
    }

    /** A piece of a segmented session, ended by a pause: kept, and the session listens on. */
    override fun onSegmentResults(segmentResults: Bundle) {
        if (!listening) return
        segmentResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let { piece = it }
        if (piece.isNotBlank()) {
            if (heard.isNotEmpty()) heard.append(' ')
            heard.append(piece.trim())
        }
        piece = ""
        listener.onHeard(text())
    }

    /** The segmented session ended: by the person's tap, or by the recognizer itself while they still want it. */
    override fun onEndOfSegmentedSession() {
        if (!listening) return
        if (on) listenOnce() else finish(null)
    }

    private fun text(): String = listOf(heard.toString(), piece).filter { it.isNotBlank() }.joinToString(" ").trim()

    private fun finish(problem: String?) {
        main.removeCallbacks(giveUp)
        if (piece.isNotBlank()) {
            if (heard.isNotEmpty()) heard.append(' ')
            heard.append(piece.trim())
        }
        piece = ""
        on = false
        ending = false
        recognizer?.cancel()
        listener.onDone(heard.toString().trim(), problem)
    }

    // What the recognizer says, on the main thread

    override fun onPartialResults(partial: Bundle) {
        if (!listening) return
        partial.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let { piece = it }
        listener.onHeard(text())
    }

    override fun onResults(results: Bundle) {
        if (!listening) return  // a recognizer that answers after it was let go
        results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let { piece = it }
        if (piece.isNotBlank()) {
            if (heard.isNotEmpty()) heard.append(' ')
            heard.append(piece.trim())
        }
        piece = ""
        if (on) {
            listener.onHeard(text())
            listenOnce()  // a pause ended this piece: the person has not tapped yet, so it listens on
        } else {
            finish(null)
        }
    }

    override fun onError(error: Int) {
        Log.d(MainActivity.TAG, "speech recognition: error $error")
        if (!listening) return
        when {
            // Nothing heard in a pause, or the next piece asked too soon: still listening while the person wants.
            on && (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) ->
                listenOnce()
            on && error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> main.postDelayed({ if (on) listenOnce() }, 300)
            !on -> finish(null)  // tapped again with nothing more to hear
            else -> finish(problem(error))
        }
    }

    private fun problem(error: Int): String = when (error) {
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Voice Console may not use the microphone."
        SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT, SpeechRecognizer.ERROR_SERVER,
        SpeechRecognizer.ERROR_SERVER_DISCONNECTED -> "Speech recognition needs the internet, and could not reach it."
        SpeechRecognizer.ERROR_AUDIO -> "The microphone could not be used. Is another app using it?"
        SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE ->
            "Speech recognition does not know this phone's language."
        else -> "Speech recognition stopped (error $error)."
    }

    override fun onReadyForSpeech(params: Bundle?) {}
    override fun onBeginningOfSpeech() {}
    override fun onRmsChanged(rmsdB: Float) {
        // The recognizer's loudness, about -2 dB in silence to 10 dB for a raised voice, made 0 to 1.
        if (on) listener.onLevel(((rmsdB - QUIET_DB) / (LOUD_DB - QUIET_DB)).coerceIn(0f, 1f))
    }
    override fun onBufferReceived(buffer: ByteArray?) {}
    override fun onEndOfSpeech() {}
    override fun onEvent(eventType: Int, params: Bundle?) {}

    companion object {
        const val PAUSE_MS = 4000L
        const val QUIET_DB = -2f
        const val LOUD_DB = 10f
        const val GIVE_UP_MS = 4000L
    }
}
