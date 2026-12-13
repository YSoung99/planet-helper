import QtQuick
import QtQuick.Controls.Basic

// The B layout shares one transparent window and HUD model between both views.
Window {
    id: win
    readonly property bool rail: variant === "rail"
    property bool compact: false
    property bool wide: false
    property int wideWidth: 1200
    readonly property bool horizontal: wide && rail && !compact && wideWidth >= 1100
    signal toggleWide()
    width: horizontal ? wideWidth : compact ? (rail ? 334 : 340) : 640
    height: compact ? (rail ? 176 : 232) + paceHeight + Math.max(0, (compactView.item ? compactView.item.actionsImplicitHeight : 0) - (rail ? 26 : 30))
                    : Math.max(horizontal ? 206 : 332, cy + (detailedView.item ? detailedView.item.implicitHeight : 0) + 10)
    visible: true
    color: "transparent"
    title: "플래닛 도우미"
    flags: hud.preferences.pinned ? Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint : Qt.FramelessWindowHint
    onClosing: function(event) { event.accepted = hud.prepareClose() }

    readonly property bool stale: hud.staleAge > 0
    readonly property bool statusWarning: hud.statusTone === "warn"
    readonly property string statusHelp: hud.statusDetail || hud.statusText
    readonly property bool narrow: rail && compact
    readonly property real railButtonSize: narrow ? (hud.chat ? 22 : 27) : 32
    readonly property color fg: hud.skin.text
    readonly property color sub: hud.skin.sub
    readonly property color acc: hud.skin.accent
    readonly property color accInk: "#18210a"
    readonly property color eta: hud.skin.warning
    readonly property color line: hud.skin.line
    readonly property color shellColor: hud.skin.shell

    // content origin / width: A starts under the header, rail starts right of the icon rail
    readonly property real cx: rail ? (narrow ? 51 : 64) : 10
    readonly property real cy: rail ? (narrow ? 8 : 10) : 46
    readonly property real cw: width - cx - 10
    readonly property real paceHeight: hud.minuteGain !== "—" || hud.threeMinuteAverage !== "—" ? 20 : 0
    readonly property real compactCardHeight: (rail ? 84 : 104) + paceHeight
    readonly property real compactChipY: cy + compactCardHeight + (rail ? 5 : 8)
    readonly property real compactFooterY: compactChipY + 26 + (rail ? 4 : 8)
    readonly property real leftWidth: horizontal ? Math.round((cw - 8) / 2) : cw
    readonly property real modeButtonSpace: rail ? modeButton.width + (narrow ? 4 : 6)
        + (wideButton.visible ? wideButton.width + 6 : 0) : 0

    // ---- glass shell (mockup .ph: radius 22, rgba(10,11,14,.80), 1px border, top highlight)
    Rectangle {
        id: shell
        anchors.fill: parent
        radius: 22
        color: Qt.rgba(win.shellColor.r, win.shellColor.g, win.shellColor.b,
                       hud.preferences.opacity / 100 * (hud.preferences.nativeGlass ? 0.77 : 1))
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.10)
        Rectangle { // soft blue glow behind the header
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            height: 68; radius: parent.radius
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(110/255, 150/255, 255/255, 0.14) }
                GradientStop { position: 0.45; color: Qt.rgba(110/255, 150/255, 255/255, 0.04) }
                GradientStop { position: 1.0; color: "transparent" }
            }
        }
        Rectangle { // 135deg sheen
            anchors.fill: parent; radius: parent.radius
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Qt.rgba(1, 1, 1, 0.05) }
                GradientStop { position: 0.4; color: Qt.rgba(1, 1, 1, 0) }
            }
        }
        Rectangle { x: 22; y: 1; width: parent.width - 44; height: 1; color: Qt.rgba(1, 1, 1, 0.14) }
    }

    DragHandler { onActiveChanged: if (active) win.startSystemMove() }
    TapHandler {
        acceptedButtons: Qt.RightButton
        onTapped: function(point) { tools.openMenu(point.position) }
    }
    Shortcut { sequence: "Shift+F10"; onActivated: tools.openMenu(Qt.point(16, 34)) }
    HudTools { id: tools; host: win }

    ChatPanel { id: chatPanel }
    Loader {
        id: detailedView
        objectName: "detailedView"
        x: win.cx; y: win.cy; width: win.cw
        active: !win.compact
        sourceComponent: DetailedHud {
            onOpenChat: hud.presentPanel(chatPanel, win)
            wide: win.horizontal
            actionWidth: Math.max(0, win.leftWidth - win.modeButtonSpace)
            fg: win.fg
            sub: win.sub
            acc: win.acc
            eta: win.eta
            line: win.line
        }
    }

    // ---- variant A header: status pill | segmented control | round close
    Loader {
        id: headerLoader
        active: !win.rail
        x: 12; y: 10; width: win.width - 24; height: 28
        sourceComponent: Component {
            Item {
                id: header
                anchors.fill: parent

                Rectangle { // glow under the running pill
                    visible: hud.statusTone === "ok"
                    x: 0; y: 1; width: status.width; height: status.height + 2
                    radius: height / 2
                    color: Qt.rgba(198/255, 243/255, 106/255, 0.22)
                }
                Rectangle {
                    id: status
                    anchors.verticalCenter: parent.verticalCenter
                    height: 24
                    width: Math.max(0, Math.min(statusLabel.implicitWidth + 28, seg.x - 8))
                    radius: height / 2
                    color: hud.statusTone === "ok" ? win.acc : Qt.rgba(1, 1, 1, 0.07)
                    border.width: 1
                    border.color: win.statusWarning ? win.eta : Qt.rgba(1, 1, 1, 0.10)
                    Accessible.name: hud.statusText
                    Accessible.description: hud.statusDetail
                    HoverHandler { id: headerStatusHover }
                    ToolTip.visible: headerStatusHover.hovered && win.statusHelp !== ""
                    ToolTip.text: win.statusHelp
                    Row {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 6
                        Rectangle {
                            width: 6; height: 6; radius: 3
                            anchors.verticalCenter: parent.verticalCenter
                            color: win.statusWarning ? win.eta : hud.statusTone === "ok" ? win.accInk : win.sub
                        }
                        Text {
                            id: statusLabel
                            width: Math.max(0, status.width - 28)
                            text: hud.statusText
                            elide: Text.ElideRight
                            font.pointSize: 11.5; font.weight: Font.DemiBold
                            color: win.statusWarning ? win.eta : hud.statusTone === "ok" ? win.accInk : win.fg
                        }
                    }
                }
                Rectangle {
                    id: closeBtn
                    anchors.right: parent.right
                    width: 28; height: 28; radius: 14
                    color: closeMouse.containsMouse ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(1, 1, 1, 0.05)
                    border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.10)
                    RailIcon { anchors.centerIn: parent; size: 14; path1: "M6 6l12 12M18 6L6 18"; stroke: win.sub }
                    MouseArea { id: closeMouse; anchors.fill: parent; hoverEnabled: true; onClicked: win.close() }
                }
                Rectangle {
                    id: seg
                    anchors.right: closeBtn.left; anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    height: 28
                    width: segRow.implicitWidth + 8
                    radius: height / 2
                    color: Qt.rgba(1, 1, 1, 0.05)
                    border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.10)
                    Row {
                        id: segRow
                        x: 4; y: 3
                        Repeater {
                            model: ["고정", "상세", "설정"]
                            Rectangle {
                                readonly property bool on: index === 0
                                width: segText.implicitWidth + 22; height: 20; radius: 10
                                gradient: Gradient {
                                    GradientStop { position: 0; color: on ? Qt.rgba(198/255, 243/255, 106/255, 0.32) : "transparent" }
                                    GradientStop { position: 1; color: on ? Qt.rgba(198/255, 243/255, 106/255, 0.16) : "transparent" }
                                }
                                Text {
                                    id: segText
                                    anchors.centerIn: parent
                                    text: modelData
                                    font.pointSize: 11.5; font.weight: Font.DemiBold
                                    color: parent.on ? "#e7ffc0" : win.sub
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    HudIconButton {
        objectName: "close"
        visible: win.rail
        x: 10 + ((win.narrow ? 34 : 44) - width) / 2; y: 6; width: 24; height: 24
        iconSize: 13
        destructive: true
        text: "닫기"
        path: "M6 6l12 12M18 6L6 18"
        onClicked: win.close()
    }

    // The rail stays in the same place when the HUD changes modes.
    Rectangle {
        visible: win.rail
        x: 10; y: 34; width: win.narrow ? 34 : 44; height: win.height - 44
        radius: 16
        color: hud.skin.rail
        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.10)
        Column {
            y: 6; width: parent.width; spacing: win.narrow ? 4 : 5

            HudIconButton {
                objectName: "pin"
                width: win.railButtonSize; height: width
                anchors.horizontalCenter: parent.horizontalCenter
                text: "항상 맨 위"
                selected: hud.preferences.pinned
                Accessible.checkable: true
                Accessible.checked: selected
                path: "M12 17v5M8 3h8l-1 6 3 4H6l3-4z"
                onClicked: hud.changePreference("pinned", !hud.preferences.pinned)
            }
            HudIconButton {
                objectName: "history"
                width: win.railButtonSize; height: width
                anchors.horizontalCenter: parent.horizontalCenter
                text: "사냥 기록"
                path: "M5 4h11l3 3v13H5z"
                extraPath: "M9 11h6M9 15h6"
                onClicked: tools.openHistory()
            }
            HudIconButton {
                objectName: "settings"
                width: win.railButtonSize; height: width
                anchors.horizontalCenter: parent.horizontalCenter
                text: "설정"
                selected: hud.preferences.updateAvailable
                path: "M15 12A3 3 0 1 0 9 12A3 3 0 1 0 15 12"
                extraPath: "M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"
                onClicked: tools.openSettings()
            }
            HudIconButton {
                objectName: "railChat"
                visible: !!hud.chat
                width: win.railButtonSize; height: width
                anchors.horizontalCenter: parent.horizontalCenter
                text: "채팅 필터"
                selected: !!hud.chat && hud.chat.state.active
                path: "M4 4h16v12h-9l-5 4v-4H4z"
                extraPath: "M8 9h8M8 12h4"
                onClicked: hud.presentPanel(chatPanel, win)
            }
            HudIconButton {
                objectName: "compactRepeat"
                width: win.railButtonSize; height: width
                visible: win.compact && hud.live
                anchors.horizontalCenter: parent.horizontalCenter
                text: hud.preferences.repeatEnabled ? "연타 끄기" : "연타 켜기"
                selected: hud.preferences.repeatEnabled
                path: "M20 7H4l3-3M4 17h16l-3 3M20 7v5M4 17v-5"
                onClicked: {
                    if (hud.preferences.repeatReady)
                        hud.changePreference("repeat", !hud.preferences.repeatEnabled)
                    else
                        hud.openUtility("repeatSettings", win)
                }
            }
        }
    }

    PillButton {
        id: wideButton
        objectName: "wideMode"
        visible: win.rail && !win.compact && win.wideWidth >= 1100
        x: modeButton.x - width - 6
        y: modeButton.y
        z: 1
        label: win.horizontal ? "기본" : "가로"
        detail: win.horizontal ? "기본 배치로 돌아가기" : "화면 아래에 가로로 배치"
        horizontalPadding: 10
        onClicked: {
            win.wide = !win.wide
            win.toggleWide()
        }
    }

    ViewModeButton {
        id: modeButton
        objectName: "displayMode"
        visible: win.rail
        compact: win.compact
        x: win.cx + win.leftWidth - width
        y: win.compact ? win.compactFooterY : win.cy + (detailedView.item ? detailedView.item.actionY : 0)
        z: 1
        onClicked: win.compact = !win.compact
    }

    Loader {
        id: compactView
        objectName: "compactView"
        anchors.fill: parent
        active: win.compact
        sourceComponent: Component {
            Item {
                readonly property real actionsImplicitHeight: compactActions.implicitHeight

                // ---- card: two-column strip + ruler
                Item {
                    id: card
                    objectName: "compactCard"
                    x: win.cx; y: win.cy
                    width: win.cw; height: win.compactCardHeight

                    Rectangle { // soft drop shadow
                        x: 1; y: 4; width: parent.width - 2; height: parent.height - 1; radius: 16
                        color: Qt.rgba(0, 0, 0, 0.24)
                    }
                    Rectangle {
                        x: 2; y: 2; width: parent.width - 4; height: parent.height - 1; radius: 16
                        color: Qt.rgba(0, 0, 0, 0.18)
                    }
                    Rectangle {
                        anchors.fill: parent
                        radius: 16
                        gradient: Gradient {
                            GradientStop { position: 0; color: hud.skin.card }
                            GradientStop { position: 1; color: hud.skin.surface }
                        }
                        border.width: 1; border.color: win.line
                    }
                    Rectangle { x: 16; y: 1; width: parent.width - 32; height: 1; color: Qt.rgba(1, 1, 1, 0.05) }

                    readonly property real half: (width - 28) / 2   // strip columns inside the 14px padding

                    // left: 분당 평균
                    Text {
                        objectName: "compactAverageLabel"
                        x: 16; y: win.narrow ? 8 : 12
                        text: win.stale ? "분당 평균 · 마지막 값" : "분당 평균"
                        color: win.sub; font.pixelSize: 11; height: 16
                        verticalAlignment: Text.AlignVCenter
                    }
                    FitText {
                        objectName: "compactAverageValue"
                        x: 16; y: win.narrow ? 25 : 32
                        avail: card.half - 12
                        text: hud.average
                        color: win.stale ? win.sub : win.fg
                        Accessible.description: hud.averageTip
                        HoverHandler { id: averageHover }
                        ToolTip.visible: averageHover.hovered && (hud.averageTip !== "" || truncated)
                        ToolTip.text: hud.averageTip || text
                    }

                    Rectangle { x: 14 + card.half; y: win.narrow ? 8 : 12; width: 1; height: win.narrow ? 42 : 48; color: win.line }

                    // right: 최근 6분 [▼ 6%] + number in 만
                    Row {
                        x: 14 + card.half + 8; y: win.narrow ? 8 : 12; spacing: 4
                        width: card.width - x - 12
                        height: 16
                        Text {
                            objectName: "compactRecentLabel"
                            width: Math.min(implicitWidth, Math.max(0, parent.width - (deltaBadge.visible ? deltaBadge.width + 4 : 0)))
                            text: (hud.recentHeading || (hud.recentProjected ? "6분 예상" : "최근 6분"))
                                  + (win.stale ? " · 마지막 값" : "")
                            elide: Text.ElideRight
                            color: win.sub; font.pixelSize: 11
                            anchors.verticalCenter: parent.verticalCenter
                            Accessible.description: hud.recentTip
                            HoverHandler { id: headingHover }
                            ToolTip.visible: headingHover.hovered && (truncated || hud.recentTip !== "")
                            ToolTip.text: [text, hud.recentTip].filter(Boolean).join("\n")
                        }
                        Rectangle {
                            id: deltaBadge
                            visible: !win.stale && hud.deltaText !== ""
                            anchors.verticalCenter: parent.verticalCenter
                            height: 16; width: deltaTxt.implicitWidth + 12; radius: 8
                            color: hud.deltaDown ? Qt.rgba(1, 110/255, 80/255, 0.16) : Qt.rgba(198/255, 243/255, 106/255, 0.16)
                            Text {
                                id: deltaTxt
                                anchors.centerIn: parent
                                text: hud.deltaText
                                font.pointSize: 10; font.weight: Font.Bold
                                font.features: ({ "tnum": 1 })
                                color: hud.deltaDown ? hud.skin.negative : win.acc
                            }
                        }
                    }
                    FitText {
                        id: recent
                        objectName: "compactRecentValue"
                        x: 14 + card.half + 8; y: win.narrow ? 25 : 32
                        avail: card.half - 22 - (hud.recentHasUnit ? 17 : 0)
                        text: hud.recentSix
                        color: win.stale || text === "—" ? win.sub : win.fg
                        Accessible.description: hud.recentTip
                        HoverHandler { id: recentHover }
                        ToolTip.visible: recentHover.hovered && (hud.recentTip !== "" || hud.recentHasUnit || truncated)
                        ToolTip.text: (hud.recentTip || hud.recentFull) + (win.stale ? " · 마지막 값" : "")
                    }
                    Text {
                        visible: hud.recentHasUnit
                        x: recent.x + recent.used + 3
                        y: recent.y + recent.height - height - 5
                        text: "만"; color: win.sub
                        font.pointSize: 12; font.weight: Font.Medium
                    }

                    component PaceCell: Row {
                        required property string caption
                        required property string value
                        required property string hint
                        required property bool held
                        visible: win.paceHeight > 0
                        y: win.narrow ? 56 : 66
                        spacing: 5
                        Text {
                            id: captionText
                            text: parent.caption; color: parent.held ? win.eta : win.sub
                            font.pixelSize: 11
                        }
                        Text {
                            fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9
                            text: parent.value; color: parent.held ? win.sub : win.fg
                            font.pixelSize: 11; font.weight: Font.DemiBold
                            font.features: ({ "tnum": 1 })
                            width: Math.max(0, parent.width - captionText.width - parent.spacing)
                            elide: Text.ElideRight
                        }
                        Accessible.name: caption + " " + value
                        Accessible.description: hint
                        HoverHandler { id: cellHover }
                        ToolTip.visible: cellHover.hovered && hint !== ""
                        ToolTip.text: hint
                    }
                    PaceCell {
                        objectName: "compactMinuteGain"
                        x: 16; width: card.half - 10
                        held: win.stale || hud.minuteGainHeld
                        caption: held ? "이전 1분" : "직전 1분"
                        value: hud.minuteGain; hint: hud.minuteGainTip
                    }
                    PaceCell {
                        objectName: "compactThreeMinuteAverage"
                        x: 14 + card.half + 8; width: card.width - x - 8
                        held: win.stale
                        caption: (hud.threeMinutePeriod > 0 && hud.threeMinutePeriod < 180
                                  ? hud.threeMinutePeriod + "초" : "3분") + " 평균"
                        value: hud.threeMinuteAverage; hint: hud.threeMinuteTip
                    }

                    // ruler: Lv | ticks | ETA, border-top, gap 10
                    Rectangle { x: 14; y: (win.narrow ? 56 : 66) + win.paceHeight; width: parent.width - 28; height: 1; color: win.line }
                    Text {
                        id: lvText
                        x: 14; y: (win.narrow ? 63 : 77) + win.paceHeight; height: 14
                        verticalAlignment: Text.AlignVCenter
                        text: hud.level; color: win.fg
                        font.pointSize: 11.5; font.weight: Font.Bold
                    }
                    Text {
                        id: etaText
                        x: parent.width - 14 - implicitWidth; y: (win.narrow ? 63 : 77) + win.paceHeight; height: 14
                        verticalAlignment: Text.AlignVCenter
                        objectName: "compactEta"
                        text: win.stale ? (hud.eta === "—" ? "예상 보류" : hud.eta + " · 마지막") : hud.eta
                        color: win.stale ? win.sub : win.eta
                        font.pixelSize: 11; font.weight: Font.DemiBold
                        Accessible.name: win.stale ? text : "레벨업 예상 " + text + " " + hud.etaDetail
                        HoverHandler { id: etaHover }
                        ToolTip.visible: etaHover.hovered && !win.stale && (hud.eta !== "—" || hud.etaDetail !== "")
                        ToolTip.text: hud.eta === "—" ? hud.etaDetail
                                    : "레벨업까지 " + hud.eta + (hud.etaDetail === "" ? "" : " " + hud.etaDetail)
                    }
                    LevelRuler {
                        x: lvText.x + lvText.implicitWidth + 10; y: lvText.y
                        width: etaText.x - 10 - x
                        progress: hud.progress
                        known: hud.progressKnown
                    }
                }

                // ---- chips row (priority fold into +N)
                ChipRow {
                    x: win.cx; y: win.compactChipY
                    width: win.cw
                    chips: [
                        { key: "사냥", text: hud.huntTime, tone: "", priority: 3, show: true },
                        { key: "", text: hud.mesoChip, detail: hud.mesoTip, tone: hud.mesoTone, priority: 6, show: true },
                        { key: "", text: hud.potionChip, detail: hud.potionTip, tone: "warn", priority: 2, show: hud.potionChip !== "" },
                        { key: "", text: hud.goalChip, tone: "", priority: 4, show: hud.goalChip !== "" },
                        { key: "", text: hud.buffChip, tone: "warn", priority: 1, show: hud.buffChip !== "" },
                        { key: "", text: hud.mapChip, tone: "ok", priority: 5, show: hud.mapChip !== "" }
                    ]
                }

                Flow {
                    id: compactActions
                    x: win.cx; y: win.compactFooterY; spacing: win.narrow ? 4 : 6
                    width: Math.max(0, win.cw - win.modeButtonSpace)
                    PillButton {
                        objectName: "compactMeasure"
                        implicitHeight: win.narrow ? 26 : 30
                        horizontalPadding: win.narrow ? 6 : 15
                        label: hud.running ? "측정 정지" : "측정 시작"
                        primary: true
                        onClicked: hud.toggleRunning()
                    }
                    PillButton {
                        implicitHeight: win.narrow ? 26 : 30
                        horizontalPadding: win.narrow ? 6 : 15
                        label: "새 측정"; enabled: hud.live
                        onClicked: hud.resetMeasurement()
                    }
                    PillButton {
                        objectName: "compactRecent"
                        visible: hud.recentAvailable
                        label: "최근 5분"
                        implicitHeight: win.narrow ? 26 : 30
                        horizontalPadding: win.narrow ? 4 : 8
                        detail: "최근 5분 포함하여 측정 시작"
                        onClicked: hud.includeRecent()
                    }
                    PillButton {
                        objectName: "compactClassifyMeso"
                        visible: hud.mesoPrompt !== ""
                        label: "메소 변동 분류"
                        implicitHeight: win.narrow ? 26 : 30
                        horizontalPadding: win.narrow ? 6 : 15
                        detail: hud.mesoPrompt
                        Accessible.description: detail
                        onClicked: hud.openUtility("classifyMeso", win)
                    }
                }

                Item {
                    visible: hud.live
                    x: win.cx; y: win.compactFooterY + compactActions.implicitHeight + 5
                    width: win.cw; height: 14

                    Text {
                        id: statusLabel
                        objectName: "compactStatus"
                        width: Math.max(0, parent.width - readout.width - (readout.width > 0 ? 8 : 0))
                        text: hud.statusText
                        elide: Text.ElideRight
                        color: win.statusWarning ? win.eta : win.sub
                        font.pixelSize: 11; font.weight: win.statusWarning ? Font.DemiBold : Font.Normal
                        Accessible.name: text
                        Accessible.description: hud.statusDetail
                        HoverHandler { id: statusHover }
                        ToolTip.visible: statusHover.hovered && win.statusHelp !== ""
                        ToolTip.text: win.statusHelp
                    }
                    Text {
                        id: readout
                        anchors.right: parent.right
                        width: Math.min(implicitWidth, Math.max(parent.width * (win.statusWarning ? 0.38 : 0.52),
                                                               parent.width - statusLabel.implicitWidth - 8))
                        text: hud.observedExp
                        elide: Text.ElideRight
                        color: win.sub; font.pixelSize: 11
                        font.features: ({ "tnum": 1 })
                        Accessible.name: text
                        HoverHandler { id: readoutHover }
                        ToolTip.visible: readoutHover.hovered && (truncated || hud.expRemaining !== "")
                        ToolTip.text: text + (hud.expRemaining === "" ? ""
                                      : "\n레벨업까지 " + hud.expRemaining + " · " + hud.expRemainingPercent + " 남음")
                    }
                }
            }
        }
    }
}
