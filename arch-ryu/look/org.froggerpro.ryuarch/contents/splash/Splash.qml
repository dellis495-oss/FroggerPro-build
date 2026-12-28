// Ryu Arch loading screen: the lock screen's picture, with a line that fills as Plasma starts.
import QtQuick

Rectangle {
    id: root
    color: "#03090c"

    property int stage          // set by ksplashqml, 1 to 6

    Image {
        id: art
        anchors.fill: parent
        source: "images/ryu-lock.png"
        sourceSize.height: root.height
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        opacity: status === Image.Ready ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 350 } }
    }

    Rectangle {
        id: track
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.round(root.height * 0.967)
        width: Math.round(root.width * 0.44)
        height: Math.max(2, Math.round(root.height * 0.0022))
        radius: height / 2
        color: "#3340c0b0"
        opacity: art.opacity

        Rectangle {
            id: glow
            anchors.centerIn: fill
            width: fill.width + track.height * 4
            height: track.height * 5
            radius: height / 2
            color: "#2ee8b4"
            opacity: 0.18
        }
        Rectangle {
            id: fill
            height: parent.height
            radius: parent.radius
            color: "#2ee8b4"
            width: parent.width * Math.min(1, Math.max(0.06, root.stage / 6))
            Behavior on width { NumberAnimation { duration: 700; easing.type: Easing.OutCubic } }
        }
    }
}
