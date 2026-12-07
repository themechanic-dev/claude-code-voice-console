package store.themechanic.voiceconsole

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class StartAgainTest {
    private val updated = "android.intent.action.MY_PACKAGE_REPLACED"
    private val started = "android.intent.action.BOOT_COMPLETED"

    @Test
    fun anUpdatedAppConnectsAgainOnEveryAndroid() {
        for (sdk in 30..36) assertTrue(sdk.toString(), StartAgain.wanted(updated, sdk, paired = true, leftDisconnected = false))
    }

    @Test
    fun aRestartedPhoneConnectsAgainUpToAndroid14Only() {
        for (sdk in 30..34) assertTrue(sdk.toString(), StartAgain.wanted(started, sdk, paired = true, leftDisconnected = false))
        for (sdk in 35..36) assertFalse(sdk.toString(), StartAgain.wanted(started, sdk, paired = true, leftDisconnected = false))
    }

    @Test
    fun anUnpairedPhoneOrOneLeftDisconnectedStaysAsItWas() {
        for (action in listOf(updated, started)) {
            assertFalse(StartAgain.wanted(action, 33, paired = false, leftDisconnected = false))
            assertFalse(StartAgain.wanted(action, 33, paired = true, leftDisconnected = true))
        }
        assertFalse(StartAgain.wanted("android.intent.action.SCREEN_ON", 33, paired = true, leftDisconnected = false))
        assertFalse(StartAgain.wanted(null, 33, paired = true, leftDisconnected = false))
    }
}
