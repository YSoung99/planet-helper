import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ToolWindow {
    id: panel
    title: "설정"
    width: 490; height: 635
    signal advancedRequested()

    component Section: Rectangle {
        default property alias controls: stack.data
        width: parent.width
        implicitHeight: stack.implicitHeight + 24
        radius: 13
        color: hud.skin.card
        border.color: hud.skin.line

        Column { id: stack; x: 13; y: 12; width: parent.width - 26; spacing: 7 }
    }

    component Heading: Text {
        font.pixelSize: 13; font.weight: Font.DemiBold
        color: hud.skin.text
    }

    component PreferenceSwitch: Switch {
        id: toggle
        required property string preference
        readonly property bool appliedChecked: Boolean(hud.preferences[preference])
        objectName: preference
        width: parent.width
        implicitHeight: 30
        checked: appliedChecked
        enabled: hud.live || preference === "pinned"
        onToggled: {
            hud.changePreference(preference, checked)
            if (checked !== appliedChecked)
                checked = Qt.binding(() => appliedChecked)
        }
        indicator: Rectangle {
            x: toggle.width - width
            anchors.verticalCenter: parent.verticalCenter
            implicitWidth: 34; implicitHeight: 19
            radius: height / 2
            color: toggle.checked ? "#415e27" : "#303844"
            border.color: toggle.activeFocus ? hud.skin.accent : "transparent"
            Rectangle {
                x: toggle.checked ? parent.width - width - 3 : 3
                anchors.verticalCenter: parent.verticalCenter
                width: 13; height: 13; radius: 7
                color: toggle.checked ? hud.skin.accent : "#a3aab4"
            }
        }
        contentItem: Text {
            text: toggle.text
            font.pixelSize: 13
            color: toggle.enabled ? hud.skin.text : hud.skin.muted
            verticalAlignment: Text.AlignVCenter
        }
    }

    body: Component {
        ScrollView {
            id: scroll
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            Column {
                width: scroll.availableWidth
                spacing: 9
                Section {
                    Heading { text: "화면" }
                    PreferenceSwitch { preference: "pinned"; text: "항상 맨 위" }
                    RowLayout {
                        width: parent.width
                        Text { text: "테마"; color: hud.skin.text; font.pixelSize: 13; Layout.fillWidth: true }
                        HudCombo {
                            objectName: "hudTheme"
                            readonly property var modes: ["dark", "light", "system"]
                            Layout.preferredWidth: 128
                            model: ["다크", "라이트", "시스템 연동"]
                            currentIndex: Math.max(0, modes.indexOf(hud.preferences.theme))
                            Accessible.name: "테마"
                            onActivated: function(index) { hud.changePreference("theme", modes[index]) }
                        }
                    }
                    RowLayout {
                        width: parent.width
                        Text { text: "배경 불투명도"; color: hud.skin.text; font.pixelSize: 13 }
                        Slider {
                            id: opacitySlider
                            objectName: "hudOpacity"
                            Layout.fillWidth: true
                            from: 20; to: 100; stepSize: 5
                            value: hud.preferences.opacity
                            implicitHeight: 28
                            background: Rectangle {
                                x: opacitySlider.leftPadding
                                y: (opacitySlider.height - height) / 2
                                width: opacitySlider.availableWidth; height: 4
                                radius: 2; color: hud.skin.line
                                Rectangle {
                                    width: parent.width * opacitySlider.visualPosition
                                    height: parent.height
                                    radius: 2; color: "#91bf56"
                                }
                            }
                            handle: Rectangle {
                                x: opacitySlider.leftPadding + (opacitySlider.availableWidth - width) * opacitySlider.visualPosition
                                y: (opacitySlider.height - height) / 2
                                implicitWidth: 14; implicitHeight: 14; radius: 7
                                color: opacitySlider.pressed ? "#e0ffb3" : hud.skin.accent
                                border.color: opacitySlider.activeFocus ? "#e0ffb3" : "#7a9b58"
                            }
                            Accessible.name: "배경 불투명도"
                            onPressedChanged: if (!pressed && value !== hud.preferences.opacity)
                                                  hud.changePreference("opacity", value)
                            onMoved: if (!pressed) hud.changePreference("opacity", value)
                        }
                        Text {
                            Layout.preferredWidth: 38
                            text: Math.round(opacitySlider.value) + "%"
                            color: hud.skin.accent; horizontalAlignment: Text.AlignRight; font.pixelSize: 12
                        }
                    }
                }

                Section {
                    Heading { text: "측정" }
                    PreferenceSwitch { preference: "autoMeasure"; text: "경험치 증가 시 자동 측정" }
                    PreferenceSwitch { preference: "recent"; text: "대기 중 최근 경험치 모으기" }
                    PreferenceSwitch { preference: "burning"; text: "플래닛 버닝 적용" }
                    PreferenceSwitch { preference: "buffWarning"; text: "버프 1분 미만 알림" }
                    RowLayout {
                        width: parent.width
                        Text { text: "사냥 시간 휴식 알림"; color: hud.skin.text; font.pixelSize: 13; Layout.fillWidth: true }
                        HudCombo {
                            objectName: "settingBreak"
                            enabled: hud.live
                            Layout.preferredWidth: 128
                            Accessible.name: "사냥 시간 휴식 알림"
                            model: hud.preferences.breakChoices.map(minutes => minutes ? minutes + "분마다" : "끄기")
                            currentIndex: Math.max(0, hud.preferences.breakChoices.indexOf(hud.preferences.breakMinutes))
                            onActivated: function(index) { hud.changePreference("breakMinutes", hud.preferences.breakChoices[index]) }
                        }
                    }
                    RowLayout {
                        width: parent.width
                        Text { text: "목표 EXP"; color: hud.skin.text; font.pixelSize: 13 }
                        TextField {
                            id: goal
                            Layout.fillWidth: true
                            enabled: hud.live
                            maximumLength: 24
                            placeholderText: "예: 3억"
                            color: hud.skin.text
                            placeholderTextColor: hud.skin.muted
                            Accessible.name: "목표 경험치"
                            Component.onCompleted: text = hud.preferences.goal
                            background: Rectangle {
                                radius: 7; color: hud.skin.field; border.color: goal.activeFocus ? hud.skin.accent : hud.skin.line
                            }
                            onAccepted: applyGoal.clicked()
                        }
                        PillButton {
                            id: applyGoal
                            label: "적용"; enabled: hud.live
                            onClicked: {
                                goalError.text = hud.changeGoal(goal.text, reuseGoal.checked)
                                if (!goalError.text)
                                    goal.text = hud.preferences.goal
                            }
                        }
                        PillButton {
                            label: "끄기"; enabled: hud.live
                            onClicked: {
                                goalError.text = hud.changeGoal("", false)
                                goal.text = ""
                                reuseGoal.checked = false
                            }
                        }
                    }
                    CheckBox {
                        id: reuseGoal
                        enabled: hud.live
                        text: "새 측정에도 목표 유지"
                        checked: Boolean(hud.preferences.goalReusable)
                        implicitHeight: 28
                        indicator: Rectangle {
                            x: 1
                            anchors.verticalCenter: parent.verticalCenter
                            implicitWidth: 16; implicitHeight: 16
                            radius: 4
                            color: reuseGoal.checked ? "#415e27" : hud.skin.field
                            border.color: reuseGoal.activeFocus ? hud.skin.accent : "#57616c"
                            RailIcon {
                                anchors.centerIn: parent
                                visible: reuseGoal.checked
                                size: 13
                                path1: "M5 12l4 4L19 6"
                                stroke: hud.skin.accent
                            }
                        }
                        contentItem: Text {
                            leftPadding: 24
                            text: reuseGoal.text; color: hud.skin.sub; font.pixelSize: 12
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                    Text { id: goalError; visible: text.length > 0; color: hud.skin.negative; font.pixelSize: 12 }
                }

                Section {
                    Heading { text: "게임 인식" }
                    PreferenceSwitch { preference: "autoHud"; text: "레벨·경험치 자동 인식" }
                    RowLayout {
                        visible: !hud.preferences.autoHud
                        width: parent.width
                        Text { text: "수동 인식 레벨"; color: hud.skin.text; font.pixelSize: 13; Layout.fillWidth: true }
                        SpinBox {
                            objectName: "manualLevel"
                            readonly property int appliedLevel: hud.preferences.manualLevel
                            editable: true
                            from: 1; to: 219
                            value: appliedLevel
                            palette.base: hud.skin.field
                            palette.text: hud.skin.text
                            palette.button: hud.skin.card
                            palette.buttonText: hud.skin.text
                            Accessible.name: "수동 인식 캐릭터 레벨"
                            onValueModified: {
                                hud.changePreference("manualLevel", value)
                                if (value !== appliedLevel)
                                    value = Qt.binding(() => appliedLevel)
                            }
                        }
                    }
                    Flow {
                        width: parent.width; spacing: 7
                        PillButton {
                            label: hud.preferences.character || "캐릭터 지정"
                            enabled: hud.live
                            onClicked: panel.openUtility("chooseCharacter")
                        }
                        PillButton { label: "경험치 영역"; enabled: hud.live; onClicked: panel.openUtility("expRegion") }
                        PillButton { label: "메소 영역"; enabled: hud.live; onClicked: panel.openUtility("mesoRegion") }
                        PillButton { label: "포션 설정"; enabled: hud.live; onClicked: panel.openUtility("potions") }
                    }
                }
                Section {
                    Heading { text: "JEV 판독 보조" }
                    PreferenceSwitch { preference: "jev"; text: "JEV 사용 · 판독 시 게임 화면 일부 전송" }
                    PreferenceSwitch { preference: "jevFullScreen"; text: "필요할 때 게임 전체 화면 전송 허용" }
                    PillButton { label: "JEV API 키 설정"; enabled: hud.live; onClicked: panel.openUtility("jevKey") }
                }
                Section {
                    Heading { text: "기록 관리" }
                    Flow {
                        width: parent.width; spacing: 7
                        PillButton { label: "기록 폴더"; enabled: hud.live; onClicked: hud.openUtility("recordsFolder", panel) }
                        PillButton { label: "백업 내보내기"; enabled: hud.live; onClicked: panel.openUtility("export") }
                        PillButton { label: "백업 가져오기"; enabled: hud.live; onClicked: panel.openUtility("import") }
                        PillButton { label: "지금 백업"; enabled: hud.live; onClicked: panel.openUtility("backupNow") }
                    }
                }
                Section {
                    visible: hud.preferences.updateSupported
                    PillButton {
                        objectName: "settingsUpdate"
                        label: hud.preferences.updateAvailable ? "새 업데이트 및 롤백" : "업데이트 및 롤백"
                        enabled: hud.live && hud.preferences.updateSupported
                        onClicked: panel.openUtility("appUpdate")
                    }
                }
                Row {
                    spacing: 7
                    PillButton { label: "연타 설정"; enabled: hud.live; onClicked: panel.openUtility("repeatSettings") }
                    PillButton { label: "고급 설정"; enabled: hud.live; onClicked: { panel.hide(); panel.advancedRequested() } }
                }
            }
        }
    }
}
