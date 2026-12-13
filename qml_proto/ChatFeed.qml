import QtQuick
import QtQuick.Controls.Basic

ListView {
    id: feed
    property bool preview: false
    property var entries: []
    property bool follow: true
    property color fadeColor: "#101419"
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    model: preview ? entries.slice(-2) : entries
    spacing: preview ? 2 : 1
    onModelChanged: if (preview || follow) Qt.callLater(positionViewAtEnd)
    onMovementStarted: follow = false
    onMovementEnded: follow = atYEnd
    ScrollBar.vertical: ScrollBar { policy: feed.preview ? ScrollBar.AlwaysOff : ScrollBar.AsNeeded }
    delegate: Row {
        required property var modelData
        width: feed.width
        height: feed.preview ? 17 : 26
        spacing: feed.preview ? 3 : 6
        Text {
            id: label
            objectName: "chatChannelLabel"
            width: feed.preview ? 29 : 49
            anchors.verticalCenter: parent.verticalCenter
            text: hud.chat.state.names[modelData.channel]
            font.pixelSize: feed.preview ? 10 : 12
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: feed.preview ? 8 : 10
            color: "#" + modelData.color
            horizontalAlignment: Text.AlignHCenter
        }
        Item {
            width: Math.max(0, parent.width - label.width - parent.spacing - (feed.preview ? 0 : 9))
            height: parent.height
            Flickable {
                id: flick
                objectName: "chatStripViewport"
                anchors.fill: parent
                contentWidth: strip.width
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                Image {
                    id: strip
                    objectName: "chatStripImage"
                    anchors.verticalCenter: parent.verticalCenter
                    source: modelData.url
                    cache: false
                    height: feed.preview ? 14 : 26
                    width: implicitHeight ? implicitWidth * height / implicitHeight : 0
                    smooth: true
                    mipmap: true
                }
            }
            Rectangle {
                objectName: "chatRightFade"
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                anchors.right: parent.right
                width: feed.preview ? 18 : 24
                visible: flick.contentWidth > flick.width + 1
                         && flick.contentX + flick.width < flick.contentWidth - 1
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: Qt.rgba(feed.fadeColor.r, feed.fadeColor.g, feed.fadeColor.b, 0) }
                    GradientStop { position: 1.0; color: feed.fadeColor }
                }
            }
        }
    }
}
