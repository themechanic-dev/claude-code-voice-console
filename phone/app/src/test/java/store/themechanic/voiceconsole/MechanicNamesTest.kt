package store.themechanic.voiceconsole

import org.junit.Assert.assertArrayEquals
import org.junit.Test

class MechanicNamesTest {
    @Test
    fun aRenamedCopyIsFoundWhereverAndroidPutTheNumber() {
        assertArrayEquals(arrayOf("Start Claude Mechanic (%).cmd", "Start Claude Mechanic.cmd (%)"),
                          renamedPatterns("Start Claude Mechanic.cmd"))
        assertArrayEquals(arrayOf("start-claude-mechanic (%).py", "start-claude-mechanic.py (%)"),
                          renamedPatterns("start-claude-mechanic.py"))
        assertArrayEquals(arrayOf("README (%)", "README (%)"), renamedPatterns("README"))
    }
}
