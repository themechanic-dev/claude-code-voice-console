package store.themechanic.voiceconsole

import android.content.Context
import java.net.URI
import java.net.URLDecoder
import java.security.MessageDigest

/**
 * What the console's pairing QR code holds:
 * `voiceconsole://pair?v=1&a=<addresses, comma separated>&p=<port>&f=<certificate SHA-256>&s=<one-time secret>&n=<name>`.
 * The addresses are tried in order; the fingerprint is the only certificate the phone will ever trust.
 */
data class PairingLink(
    val addresses: List<String>,
    val port: Int,
    val fingerprint: String,
    val secret: String,
    val consoleName: String,
) {
    companion object {
        private val FINGERPRINT = Regex("[0-9a-f]{64}")

        fun parse(text: String): PairingLink? {
            val uri = try {
                URI(text.trim())
            } catch (e: Exception) {
                return null
            }
            if (uri.scheme != "voiceconsole" || uri.host != "pair") return null
            val params = (uri.rawQuery ?: return null).split("&").mapNotNull { part ->
                val equals = part.indexOf('=')
                if (equals <= 0) null
                else decode(part.substring(0, equals)) to decode(part.substring(equals + 1))
            }.toMap()
            if (params["v"] != "1") return null
            val addresses = params["a"]?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() }
            if (addresses.isNullOrEmpty()) return null
            val port = params["p"]?.toIntOrNull()?.takeIf { it in 1..65535 } ?: return null
            val fingerprint = params["f"]?.lowercase()?.takeIf { FINGERPRINT.matches(it) } ?: return null
            val secret = params["s"]?.takeIf { it.isNotEmpty() } ?: return null
            val name = params["n"]?.trim()?.takeIf { it.isNotEmpty() } ?: "your computer"
            return PairingLink(addresses, port, fingerprint, secret, name)
        }

        // By the charset's name: decode(String, Charset) is Android 13's, and pairing crashed on 11 and 12.
        private fun decode(text: String): String = URLDecoder.decode(text, "UTF-8")
    }
}

/** A finished pairing: who the console is, where to find it, and the key it gave this phone. */
data class Pairing(
    val deviceId: String,
    val token: String,
    val addresses: List<String>,
    val port: Int,
    val fingerprint: String,
    val consoleName: String,
)

/**
 * Keeps the pairing in the app's own preferences: plain SharedPreferences, not the Android Keystore, which loses its
 * keys when a phone is restored and would leave the app unable to read its own pairing. The app is not backed up, so
 * the key stays on this phone.
 */
object PairingStore {
    private const val FILE = "pairing"

    fun load(context: Context): Pairing? {
        val prefs = context.getSharedPreferences(FILE, Context.MODE_PRIVATE)
        val deviceId = prefs.getString("deviceId", null) ?: return null
        val token = prefs.getString("token", null) ?: return null
        val fingerprint = prefs.getString("fingerprint", null) ?: return null
        val addresses = prefs.getString("addresses", null)?.split(",")?.filter { it.isNotEmpty() } ?: return null
        val port = prefs.getInt("port", 0).takeIf { it > 0 } ?: return null
        return Pairing(deviceId, token, addresses, port, fingerprint, prefs.getString("consoleName", null) ?: "your computer")
    }

    fun save(context: Context, pairing: Pairing) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit()
            .putString("deviceId", pairing.deviceId)
            .putString("token", pairing.token)
            .putString("fingerprint", pairing.fingerprint)
            .putString("addresses", pairing.addresses.joinToString(","))
            .putInt("port", pairing.port)
            .putString("consoleName", pairing.consoleName)
            .commit()
    }

    fun clear(context: Context) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().clear().commit()
    }
}

fun sha256Hex(bytes: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
