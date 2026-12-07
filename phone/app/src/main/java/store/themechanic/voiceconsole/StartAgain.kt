package store.themechanic.voiceconsole

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import androidx.core.content.ContextCompat

/**
 * Connects to the computer again by itself once the app was updated, or the phone started again: before 0.25.5 the
 * connection came back only when the app was opened, so a phone in a pocket stayed silent after an update (S22,
 * 28/11/2026). Only a paired phone the person did not leave disconnected (the notification's Disconnect). Android 15
 * and newer let no service that plays sound start as the phone starts: there, after a restart of the phone, the
 * connection comes back when the app opens, as before.
 */
class StartAgain : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val paired = PairingStore.load(context) != null
        if (!wanted(intent.action, Build.VERSION.SDK_INT, paired, LinkService.leftDisconnected(context))) return
        try {
            ContextCompat.startForegroundService(
                context, Intent(context, LinkService::class.java).setAction(LinkService.ACTION_CONNECT_AGAIN))
        } catch (e: IllegalStateException) {  // ForegroundServiceStartNotAllowedException is one
            Log.w(MainActivity.TAG, "could not connect again after ${intent.action}", e)
        }
    }

    companion object {
        /** The last Android that lets a service playing sound start from BOOT_COMPLETED (15, API 35, does not). */
        const val LAST_SDK_PLAYING_FROM_BOOT = 34

        fun wanted(action: String?, sdk: Int, paired: Boolean, leftDisconnected: Boolean): Boolean {
            if (!paired || leftDisconnected) return false
            return when (action) {
                Intent.ACTION_MY_PACKAGE_REPLACED -> true
                Intent.ACTION_BOOT_COMPLETED -> sdk <= LAST_SDK_PLAYING_FROM_BOOT
                else -> false
            }
        }
    }
}
