// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only

// Ryu Arch loading screen: Obsidian backdrop, subtle vignette over lock art,
// pulsing cyan-emerald aura, crisp Barlow stage status, and luminous progress bar.
import QtQuick

Rectangle {
    id: root
    color: "#08080b"

    property int stage: 0          // set by ksplashqml, 1 to 6

    readonly property var stageLabels: [
        "INITIALIZING RYU ARCH",
        "STARTING WAYLAND COMPOSITOR",
        "PREPARING PLASMA SHELL",
        "LOADING MOBILE WORKSPACE",
        "APPLYING OBSIDIAN THEME",
        "ACTIVATING RYUHEART",
        "SYSTEM READY"
    ]
    readonly property real progress: Math.min(1, Math.max(0.08, stage / 6))
    readonly property string stageText: stageLabels[Math.min(stageLabels.length - 1, Math.max(0, stage))]

    Image {
        id: art
        anchors.fill: parent
        source: "images/ryu-lock.png"
        sourceSize.height: root.height
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        opacity: status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 400; easing.type: Easing.OutCubic } }
    }

    // Subtle atmospheric obsidian top scrim for balanced framing.
    Rectangle {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: Math.round(root.height * 0.24)
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#a608080b" }
            GradientStop { position: 0.55; color: "#3d08080b" }
            GradientStop { position: 1.0; color: "#0008080b" }
        }
    }

    // Bottom atmospheric vignette behind stage status and progress track.
    Rectangle {
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: Math.round(root.height * 0.22)
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#0008080b" }
            GradientStop { position: 0.56; color: "#6608080b" }
            GradientStop { position: 1.0; color: "#e6050507" }
        }
    }

    // Side obsidian edge vignette (soft layered strips, no shader/filter).
    Rectangle {
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        width: Math.round(root.width * 0.14)
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: "#66050507" }
            GradientStop { position: 1.0; color: "#00050507" }
        }
    }
    Rectangle {
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        width: Math.round(root.width * 0.14)
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0.0; color: "#00050507" }
            GradientStop { position: 1.0; color: "#66050507" }
        }
    }

    // Gentle pulsing cyan-emerald ambient aura (layered translucent ellipses).
    Item {
        id: aura
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.round(root.height * 0.962) - height / 2
        width: Math.round(root.width * 0.68)
        height: Math.round(root.height * 0.055)
        property real pulse: 0.72
        opacity: art.opacity * pulse

        SequentialAnimation {
            running: root.visible
            loops: Animation.Infinite
            NumberAnimation { target: aura; property: "pulse"; from: 0.52; to: 1.0; duration: 1600; easing.type: Easing.InOutSine }
            NumberAnimation { target: aura; property: "pulse"; from: 1.0; to: 0.52; duration: 1600; easing.type: Easing.InOutSine }
        }

        Rectangle {
            anchors.centerIn: parent
            width: parent.width
            height: parent.height
            radius: height / 2
            color: "#16b870"
            opacity: 0.07
        }
        Rectangle {
            anchors.centerIn: parent
            width: parent.width * 0.66
            height: parent.height * 0.60
            radius: height / 2
            color: "#2ee8b4"
            opacity: 0.10
        }
    }

    // Luminous emerald-to-cyan progress bar & crisp Barlow stage status label
    // positioned cleanly below the "Ryū Arch" wordmark (ends ~0.947 of height).
    Column {
        id: footer
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.round(root.height * 0.958)
        width: Math.round(root.width * 0.54)
        spacing: Math.max(8, Math.round(root.height * 0.004))
        opacity: art.opacity

        // Track + luminous emerald-to-cyan progress fill.
        Item {
            id: trackHost
            width: parent.width
            height: Math.max(4, Math.round(root.height * 0.0024))

            Rectangle {
                id: track
                anchors.fill: parent
                radius: height / 2
                color: "#cc14141a"
                border.width: 1
                border.color: "#332ee8b4"
            }

            // Layered outer glow halo following fill width.
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                x: -6
                width: fill.width + 12
                height: trackHost.height * 3.6
                radius: height / 2
                color: "#2ee8b4"
                opacity: 0.14
            }
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                x: -2
                width: fill.width + 4
                height: trackHost.height * 2.0
                radius: height / 2
                color: "#16b870"
                opacity: 0.22
            }

            Rectangle {
                id: fill
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                height: parent.height
                radius: height / 2
                width: Math.max(height * 2, parent.width * root.progress)
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: "#16b870" }
                    GradientStop { position: 0.72; color: "#2ee8b4" }
                    GradientStop { position: 1.0; color: "#a8ffe6" }
                }
                Behavior on width { NumberAnimation { duration: 650; easing.type: Easing.OutCubic } }

                // Bright ice-mint leading edge specular cap.
                Rectangle {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(6, parent.height * 1.8)
                    height: parent.height
                    radius: height / 2
                    color: "#e6ffffff"
                    opacity: 0.55
                }
            }
        }

        Item {
            width: parent.width
            height: statusLabel.implicitHeight

            Text {
                id: statusLabel
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                text: root.stageText
                font.family: "Barlow"
                font.weight: Font.Medium
                font.pixelSize: Math.max(11, Math.round(root.width * 0.022))
                font.letterSpacing: 1.4
                color: "#d4e8e1"
            }

            Text {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                text: Math.min(6, Math.max(1, root.stage)) + " / 6"
                font.family: "Barlow"
                font.weight: Font.Bold
                font.pixelSize: Math.max(11, Math.round(root.width * 0.022))
                font.letterSpacing: 0.8
                color: "#2ee8b4"
            }
        }
    }
}
