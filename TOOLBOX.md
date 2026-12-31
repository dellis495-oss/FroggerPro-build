# FroggerPro Toolbox

Open RyuHeart → Kaeru Toolbox. Nothing runs continuously until you start a session. Use the Stop action in its notification or the Toolbox. An overlay and a routine share one session.

- **Monitor** shows the highest current CPU clock it can read, GPU counters, available memory, storage, battery and thermal status. The panel rate is distinct from rendered FPS. Protected counters may require the explicit root button.
- **Battery** keeps at most 288 samples locally, at least five minutes apart while sampling. On compatible kernels the selected end threshold must exceed the existing start threshold. Note the original ceiling before changing it and choose it again to restore. The OS may override the limit.
- **Game mode** uses Android Game Manager for supported games. Record the current profile first. A custom cap replaces the game mode. Choose 0 to disable that cap and reselect the previous profile. Lower refresh adds the app to Android's low-rate preference list. Default removes that entry. These changes apply across the device. System display policy and fingerprint requirements still apply. Priority notifications require policy access. Toggle again to release the request.
- **FPS overlay** needs root and overlay permission. It measures the selected app's Android UI frame counter. A dash means no usable samples. Separate game surfaces may render independently.
- **Appearance** shares only the accent, surface and font choices with KaeruTheme users. Existing custom artwork and explicit colors remain. Enable Remove animations in Android accessibility to suppress the drawer reveal. The launcher's shape setting controls drawer masks.
- **Desktop** requests full, centered or side-by-side app placement on a selected display. Android can reject placement or ignore bounds unless freeform windows are supported.
- **Routines** runs one local condition and action. Bluetooth reacts to a new ACL connection. App detection samples the resumed activity with root. Time uses the phone's local clock. Sleeping devices may skip polls. Priority requests last while the condition is active, one poll for a connection event. Stop before switching notification modes.
- **Recovery** keeps the latest boot or RyuHeart crash snapshot on app startup. Sharing opens Android's chooser. The page does not reboot or write partitions. New phone backups include a full file checksum list. This detects corruption but does not authenticate the drive. Older backups require explicit confirmation.

## Host checks

From the Android tree, run with a single authorized device or set ANDROID_SERIAL.

    python3 frogger-build/health-report.py
    bash frogger-build/check-daily-driver.sh
    python3 frogger-build/ryu-perf.py --save-baseline /tmp/before.json
    python3 frogger-build/ryu-perf.py --baseline /tmp/before.json --fail-on-regression
    python3 -m pytest -q frogger-build/tests
    bash frogger-build/typecheck-app.sh RyuHeart RyuHeart
    bash frogger-build/run-app-host-tests.sh RyuHeart ToolboxCoreTest

Exercise the same screens before each capture. Counters accumulate over the process lifetime. A missing package or zero-frame sample cannot pass comparison.

The combined Android builder checks imported Java dependencies, vendor runtime files and privileged grants after bacon. Reports sit beside the build log. USB sideload checks charge (at least 30%) and Android data headroom (1 GiB). These are conservative minimums for this helper. Recovery cannot reliably check encrypted data. Snapshot allocation can still need more space. On a failed install the helper tries to capture a boot report when ADB is available.
