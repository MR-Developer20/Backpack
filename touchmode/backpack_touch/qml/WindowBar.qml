import QtQuick
import QtQuick.Window

// The top bar of an app window (windows.py frames every app: this bar on top, the app below, both
// in one floating sway container). Sway draws the 5px strip above it (the bar's own title strip),
// which drags the whole frame. Close / Maximize / Split sit at the top left; the rest is the app's
// name, or the split question (left or right; top or bottom in portrait).
Window {
    id: bar
    property string appTitle: ""
    property bool active: false        // the frame holds the focused window
    property bool maximized: true
    property string side: ""           // "" | "a" (left / top) | "b" (right / bottom)
    property bool portrait: false
    property bool asking: false
    // the bar's height without sway's strip; windows.py sizes the bar's sway container to it
    readonly property int contentH: Theme.chipH + Theme.space2 * 2
    // the buttons look 48px (chipH) but take touches over Theme.touch: the background is inset by
    // `pad` (+ `pad2`, the odd pixel) on each side; spacing and margins subtract it again
    readonly property int pad: Math.floor((Theme.touch - Theme.chipH) / 2)
    readonly property int pad2: Theme.touch - Theme.chipH - pad
    component BarButton: TouchButton {
        implicitHeight: Theme.touch
        topInset: bar.pad; bottomInset: bar.pad2
        focusPolicy: Qt.NoFocus
    }
    component IconButton: BarButton {
        compact: true
        implicitWidth: Theme.touch
        leftInset: bar.pad; rightInset: bar.pad2
    }
    signal closeRequested()
    signal maximizeRequested()
    signal splitRequested()
    signal sideChosen(string side)

    title: "Backpack window bar"
    color: Theme.panel
    flags: Qt.FramelessWindowHint
    onContentHChanged: windows.refit(bar)

    Row {
        id: buttons
        anchors.left: parent.left; anchors.leftMargin: Theme.space2 - bar.pad
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.space2 - bar.pad - bar.pad2
        IconButton {
            icon.name: "close"
            textColor: Theme.danger; borderColor: Theme.danger
            onClicked: bar.closeRequested()
        }
        IconButton {
            visible: !bar.asking || askRow.fits
            icon.name: bar.maximized ? "restore" : "maximize"
            onClicked: bar.maximizeRequested()
        }
        IconButton {
            icon.name: "split"
            selected: bar.side !== "" || bar.asking
            borderColor: selected ? Theme.accent : Theme.borderStrong
            onClicked: bar.splitRequested()
        }
    }

    Text { textFormat: Text.PlainText   // the app's name
        visible: !bar.asking
        anchors.left: buttons.right; anchors.leftMargin: Theme.space4 - bar.pad2
        anchors.right: parent.right; anchors.rightMargin: Theme.space4
        anchors.verticalCenter: parent.verticalCenter
        text: bar.appTitle.toUpperCase()
        elide: Text.ElideRight
        font.family: Theme.fontSans; font.pixelSize: Theme.labelFont
        font.letterSpacing: Theme.labelFont * 0.14
        color: bar.active ? Theme.text : Theme.muted
    }

    Row {   // split: which side; a narrow frame keeps only the two sides (the split icon also cancels)
        id: askRow
        readonly property bool fits: bar.width >= Theme.s(560)
        visible: bar.asking
        anchors.left: buttons.right; anchors.leftMargin: Theme.space4 - bar.pad2
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.space2
        Text { textFormat: Text.PlainText
            visible: askRow.fits
            anchors.verticalCenter: parent.verticalCenter
            text: "SPLIT TO"
            font.family: Theme.fontSans; font.pixelSize: Theme.microFont
            font.letterSpacing: Theme.microFont * 0.16
            color: Theme.muted
        }
        BarButton {
            text: bar.portrait ? "Top" : "Left"
            onClicked: bar.sideChosen("a")
        }
        BarButton {
            text: bar.portrait ? "Bottom" : "Right"
            onClicked: bar.sideChosen("b")
        }
        BarButton {
            visible: askRow.fits
            text: "Cancel"
            onClicked: bar.asking = false
        }
    }

    Rectangle {   // hairline between the bar and the app: acid on the focused frame
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        height: 1
        color: bar.active ? Theme.accent : Theme.border
    }
}
