import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Form generated from the selected command's args. Exposes values() for the runner and emits
// changed() whenever a value is edited, so the command line shown next to Run can follow.
ColumnLayout {
    id: form
    // the tool and which of its commands: one source, so the remembered values below are always
    // looked up under the tool the command belongs to
    property var tool: null
    property int cmdIndex: 0
    readonly property var command: tool && cmdIndex < tool.commands.length ? tool.commands[cmdIndex] : null
    property var fieldItems: []
    // what was typed or picked, per tool and argument name: switching action chips (or tools) and
    // back reseeds a field from here before falling back to the manifest default
    property var memory: ({})
    signal changed()
    spacing: Theme.space2
    onCommandChanged: Qt.callLater(changed)

    function seed(a) {
        var m = tool ? memory[tool.id] : undefined
        if (m && m.hasOwnProperty(a.name)) {
            var v = m[a.name]
            if (a.type === "flag" ? typeof v === "boolean"
                : typeof v === "string" && (a.type !== "choice" || a.options.indexOf(v) >= 0)) return v
        }
        return a.type === "flag" ? (a.default === true) : String(a.default)
    }
    function remember(name, v) {
        if (!tool) return
        var m = memory[tool.id] || {}
        m[name] = v
        memory[tool.id] = m
    }

    function values() {
        var v = {}
        for (var i = 0; i < repeater.count; i++) {
            var it = repeater.itemAt(i)
            if (it) v[it.argName] = it.value
        }
        return v
    }

    Repeater {
        id: repeater
        // a `fixed` arg is a word of the command line itself: nothing to fill in
        model: command ? command.args.filter(function (a) { return a.type !== "fixed" }) : []
        delegate: RowLayout {
            id: row
            required property var modelData
            property string argName: modelData.name
            property var value: form.seed(modelData)
            // an edit by the person (not the seeding above): this is what other actions and a return find again
            function edit(v) { value = v; form.remember(argName, v); form.changed() }
            Layout.fillWidth: true
            spacing: Theme.space3

            Text { textFormat: Text.PlainText; font.family: Theme.fontSans
                text: modelData.label + (modelData.required ? " *" : "")   // what a person recognises, from the manifest
                color: Theme.text
                font.pixelSize: Theme.fontSize
                Layout.preferredWidth: Math.min(Theme.s(190), Math.floor(form.width * 0.42))
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                lineHeightMode: Text.FixedHeight; lineHeight: Theme.bodyLine
            }
            Loader {   // as tall as its control: a choice row wraps when the options do not fit
                Layout.fillWidth: true
                Layout.preferredHeight: item ? Math.max(Theme.touch, Math.ceil(item.implicitHeight)) : Theme.touch
                sourceComponent: modelData.type === "flag" ? flagC : (modelData.type === "choice" ? choiceC
                                 : (modelData.type === "interface" ? ifaceC : textC))
                onLoaded: item.row = row
            }
        }
    }

    Component {
        id: textC
        Chamfer {
            property var row
            onRowChanged: if (row) input.text = String(row.value)   // set once (no binding: typing writes row.value): the remembered value, else the default
            cut: Theme.cutSm; color: Theme.panelAlt; borderColor: input.activeFocus ? Theme.focus : Theme.borderStrong; borderWidth: input.activeFocus ? 2 : 1
            TextInput {
                id: input
                // the Stream Deck shows a 0-9 . / keypad for numbers and addresses ("ip"), and offers the
                // on-screen keyboard for anything else: an address is a default made of digits, dots and
                // slashes, or an empty field named like one
                readonly property string deckRole: {
                    if (!row) return "text"
                    var a = row.modelData, d = String(a.default)
                    if (a.type === "int" || (/^[0-9.\/]+$/.test(d) && /[0-9]/.test(d))) return "ip"   // "/" alone is a path"
                    return d === "" && /^(target|host|range|ip|address|cidr|subnet|gateway)$/.test(a.name) ? "ip" : "text"
                }
                activeFocusOnTab: true
                selectionColor: Theme.accent; selectedTextColor: Theme.inkOnAccent   // the text the keypad's first digit replaces
                anchors.fill: parent; anchors.margins: Theme.space3
                color: Theme.text
                font.pixelSize: Theme.fontSize
                font.family: Theme.fontMono
                inputMethodHints: row && row.modelData.type === "int" ? Qt.ImhDigitsOnly : Qt.ImhNone
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                onTextChanged: if (row && text !== String(row.value)) row.edit(text)
                onActiveFocusChanged: if (activeFocus) system.fieldFocused()   // the on-screen keyboard only for a finger or pen
            }
        }
    }
    Component {
        id: flagC
        Item {
            property var row
            Switch {   // touch tall (the hit area), chamfered track; the flag it emits beside it in command type
                id: sw
                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                padding: 0; implicitHeight: Theme.touch
                checked: row ? row.value === true : false
                onToggled: if (row) row.edit(checked)
                indicator: Chamfer {
                    implicitWidth: Theme.s(96); implicitHeight: Theme.s(44)
                    y: Math.round((sw.height - height) / 2)   // whole pixels: no blended edge row
                    cut: Theme.cutSm
                    color: sw.checked ? Theme.accent : Theme.panelAlt
                    borderColor: sw.checked ? Theme.accent : Theme.borderStrong
                    Chamfer {   // focus ring
                        visible: sw.visualFocus
                        anchors.fill: parent; anchors.margins: -Theme.s(4)
                        cut: Theme.cutSm + Theme.s(4)
                        color: "transparent"; borderColor: Theme.focus; borderWidth: 2
                    }
                    Rectangle {
                        x: sw.checked ? parent.width - width - Theme.s(4) : Theme.s(4)
                        y: Theme.s(4); width: Theme.s(36); height: Theme.s(36); color: sw.checked ? Theme.bg : Theme.text
                        Behavior on x { NumberAnimation { duration: 80 } }
                    }
                }
                contentItem: Text { textFormat: Text.PlainText
                    leftPadding: sw.indicator.width + Theme.s(12)
                    text: sw.checked ? (row ? row.modelData.flag : "on") : "off"
                    color: Theme.muted; font.family: Theme.fontMono; font.pixelSize: Theme.commandFont
                    font.weight: Font.Normal; font.letterSpacing: 0
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }
    Component {
        id: choiceC
        Flow {
            property var row
            spacing: Theme.space2
            Repeater {
                model: row ? row.modelData.options : []
                delegate: Chip {   // one value each; selected = the 2px accent border, not a second primary
                    required property var modelData
                    text: modelData
                    selected: row && row.value === modelData
                    onClicked: row.edit(modelData)
                }
            }
        }
    }
    Component {
        id: ifaceC
        // An interface field: the machine's interfaces as a list that drops down under the field,
        // read again each time it opens (USB adapters come and go, monitor mode renames them).
        AbstractButton {
            id: pick
            objectName: "interfacePicker"
            property var row
            // [{name, tag}]: manifest options first (e.g. "any"), "Auto" when the field may be empty
            property var entries: []
            function refresh() {
                if (!row) return
                var a = row.modelData, list = []
                if (!a.required) list.push({ name: "", tag: "THE TOOL CHOOSES" })
                for (var i = 0; i < a.options.length; i++) list.push({ name: a.options[i], tag: a.options[i] === "any" ? "ALL INTERFACES" : "" })
                var found = manifest.interfaces(a.kind)
                for (var j = 0; j < found.length; j++) {
                    var f = found[j]
                    list.push({ name: f.name, tag: ({ wifi: "WI-FI", monitor: "WI-FI // MONITOR", wired: "WIRED", other: "VIRTUAL" })[f.kind] + (f.up ? " // UP" : " // DOWN") })
                }
                entries = list
            }
            function tagOf(v) {
                for (var i = 0; i < entries.length; i++) if (entries[i].name === v) return entries[i].tag
                return ""
            }
            function choose(v) { if (row) row.edit(v) }
            // Stream Deck: a dropdown opens as soon as the deck moves focus onto it; then the list
            // has focus, so Up/Down move through it and Enter or Space picks
            readonly property string deckRole: "dropdown"
            readonly property bool deckListOpen: popup.visible
            // opened from the keyboard or the deck: the list's current row and, once it closes, the
            // field show the focus ring; a finger or mouse gets no ring
            property bool keyNav: false
            function openList(byKeys) { keyNav = byKeys; refresh(); popup.open() }
            function deckOpenList() { openList(true) }
            onRowChanged: {
                refresh()
                if (!row) return
                var kept = String(row.value), d = String(row.modelData.default)
                function has(v) { return entries.some(function (e) { return e.name === v }) }
                // what was picked before (if still there), the manifest default when it exists here, else
                // the first real interface (up ones are listed first)
                var hw = entries.filter(function (e) { return e.name !== "" && row.modelData.options.indexOf(e.name) < 0 })
                row.value = (kept !== d && has(kept) ? kept : (has(d) ? d : (hw.length ? hw[0].name : (entries.length ? entries[0].name : ""))))
                form.changed()
            }
            onClicked: popup.visible ? popup.close() : openList(pick.visualFocus)   // Space after Tab counts as keys; a tap does not
            padding: 0
            activeFocusOnTab: true
            Accessible.role: Accessible.ComboBox
            Accessible.name: (row ? row.modelData.label : "") + ": " + (row && row.value !== "" ? row.value : "auto")
            Keys.onReturnPressed: openList(true)
            Keys.onEnterPressed: openList(true)
            onActiveFocusChanged: if (!activeFocus && !popup.visible) keyNav = false
            background: Item {
                Chamfer {   // focus ring; after the list closes Qt hands focus back without a Tab reason
                    visible: pick.visualFocus || (pick.activeFocus && pick.keyNav)
                    anchors.fill: parent; anchors.margins: -Theme.s(4)
                    cut: Theme.cutSm + Theme.s(4)
                    color: "transparent"; borderColor: Theme.focus; borderWidth: 2
                }
                Chamfer {
                    anchors.fill: parent
                    cut: Theme.cutSm; color: pick.down ? Qt.lighter(Theme.panelAlt, 1.6) : Theme.panelAlt
                    borderColor: popup.visible ? Theme.accent : Theme.borderStrong; borderWidth: popup.visible ? 2 : 1
                }
            }
            contentItem: RowLayout {
                spacing: Theme.space3
                Text { textFormat: Text.PlainText
                    readonly property bool none: !pick.row || (pick.row.value === "" && pick.row.modelData.required)
                    text: none ? (pick.row && pick.row.modelData.kind === "wired" ? "No wired interface found"
                                  : (pick.row && (pick.row.modelData.kind === "wifi" || pick.row.modelData.kind === "monitor")
                                     ? "No Wi-Fi interface found" : "No interface found"))
                          : (pick.row.value === "" ? "Auto" : pick.row.value)
                    color: none ? Theme.muted : Theme.text
                    font.family: Theme.fontMono; font.pixelSize: Theme.fontSize
                    elide: Text.ElideRight; Layout.fillWidth: true; Layout.leftMargin: Theme.space3
                }
                Text { textFormat: Text.PlainText   // what the chosen entry is, in the micro strip type; first to go on a narrow pane
                    visible: pick.width >= Theme.s(360)
                    text: pick.row ? pick.tagOf(pick.row.value) : ""
                    color: Theme.muted
                    font.family: Theme.fontSans; font.pixelSize: Theme.microFont; font.weight: Font.Medium; font.letterSpacing: Theme.microFont * 0.16
                }
                Text { textFormat: Text.PlainText
                    text: "CHANGE"; color: Theme.accent
                    font.family: Theme.fontSans; font.pixelSize: Theme.microFont; font.weight: Font.Medium; font.letterSpacing: Theme.microFont * 0.16
                    Layout.rightMargin: Theme.space3
                }
            }

            Popup {
                id: popup
                y: pick.height + Theme.space1
                width: pick.width
                margins: Theme.space2   // stays inside the window; moves up when there is no room below
                padding: Theme.space1   // + the list's own s(4) margins = space2, room for the rows' focus ring
                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent   // a tap on the field toggles the list
                focus: true             // keys go to the list while it is open; Escape closes it
                onOpened: {
                    var i = 0
                    for (var k = 0; k < pick.entries.length; k++) if (pick.row && pick.entries[k].name === pick.row.value) i = k
                    list.currentIndex = i
                    list.forceActiveFocus()
                }
                height: Math.min(implicitHeight, Theme.touch * 5 + Theme.space2 * 6)
                background: Chamfer { cut: Theme.cutMd; color: Theme.panel; borderColor: Theme.borderStrong }
                contentItem: ListView {
                    id: list
                    readonly property string deckRole: "list"
                    clip: true
                    // the rows' focus ring sits 2px outside them: margins keep it clear of the clip
                    topMargin: Theme.s(4); bottomMargin: Theme.s(4); leftMargin: Theme.s(4); rightMargin: Theme.s(4)
                    implicitHeight: contentHeight + topMargin + bottomMargin
                    spacing: Theme.space2
                    model: pick.entries
                    focus: true
                    keyNavigationWraps: false
                    onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
                    function pickCurrent() { if (currentIndex >= 0 && currentIndex < pick.entries.length) { pick.choose(pick.entries[currentIndex].name); popup.close() } }
                    Keys.onReturnPressed: pickCurrent()
                    Keys.onEnterPressed: pickCurrent()
                    Keys.onSpacePressed: pickCurrent()
                    ScrollBar.vertical: BpScrollBar {}
                    delegate: AbstractButton {
                        id: opt
                        required property var modelData
                        required property int index
                        readonly property bool on: pick.row && pick.row.value === modelData.name
                        focusPolicy: Qt.NoFocus   // the list keeps focus; the current row shows the ring
                        width: list.width - list.leftMargin - list.rightMargin - (list.contentHeight + list.topMargin + list.bottomMargin > list.height ? Theme.s(14) : 0)
                        height: Theme.touch   // clear of the scroll bar
                        padding: 0
                        background: Item {
                            Chamfer {   // the row Up/Down is on: the focus ring, inside the list's spacing
                                visible: list.activeFocus && pick.keyNav && list.currentIndex === opt.index
                                anchors.fill: parent; anchors.margins: -Theme.s(4)
                                cut: Theme.cutSm + Theme.s(4)
                                color: "transparent"; borderColor: Theme.focus; borderWidth: 2
                            }
                            Chamfer {
                                anchors.fill: parent
                                cut: Theme.cutSm; color: opt.down ? Qt.lighter(Theme.panelAlt, 1.6) : Theme.panelAlt
                                borderColor: opt.on ? Theme.accent : Theme.borderStrong; borderWidth: opt.on ? 2 : 1
                            }
                        }
                        contentItem: RowLayout {
                            spacing: Theme.space3
                            Text { textFormat: Text.PlainText
                                text: opt.modelData.name === "" ? "Auto" : opt.modelData.name
                                color: opt.on ? Theme.accent : Theme.text
                                font.family: Theme.fontMono; font.pixelSize: Theme.fontSize
                                elide: Text.ElideRight; Layout.fillWidth: true; Layout.leftMargin: Theme.space3
                            }
                            Text { textFormat: Text.PlainText
                                text: opt.modelData.tag; color: Theme.muted
                                font.family: Theme.fontSans; font.pixelSize: Theme.microFont; font.weight: Font.Medium; font.letterSpacing: Theme.microFont * 0.16
                                Layout.rightMargin: Theme.space3
                            }
                        }
                        onClicked: { pick.choose(modelData.name); popup.close() }
                    }
                }
            }
        }
    }
}
