// SPDX-License-Identifier: GPL-3.0-only
// Blue Team (HARDENED mode): reads live posture (SELinux, ADB, developer options, private DNS,
// unknown-app installs), launches the offline defence tools, and keeps an incident log.
// No INTERNET permission.
package org.froggerpro.blueteam

import android.content.Context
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
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.Info
import java.io.File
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
        val log = EventLog(getSharedPreferences("blueteam", MODE_PRIVATE))
        setContent {
            MaterialTheme(colorScheme = KaeruColors) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val ctx = this@MainActivity
                    ModeScaffold(
                        getString(R.string.app_name),
                        listOf(
                            ModeTab(getString(R.string.tab_one), Icons.Filled.Info) { PostureScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_two), Icons.Filled.Build) { DefendScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_three), Icons.Filled.List) { LogPanel(log, "Incident note") },
                        ),
                    )
                }
            }
        }
    }
}

/** One posture line. [good] is null when the value could not be read. */
data class Check(val label: String, val value: String, val good: Boolean?)

fun readPosture(ctx: Context): List<Check> {
    val cr = ctx.contentResolver
    val selinux = try {
        File("/sys/fs/selinux/enforce").readText().trim().let { if (it == "1") "Enforcing" else "Permissive" }
    } catch (e: Exception) {
        "unreadable"
    }
    val adb = Settings.Global.getInt(cr, "adb_enabled", -1)
    val devOpts = Settings.Global.getInt(cr, "development_settings_enabled", -1)
    val dns = Settings.Global.getString(cr, "private_dns_mode") ?: "unknown"
    val unknown = Settings.Secure.getInt(cr, "install_non_market_apps", -1)
    return listOf(
        Check("SELinux", selinux, selinux == "Enforcing"),
        Check("USB debugging (ADB)", if (adb == 1) "On" else if (adb == 0) "Off" else "unknown", if (adb == -1) null else adb == 0),
        Check("Developer options", if (devOpts == 1) "On" else if (devOpts == 0) "Off" else "unknown", if (devOpts == -1) null else devOpts == 0),
        Check("Private DNS", dns, if (dns == "unknown") null else dns == "hostname"),
        Check("Unknown-app installs", if (unknown == 1) "Allowed" else if (unknown == 0) "Blocked" else "unknown", if (unknown == -1) null else unknown == 0),
    )
}

@Composable
fun PostureScreen(ctx: Context, log: EventLog) {
    var checks by remember { mutableStateOf(readPosture(ctx)) }
    val warnings = checks.count { it.good == false }
    SectionCard("Posture now: $warnings warning(s)") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            checks.forEach { c ->
                val mark = when (c.good) {
                    true -> "OK"
                    false -> "CHECK"
                    null -> "?"
                }
                Text("[$mark] ${c.label}: ${c.value}")
            }
            Button(
                onClick = {
                    checks = readPosture(ctx)
                    val w = checks.count { it.good == false }
                    log.add("Posture checked: $w warning(s)")
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Recheck") }
        }
    }
    SectionCard("Fix in RyuHeart") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Changes such as ADB, DNS and the firewall go through RyuHeart's Security screen. This screen only reads state.")
            Button(
                onClick = { log.add(if (openApp(ctx, "org.froggerpro.ryuheart")) "Opened RyuHeart" else "RyuHeart not installed") },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Open RyuHeart") }
        }
    }
}

@Composable
fun DefendScreen(ctx: Context, log: EventLog) {
    val tools = listOf(
        "Privacy audit (offline)" to "org.froggerpro.privacyaudit",
        "Files (offline vault)" to "org.froggerpro.files",
        "RyuHeart" to "org.froggerpro.ryuheart",
    )
    SectionCard("Offline defence tools") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            tools.forEach { (label, pkg) ->
                Button(
                    onClick = {
                        val ok = openApp(ctx, pkg)
                        log.add(if (ok) "Opened $label" else "$label is not installed")
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) { Text(label) }
            }
        }
    }
}
