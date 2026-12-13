import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: view
    signal openChat()
    readonly property var chatState: hud.chat ? hud.chat.state : null
    readonly property bool readingChat: !!chatState && chatState.active
    required property color fg
    required property color sub
    required property color acc
    required property color eta
    required property color line
    required property real actionWidth
    readonly property real actionY: actions.y
    readonly property color meso: hud.skin.meso
    readonly property bool stale: hud.staleAge > 0
    property bool wide: false
    readonly property real leftWidth: wide ? Math.round((width - 8) / 2) : width
    implicitHeight: Math.max(actions.y + actions.implicitHeight, details.y + details.height)

    component Panel: Rectangle {
        radius: 16
        color: hud.skin.surface
        border.color: view.line
    }

    component Metric: Column {
        id: metric
        property string label
        property string value
        property string detail: ""
        property string note: ""
        property color ink: view.fg
        spacing: note === "" ? 4 : 2

        Text {
            width: metric.width
            text: metric.label; color: view.sub; font.pixelSize: 12
            elide: Text.ElideRight
            HoverHandler { id: labelHover }
            ToolTip.visible: labelHover.hovered && truncated
            ToolTip.text: text
        }
        FitText {
            text: metric.value; avail: metric.width; basePx: metric.note === "" ? 26 : 22; color: metric.ink
            Accessible.description: [metric.note, metric.detail].filter(Boolean).join("\n")
            HoverHandler { id: valueHover }
            ToolTip.visible: valueHover.hovered && (metric.detail !== "" || truncated)
            ToolTip.text: metric.detail || text
        }
        Text {
            objectName: metric.objectName === "detailedTimer" ? "detailedTimerNote" : ""
            visible: metric.note !== ""
            width: metric.width
            text: metric.note; color: view.sub; font.pixelSize: 11
            elide: Text.ElideRight
            HoverHandler { id: noteHover }
            ToolTip.visible: noteHover.hovered && truncated
            ToolTip.text: text
        }
    }

    component DetailRow: RowLayout {
        id: row
        property string stamp: ""
        property bool held: false
        required property string label
        required property string value
        property string detail: ""
        property color ink: view.fg
        width: parent.width
        spacing: 6
        HoverHandler { id: rowHover }
        ToolTip.visible: rowHover.hovered && (description.truncated || detail !== "")
        ToolTip.text: detail || label

        Text {
            id: description
            fontSizeMode: Text.HorizontalFit; minimumPixelSize: 10
            text: row.label; color: view.sub; font.pixelSize: 12
            Layout.fillWidth: true; elide: Text.ElideRight
        }
        Text {
            visible: row.stamp !== ""
            text: row.stamp
            color: row.held ? view.eta : view.sub
            font.pixelSize: 11
            font.features: ({ "tnum": 1 })
        }
        Text {
            text: parent.value; color: parent.ink
            font.pixelSize: 14; font.weight: Font.DemiBold
            font.features: ({ "tnum": 1 })
            Accessible.description: parent.detail
        }
    }

    Panel {
        id: metrics
        width: view.leftWidth
        height: 114

        RowLayout {
            x: 14; y: 13
            width: parent.width - 28
            spacing: 9

            Metric {
                objectName: "detailedTimer"
                label: "사냥 시간"; value: hud.huntTime; note: hud.huntTimeDetail
                Layout.preferredWidth: 96
            }
            Rectangle { color: view.line; Layout.preferredWidth: 1; Layout.preferredHeight: 47 }
            Metric {
                objectName: "detailedAverage"
                label: view.stale ? "분당 평균 · 마지막 값" : "누적 분당 평균"
                value: hud.average; ink: view.stale ? view.sub : view.fg
                detail: hud.averageTip
                Layout.fillWidth: true; Layout.preferredWidth: 145
            }
            Rectangle { color: view.line; Layout.preferredWidth: 1; Layout.preferredHeight: 47 }
            Metric {
                objectName: "detailedRecent"
                label: (hud.recentHeading || (hud.recentProjected ? "6분 예상"
                                                             : view.stale ? "최근 6분" : "최근 6분 획득"))
                       + (view.stale ? " · 마지막 값" : !hud.recentProjected && hud.deltaText !== "" ? "  " + hud.deltaText : "")
                value: hud.recentFull; ink: view.stale ? view.sub : view.fg
                detail: hud.recentTip
                Layout.fillWidth: true; Layout.preferredWidth: 155
            }
            Rectangle { color: view.line; Layout.preferredWidth: 1; Layout.preferredHeight: 47 }
            Metric {
                label: "진행도"; value: hud.progressKnown ? hud.progress.toFixed(1) + "%" : "—"; ink: view.acc
                Layout.preferredWidth: 84
            }
        }

        Rectangle { x: 14; y: 71; width: parent.width - 28; height: 1; color: view.line }
        RowLayout {
            x: 14; y: 83
            width: parent.width - 28
            spacing: 12

            Text { text: hud.level; color: view.fg; font.pixelSize: 12; font.bold: true }
            LevelRuler {
                ticks: 50; progress: hud.progress; known: hud.progressKnown
                Layout.fillWidth: true; Layout.preferredHeight: 14
            }
            Text {
                objectName: "detailedEta"
                text: view.stale ? (hud.eta === "—" ? "레벨업 예상 보류" : hud.eta + " · 마지막 예상")
                                 : hud.eta === "—" ? "레벨업 예상 —" : "레벨업까지 " + hud.eta
                color: view.stale ? view.sub : view.eta
                font.pixelSize: 12
            }
            Text {
                objectName: "detailedEtaDetail"
                visible: !view.stale && hud.etaDetail !== ""
                text: hud.etaDetail
                color: view.sub
                font.pixelSize: 11
                elide: Text.ElideRight
                Layout.maximumWidth: 230
                HoverHandler { id: etaDetailHover }
                ToolTip.visible: etaDetailHover.hovered && truncated
                ToolTip.text: text
            }
        }
    }

    ChipRow {
        id: chipsRow
        y: metrics.height + 8
        width: view.leftWidth
        chips: [
            { key: "", text: hud.statusText, detail: hud.statusDetail || hud.statusText,
              tone: hud.statusTone, priority: 0, maximumWidth: width * 0.55, show: true },
            { key: "", text: hud.observedExp, tone: "", priority: 1, show: hud.observedExp !== "" },
            { key: "남은 EXP", text: hud.expRemainingShort,
              detail: hud.expRemaining + " · " + hud.expRemainingPercent + " 남음",
              tone: "", priority: 4, show: hud.expRemainingShort !== "" },
            { key: "", text: hud.potionChip, detail: hud.potionTip, tone: "warn", priority: 2, show: hud.potionChip !== "" },
            { key: "", text: hud.goalChip, tone: "", priority: 4, show: hud.goalChip !== "" },
            { key: "", text: hud.buffChip, tone: "warn", priority: 1, show: hud.buffChip !== "" },
            { key: "", text: hud.mapChip, tone: "ok", priority: 5, show: hud.mapChip !== "" }
        ]
    }

    RowLayout {
        id: details
        x: view.wide ? view.leftWidth + 8 : 0
        y: view.wide ? 0 : chipsRow.y + chipsRow.height + 8
        width: parent.width - x
        height: Math.max(view.wide ? 186 : 0, view.readingChat ? 182 : hud.chat ? 141 : 118, 118 + (hud.potionCards.length ? 5 + Math.ceil(hud.potionCards.length / 2) * 39 : 0))
        spacing: 8

        Panel {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.fillHeight: true

            Column {
                anchors.fill: parent
                anchors.leftMargin: 14; anchors.rightMargin: 14; anchors.topMargin: 10
                spacing: 4

                Item {
                    width: parent.width; height: 22

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "경험치"; color: view.fg; font.pixelSize: 14; font.bold: true
                    }
                    Row {
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        spacing: 3
                        height: 22
                        Repeater {
                            model: hud.expBars
                            Rectangle {
                                anchors.bottom: parent.bottom
                                width: 5; height: modelData.height; radius: 2
                                color: view.stale || hud.minuteGainHeld ? view.sub
                                     : modelData.low ? hud.skin.negative : modelData.recent ? view.acc : hud.skin.muted
                                HoverHandler { id: barHover }
                                ToolTip.visible: barHover.hovered && !!modelData.value
                                ToolTip.text: modelData.value || ""
                            }
                        }
                    }
                }
                DetailRow {
                    objectName: "detailedMinuteGain"
                    held: view.stale || hud.minuteGainHeld
                    label: held && !stamp ? "직전 1분 획득 · 마지막 값" : "직전 1분 획득"
                    stamp: hud.minuteGainAsOf ? hud.minuteGainAsOf + (held ? " 마지막" : " 확정") : ""
                    value: hud.minuteGain
                    detail: hud.minuteGainTip
                    ink: held ? view.sub : view.fg
                }
                DetailRow {
                    objectName: "detailedThreeMinuteAverage"
                    held: view.stale
                    readonly property bool partial: hud.threeMinutePeriod > 0 && hud.threeMinutePeriod < 180
                    label: (partial ? "최근 " + hud.threeMinutePeriod + "초" : "최근 3분")
                           + " 분당 평균" + (held && !stamp ? " · 마지막 값" : "")
                    stamp: hud.threeMinuteAsOf ? hud.threeMinuteAsOf + (held ? " 마지막" : " 기준") : ""
                    value: hud.threeMinuteAverage
                    detail: hud.threeMinuteTip
                    ink: held ? view.sub : view.fg
                }
                DetailRow { label: "총 획득 EXP"; value: hud.totalExp }
                Rectangle { visible: !!hud.chat; width: parent.width; height: 1; color: view.line }
                RowLayout {
                    visible: !!hud.chat
                    width: parent.width; height: 24
                    Text {
                        text: view.chatState ? view.chatState.status : ""
                        Layout.fillWidth: true; elide: Text.ElideRight
                        color: view.readingChat ? view.acc : view.sub; font.pixelSize: 12
                    }
                    PillButton {
                        objectName: "chatToggle"
                        implicitHeight: 23; horizontalPadding: 9
                        label: view.readingChat ? "끄기" : "켜기"
                        detail: "확성기와 공지를 걸러내고 대화만 모아 봐요"
                        onClicked: hud.chat.toggle()
                    }
                    PillButton {
                        objectName: "chatExpand"
                        implicitHeight: 23; horizontalPadding: 9
                        label: view.chatState && view.chatState.unknown ? "새 색상 · 확인" : "필터 · 펼치기"
                        onClicked: view.openChat()
                    }
                }
                Rectangle {
                    width: parent.width; height: 41; radius: 6; color: "#101419"
                    visible: view.readingChat
                    ChatFeed {
                        objectName: "chatPreviewFeed"
                        anchors.fill: parent; anchors.margins: 2; preview: true
                        entries: view.chatState ? view.chatState.lines : []
                    }
                    Text {
                        anchors.centerIn: parent; color: "#abb4bf"; font.pixelSize: 11
                        visible: !view.chatState || !view.chatState.lines.length
                        text: "표시할 대화 대기 중"
                    }
                }
            }
        }

        Panel {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.fillHeight: true

            Column {
                x: 14; y: 10; width: parent.width - 28
                spacing: 5

                Row {
                    width: parent.width
                    spacing: 8
                    Text { id: mesoHeading; text: "메소 순증감"; color: view.sub; font.pixelSize: 12 }
                    Text {
                        objectName: "detailedMesoRate"
                        width: Math.max(0, parent.width - mesoHeading.width - parent.spacing)
                        text: hud.mesoRate; color: view.meso; font.pixelSize: 12
                        visible: text !== ""
                        elide: Text.ElideRight
                        Accessible.description: hud.mesoTip
                        HoverHandler { id: mesoRateHover }
                        ToolTip.visible: mesoRateHover.hovered && (hud.mesoTip !== "" || truncated)
                        ToolTip.text: hud.mesoTip || text
                    }
                }
                FitText {
                    text: hud.mesoNet; avail: parent.width; basePx: 24; color: view.meso
                    Accessible.description: hud.mesoTip
                    HoverHandler { id: mesoNetHover }
                    ToolTip.visible: mesoNetHover.hovered && (hud.mesoTip !== "" || truncated)
                    ToolTip.text: hud.mesoTip || text
                }
                DetailRow { label: "물약 비용"; value: hud.potionCost }
                Text {
                    objectName: "mesoReadingStatus"
                    width: parent.width
                    text: hud.mesoStatus
                    color: view.sub; font.pixelSize: 11
                    elide: Text.ElideRight
                    HoverHandler { id: mesoHover }
                    ToolTip.visible: mesoHover.hovered && truncated
                    ToolTip.text: text
                }
            }

            Grid {
                id: potions
                objectName: "detailedPotionCards"
                x: 14; y: 107; width: parent.width - 28
                columns: 2
                spacing: 5
                Repeater {
                    model: hud.potionCards
                    Rectangle {
                        id: potion
                        required property var modelData
                        width: (potions.width - potions.spacing) / 2
                        height: 34
                        radius: 7
                        color: hud.skin.field
                        border.color: modelData.low ? view.eta : view.line
                        Accessible.name: modelData.hint || (modelData.name + " " + modelData.count + "개 · " + modelData.detail)

                        Image {
                            id: art
                            x: 5
                            anchors.verticalCenter: parent.verticalCenter
                            width: potion.modelData.icon ? 23 : 0
                            height: 23
                            cache: true
                            sourceSize.width: 46
                            sourceSize.height: 46
                            asynchronous: false
                            fillMode: Image.PreserveAspectFit
                            source: potion.modelData.icon
                        }
                        Text {
                            x: art.x + art.width + (art.width ? 4 : 0); y: 3
                            width: Math.max(0, count.x - x - 3)
                            text: potion.modelData.name
                            color: view.fg; font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                        Text {
                            id: count
                            anchors.right: parent.right; anchors.rightMargin: 5; y: 2
                            text: potion.modelData.count
                            color: potion.modelData.low ? view.eta : view.fg
                            font.pixelSize: 12; font.weight: Font.DemiBold
                            font.features: ({ "tnum": 1 })
                        }
                        Text {
                            anchors.right: count.right; y: 17
                            width: count.x + count.width - art.x - art.width - (art.width ? 3 : 0)
                            horizontalAlignment: Text.AlignRight
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 8
                            elide: Text.ElideRight
                            text: potion.modelData.detail
                            color: view.sub; font.pixelSize: 9
                        }
                        HoverHandler { id: potionCardHover }
                        ToolTip.visible: potionCardHover.hovered
                        ToolTip.text: potion.Accessible.name
                    }
                }
            }
            Text {
                objectName: "potionUsage"
                anchors.left: parent.left; anchors.right: parent.right
                anchors.leftMargin: 14; anchors.rightMargin: 14
                anchors.bottom: parent.bottom; anchors.bottomMargin: 7
                text: hud.potionSummary
                visible: hud.potionCards.length === 0
                color: view.sub; font.pixelSize: 11
                elide: Text.ElideRight
                HoverHandler { id: potionHover }
                ToolTip.visible: potionHover.hovered && truncated
                ToolTip.text: text
            }
        }
    }

    Flow {
        id: actions
        y: view.wide ? chipsRow.y + chipsRow.height + 8 : details.y + details.height + 8
        width: view.actionWidth
        spacing: 6
        PillButton {
            horizontalPadding: 8
            objectName: "detailedMeasure"
            label: hud.running ? "측정 정지" : "측정 시작"
            primary: true
            onClicked: hud.toggleRunning()
        }
        PillButton {
            horizontalPadding: 8
            label: "새 측정"; enabled: hud.live
            onClicked: hud.resetMeasurement()
        }
        PillButton {
            horizontalPadding: 8
            label: "최근 5분 포함"; dim: !enabled; enabled: hud.live && hud.recentAvailable
            onClicked: hud.includeRecent()
        }
        PillButton {
            horizontalPadding: 8
            label: hud.preferences.repeatEnabled ? "연타 끄기" : "연타 켜기"
            enabled: hud.live && hud.preferences.repeatReady
            detail: hud.preferences.repeatStatus
            onClicked: hud.changePreference("repeat", !hud.preferences.repeatEnabled)
        }
        PillButton {
            horizontalPadding: 8
            label: "연타 설정"; enabled: hud.live
            onClicked: hud.openUtility("repeatSettings", Window.window)
        }
        PillButton {
            horizontalPadding: 8
            objectName: "classifyMeso"
            label: "메소 변동 분류"
            visible: hud.mesoPrompt !== ""
            detail: hud.mesoPrompt
            onClicked: hud.openUtility("classifyMeso", Window.window)
        }
    }
}
