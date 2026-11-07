package store.themechanic.voiceconsole

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ClipTest {
    /** Written the way the mouth writes it: a line of JSON (UTF-8), then the MP3. */
    private fun clip(text: String, audio: ByteArray) =
        "{\"v\": 1, \"text\": \"$text\", \"at\": 1}\n".toByteArray(Charsets.UTF_8) + audio

    @Test
    fun splitsTheSentenceFromItsSound() {
        val audio = byteArrayOf(0x49, 0x44, 0x33, 0x0A, 0x00, 0x7F)  // a newline inside the sound stays in it
        val (header, sound) = splitClip(clip("Good morning, café.", audio))!!
        assertEquals("{\"v\": 1, \"text\": \"Good morning, café.\", \"at\": 1}", header)
        assertArrayEquals(audio, sound)
    }

    @Test
    fun refusesWhatHasNoFirstLine() {
        assertNull(splitClip(byteArrayOf()))
        assertNull(splitClip(byteArrayOf(0x49, 0x44, 0x33)))
        assertNull(splitClip("\nID3".toByteArray()))
    }
}

class VoiceLevelTest {
    @Test
    fun theVisualizersMillibelsAsTheGraphsLevel() {
        assertEquals(0f, voiceLevel(-9600), 0.001f)
        assertEquals(0f, voiceLevel(-6000), 0.001f)
        assertEquals(0.5f, voiceLevel(-3000), 0.001f)
        assertEquals(1f, voiceLevel(0), 0.001f)
    }
}
