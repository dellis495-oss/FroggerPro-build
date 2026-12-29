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
    readonly property var modeBadges: ({
        ops: "OPS",
        dark: "DARK · TOR",
        hardened: "HARDENED",
        lab: "LAB · OFFLINE",
        rf: "RF SILENCE"
    })
    readonly property var modeColors: ({
        ops: "#16b870",
        dark: "#2ee8b4",
        hardened: "#a8ffe6",
        lab: "#f59e0b",
        rf: "#f0524f"
    })
    readonly property bool statusValid: mode !== "" && mode !== "Status unavailable"
    readonly property color accentColor: {
        if (mode === "Status unavailable") {
            return "#f0524f";
        }
        return modeColors[mode] ?? "#2ee8b4";
    }

    preferredRepresentation: fullRepresentation
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    toolTipMainText: "RyuHeart"
    toolTipSubText: modeText()

    function modeText(): string {
        return mode === "" ? "Reading status…" : (modeNames[mode] ?? mode);
    }

    function modeBadgeText(): string {
        if (mode === "") {
            return "SYNCING";
        }
        if (mode === "Status unavailable") {
            return "UNAVAILABLE";
        }
        return modeBadges[mode] ?? mode.toUpperCase();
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

    fullRepresentation: Item {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 12
        Layout.minimumHeight: Kirigami.Units.gridUnit * 7
        Layout.preferredWidth: Kirigami.Units.gridUnit * 17
        Layout.preferredHeight: Kirigami.Units.gridUnit * 8.5

        // Obsidian glass tactical card.
        Rectangle {
            id: card
            anchors.fill: parent
            radius: 18
            color: "#e6101218"
            border.width: 1
            border.color: "#402ee8b4"
            clip: true

            // Subtle vertical obsidian sheen over the glass base.
            Rectangle {
                anchors.fill: parent
                radius: card.radius
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "#281c1f2a" }
                    GradientStop { position: 0.5; color: "#00101218" }
                    GradientStop { position: 1.0; color: "#38050507" }
                }
            }

            // Crisp specular top inner edge highlight.
            Rectangle {
                anchors.top: parent.top
                anchors.topMargin: 1
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.leftMargin: 18
                anchors.rightMargin: 18
                height: 1
                color: "#1cffffff"
            }

            // Luminous emerald-to-cyan top accent bar.
            Rectangle {
                anchors.top: parent.top
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                height: 2
                radius: 1
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: "#0016b870" }
                    GradientStop { position: 0.22; color: "#16b870" }
                    GradientStop { position: 0.58; color: "#2ee8b4" }
                    GradientStop { position: 0.80; color: "#a8ffe6" }
                    GradientStop { position: 1.0; color: "#002ee8b4" }
                }
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 10

                // Header row: emblem badge + posture readout + vault pill.
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    // RyuHeart obsidian-emerald squircle emblem badge.
                    Rectangle {
                        Layout.preferredWidth: 44
                        Layout.preferredHeight: 44
                        radius: 13
                        border.width: 1
                        border.color: "#442ee8b4"
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: "#191c26" }
                            GradientStop { position: 1.0; color: "#090b10" }
                        }

                        Rectangle {
                            anchors.top: parent.top
                            anchors.topMargin: 1
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            height: 1
                            color: "#24a8ffe6"
                        }

                        Kirigami.Icon {
                            anchors.centerIn: parent
                            source: "/usr/share/ryukaeru/icons/kaeru-heart.svg"
                            implicitWidth: 30
                            implicitHeight: 30
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3

                        // Live color-coded security posture badge + pulsing status dot.
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Rectangle {
                                implicitWidth: badgeRow.implicitWidth + 14
                                implicitHeight: 20
                                radius: 10
                                color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.16)
                                border.width: 1
                                border.color: Qt.rgba(root.accentColor.r, root.accentColor.g, root.accentColor.b, 0.45)

                                RowLayout {
                                    id: badgeRow
                                    anchors.centerIn: parent
                                    spacing: 5

                                    Item {
                                        implicitWidth: 10
                                        implicitHeight: 10

                                        Rectangle {
                                            id: haloDot
                                            anchors.centerIn: parent
                                            width: 10
                                            height: 10
                                            radius: 5
                                            property real haloOpacity: 0.45
                                            color: root.accentColor
                                            opacity: pulseAnim.running ? haloOpacity : 0.25

                                            SequentialAnimation {
                                                id: pulseAnim
                                                running: root.visible && root.statusValid
                                                loops: Animation.Infinite
                                                NumberAnimation { target: haloDot; property: "haloOpacity"; from: 0.55; to: 0.12; duration: 1100; easing.type: Easing.InOutSine }
                                                NumberAnimation { target: haloDot; property: "haloOpacity"; from: 0.12; to: 0.55; duration: 1100; easing.type: Easing.InOutSine }
                                            }
                                        }
                                        Rectangle {
                                            anchors.centerIn: parent
                                            width: 6
                                            height: 6
                                            radius: 3
                                            color: root.accentColor
                                        }
                                    }

                                    Text {
                                        text: root.modeBadgeText()
                                        font.family: "Barlow"
                                        font.weight: Font.Bold
                                        font.pixelSize: 10
                                        font.letterSpacing: 0.9
                                        color: root.accentColor
                                    }
                                }
                            }

                            Item { Layout.fillWidth: true }

                            // Vault open/locked pill.
                            Rectangle {
                                implicitWidth: vaultRow.implicitWidth + 12
                                implicitHeight: 20
                                radius: 10
                                color: root.vaultOpen ? "#2216b870" : "#b3191922"
                                border.width: 1
                                border.color: root.vaultOpen ? "#5516b870" : "#2a2b36"

                                RowLayout {
                                    id: vaultRow
                                    anchors.centerIn: parent
                                    spacing: 4

                                    Rectangle {
                                        implicitWidth: 5
                                        implicitHeight: 5
                                        radius: 2.5
                                        color: root.vaultOpen ? "#a8ffe6" : "#6e7774"
                                    }

                                    Text {
                                        text: root.vaultOpen ? "VAULT OPEN" : "LOCKED"
                                        font.family: "Barlow"
                                        font.weight: Font.Bold
                                        font.pixelSize: 9
                                        font.letterSpacing: 0.7
                                        color: root.vaultOpen ? "#a8ffe6" : "#98a09e"
                                    }
                                }
                            }
                        }

                        PlasmaComponents.Label {
                            Layout.fillWidth: true
                            text: root.modeText()
                            font.family: "Barlow"
                            font.weight: Font.Bold
                            font.pixelSize: 15
                            color: "#f0f3f1"
                            elide: Text.ElideRight
                        }

                        PlasmaComponents.Label {
                            Layout.fillWidth: true
                            text: root.vaultOpen ? "RyuHeart · Shared vault mounted" : "RyuHeart · Tap to open control"
                            font.family: "Barlow"
                            font.weight: Font.Medium
                            font.pixelSize: 11
                            color: "#98a09e"
                            elide: Text.ElideRight
                        }
                    }

                    TapHandler {
                        onTapped: root.open("/usr/bin/ryu-control")
                    }
                }

                // Subtle obsidian divider.
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 1
                    color: "#22ffffff"
                }

                // Custom dark obsidian tactical quick-action buttons.
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    Repeater {
                        model: [
                            { label: "Terminal", page: "console", accent: "#2ee8b4" },
                            { label: "Health", page: "health", accent: "#16b870" },
                            { label: "Backups", page: "backup", accent: "#a8ffe6" }
                        ]
                        delegate: PlasmaComponents.Button {
                            id: actionBtn
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.minimumHeight: 38
                            onClicked: root.open("/usr/bin/ryu-control " + modelData.page)

                            background: Rectangle {
                                radius: 11
                                border.width: 1
                                border.color: actionBtn.down ? "#992ee8b4"
                                            : actionBtn.hovered ? "#662ee8b4"
                                            : "#2a2b36"
                                gradient: Gradient {
                                    GradientStop { position: 0.0; color: actionBtn.down ? "#232634" : "#1c1e29" }
                                    GradientStop { position: 1.0; color: actionBtn.down ? "#14161e" : "#101218" }
                                }

                                // Specular top edge inside button.
                                Rectangle {
                                    anchors.top: parent.top
                                    anchors.topMargin: 1
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 10
                                    height: 1
                                    color: actionBtn.down ? "#33a8ffe6" : "#17ffffff"
                                }
                            }

                            contentItem: RowLayout {
                                spacing: 5

                                Item { Layout.fillWidth: true }

                                Rectangle {
                                    implicitWidth: 5
                                    implicitHeight: 5
                                    radius: 2.5
                                    color: actionBtn.modelData.accent
                                    opacity: actionBtn.down ? 1.0 : 0.85
                                }

                                Text {
                                    text: actionBtn.modelData.label
                                    font.family: "Barlow"
                                    font.weight: Font.Bold
                                    font.pixelSize: 12
                                    font.letterSpacing: 0.3
                                    color: "#f0f3f1"
                                    elide: Text.ElideRight
                                }

                                Item { Layout.fillWidth: true }
                            }
                        }
                    }
                }
            }
        }
    }
}
