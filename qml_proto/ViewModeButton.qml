import QtQuick
import QtQuick.Controls.Basic

Button {
    id: control
    required property bool compact
    readonly property string modeLabel: compact ? "펼치기" : "접기"
    text: modeLabel
    hoverEnabled: true
    leftPadding: compact ? 7 : 11; rightPadding: leftPadding
    topPadding: 0; bottomPadding: 0
    implicitHeight: compact ? 26 : 30
    Accessible.name: compact ? "큰 화면으로 펼치기" : "작은 화면으로 접기"
    background: Rectangle {
        radius: height / 2
        readonly property bool light: hud.preferences.resolvedTheme === "light"
        color: light ? (control.down || control.hovered ? hud.skin.softAccent : hud.skin.surface)
                     : control.down ? "#303a24" : control.hovered ? "#27321e" : "#151c14"
        border.color: control.activeFocus ? hud.skin.accent : light ? hud.skin.line : "#485a37"
    }
    contentItem: Row {
        spacing: 6
        RailIcon {
            size: 13
            anchors.verticalCenter: parent.verticalCenter
            path1: control.compact ? "M5 9V5h4M15 5h4v4M19 15v4h-4M9 19H5v-4"
                                   : "M5 9h4V5M19 9h-4V5M19 15h-4v4M5 15h4v4"
            stroke: hud.skin.accent
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: control.text
            font.pixelSize: 12; font.weight: Font.DemiBold
            color: hud.skin.text
        }
    }
}
