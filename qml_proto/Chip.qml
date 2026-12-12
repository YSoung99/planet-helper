import QtQuick
import QtQuick.Controls.Basic

// Mockup .chip: 11.5px/600, padding 5px 10px, gap 6; tones: "" | ok | warn | meso | mute.
Rectangle {
    id: chip
    property string key: ""
    property string text: ""
    property string tone: ""
    property string detail: ""
    property real maximumWidth: Infinity
    property bool interactive: true

    readonly property bool light: hud.preferences.resolvedTheme === "light"
    readonly property color toneColor: tone === "warn" ? hud.skin.warning
        : tone === "meso" ? hud.skin.meso : tone === "ok" ? hud.skin.accent
        : tone === "mute" ? hud.skin.sub : hud.skin.text

    implicitWidth: Math.min(maximumWidth, key !== "" ? keyText.implicitWidth + 6 + valueText.implicitWidth + 20
                                                       : valueText.implicitWidth + 20)
    implicitHeight: 26
    radius: height / 2
    color: light ? (tone === "warn" ? "#fff1d9" : hud.skin.surface)
                 : tone === "warn" ? Qt.rgba(60/255, 34/255, 14/255, 0.85) : Qt.rgba(20/255, 22/255, 25/255, 0.82)
    border.width: 1
    border.color: light ? (tone === "warn" ? "#d19a56" : hud.skin.line)
                        : tone === "warn" ? Qt.rgba(1, 176/255, 102/255, 0.45) : Qt.rgba(1, 1, 1, 0.14)
    Accessible.name: [key, text].filter(Boolean).join(" ")
    Accessible.description: detail
    HoverHandler { id: hover; enabled: chip.interactive }
    ToolTip.visible: chip.interactive && hover.hovered && (detail !== "" || valueText.truncated)
    ToolTip.text: detail || [key, text].filter(Boolean).join(" ")

    Rectangle { // inset 0 1px 0 rgba(255,255,255,.08)
        x: chip.height / 2; y: 1; width: Math.max(0, chip.width - chip.height); height: 1
        color: Qt.rgba(1, 1, 1, 0.08)
    }
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6
        Text {
            id: keyText
            anchors.verticalCenter: parent.verticalCenter
            visible: chip.key !== ""
            text: chip.key
            color: hud.skin.sub
            font.pointSize: 11.5
            font.weight: Font.Medium
        }
        Text {
            id: valueText
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, chip.width - 20 - (chip.key !== "" ? keyText.implicitWidth + row.spacing : 0))
            text: chip.text
            elide: Text.ElideRight
            color: chip.toneColor
            font.pointSize: 11.5
            font.weight: Font.DemiBold
            font.features: ({ "tnum": 1 })
        }
    }
}
