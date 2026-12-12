import QtQuick
import QtQuick.Controls.Basic

Button {
    id: btn
    property string label: ""
    property bool primary: false
    property bool dim: false
    property string detail: ""
    text: label
    implicitHeight: 30
    horizontalPadding: 15
    verticalPadding: 0
    hoverEnabled: true

    scale: down ? 0.97 : 1
    Behavior on scale { NumberAnimation { duration: 80 } }
    ToolTip.visible: hovered && detail !== ""
    ToolTip.delay: 600
    ToolTip.text: detail

    background: Item {
        Rectangle {
            visible: btn.primary
            x: -1; y: 3; width: parent.width + 2; height: parent.height
            radius: height / 2
            color: Qt.rgba(160/255, 220/255, 60/255, 0.14)
        }
        Rectangle {
            visible: btn.primary
            x: 2; y: 4; width: parent.width - 4; height: parent.height - 2
            radius: height / 2
            color: Qt.rgba(160/255, 220/255, 60/255, 0.24)
        }
        Rectangle {
            anchors.fill: parent
            radius: height / 2
            border.color: btn.activeFocus ? hud.skin.accent
                                         : btn.primary ? "#b8dc74" : btn.hovered ? hud.skin.sub : hud.skin.line
            gradient: Gradient {
                GradientStop { position: 0; color: btn.primary ? "#d9ff8a" : hud.skin.card }
                GradientStop { position: 1; color: btn.primary ? "#b6e75a" : hud.skin.surface }
            }
        }
        Rectangle {
            x: parent.height / 2; y: 1; width: Math.max(0, parent.width - parent.height); height: 1
            color: Qt.rgba(1, 1, 1, btn.primary ? 0.6 : 0.12)
        }
    }
    contentItem: Text {
        text: btn.text
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        font.pointSize: 12; font.weight: Font.DemiBold
        color: btn.primary ? "#18210a" : btn.dim || !btn.enabled ? hud.skin.muted : hud.skin.text
    }
}
