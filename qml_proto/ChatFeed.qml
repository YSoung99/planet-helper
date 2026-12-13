import QtQuick
import QtQuick.Controls.Basic

ListView {
    id: feed
    property bool preview: false
    property var entries: []
    property bool follow: true
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    model: preview ? entries.slice(-2) : entries
    spacing: 1
    onModelChanged: if (preview || follow) Qt.callLater(positionViewAtEnd)
    onMovementStarted: follow = false
    onMovementEnded: follow = atYEnd
    ScrollBar.vertical: ScrollBar { policy: feed.preview ? ScrollBar.AlwaysOff : ScrollBar.AsNeeded }
    delegate: Row {
        required property var modelData
        width: feed.width
        height: feed.preview ? 18 : 26
        spacing: 6
        Text {
            width: feed.preview ? 35 : 49
            anchors.verticalCenter: parent.verticalCenter
            text: hud.chat.state.names[modelData.channel]
            font.pixelSize: feed.preview ? 10 : 12
            color: "#" + modelData.color
            horizontalAlignment: Text.AlignHCenter
        }
        Flickable {
            width: parent.width - (feed.preview ? 44 : 64)
            height: parent.height
            contentWidth: strip.width
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            Image {
                id: strip
                source: modelData.url
                cache: false
                height: feed.preview ? 18 : 26
                width: implicitHeight ? implicitWidth * height / implicitHeight : 0
                smooth: true
            }
        }
    }
}
