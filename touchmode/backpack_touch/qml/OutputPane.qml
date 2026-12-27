import QtQuick
import QtQuick.Controls

Chamfer {
    id: pane
    property alias text: area.text
    cut: Theme.cutMd
    color: Theme.outputBg
    borderColor: Theme.border

    property bool follow: true    // stay at the end as output arrives; off while someone reads further up
    property int written: 0       // characters since the text was last assigned

    // the end was reached in the scroll gesture under way: lines that arrive before it is over move the
    // end away again, so its last position alone does not say it
    property bool reached: false
    readonly property bool scrolling: flick.moving || sb.pressed
    onScrollingChanged: {
        if (scrolling) { reached = nearEnd(); follow = false }
        else if (reached || nearEnd()) { follow = true; toEnd() }
    }
    function nearEnd(lines) { return flick.contentY >= area.height - flick.height - Theme.smallLine * (lines || 1) }

    function append(s) {
        if (!scrolling && nearEnd()) follow = true
        // a leading carriage return redraws the last line (rsync's progress; runner.py _pane_text)
        if (s.charAt(0) === "\r") { area.remove(area.text.lastIndexOf("\n") + 1, area.length); s = s.slice(1) }
        // insert/remove lay out only what changed; `text += s` would lay out the whole pane each time
        area.insert(area.length, s)
        written += s.length
        // insert/remove are kept for undo, for ever; assigning the text drops that history
        if (area.length > 150000 || written > 1000000) { area.text = area.text.slice(-120000); written = 0 }
        if (follow) toEnd()
    }
    // the same for text kept outside the pane (a tool running while another one is open)
    function appended(t, s) {
        if (s.charAt(0) === "\r") { t = t.slice(0, t.lastIndexOf("\n") + 1); s = s.slice(1) }
        return (t + s).slice(-150000)
    }
    function toEnd() { flick.contentY = Math.max(0, area.height - flick.height) }
    function clear() { area.text = ""; written = 0; follow = true }

    Flickable {
        id: flick
        anchors.fill: parent
        anchors.margins: Theme.space3
        contentHeight: area.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        onHeightChanged: if (pane.follow) pane.toEnd()   // Split, the on-screen keyboard, rotation
        property real lastY: 0
        property real turnY: 0   // where the last movement up ended
        onContentYChanged: {
            // on the way down (by more than a rounding step) a few lines short will do: fast output keeps
            // moving the end ahead of the wheel
            if (contentY < lastY) { pane.reached = pane.nearEnd(); turnY = contentY }
            else if (pane.nearEnd(contentY > turnY + Theme.smallLine ? 5 : 1)) pane.reached = true
            lastY = contentY
        }
        TextEdit {
            id: area
            width: flick.width - (sb.visible ? sb.width : 0)
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.WrapAnywhere
            color: Theme.outputInk
            font.family: Theme.fontMono
            font.pixelSize: Theme.smallFont
            text: ""
            onHeightChanged: if (pane.follow) pane.toEnd()
        }
        ScrollBar.vertical: BpScrollBar { id: sb }
    }
}
