// SPDX-License-Identifier: GPL-3.0-only
// RF Silent (RF mode): reads radio state (Wi-Fi, NFC, location, airplane mode), lists attached USB
// devices for external Wi-Fi cards and SDRs, and keeps a radio log. Reads only: it does not change
// radios; that is done through RyuHeart and kaeru-mode. ACCESS_WIFI_STATE only.
package org.froggerpro.rf

import android.content.Context
import android.content.Intent
import android.hardware.usb.UsbManager
import android.location.LocationManager
import android.nfc.NfcAdapter
import android.net.wifi.WifiManager
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Share
import org.froggerpro.common.EventLog
import org.froggerpro.common.KaeruColors
import org.froggerpro.common.KaeruWindow
import org.froggerpro.common.LogPanel
import org.froggerpro.common.ModeScaffold
import org.froggerpro.common.ModeTab
import org.froggerpro.common.SectionCard
import org.froggerpro.common.openApp

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        KaeruWindow.harden(this)
        val log = EventLog(getSharedPreferences("rf", MODE_PRIVATE))
        setContent {
            MaterialTheme(colorScheme = KaeruColors) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val ctx = this@MainActivity
                    ModeScaffold(
                        getString(R.string.app_name),
                        listOf(
                            ModeTab(getString(R.string.tab_one), Icons.Filled.Info) { RadiosScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_two), Icons.Filled.Share) { OtgScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_three), Icons.Filled.List) { LogPanel(log, "Radio note") },
                        ),
                    )
                }
            }
        }
    }
}

/** Radio state as text lines. Each read is guarded so one failure does not hide the rest. */
fun readRadios(ctx: Context): List<String> {
    val cr = ctx.contentResolver
    val wifi = try {
        @Suppress("DEPRECATION")
        ctx.getSystemService(WifiManager::class.java)?.isWifiEnabled?.let { if (it) "ON" else "OFF" } ?: "unavailable"
    } catch (e: Exception) {
        "unreadable"
    }
    val nfc = try {
        NfcAdapter.getDefaultAdapter(ctx)?.let { if (it.isEnabled) "ON" else "OFF" } ?: "not present"
    } catch (e: Exception) {
        "unreadable"
    }
    val location = try {
        ctx.getSystemService(LocationManager::class.java)?.isLocationEnabled?.let { if (it) "ON" else "OFF" } ?: "unknown"
    } catch (e: Exception) {
        "unreadable"
    }
    val airplane = if (Settings.Global.getInt(cr, Settings.Global.AIRPLANE_MODE_ON, 0) == 1) "ON" else "OFF"
    return listOf("Wi-Fi: $wifi", "NFC: $nfc", "Location: $location", "Airplane mode: $airplane")
}

@Composable
fun RadiosScreen(ctx: Context, log: EventLog) {
    var lines by remember { mutableStateOf(readRadios(ctx)) }
    SectionCard("Radio state") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            lines.forEach { Text(it) }
            Button(
                onClick = {
                    lines = readRadios(ctx)
                    log.add("Radios: " + lines.joinToString(", "))
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Refresh") }
        }
    }
    SectionCard("Radio controls") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Changes go through RyuHeart's Wireless and RF screen or kaeru-mode, so the firewall and mode state stay consistent.")
            Button(
                onClick = {
                    ctx.startActivity(Intent(Settings.ACTION_WIRELESS_SETTINGS))
                    log.add("Opened wireless settings")
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Wireless settings") }
            Button(
                onClick = { log.add(if (openApp(ctx, "org.froggerpro.ryuheart")) "Opened RyuHeart" else "RyuHeart not installed") },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Wireless and RF (RyuHeart)") }
        }
    }
}

@Composable
fun OtgScreen(ctx: Context, log: EventLog) {
    var devices by remember { mutableStateOf(listDevices(ctx)) }
    SectionCard("USB devices (${devices.size})") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (devices.isEmpty()) Text("No USB devices attached.")
            devices.forEach { Text(it) }
            Button(
                onClick = {
                    devices = listDevices(ctx)
                    log.add("USB devices: ${devices.size}")
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Refresh devices") }
        }
    }
    SectionCard("External Wi-Fi and SDR") {
        Text("Plug in a USB Wi-Fi card or SDR. The usb-autoload service loads allowed drivers only in OPS, LAB and RF modes. Check the device appears here.")
    }
}

fun listDevices(ctx: Context): List<String> {
    val usb = ctx.getSystemService(UsbManager::class.java) ?: return emptyList()
    return usb.deviceList.values.map { d ->
        "%s  vid=%04x pid=%04x class=%d".format(d.deviceName, d.vendorId, d.productId, d.deviceClass)
    }
}
