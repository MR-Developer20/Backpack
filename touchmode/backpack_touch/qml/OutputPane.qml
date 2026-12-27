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

    // output that arrives during a scroll gesture waits until it is over: each new line would stop the
    // wheel's movement and move the end away, so that fast output could never be caught up with
    property var held: []
    property int heldSize: 0
    readonly property bool scrolling: flick.moving || sb.pressed
    onScrollingChanged: {
        follow = !scrolling && nearEnd()
        if (!scrolling) flush()
    }
    function nearEnd() { return flick.contentY >= area.height - flick.height - Theme.smallLine }
    function flush() {
        var h = held
        held = []; heldSize = 0
        for (var i = 0; i < h.length; i++) add(h[i])
        if (follow) toEnd()
    }

    function append(s) {
        if (scrolling) {
            held.push(s); heldSize += s.length
            if (heldSize > 150000) flush()   // a scroll bar held for long
            return
        }
        if (nearEnd()) follow = true
        add(s)
        if (follow) toEnd()
    }
    function add(s) {
        // a leading carriage return redraws the last line (rsync's progress; runner.py _pane_text)
        if (s.charAt(0) === "\r") { area.remove(area.text.lastIndexOf("\n") + 1, area.length); s = s.slice(1) }
        // insert/remove lay out only what changed; `text += s` would lay out the whole pane each time
        area.insert(area.length, s)
        written += s.length
        // insert/remove are kept for undo, for ever; assigning the text drops that history
        if (area.length > 150000 || written > 1000000) { area.text = area.text.slice(-120000); written = 0 }
    }
    // the same for text kept outside the pane (a tool running while another one is open)
    function appended(t, s) {
        if (s.charAt(0) === "\r") { t = t.slice(0, t.lastIndexOf("\n") + 1); s = s.slice(1) }
        return (t + s).slice(-150000)
    }
    function toEnd() { flick.contentY = Math.max(0, area.height - flick.height) }
    function clear() { held = []; heldSize = 0; area.text = ""; written = 0; follow = true }

    Flickable {
        id: flick
        anchors.fill: parent
        anchors.margins: Theme.space3
        contentHeight: area.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        onHeightChanged: if (pane.follow) pane.toEnd()   // Split, the on-screen keyboard, rotation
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
