import QtQuick

Window {
    id: panel
    property Component body
    color: "transparent"
    flags: Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    function openUtility(action) {
        panel.hide()
        hud.openUtility(action, panel)
    }

    Rectangle {
        anchors.fill: parent
        radius: 20
        color: hud.skin.shell
        border.color: hud.skin.line
    }
    Item {
        width: parent.width; height: 48
        DragHandler { onActiveChanged: if (active) panel.startSystemMove() }
        HudIconButton {
            anchors.left: parent.left; anchors.leftMargin: 10
            anchors.verticalCenter: parent.verticalCenter
            width: 25; height: 25
            iconSize: 13
            text: "닫기"
            destructive: true
            path: "M6 6l12 12M18 6L6 18"
            onClicked: panel.close()
        }
        Text {
            x: 48
            anchors.verticalCenter: parent.verticalCenter
            text: panel.title
            color: hud.skin.text
            font.pixelSize: 16; font.weight: Font.DemiBold
        }
        Rectangle {
            anchors.bottom: parent.bottom
            x: 14; width: parent.width - 28; height: 1
            color: "#292e35"
        }
    }
    Loader {
        anchors.fill: parent
        anchors.leftMargin: 14; anchors.rightMargin: 14
        anchors.topMargin: 58; anchors.bottomMargin: 14
        active: panel.visible
        sourceComponent: panel.body
    }
    Shortcut { sequence: "Escape"; enabled: panel.visible; onActivated: panel.close() }
}
