import QtQuick
import QtQuick.Controls

Chamfer {
    id: pane
    property alias text: area.text
    cut: Theme.cutMd
    color: Theme.outputBg
    borderColor: Theme.border

    function append(s) {
        var atEnd = flick.contentY >= area.height - flick.height - Theme.smallLine
        // a leading carriage return redraws the last line (rsync's progress; runner.py _pane_text)
        if (s.charAt(0) === "\r") { area.remove(area.text.lastIndexOf("\n") + 1, area.length); s = s.slice(1) }
        // insert/remove lay out only what changed; `text += s` would lay out the whole pane each time
        area.insert(area.length, s)
        if (area.length > 150000) area.remove(0, area.length - 120000)
        if (atEnd) toEnd()   // someone reading further up is left there
    }
    // the same for text kept outside the pane (a tool running while another one is open)
    function appended(t, s) {
        if (s.charAt(0) === "\r") { t = t.slice(0, t.lastIndexOf("\n") + 1); s = s.slice(1) }
        return (t + s).slice(-150000)
    }
    function toEnd() { flick.contentY = Math.max(0, area.height - flick.height) }
    function clear() { area.text = "" }

    Flickable {
        id: flick
        anchors.fill: parent
        anchors.margins: Theme.space3
        contentHeight: area.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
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
        }
        ScrollBar.vertical: BpScrollBar { id: sb }
    }
}
