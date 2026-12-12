import QtQuick
import QtQuick.Controls.Basic

ToolWindow {
    id: panel
    title: "고급 설정"
    width: 475; height: 610
    property var actions: []

    body: Component {
        ListView {
            id: entries
            objectName: "advancedActions"
            anchors.fill: parent
            spacing: 4
            clip: true
            model: panel.actions
            ScrollBar.vertical: ScrollBar {}
            delegate: ItemDelegate {
                id: entry
                required property var modelData
                width: ListView.view.width
                implicitHeight: modelData.heading ? 35 : 36
                enabled: modelData.enabled
                text: modelData.label
                background: Rectangle {
                    radius: 8
                    color: entry.modelData.heading ? "transparent"
                           : entry.hovered || entry.activeFocus ? hud.skin.hover : hud.skin.surface
                    border.color: entry.activeFocus ? hud.skin.accent : "transparent"
                }
                contentItem: Text {
                    text: (entry.modelData.checked ? "✓  " : "") + entry.text
                    verticalAlignment: Text.AlignVCenter
                    font.pixelSize: entry.modelData.heading ? 12 : 13
                    font.weight: entry.modelData.heading ? Font.DemiBold : Font.Normal
                    color: entry.modelData.checked ? hud.skin.accent
                           : entry.modelData.heading || !entry.enabled ? hud.skin.sub : hud.skin.text
                    elide: Text.ElideRight
                }
                onClicked: {
                    panel.hide()
                    hud.runAdvanced(modelData.key, panel)
                }
            }
        }
    }
}
