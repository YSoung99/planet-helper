import QtQuick
import QtQuick.Controls.Basic

ComboBox {
    id: control
    implicitHeight: 32
    leftPadding: 10; rightPadding: 30
    hoverEnabled: true

    background: Rectangle {
        radius: 8
        color: control.hovered ? hud.skin.hover : hud.skin.field
        border.color: control.activeFocus ? hud.skin.accent : hud.skin.line
    }
    contentItem: Text {
        text: control.displayText
        font.pixelSize: 13
        color: hud.skin.text
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }
    indicator: RailIcon {
        x: parent.width - width - 9
        anchors.verticalCenter: parent.verticalCenter
        size: 13
        path1: "M6 9l6 6 6-6"
        stroke: hud.skin.sub
    }
    delegate: ItemDelegate {
        id: option
        required property int index
        required property var modelData
        width: control.width - 8
        implicitHeight: 31
        highlighted: control.highlightedIndex === index
        contentItem: Text {
            text: typeof option.modelData === "string" ? option.modelData : option.modelData[control.textRole]
            font.pixelSize: 13
            color: option.highlighted ? hud.skin.accent : hud.skin.text
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 6
            color: option.highlighted ? hud.skin.softAccent : "transparent"
        }
    }
    popup: Popup {
        y: control.height + 4
        width: control.width
        padding: 4
        popupType: Popup.Window
        contentItem: ListView {
            clip: true
            implicitHeight: Math.min(contentHeight, 220)
            model: control.delegateModel
            currentIndex: control.highlightedIndex
        }
        background: Rectangle { radius: 8; color: hud.skin.surface; border.color: hud.skin.line }
    }
}
