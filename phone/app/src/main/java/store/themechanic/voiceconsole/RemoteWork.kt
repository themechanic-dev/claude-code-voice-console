package store.themechanic.voiceconsole

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.Settings
import android.util.Log
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket

/**
 * "Let Claude work on this phone": the phone's debugging switch, so Claude, on the computer, can install, remove and run
 * apps on this phone from anywhere (through Tailscale, at the phone's Tailscale address, port 5555). On: Android's
 * debugging is on (and its wireless debugging too while on a Wi-Fi, so the computer can open port 5555 again after the
 * phone restarted). Off: debugging is off altogether, and nothing on the phone listens for it.
 *
 * Changing these settings takes a permission an app cannot ask for itself (WRITE_SECURE_SETTINGS): it is given once
 * from the computer, over debugging (adb shell pm grant). Every computer that connects still needs the person's yes on
 * this phone's screen the first time (Android's own key check).
 */
object RemoteWork {
    const val PORT = 5555
    private const val ADB_WIFI_ENABLED = "adb_wifi_enabled"  // Settings.Global, hidden in the SDK

    /** Whether this app may change the debugging settings (given from the computer, once). */
    fun allowed(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) == PackageManager.PERMISSION_GRANTED

    /** Whether Android's debugging is on now (whoever switched it). */
    fun on(context: Context): Boolean =
        Settings.Global.getInt(context.contentResolver, Settings.Global.ADB_ENABLED, 0) == 1

    /** Switches debugging on or off; false when this app is not allowed to. */
    fun set(context: Context, on: Boolean): Boolean {
        if (!allowed(context)) return false
        return try {
            val resolver = context.contentResolver
            Settings.Global.putInt(resolver, Settings.Global.ADB_ENABLED, if (on) 1 else 0)
            if (on && Tailscale.onLocalNetwork(context)) Settings.Global.putInt(resolver, ADB_WIFI_ENABLED, 1)
            if (!on) Settings.Global.putInt(resolver, ADB_WIFI_ENABLED, 0)
            true
        } catch (e: SecurityException) {
            Log.w(MainActivity.TAG, "remote work: the setting could not be changed", e)
            false
        }
    }

    /**
     * While on, and on a Wi-Fi: wireless debugging on too, so the computer can open port 5555 again after the phone
     * restarted (Android switches wireless debugging off on a restart, and whenever the Wi-Fi goes).
     */
    fun keepWireless(context: Context) {
        if (!allowed(context) || !on(context) || !Tailscale.onLocalNetwork(context)) return
        try {
            if (Settings.Global.getInt(context.contentResolver, ADB_WIFI_ENABLED, 0) != 1) {
                Settings.Global.putInt(context.contentResolver, ADB_WIFI_ENABLED, 1)
                Log.d(MainActivity.TAG, "remote work: wireless debugging switched on again")
            }
        } catch (e: SecurityException) {
            Log.w(MainActivity.TAG, "remote work: wireless debugging could not be switched on", e)
        }
    }

    /** Whether port 5555 answers on this phone now (it does until the phone restarts, once the computer opened it). */
    fun portOpen(): Boolean = try {
        Socket().use { it.connect(InetSocketAddress("127.0.0.1", PORT), 300) }
        true
    } catch (e: IOException) {
        false
    }
}
