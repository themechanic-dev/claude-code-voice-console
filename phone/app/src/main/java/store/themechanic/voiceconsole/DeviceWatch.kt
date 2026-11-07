package store.themechanic.voiceconsole

import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.TrafficStats
import android.os.BatteryManager
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.SystemClock
import java.io.File
import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

/**
 * The phone's own instruments for the full screen, read once a second while it is open, on a thread of their own: the
 * battery (charge, charging, temperature, the power going in or out), how hot Android says the phone is (its thermal
 * status, 0 none … 6 shutdown, and how close it is to slowing down: the headroom, 1.0 = slowing down now), how fast
 * each group of cores runs (a share of its top speed: Android gives apps no load figure since Android 8), memory, the
 * network's speed and the time since the phone started. Measured on the S22 (Android 16, 2026-11-03): all of these are
 * open to the app; the processor's and the skin's temperatures are not (only the system reads them).
 */
class DeviceWatch(private val context: Context, private val report: (String) -> Unit) {

    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var lastBytes: Pair<Long, Long>? = null
    private var lastAt = 0L
    private var headroomAt = 0L
    private var headroom = Float.NaN

    fun start() {
        if (thread != null) return
        val started = HandlerThread("device-watch").apply { start() }
        thread = started
        handler = Handler(started.looper).also { it.post(tick) }
    }

    fun stop() {
        handler?.removeCallbacksAndMessages(null)
        thread?.quitSafely()
        thread = null
        handler = null
        lastBytes = null
    }

    private val tick = object : Runnable {
        override fun run() {
            try {
                report(read().toString())
            } catch (e: Exception) {
                android.util.Log.w(MainActivity.TAG, "the phone's instruments could not be read", e)
            }
            handler?.postDelayed(this, EVERY_MS)
        }
    }

    private fun read(): JSONObject {
        val out = JSONObject()
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        if (battery != null) {
            val level = battery.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
            val scale = battery.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
            val status = battery.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
            val tenths = battery.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, Int.MIN_VALUE)
            val millivolts = battery.getIntExtra(BatteryManager.EXTRA_VOLTAGE, 0)
            val manager = context.getSystemService(BatteryManager::class.java)
            val current = manager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW)
            out.put("battery", JSONObject()
                .put("percent", if (level >= 0 && scale > 0) level * 100 / scale else JSONObject.NULL)
                .put("charging", status == BatteryManager.BATTERY_STATUS_CHARGING ||
                                 status == BatteryManager.BATTERY_STATUS_FULL)
                .put("celsius", if (tenths != Int.MIN_VALUE) tenths / 10.0 else JSONObject.NULL)
                .put("watts", watts(current, millivolts) ?: JSONObject.NULL))
        }
        val power = context.getSystemService(PowerManager::class.java)
        val now = SystemClock.elapsedRealtime()
        if (now - headroomAt >= HEADROOM_EVERY_MS) {  // Android answers NaN when asked more often than once a second
            headroomAt = now
            headroom = power.getThermalHeadroom(HEADROOM_FORECAST_S)
        }
        out.put("heat", JSONObject().put("status", power.currentThermalStatus)
            .put("headroom", if (headroom.isNaN()) JSONObject.NULL else headroom.toDouble()))
        out.put("cores", JSONArray(clusters(cores()).map { it.toDouble() }))
        val memory = ActivityManager.MemoryInfo()
        context.getSystemService(ActivityManager::class.java).getMemoryInfo(memory)
        out.put("memory", JSONObject().put("total", memory.totalMem).put("free", memory.availMem))
        val bytes = TrafficStats.getTotalRxBytes() to TrafficStats.getTotalTxBytes()
        val before = lastBytes
        if (before != null && now > lastAt && bytes.first >= 0) {
            val seconds = (now - lastAt) / 1000.0
            out.put("network", JSONObject().put("down", ((bytes.first - before.first) / seconds).toLong())
                .put("up", ((bytes.second - before.second) / seconds).toLong()))
        }
        lastBytes = bytes
        lastAt = now
        out.put("uptime", now / 1000)
        return out
    }

    /** Each core's speed now and its top speed, in kHz, as Linux keeps them; a core switched off reads nothing. */
    private fun cores(): List<Pair<Long, Long>> {
        val out = mutableListOf<Pair<Long, Long>>()
        for (index in 0 until MAX_CORES) {
            val folder = File("/sys/devices/system/cpu/cpu$index/cpufreq")
            if (!File("/sys/devices/system/cpu/cpu$index").exists()) break
            val now = readNumber(File(folder, "scaling_cur_freq")) ?: 0L
            val top = readNumber(File(folder, "cpuinfo_max_freq")) ?: continue
            out.add(now to top)
        }
        return out
    }

    private fun readNumber(file: File): Long? = try {
        file.readText().trim().toLongOrNull()
    } catch (e: Exception) {
        null
    }

    companion object {
        const val EVERY_MS = 1000L
        const val HEADROOM_EVERY_MS = 2000L
        const val HEADROOM_FORECAST_S = 10
        const val MAX_CORES = 16
        // Android's current reading comes in µA on most phones and in mA on some (Samsung's older ones): a phone with
        // its screen on draws far more than this many µA, and far fewer mA.
        const val MICROAMPS_FROM = 20_000

        /** The power going into or out of the battery, in W, from Android's current reading and the voltage in mV. */
        fun watts(current: Int, millivolts: Int): Double? {
            if (current == Int.MIN_VALUE || current == 0 || millivolts <= 0) return null
            val amps = if (abs(current) > MICROAMPS_FROM) abs(current) / 1_000_000.0 else abs(current) / 1000.0
            return amps * millivolts / 1000.0
        }

        /**
         * The cores grouped by their top speed (a phone's small, big and fastest cores), each group's speed now as a
         * share of its top speed (0–100), slowest group first.
         */
        fun clusters(cores: List<Pair<Long, Long>>): List<Int> =
            cores.filter { it.second > 0 }
                .groupBy { it.second }
                .toSortedMap()
                .values
                .map { group -> (group.sumOf { it.first * 100.0 / it.second } / group.size).toInt().coerceIn(0, 100) }
    }
}
