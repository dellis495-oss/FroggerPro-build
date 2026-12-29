// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only

import QtQuick

import org.kde.plasma.private.mobileshell as MobileShell
import org.kde.plasma.private.mobileshell.quicksettingsplugin as QS
import org.kde.plasma.private.mobileshell.state as MobileShellState

QS.QuickSetting {
    text: "Terminal"
    status: "Open console"
    icon: "/usr/share/ryukaeru/icons/utilities-terminal.svg"
    enabled: false

    function toggle() {
        MobileShellState.ShellDBusClient.closeActionDrawer();
        MobileShell.ShellUtil.executeCommand("/usr/bin/ryu-control console");
    }
}
