// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only

import QtQuick
import QtQuick.Layouts

import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasma5support as P5Support
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    property string mode: ""
    property bool vaultOpen: false
    readonly property string statusCommand: "/usr/libexec/ryuheart-status"
    readonly property var modeNames: ({
        ops: "Standard",
        dark: "Dark: Tor only",
        hardened: "Hardened",
        lab: "Lab: no network",
        rf: "Radio silence"
    })

    preferredRepresentation: fullRepresentation
    toolTipMainText: "RyuHeart"
    toolTipSubText: modeText()

    function modeText(): string {
        return mode === "" ? "Reading status…" : (modeNames[mode] ?? mode);
    }

    function open(command: string): void {
        runner.connectSource(command);
    }

    P5Support.DataSource {
        id: runner
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source);
            if (source !== root.statusCommand) {
                return;
            }
            // A failed read must not leave an old security mode on the screen.
            const lines = data["exit code"] === 0 ? data["stdout"].split("\n") : [];
            const found = lines.find(line => line.startsWith("mode="));
            root.mode = found ? found.slice(5) : "Status unavailable";
            root.vaultOpen = lines.includes("vault=open");
        }
    }

    Timer {
        interval: 60000
        repeat: true
        running: root.visible
        triggeredOnStart: true
        onTriggered: runner.connectSource(root.statusCommand)
    }

    fullRepresentation: ColumnLayout {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 10
        Layout.minimumHeight: Kirigami.Units.gridUnit * 6
        Layout.preferredWidth: Kirigami.Units.gridUnit * 16
        Layout.preferredHeight: Kirigami.Units.gridUnit * 8
        spacing: Kirigami.Units.smallSpacing

        RowLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.smallSpacing
            spacing: Kirigami.Units.largeSpacing

            Kirigami.Icon {
                source: "/usr/share/ryukaeru/icons/kaeru-heart.svg"
                implicitWidth: Kirigami.Units.iconSizes.large
                implicitHeight: Kirigami.Units.iconSizes.large
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    text: root.modeText()
                    font.bold: true
                    elide: Text.ElideRight
                }
                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    text: root.vaultOpen ? "Shared vault is open" : "RyuHeart"
                    opacity: 0.7
                    elide: Text.ElideRight
                }
            }
            TapHandler {
                onTapped: root.open("/usr/bin/ryu-control")
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.smallSpacing
            spacing: Kirigami.Units.smallSpacing

            Repeater {
                model: [
                    { label: "Terminal", page: "console" },
                    { label: "Health", page: "health" },
                    { label: "Backups", page: "backup" }
                ]
                delegate: PlasmaComponents.Button {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.minimumHeight: Kirigami.Units.gridUnit * 2.5
                    text: modelData.label
                    onClicked: root.open("/usr/bin/ryu-control " + modelData.page)
                }
            }
        }
    }
}
