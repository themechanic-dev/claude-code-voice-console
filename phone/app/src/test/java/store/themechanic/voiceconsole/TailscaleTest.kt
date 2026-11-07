package store.themechanic.voiceconsole

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TailscaleTest {
    @Test
    fun namesThatAnswerLeaveTailscaleAlone() {
        var restarts = 0
        assertTrue(settleNames({ true }, { true }, { restarts++ }, {}))
        assertEquals(0, restarts)
    }

    @Test
    fun noNamesStartTailscaleAgainTwiceAtMost() {
        var restarts = 0
        var looks = 0
        assertTrue(settleNames({ true }, { ++looks > 1 }, { restarts++ }, {}))
        assertEquals(1, restarts)
        restarts = 0
        assertFalse(settleNames({ true }, { false }, { restarts++ }, {}))
        assertEquals(2, restarts)
    }

    @Test
    fun aTailscaleThatNeverCameUpIsNotTouched() {
        var restarts = 0
        assertFalse(settleNames({ false }, { false }, { restarts++ }, {}))
        assertEquals(0, restarts)
    }

    @Test
    fun knowsTailscalesRange() {
        assertTrue(isTailscaleAddress("100.101.102.103"))
        assertTrue(isTailscaleAddress("100.64.0.1"))
        assertTrue(isTailscaleAddress("100.127.255.254"))
        assertFalse(isTailscaleAddress("100.128.0.1"))
        assertFalse(isTailscaleAddress("100.63.255.255"))
        assertFalse(isTailscaleAddress("192.168.1.10"))
        assertFalse(isTailscaleAddress("fd7a:115c:a1e0::1"))
        assertFalse(isTailscaleAddress("garbage"))
    }

    @Test
    fun triesHomeFirstOnWifiAndTailscaleFirstOnMobileData() {
        val kept = listOf("100.101.102.103", "192.168.1.10", "10.0.0.5")
        assertEquals(listOf("192.168.1.10", "10.0.0.5", "100.101.102.103"), orderForNetwork(kept, onLocalNetwork = true))
        assertEquals(listOf("100.101.102.103", "192.168.1.10", "10.0.0.5"), orderForNetwork(kept, onLocalNetwork = false))
    }

    @Test
    fun takesTheConsolesAddressesKeepingTheOneThatAnsweredFirst() {
        assertEquals(listOf("192.168.1.10", "100.101.102.103"),
                     mergeAddresses(listOf("192.168.1.10", "100.101.102.103"), "192.168.1.10"))
        assertEquals(listOf("100.101.102.103", "192.168.1.10"),
                     mergeAddresses(listOf("192.168.1.10", "100.101.102.103", ""), "100.101.102.103"))
    }
}
