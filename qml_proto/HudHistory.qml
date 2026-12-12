import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ToolWindow {
    id: panel
    title: "사냥 기록"
    width: 880; height: 580
    property string search: ""
    property string character: "*"
    property int periodIndex: 0
    property string selectedKey: ""
    signal reloadRequested()
    onClosing: hud.releasePanelCache("history")

    component Summary: Rectangle {
        required property string label
        required property var totals
        Layout.fillWidth: true
        implicitHeight: 80
        radius: 13
        color: hud.skin.card
        border.color: hud.skin.line
        Column {
            x: 13; y: 10; spacing: 4
            Text { text: parent.parent.label; font.pixelSize: 12; color: hud.skin.sub }
            Text {
                text: (parent.parent.totals.exp || "0") + " EXP"
                font.pixelSize: 20; font.weight: Font.DemiBold
                color: hud.skin.accent
            }
            Text {
                text: (parent.parent.totals.count || 0) + "회  ·  " + (parent.parent.totals.active || "00:00")
                font.pixelSize: 11; color: hud.skin.sub
            }
        }
    }

    body: Component {
        ColumnLayout {
            id: history
            spacing: 9
            property var result: ({})
            readonly property int selectedIndex: (result.rows || []).findIndex(item => item.key === panel.selectedKey)
            readonly property var selected: selectedIndex < 0 ? null : result.rows[selectedIndex]
            property var periods: [
                {label: "전체 기간", value: ""},
                {label: "오늘", value: "today"},
                {label: "최근 7일", value: "7d"},
                {label: "최근 30일", value: "30d"}
            ]

            function refresh(reload) {
                const periodValue = periods[panel.periodIndex].value
                let updated = hud.history(panel.search, periodValue, panel.character, reload)
                if (panel.character !== "*" && !(updated.characters || []).some(item => item.key === panel.character)) {
                    panel.character = "*"
                    updated = hud.history(panel.search, periodValue, panel.character, false)
                }
                result = updated
                if (selectedIndex < 0)
                    panel.selectedKey = ""
                else
                    entries.positionViewAtIndex(selectedIndex, ListView.Contain)
            }

            Component.onCompleted: refresh(true)
            Connections {
                target: panel
                function onReloadRequested() { history.refresh(true) }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 7
                TextField {
                    id: query
                    objectName: "historySearch"
                    Layout.fillWidth: true
                    text: panel.search
                    placeholderText: "사냥터·캐릭터·레벨 검색"
                    color: hud.skin.text
                    placeholderTextColor: hud.skin.muted
                    Accessible.name: "사냥 기록 검색"
                    background: Rectangle { radius: 7; color: hud.skin.field; border.color: query.activeFocus ? hud.skin.accent : hud.skin.line }
                    onTextEdited: {
                        panel.search = text
                        debounce.restart()
                    }
                    Timer { id: debounce; interval: 150; onTriggered: history.refresh(false) }
                }
                HudCombo {
                    id: names
                    objectName: "historyCharacter"
                    Layout.preferredWidth: 135
                    Accessible.name: "기록 캐릭터"
                    model: history.result.characters || []
                    textRole: "name"; valueRole: "key"
                    currentIndex: Math.max(0, model.findIndex(item => item.key === panel.character))
                    onActivated: {
                        panel.character = currentValue
                        history.refresh(false)
                    }
                }
                HudCombo {
                    id: period
                    objectName: "historyPeriod"
                    Layout.preferredWidth: 100
                    Accessible.name: "기록 기간"
                    model: history.periods; textRole: "label"
                    currentIndex: panel.periodIndex
                    onActivated: {
                        panel.periodIndex = currentIndex
                        history.refresh(false)
                    }
                }
                PillButton { label: "새로고침"; onClicked: history.refresh(true) }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Summary { label: "오늘"; totals: history.result.today || ({}) }
                Summary { label: "이번 주"; totals: history.result.week || ({}) }
            }

            Text {
                text: (history.result.rows || []).length + "개 기록"
                font.pixelSize: 12
                color: hud.skin.sub
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 13
                color: hud.skin.field
                border.color: hud.skin.line
                ListView {
                    id: entries
                    objectName: "historyEntries"
                    anchors.fill: parent
                    anchors.margins: 5
                    clip: true
                    spacing: 3
                    model: history.result.rows || []
                    currentIndex: history.selectedIndex
                    ScrollBar.vertical: ScrollBar {}
                    delegate: ItemDelegate {
                        id: entry
                        required property var modelData
                        width: ListView.view.width
                        implicitHeight: 56
                        highlighted: ListView.isCurrentItem
                        Accessible.name: modelData.date + " " + modelData.character + " " + modelData.gained + " 경험치"
                        onClicked: panel.selectedKey = modelData.key
                        onDoubleClicked: {
                            if (hud.live) {
                                panel.selectedKey = modelData.key
                                hud.openHistoryDetail(panel, modelData.key)
                            }
                        }
                        background: Rectangle {
                            radius: 9
                            color: entry.highlighted ? hud.skin.softAccent : entry.hovered ? hud.skin.hover : hud.skin.card
                            border.color: entry.activeFocus ? hud.skin.accent : "transparent"
                        }
                        contentItem: RowLayout {
                            spacing: 10
                            Column {
                                Layout.preferredWidth: 125
                                Text { text: entry.modelData.date; color: hud.skin.sub; font.pixelSize: 11 }
                                Text {
                                    width: parent.width
                                    text: entry.modelData.character + " · " + entry.modelData.level
                                    elide: Text.ElideRight; color: hud.skin.text; font.pixelSize: 13
                                }
                            }
                            Column {
                                Layout.preferredWidth: 145
                                Text { text: entry.modelData.gained + " EXP"; color: hud.skin.accent; font.pixelSize: 13; font.bold: true }
                                Text { text: "분당 " + entry.modelData.rate; color: hud.skin.sub; font.pixelSize: 11 }
                            }
                            Column {
                                Layout.preferredWidth: 104
                                Text { text: "사냥 " + entry.modelData.active; color: hud.skin.text; font.pixelSize: 12 }
                                Text { text: "메소 " + entry.modelData.meso; color: hud.skin.meso; font.pixelSize: 11 }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: entry.modelData.memo || (entry.modelData.blocked ? "확인 필요" : "")
                                elide: Text.ElideRight
                                color: entry.modelData.blocked ? hud.skin.negative : hud.skin.sub
                                font.pixelSize: 12
                            }
                        }
                    }
                    Text {
                        anchors.centerIn: parent
                        visible: entries.count === 0
                        text: hud.live ? "조건에 맞는 사냥 기록이 없어요." : "앱을 실행하면 저장된 사냥 기록이 표시돼요."
                        color: hud.skin.sub
                        font.pixelSize: 13
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                visible: history.selected !== null
                text: history.selected ? "휴식 " + history.selected.idle + " · 기록 공백 " + history.selected.gap
                                         + (history.selected.stopReason ? " · " + history.selected.stopReason : "") : ""
                elide: Text.ElideRight
                color: hud.skin.sub; font.pixelSize: 12
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 7
                PillButton {
                    objectName: "historyDetail"
                    label: "세션 상세"; enabled: hud.live && history.selected !== null
                    onClicked: hud.openHistoryDetail(panel, panel.selectedKey)
                }
                PillButton {
                    objectName: "historyEditor"
                    label: "통계·메모 편집"; enabled: hud.live
                    onClicked: hud.openHistoryEditor(panel, panel.search, history.periods[panel.periodIndex].value,
                                                     panel.character, panel.selectedKey)
                }
                PillButton {
                    label: "기록 폴더"; enabled: hud.live
                    onClicked: hud.openUtility("recordsFolder", panel)
                }
            }
        }
    }
}
