package store.themechanic.voiceconsole

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PairingLinkTest {
    private val fingerprint = "a".repeat(64)

    /** Written the way the console writes it (Python's urlencode). */
    private val link = "voiceconsole://pair?v=1&a=192.168.1.10%2C100.64.0.7&p=18765&f=$fingerprint" +
        "&s=Xy_z-123&n=my+desk"

    @Test
    fun readsWhatTheConsoleWrites() {
        val parsed = PairingLink.parse(link)!!
        assertEquals(listOf("192.168.1.10", "100.64.0.7"), parsed.addresses)
        assertEquals(18765, parsed.port)
        assertEquals(fingerprint, parsed.fingerprint)
        assertEquals("Xy_z-123", parsed.secret)
        assertEquals("my desk", parsed.consoleName)
    }

    @Test
    fun refusesAnythingElse() {
        for (text in listOf(
            "https://example.com/pair?v=1",
            "voiceconsole://other?v=1&a=1.2.3.4&p=1&f=$fingerprint&s=x",
            link.replace("v=1", "v=2"),
            link.replace("p=18765", "p=70000"),
            link.replace(fingerprint, "abc"),
            link.replace("&s=Xy_z-123", ""),
            link.replace("a=192.168.1.10%2C100.64.0.7", "a="),
            "not a link at all",
        )) {
            assertNull(text, PairingLink.parse(text))
        }
    }

    @Test
    fun aMissingNameIsSaidPlainly() {
        assertEquals("your computer", PairingLink.parse(link.replace("&n=my+desk", ""))!!.consoleName)
    }

    @Test
    fun fingerprintsAreLowercaseHex() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", sha256Hex("abc".toByteArray()))
    }
}
