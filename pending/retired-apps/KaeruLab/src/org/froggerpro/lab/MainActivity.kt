// SPDX-License-Identifier: GPL-3.0-only
// Lab (LAB mode): detonation checklist, a sample registry that records SHA-256 of files you pick,
// and a lab log. Hashing is local; no INTERNET permission.
package org.froggerpro.lab

import android.content.Context
import android.content.SharedPreferences
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Build
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.froggerpro.common.EventLog
import org.froggerpro.common.KaeruColors
import org.froggerpro.common.KaeruWindow
import org.froggerpro.common.LogPanel
import org.froggerpro.common.ModeScaffold
import org.froggerpro.common.ModeTab
import org.froggerpro.common.SectionCard
import org.froggerpro.common.copyText
import org.froggerpro.common.openApp

private val STEPS = listOf(
    "Create the lab compartment: kaeru-compartment create-lab \"APK Lab\" 127.0.0.1:8080",
    "Confirm the lab user has no route to the clearnet",
    "Hash the sample in the Samples tab and check it against known hashes",
    "Install and run the sample inside the lab user only",
    "Record indicators (domains, files, permissions) in the log",
    "Wipe the lab when done: kaeru-compartment wipe",
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        KaeruWindow.harden(this)
        val prefs = getSharedPreferences("lab", MODE_PRIVATE)
        val log = org.froggerpro.common.EventLog(prefs)
        setContent {
            MaterialTheme(colorScheme = KaeruColors) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val ctx = this@MainActivity
                    ModeScaffold(
                        getString(R.string.app_name),
                        listOf(
                            ModeTab(getString(R.string.tab_one), Icons.Filled.Check) { WorkflowScreen(prefs, log) },
                            ModeTab(getString(R.string.tab_two), Icons.Filled.Build) { SamplesScreen(ctx, prefs, log) },
                            ModeTab(getString(R.string.tab_three), Icons.Filled.List) { LogPanel(log, "Lab note") },
                        ),
                    )
                }
            }
        }
    }
}

@Composable
fun WorkflowScreen(prefs: SharedPreferences, log: EventLog) {
    var done by remember {
        mutableStateOf((prefs.getString("steps", "") ?: "").split(",").filter { it.isNotBlank() }.map { it.toInt() }.toSet())
    }
    SectionCard("Detonation checklist (${done.size}/${STEPS.size})") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            STEPS.forEachIndexed { i, step ->
                Column {
                    Checkbox(
                        checked = i in done,
                        onCheckedChange = { on ->
                            done = if (on) done + i else done - i
                            prefs.edit().putString("steps", done.joinToString(",")).apply()
                            log.add("${if (on) "Done" else "Undone"}: step ${i + 1}")
                        },
                    )
                    Text(step)
                }
            }
            OutlinedButton(
                onClick = {
                    done = emptySet()
                    prefs.edit().remove("steps").apply()
                    log.add("Checklist reset")
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Reset checklist") }
        }
    }
}

/** A sample the user picked: name, byte size and SHA-256. Stored as "name|size|sha256". */
data class Sample(val name: String, val size: Long, val sha256: String)

fun loadSamples(prefs: SharedPreferences): List<Sample> =
    (prefs.getString("samples", "") ?: "").lines().filter { it.isNotBlank() }.mapNotNull { line ->
        val p = line.split("|")
        if (p.size == 3) Sample(p[0], p[1].toLongOrNull() ?: 0L, p[2]) else null
    }

fun saveSamples(prefs: SharedPreferences, samples: List<Sample>) {
    prefs.edit().putString("samples", samples.joinToString("\n") { "${it.name}|${it.size}|${it.sha256}" }).apply()
}

/** Hashes a document without loading it into memory. Runs on the IO dispatcher. */
suspend fun hashDocument(ctx: Context, uri: Uri): Sample = withContext(Dispatchers.IO) {
    val digest = MessageDigest.getInstance("SHA-256")
    var size = 0L
    ctx.contentResolver.openInputStream(uri)?.use { input ->
        val buf = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            digest.update(buf, 0, n)
            size += n
        }
    }
    val hex = digest.digest().joinToString("") { "%02x".format(it) }
    val name = uri.lastPathSegment?.substringAfterLast('/') ?: "sample"
    Sample(name, size, hex)
}

@Composable
fun SamplesScreen(ctx: Context, prefs: SharedPreferences, log: EventLog) {
    val scope = rememberCoroutineScope()
    var samples by remember { mutableStateOf(loadSamples(prefs)) }
    var busy by remember { mutableStateOf(false) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri != null) {
            scope.launch {
                busy = true
                val s = hashDocument(ctx, uri)
                samples = samples + s
                saveSamples(prefs, samples)
                log.add("Hashed ${s.name} (${s.size} bytes) sha256=${s.sha256}")
                busy = false
            }
        }
    }
    SectionCard("Add a sample") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(if (busy) "Hashing..." else "Pick a file to hash. It is read locally and never uploaded.")
            Button(onClick = { picker.launch(arrayOf("*/*")) }, modifier = Modifier.fillMaxWidth()) { Text("Pick and hash a file") }
        }
    }
    SectionCard("Sample registry (${samples.size})") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (samples.isEmpty()) Text("No samples recorded yet.")
            samples.forEachIndexed { i, s ->
                Text("${s.name}  ${s.size} bytes\n${s.sha256}")
                Row2(
                    onCopy = { copyText(ctx, "SHA-256", s.sha256); log.add("Copied hash of ${s.name}") },
                    onRemove = {
                        samples = samples.filterIndexed { j, _ -> j != i }
                        saveSamples(prefs, samples)
                        log.add("Removed sample ${s.name}")
                    },
                )
            }
        }
    }
}

@Composable
fun Row2(onCopy: () -> Unit, onRemove: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Button(onClick = onCopy, modifier = Modifier.fillMaxWidth()) { Text("Copy hash") }
        OutlinedButton(onClick = onRemove, modifier = Modifier.fillMaxWidth()) { Text("Remove") }
    }
}
