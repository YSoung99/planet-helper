import QtQuick
import QtQuick.Controls.Basic

// One-pass priority fit, same rule as liquid_glass.ChipRowLayout: when the row is too narrow the
// lowest-priority chips fold into a "+N" pill. Chips are never clipped.
// A lower priority number is kept first. Chips may supply detail and maximumWidth.
Item {
    id: row
    property var chips: []
    property int gap: 6
    implicitHeight: 26
    height: 26

    property var widths: ({})
    property int rev: 0

    readonly property var plan: {
        rev; chips; width;
        const vis = [];
        for (let i = 0; i < chips.length; ++i)
            if (chips[i].show) vis.push(i);
        const w = i => widths[i] || 0;
        const span = list => list.reduce((s, i) => s + w(i), 0) + gap * Math.max(0, list.length - 1);
        if (span(vis) <= width) return { shown: vis, folded: 0 };
        const ranked = vis.slice().sort((a, b) => chips[a].priority - chips[b].priority);
        for (let keep = ranked.length - 1; keep >= 0; --keep) {
            const kept = ranked.slice(0, keep);
            const pill = widths[-1] || 0;
            if (span(kept) + (kept.length ? gap : 0) + pill <= width)
                return { shown: vis.filter(i => kept.indexOf(i) >= 0), folded: ranked.length - keep };
        }
        return { shown: [], folded: ranked.length };
    }
    readonly property string foldedText: chips
        .filter((chip, index) => chip.show && plan.shown.indexOf(index) < 0)
        .map(chip => [[chip.key, chip.text].filter(Boolean).join(" "), chip.detail]
            .filter(Boolean).join("\n"))
        .join("\n\n")

    // invisible measuring copies (implicit width only)
    Repeater {
        model: row.chips.length
        Chip {
            visible: false
            interactive: false
            key: row.chips[index].key; text: row.chips[index].text; tone: row.chips[index].tone
            maximumWidth: row.chips[index].maximumWidth ?? Infinity
            onImplicitWidthChanged: {
                if (row.widths[index] !== implicitWidth) {
                    row.widths[index] = implicitWidth;
                    row.rev++;
                }
            }
            Component.onCompleted: {
                if (row.widths[index] !== implicitWidth) {
                    row.widths[index] = implicitWidth;
                    row.rev++;
                }
            }
        }
    }
    Chip {
        id: probe
        visible: false
        interactive: false
        text: "+" + row.plan.folded
        tone: "mute"
        onImplicitWidthChanged: {
            if (row.widths[-1] !== implicitWidth) {
                row.widths[-1] = implicitWidth;
                row.rev++;
            }
        }
        Component.onCompleted: {
            if (row.widths[-1] !== implicitWidth) {
                row.widths[-1] = implicitWidth;
                row.rev++;
            }
        }
    }

    Row {
        spacing: row.gap
        Repeater {
            model: row.chips.length
            Chip {
                visible: row.plan.shown.indexOf(index) >= 0
                key: row.chips[index].key; text: row.chips[index].text; tone: row.chips[index].tone
                detail: row.chips[index].detail ?? ""
                maximumWidth: row.chips[index].maximumWidth ?? Infinity
            }
        }
        Chip {
            id: more
            visible: row.plan.folded > 0
            text: "+" + row.plan.folded
            tone: "mute"
            Accessible.name: row.foldedText
            detail: row.foldedText
            ToolTip.delay: 450
        }
    }
}
