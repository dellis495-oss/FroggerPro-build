// SPDX-License-Identifier: GPL-3.0-only
// Dark Tor (DARK mode): checks that Tor is up and that traffic really leaves through a Tor exit,
// launches Tor-using apps, and keeps a session log. INTERNET is declared only so the app can talk
// to the Tor SOCKS listener on 127.0.0.1 and the check.torproject.org API through it.
package org.froggerpro.darktor

import android.content.Context
import android.os.Bundle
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.List
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Share
import java.net.HttpURLConnection
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import java.net.URL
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
import org.froggerpro.common.openApp

private const val TOR_HOST = "127.0.0.1"
private const val TOR_PORT = 9050

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        KaeruWindow.harden(this)
        val log = EventLog(getSharedPreferences("darktor", MODE_PRIVATE))
        setContent {
            MaterialTheme(colorScheme = KaeruColors) {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val ctx = this@MainActivity
                    ModeScaffold(
                        getString(R.string.app_name),
                        listOf(
                            ModeTab(getString(R.string.tab_one), Icons.Filled.Info) { StatusScreen(log) },
                            ModeTab(getString(R.string.tab_two), Icons.Filled.Share) { RouteScreen(ctx, log) },
                            ModeTab(getString(R.string.tab_three), Icons.Filled.List) { LogPanel(log, "Session note") },
                        ),
                    )
                }
            }
        }
    }
}

/** Result of one Tor check. [socks] is whether the listener accepted a connection. */
data class TorResult(val socks: Boolean, val isTor: Boolean?, val ip: String?, val error: String?)

/** Probes the SOCKS listener, then asks check.torproject.org through it whether this is a Tor exit. */
suspend fun checkTor(): TorResult = withContext(Dispatchers.IO) {
    val listening = try {
        Socket().use { it.connect(InetSocketAddress(TOR_HOST, TOR_PORT), 1500) }
        true
    } catch (e: Exception) {
        false
    }
    if (!listening) {
        return@withContext TorResult(false, null, null, "Nothing answers on $TOR_HOST:$TOR_PORT. Start Orbot.")
    }
    try {
        val proxy = Proxy(Proxy.Type.SOCKS, InetSocketAddress(TOR_HOST, TOR_PORT))
        val conn = URL("https://check.torproject.org/api/ip").openConnection(proxy) as HttpURLConnection
        conn.connectTimeout = 15000
        conn.readTimeout = 15000
        val body = conn.inputStream.bufferedReader().use { it.readText() }
        val isTor = Regex("\"IsTor\"\\s*:\\s*(true|false)").find(body)?.groupValues?.get(1) == "true"
        val ip = Regex("\"IP\"\\s*:\\s*\"([^\"]+)\"").find(body)?.groupValues?.get(1)
        TorResult(true, isTor, ip, null)
    } catch (e: Exception) {
        TorResult(true, null, null, "SOCKS answers but the exit check failed (${e.javaClass.simpleName})")
    }
}

fun describe(r: TorResult?): String = when {
    r == null -> "Not checked yet."
    !r.socks -> r.error ?: "Tor is not running."
    r.isTor == true -> "Tor exit ${r.ip ?: "?"}: traffic is leaving through Tor."
    r.isTor == false -> "SOCKS works, but this is NOT a Tor exit (IP ${r.ip ?: "?"}). Do not use this route."
    else -> r.error ?: "Unknown result."
}

@Composable
fun StatusScreen(log: EventLog) {
    val scope = rememberCoroutineScope()
    var result by remember { mutableStateOf<TorResult?>(null) }
    var busy by remember { mutableStateOf(false) }
    SectionCard("Tor status") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(if (busy) "Checking..." else describe(result))
            Button(
                onClick = {
                    scope.launch {
                        busy = true
                        val r = checkTor()
                        result = r
                        busy = false
                        log.add(describe(r))
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Run Tor check") }
        }
    }
    SectionCard("What this checks") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("1. Tor SOCKS answers on 127.0.0.1:9050.")
            Text("2. The check goes through that SOCKS proxy and asks check.torproject.org whether the exit is Tor.")
        }
    }
}

@Composable
fun RouteScreen(ctx: Context, log: EventLog) {
    val apps = listOf(
        "Orbot (Tor daemon)" to "org.torproject.android",
        "Tor Browser" to "org.torproject.torbrowser",
        "OSINT (turn its Tor toggle on)" to "org.froggerpro.osint",
    )
    SectionCard("Launch over Tor") {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            apps.forEach { (label, pkg) ->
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
    SectionCard("Guard status") {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("DARK enforces the outbound Tor guard. Clearnet is dropped except Tor (loopback SOCKS and the Orbot and Tor Browser UIDs), VPN tunnels and DHCP.")
            Text("Keep Orbot running. Apps that do not use Tor SOCKS get no internet while Tor is down.")
        }
    }
}
