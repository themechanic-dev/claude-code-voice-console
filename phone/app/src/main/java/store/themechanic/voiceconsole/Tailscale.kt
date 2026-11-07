package store.themechanic.voiceconsole

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.util.Log
import java.net.InetAddress
import java.net.UnknownHostException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Tailscale, the way this app reaches the computer away from home: the official Tailscale app does the work, signed in
 * once by the person to the same account as the computer, and this app turns it on and off with the commands it takes
 * from other apps (com.tailscale.ipn.CONNECT_VPN / DISCONNECT_VPN, sent to its IPNReceiver). On when the computer
 * cannot be reached on this network; off again when it can be reached at home without it, or on Disconnect — but only
 * if this app was the one that turned it on.
 */
object Tailscale {
    const val PACKAGE = "com.tailscale.ipn"
    private const val RECEIVER = "$PACKAGE.IPNReceiver"
    private const val PREFS = "tailscale"
    private const val TURNED_ON = "turnedOnByUs"
    private const val AUTO = "auto"
    private const val LOOKUP_DOMAIN = "connectivitycheck.gstatic.com"  // the name Android's own network check asks for
    private const val LOOKUP_MS = 5_000L
    private const val RESTART_GAP_MS = 3_000L
    private val watching = AtomicBoolean(false)

    enum class State { MISSING, OFF, ON }

    fun installed(context: Context): Boolean = try {
        context.packageManager.getPackageInfo(PACKAGE, 0)
        true
    } catch (e: PackageManager.NameNotFoundException) {
        false
    }

    /** Whether a VPN with a Tailscale address (100.64.0.0/10) is up on this phone. */
    @Suppress("DEPRECATION")  // allNetworks: the one call that lists every network, VPNs included
    fun active(context: Context): Boolean {
        val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return false
        return connectivity.allNetworks.any { network ->
            connectivity.getNetworkCapabilities(network)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true &&
                connectivity.getLinkProperties(network)?.linkAddresses?.any {
                    isTailscaleAddress(it.address.hostAddress ?: "")
                } == true
        }
    }

    fun state(context: Context): State = when {
        !installed(context) -> State.MISSING
        active(context) -> State.ON
        else -> State.OFF
    }

    /** Whether this app may turn Tailscale on by itself when the computer is out of reach. On until switched off. */
    fun auto(context: Context): Boolean = prefs(context).getBoolean(AUTO, true)

    fun setAuto(context: Context, on: Boolean) {
        prefs(context).edit().putBoolean(AUTO, on).apply()
    }

    fun turnOn(context: Context) {
        if (!installed(context)) return
        send(context, "$PACKAGE.CONNECT_VPN")
        prefs(context).edit().putBoolean(TURNED_ON, true).apply()
    }

    /**
     * With the Wi-Fi gone, Tailscale can leave the whole phone without name lookups: its DNS timed out for every app, the
     * speech recognition too, whether Tailscale was on already or came on just after, until it was started again on the
     * mobile data (a Galaxy S22, 2026-11-06). So when the Wi-Fi comes or goes, and after turning Tailscale on, this app
     * looks a name up, and when no answer comes it starts Tailscale again. Whoever turned it on: it comes back on.
     */
    fun watchNames(context: Context) {
        val app = context.applicationContext
        if (!auto(app) || !installed(app) || !watching.compareAndSet(false, true)) return
        Thread({
            try {
                val answered = settleNames(
                    active = { active(app) },
                    lookUp = ::namesAnswer,
                    restart = {
                        Log.i(MainActivity.TAG, "tailscale: no name lookups through it: starting it again")
                        send(app, "$PACKAGE.DISCONNECT_VPN")
                        Thread.sleep(RESTART_GAP_MS)
                        send(app, "$PACKAGE.CONNECT_VPN")
                    },
                    wait = Thread::sleep,
                )
                Log.i(MainActivity.TAG, "tailscale: name lookups: ${if (answered) "working" else "not working"}")
            } finally {
                watching.set(false)
            }
        }, "tailscale-names").apply { isDaemon = true }.start()
    }

    /**
     * Whether the DNS answers within LOOKUP_MS, "no such name" too: a name never asked before, as the phone's cache
     * answered for a known one with the DNS gone (2026-11-06). A DNS that is gone takes the system 12 s or more to give
     * up on, so a lookup still going then is the sign.
     */
    private fun namesAnswer(): Boolean {
        val lookup = Thread({
            try {
                InetAddress.getByName("vc-${System.nanoTime()}.$LOOKUP_DOMAIN")
            } catch (e: UnknownHostException) {
                // no such name: what is expected
            }
        }, "tailscale-lookup").apply { isDaemon = true }
        lookup.start()
        lookup.join(LOOKUP_MS)
        return !lookup.isAlive
    }

    /** Turns it off only if this app turned it on: a Tailscale the person keeps on for other things stays on. */
    fun turnOffIfOurs(context: Context) {
        if (!prefs(context).getBoolean(TURNED_ON, false)) return
        prefs(context).edit().putBoolean(TURNED_ON, false).apply()
        if (installed(context)) send(context, "$PACKAGE.DISCONNECT_VPN")
    }

    private fun send(context: Context, action: String) {
        Log.d(MainActivity.TAG, "tailscale: $action")
        context.sendBroadcast(Intent(action).setClassName(PACKAGE, RECEIVER))
    }

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Whether the phone is on a Wi-Fi or wired network now (where the computer may be at home), not mobile data only. */
    fun onLocalNetwork(context: Context): Boolean {
        val connectivity = context.getSystemService(ConnectivityManager::class.java) ?: return false
        val capabilities = connectivity.getNetworkCapabilities(connectivity.activeNetwork) ?: return false
        return capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
            capabilities.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
    }
}

private const val NAMES_UP_WAIT_MS = 30_000L  // Tailscale coming up
private const val NAMES_STEP_MS = 1_000L
private const val NAMES_SETTLE_MS = 4_000L  // once it is up, or started again
private const val NAMES_RESTARTS = 2  // started this soon after the Wi-Fi went, once may be too early

/**
 * Waits for Tailscale to come up and looks a name up: no answer, and it is started again, twice at most. Whether names
 * are answered in the end. Nothing is done once `active` stops being true: Tailscale was turned off.
 */
fun settleNames(active: () -> Boolean, lookUp: () -> Boolean, restart: () -> Unit, wait: (Long) -> Unit): Boolean {
    var restarts = 0
    while (true) {
        var waited = 0L
        while (!active() && waited < NAMES_UP_WAIT_MS) {
            wait(NAMES_STEP_MS)
            waited += NAMES_STEP_MS
        }
        if (!active()) return false
        wait(NAMES_SETTLE_MS)
        if (!active()) return false
        if (lookUp()) return true
        if (restarts == NAMES_RESTARTS) return false
        restarts += 1
        restart()
    }
}

/** An IPv4 address in Tailscale's range, 100.64.0.0/10. */
fun isTailscaleAddress(address: String): Boolean {
    val parts = address.split(".")
    if (parts.size != 4) return false
    val first = parts[0].toIntOrNull() ?: return false
    val second = parts[1].toIntOrNull() ?: return false
    return first == 100 && second in 64..127
}

/**
 * The order to try the computer's addresses in: on Wi-Fi the home network's first (Tailscale's last), on mobile data
 * Tailscale's first; within each, the order kept (the one that answered last time leads).
 */
fun orderForNetwork(addresses: List<String>, onLocalNetwork: Boolean): List<String> {
    val (tailscale, others) = addresses.partition { isTailscaleAddress(it) }
    return if (onLocalNetwork) others + tailscale else tailscale + others
}

/** The console's addresses as it says them now, with the one that answered this time kept first. */
fun mergeAddresses(console: List<String>, answered: String): List<String> =
    listOf(answered) + console.filter { it != answered && it.isNotBlank() }
