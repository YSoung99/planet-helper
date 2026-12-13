import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ToolWindow {
    id: panel
    objectName: "chatPanel"
    width: 720
    height: 416
    property bool calibrating: false
    onVisibleChanged: if (!visible) calibrating = false
    title: "채팅 미러링"
    readonly property var dataState: hud.chat ? hud.chat.state : null
    body: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            Text {
                text: panel.dataState.active ? panel.dataState.status + "  ·  최근 60줄" : "게임 창의 왼쪽 아래 채팅을 읽어요"
                color: hud.skin.sub; font.pixelSize: 13; Layout.fillWidth: true
            }
            PillButton { label: "비우기"; onClicked: hud.chat.clear() }
            PillButton { label: panel.dataState.active ? "끄기" : "채팅 켜기"; primary: !panel.dataState.active; onClicked: hud.chat.toggle() }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 5
            Repeater {
                model: panel.dataState.names
                delegate: Button {
                    required property int index
                    required property string modelData
                    readonly property bool shown: panel.dataState.enabled[index]
                    Layout.fillWidth: true
                    implicitHeight: 30
                    Accessible.name: modelData + (shown ? " 표시 중" : " 숨김")
                    background: Rectangle {
                        radius: 9
                        color: parent.shown ? "#1b222b" : hud.skin.field
                        border.color: parent.shown ? "#"+panel.dataState.colors[parent.index] : hud.skin.line
                    }
                    contentItem: Text {
                        text: (parent.shown ? "✓ " : "") + parent.modelData
                        color: parent.shown ? "#"+panel.dataState.colors[parent.index] : hud.skin.muted
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        font.pixelSize: 12
                    }
                    onClicked: hud.chat.configure(index, "")
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true; radius: 11; color: "#101419"
            ChatFeed {
                id: log
                anchors.fill: parent; anchors.margins: 8
                entries: panel.dataState.lines
            }
            Text {
                anchors.centerIn: parent; color: "#abb4bf"; font.pixelSize: 13
                visible: !log.count
                text: panel.dataState.active ? "표시할 대화를 기다리고 있어요" : "끄면 대화가 지워져요"
            }
            PillButton {
                visible: !log.follow
                anchors.bottom: parent.bottom; anchors.right: parent.right; anchors.margins: 8
                label: "최신 ↓"
                onClicked: { log.follow = true; log.positionViewAtEnd() }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            PillButton {
                label: panel.calibrating ? "완료" : "색상 맞추기"
                primary: panel.dataState.unknown || panel.calibrating
                onClicked: panel.calibrating = !panel.calibrating
            }
            Text {
                text: panel.calibrating ? "채널을 고르고 실제 대화 색상을 눌러 주세요."
                                        : panel.dataState.unknown ? "새 글자색이 있어요. 어느 채널인지 지정해 주세요."
                                                                 : "글자색이 다르면 실제 대화로 맞출 수 있어요."
                Layout.fillWidth: true; color: hud.skin.sub; font.pixelSize: 12
            }
            HudCombo { id: channel; visible: panel.calibrating; model: panel.dataState.names; Layout.preferredWidth: 103 }
            PillButton { visible: panel.calibrating; label: "초기화"; onClicked: hud.chat.configure(-1, "") }
        }
        ListView {
            Layout.fillWidth: true; Layout.preferredHeight: 40
            visible: panel.calibrating
            orientation: ListView.Horizontal; spacing: 6; clip: true
            model: panel.dataState.samples
            Text {
                anchors.verticalCenter: parent.verticalCenter; color: hud.skin.muted; font.pixelSize: 12
                visible: !parent.count; text: "채팅이 보이면 색상 예시가 여기에 나타나요."
            }
            delegate: Rectangle {
                required property var modelData
                width: 206; height: 36; radius: 7; color: "#101419"; clip: true
                border.color: hover.hovered ? hud.skin.accent : hud.skin.line
                HoverHandler { id: hover }
                Image {
                    x: 7; y: 6; height: 24
                    width: implicitHeight ? implicitWidth * 24 / implicitHeight : 0
                    source: modelData.url; cache: false
                }
                TapHandler { onTapped: hud.chat.configure(channel.currentIndex, modelData.color) }
            }
        }
        Text {
            color: hud.skin.sub; font.pixelSize: 11
            text: "대화는 메모리에만 보관해요. 끄면 대화가 지워져요. 긴 줄은 좌우로 밀어 읽을 수 있어요."
        }
    }
}
