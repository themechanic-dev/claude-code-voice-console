package store.themechanic.voiceconsole

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DeviceWatchTest {
    @Test
    fun theCoresGoInGroupsByTheirTopSpeed() {
        // The S22's eight cores: four small, three big, one fastest (kHz).
        val cores = listOf(864_000L to 1_785_600L, 864_000L to 1_785_600L, 1_785_600L to 1_785_600L, 0L to 1_785_600L,
                           1_257_600L to 2_515_200L, 1_257_600L to 2_515_200L, 2_515_200L to 2_515_200L,
                           576_000L to 2_803_200L)
        assertEquals(listOf(49, 66, 20), DeviceWatch.clusters(cores))
        assertEquals(emptyList<Int>(), DeviceWatch.clusters(emptyList()))
    }

    @Test
    fun thePowerInWattsFromMicroampsOrMilliamps() {
        assertEquals(1.92, DeviceWatch.watts(-500_000, 3_840)!!, 0.001)  // 500 mA as µA, discharging
        assertEquals(1.92, DeviceWatch.watts(500, 3_840)!!, 0.001)  // the same, as mA
        assertNull(DeviceWatch.watts(0, 3_840))
        assertNull(DeviceWatch.watts(Int.MIN_VALUE, 3_840))
        assertNull(DeviceWatch.watts(500, 0))
    }
}
