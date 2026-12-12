import QtQuick
import QtQuick.Shapes

// 24x24 line icon (mockup svg: stroke 1.8, round caps) drawn from SVG path strings, shown at `size`.
Item {
    id: icon
    property string path1: ""
    property string path2: ""
    property color stroke: "#aab1b9"
    property real size: 15
    width: size; height: size

    Shape {
        width: 24; height: 24
        scale: icon.size / 24
        transformOrigin: Item.TopLeft
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: icon.stroke; strokeWidth: 1.8; fillColor: "transparent"
            capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
            PathSvg { path: icon.path1 }
        }
        ShapePath {
            strokeColor: icon.stroke; strokeWidth: 1.8; fillColor: "transparent"
            capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
            PathSvg { path: icon.path2 === "" ? "M0 0" : icon.path2 }
        }
    }
}
