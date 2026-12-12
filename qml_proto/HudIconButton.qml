import QtQuick
import QtQuick.Controls.Basic

Button {
    id: control
    property string path
    property string extraPath: ""
    property bool destructive: false
    property bool selected: false
    property real iconSize: 15
    implicitWidth: 32
    implicitHeight: 32
    hoverEnabled: true
    Accessible.name: text

    background: Rectangle {
        radius: Math.min(width, height) * 0.34
        border.color: control.activeFocus ? hud.skin.accent : "transparent"
        color: control.selected ? "#bdf160"
                               : control.hovered || control.down
                                 ? (control.destructive ? "#482a30" : hud.skin.hover) : "transparent"
    }
    contentItem: Item {
        RailIcon {
            anchors.centerIn: parent
            path1: control.path
            path2: control.extraPath
            size: control.iconSize
            stroke: control.selected ? "#18210a" : control.hovered && control.destructive ? "#ffaca3" : hud.skin.sub
        }
    }
    ToolTip.visible: hovered && text.length > 0
    ToolTip.delay: 600
    ToolTip.text: text
}
