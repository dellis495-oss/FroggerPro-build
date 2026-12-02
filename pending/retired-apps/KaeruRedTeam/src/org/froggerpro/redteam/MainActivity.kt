// SPDX-License-Identifier: GPL-3.0-only
// Red Team (OPS mode): engagement workbench. Launches the offensive apps, keeps the authorised
// scope and targets, and keeps an engagement log. No INTERNET permission.
package org.froggerpro.redteam

import android.content.Context
import android.content.SharedPreferences
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.material.icons.filled.Create
import org.froggerpro.common.EventLog
import org.froggerpro.common.KaeruColors
import org.froggerpro.common.KaeruWindow
import org.froggerpro.common.ModeScaffold
import org.froggerpro.common.ModeTab
import org.froggerpro.common.SectionCard
import org.froggerpro.common.copyText
import org.froggerpro.common.openApp

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        KaeruWindow.harden(this)
        val prefs = getSharedPreferences("redteam", MODE_PRIVATE)
        val log = EventLog(prefs)
        setContent {
            MaterialTheme(colorScheme = KaeruColors) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val ctx = this@MainActivity
                    ModeScaffold(
                        getString(R.string.app_name),
                        listOf(
                            ModeTab(getString(R.string.tab_one), Icons.Filled.Build) { WorkbenchScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_two), Icons.Filled.Create) { ScopeScreen(ctx, prefs, log) },
                            ModeTab(getString(R.string.tab_three), Icons.Filled.List) { LogScreen(log) },
                        ),
                    )
                }
            }
        }
    }
}

@Composable
fun WorkbenchScreen(ctx: Context, log: EventLog) {
    val tools = listOf(
        "OSINT" to "org.froggerpro.osint",
        "Recon" to "org.froggerpro.recon",
        "Chroots and Term (RyuHeart)" to "org.froggerpro.ryuheart",
    )
    SectionCard("Launch") {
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

private fun saveTargets(prefs: SharedPreferences, targets: List<String>) {
    prefs.edit().putString("targets", targets.joinToString("\n")).apply()
}

@Composable
fun ScopeScreen(ctx: Context, prefs: SharedPreferences, log: EventLog) {
    var scope by remember { mutableStateOf(prefs.getString("scope", "") ?: "") }
    var targets by remember {
        mutableStateOf((prefs.getString("targets", "") ?: "").lines().filter { it.isNotBlank() })
    }
    var newTarget by remember { mutableStateOf("") }
    SectionCard("Rules of engagement") {
        OutlinedTextField(
            value = scope,
            onValueChange = { scope = it; prefs.edit().putString("scope", it).apply() },
            label = { Text("Scope, rules, authorisation reference") },
            modifier = Modifier.fillMaxWidth(),
        )
    }
    SectionCard("Authorised targets") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = newTarget,
                onValueChange = { newTarget = it },
                label = { Text("IP, host or CIDR") },
                modifier = Modifier.fillMaxWidth(),
            )
            Button(
                onClick = {
                    val t = newTarget.trim()
                    if (t.isNotEmpty() && t !in targets) {
                        targets = targets + t
                        saveTargets(prefs, targets)
                        log.add("Target added: $t")
                    }
                    newTarget = ""
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Add target") }
            targets.forEach { t ->
                OutlinedButton(
                    onClick = {
                        targets = targets - t
                        saveTargets(prefs, targets)
                        log.add("Target removed: $t")
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("Remove $t") }
            }
            Button(
                onClick = {
                    copyText(ctx, "Engagement scope", "$scope\n\nTargets:\n${targets.joinToString("\n")}")
                    log.add("Scope copied to clipboard")
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Copy scope and targets") }
        }
    }
}

@Composable
fun LogScreen(log: EventLog) {
    var entry by remember { mutableStateOf("") }
    var version by remember { mutableStateOf(0) }
    val lines = remember(version) { log.all() }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    SectionCard("Add note") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = entry,
                onValueChange = { entry = it },
                label = { Text("Note") },
                modifier = Modifier.fillMaxWidth(),
            )
            Button(
                onClick = {
                    if (entry.isNotBlank()) log.add("NOTE: ${entry.trim()}")
                    entry = ""
                    version++
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Add to log") }
        }
    }
    SectionCard("Engagement log (${lines.size} entries)") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (lines.isEmpty()) Text("No entries yet.")
            lines.asReversed().forEach { Text(it) }
            Button(
                onClick = { copyText(ctx, "Engagement log", lines.joinToString("\n")) },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Copy log") }
            OutlinedButton(
                onClick = { log.clear(); version++ },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Clear log") }
        }
    }
}
