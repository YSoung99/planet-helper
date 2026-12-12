import QtQuick

// Bold tabular number that shrinks (never overlaps) to fit `avail`, then elides as a last resort.
Text {
    id: t
    property real avail: 100
    property real basePx: 27
    width: avail
    height: Math.ceil(basePx * 1.1)
    verticalAlignment: Text.AlignVCenter
    elide: Text.ElideRight
    font.pixelSize: Math.max(12, Math.floor(basePx * Math.min(1, avail / Math.max(1, probe.advanceWidth))))
    font.weight: Font.Bold
    font.features: ({ "tnum": 1 })
    // measured at the base size, so the fitted size never feeds back into the measurement
    TextMetrics {
        id: probe
        text: t.text
        font.pixelSize: t.basePx
        font.weight: Font.Bold
        font.features: ({ "tnum": 1 })
    }
    // width the text actually occupies, for placing a suffix right after it
    readonly property real used: Math.min(avail, probe.advanceWidth * font.pixelSize / basePx)
}
