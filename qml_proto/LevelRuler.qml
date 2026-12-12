import QtQuick

// Mockup .ticks: 14px high, ticks 1.5px (8px, major every 5th 13px), lit up to progress,
// white 10px knob with a 3px lime halo. Static: no animation.
Item {
    id: ruler
    property real progress: 0
    property bool known: true
    property int ticks: 30
    implicitHeight: 14
    height: 14

    readonly property color litColor: hud.skin.accent
    readonly property bool isLight: hud.preferences.resolvedTheme === "light"
    readonly property color unlitMajor: isLight ? Qt.rgba(0.15, 0.22, 0.32, 0.45) : Qt.rgba(1, 1, 1, 0.32)
    readonly property color unlitMinor: isLight ? Qt.rgba(0.15, 0.22, 0.32, 0.27) : Qt.rgba(1, 1, 1, 0.18)
    readonly property real progressThreshold: known ? progress * ticks : -1

    Repeater {
        model: ruler.ticks + 1
        Rectangle {
            readonly property bool major: index % 5 === 0
            readonly property bool lit: ruler.known && index * 100 <= ruler.progressThreshold
            x: index * (ruler.width - 1.5) / ruler.ticks
            width: 1.5
            height: major ? 13 : 8
            y: ruler.height - height
            radius: 1
            color: lit ? ruler.litColor : (major ? ruler.unlitMajor : ruler.unlitMinor)
        }
    }
    Rectangle { // halo (box-shadow 0 0 0 3px)
        visible: ruler.known
        width: 16; height: 16; radius: 8
        x: ruler.progress / 100 * ruler.width - 8
        y: -3 - 3
        color: Qt.rgba(198/255, 243/255, 106/255, 0.35)
        Rectangle {
            anchors.centerIn: parent; width: 10; height: 10; radius: 5; color: "white"
            border.width: ruler.isLight ? 2 : 0
            border.color: ruler.litColor
        }
    }
}
