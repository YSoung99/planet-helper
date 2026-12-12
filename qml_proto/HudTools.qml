import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: tools
    required property Window host

    property var _settings: null
    property var _history: null
    property var _advanced: null
    property var _info: null

    function ensureSettings() {
        if (_settings === null) _settings = settingsComponent.createObject(tools)
        return _settings
    }
    function ensureHistory() {
        if (_history === null) _history = historyComponent.createObject(tools)
        return _history
    }
    function ensureAdvanced() {
        if (_advanced === null) _advanced = advancedComponent.createObject(tools)
        return _advanced
    }
    function ensureInfo() {
        if (_info === null) _info = infoComponent.createObject(tools)
        return _info
    }

    function openMenu(point) {
        context.x = point.x
        context.y = point.y
        context.open()
    }
    function openSettings() { hud.presentPanel(ensureSettings(), host) }
    function openHistory() { hud.presentPanel(ensureHistory(), host) }
    function openInfo() { hud.presentPanel(ensureInfo(), host) }
    function openAdvanced() {
        const panel = ensureAdvanced()
        panel.actions = hud.advancedActions()
        hud.presentPanel(panel, host)
    }

    Menu {
        id: context
        objectName: "hudContext"
        parent: tools.host.contentItem
        popupType: Popup.Window
        width: 198
        padding: 6

        background: Rectangle { radius: 12; color: hud.skin.surface; border.color: hud.skin.line }
        delegate: MenuItem {
            id: entry
            implicitHeight: 34
            leftPadding: 12
            rightPadding: 12

            background: Rectangle { radius: 7; color: entry.highlighted ? hud.skin.softAccent : "transparent" }
            contentItem: Text {
                text: entry.text
                font.pixelSize: 13
                color: entry.enabled ? (entry.highlighted ? hud.skin.accent : hud.skin.text) : hud.skin.muted
                verticalAlignment: Text.AlignVCenter
            }
        }
        Action {
            objectName: "contextSettings"
            text: "설정"
            onTriggered: tools.openSettings()
        }
        Action {
            objectName: "contextHistory"
            text: "사냥 기록"
            onTriggered: tools.openHistory()
        }
        Action {
            text: "인식 상태"
            onTriggered: tools.openInfo()
        }
        Action {
            text: "고급 설정·백업"
            enabled: hud.live
            onTriggered: tools.openAdvanced()
        }
        Action {
            text: hud.preferences.updateAvailable ? "새 업데이트 및 롤백" : "업데이트 및 롤백"
            enabled: hud.preferences.updateSupported
            onTriggered: hud.openUtility("appUpdate", tools.host)
        }
        Action {
            text: "기록 폴더 열기"
            enabled: hud.live
            onTriggered: hud.openUtility("recordsFolder", tools.host)
        }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: hud.skin.line } }
        Action {
            text: hud.preferences.pinned ? "맨 위 고정 해제" : "항상 맨 위에 고정"
            onTriggered: hud.changePreference("pinned", !hud.preferences.pinned)
        }
        Action {
            text: tools.host.compact ? "큰 화면으로 펼치기" : "작은 화면으로 접기"
            enabled: tools.host.rail
            onTriggered: tools.host.compact = !tools.host.compact
        }
        Action { text: "닫기"; onTriggered: tools.host.close() }
    }

    Component {
        id: settingsComponent
        HudSettings {
            objectName: "hudSettings"
            transientParent: tools.host
            onAdvancedRequested: tools.openAdvanced()
        }
    }
    Component {
        id: historyComponent
        HudHistory {
            objectName: "hudHistory"
            transientParent: tools.host
        }
    }
    Component {
        id: advancedComponent
        HudAdvanced {
            objectName: "hudAdvanced"
            transientParent: tools.host
        }
    }
    Component {
        id: infoComponent
        ToolWindow {
            id: info
            objectName: "hudRecognition"
            title: "인식 상태"
            width: 395; height: 310
            transientParent: tools.host
            body: Component {
                ColumnLayout {
                    spacing: 10
                    ScrollView {
                        id: diagnosticScroll
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        contentWidth: availableWidth
                        clip: true
                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        Column {
                            width: diagnosticScroll.availableWidth
                            spacing: 10
                            Text {
                                width: parent.width
                                text: hud.statusDetail || hud.statusText
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                font.pixelSize: 14
                                color: hud.statusTone === "warn" ? hud.skin.warning : hud.skin.text
                            }
                            Text {
                                width: parent.width
                                text: hud.observedExp ? hud.level + "  ·  " + hud.observedExp : "확인된 경험치 값 없음"
                                font.pixelSize: 13
                                color: hud.skin.sub
                            }
                            Text {
                                width: parent.width
                                visible: text !== ""
                                text: hud.recognitionDetail
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                font.pixelSize: 13
                                color: hud.skin.sub
                            }
                        }
                    }
                    Row {
                        spacing: 8
                        PillButton {
                            label: "상세 진단"; enabled: hud.live
                            onClicked: info.openUtility("info")
                        }
                        PillButton {
                            label: "화면 기록 권한"; enabled: hud.live && Qt.platform.os === "osx"
                            onClicked: info.openUtility("capturePermission")
                        }
                    }
                }
            }
        }
    }
}
