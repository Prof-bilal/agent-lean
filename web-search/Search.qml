import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: panel
    signal openUrl(string url)
    signal dismissed()
    signal lookup(string term)
    property bool live: false
    property bool prefixRequired: true
    property bool directLinks: false
    property bool pending: false
    property string completedTerm: ""
    property string error: ""
    property var webRows: []
    property alias inputText: input.text
    property color foreground: "#eeeeee"
    property color surface: "#232323"
    property color selection: "#3b5578"
    property color selectionText: "#ffffff"
    spacing: 12

    readonly property var fixtures: [
        { title: "Linux memory management", source: "kernel.org", url: "https://docs.kernel.org/admin-guide/mm/index.html" },
        { title: "Linux zram", source: "kernel.org", url: "https://docs.kernel.org/admin-guide/blockdev/zram.html" },
        { title: "Linux pressure stall information", source: "kernel.org", url: "https://docs.kernel.org/accounting/psi.html" },
        { title: "Linux cgroup memory controller", source: "kernel.org", url: "https://docs.kernel.org/admin-guide/cgroup-v2.html" },
        { title: "Linux swap", source: "archlinux.org", url: "https://wiki.archlinux.org/title/Swap" }
    ]
    readonly property string query: input.text.trim().toLowerCase()
    readonly property string term: query.startsWith("web:") ? input.text.trim().slice(4).trim()
        : prefixRequired ? "" : input.text.trim()
    readonly property bool urlInput: directLinks && /^[a-z][a-z0-9+.-]*:\/\//i.test(term)
    readonly property string directUrl: directLinks && /^https:\/\/(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::443)?(?:[/?#]|$)/i.test(term)
        && !/[\s\\\u0000-\u001f\u007f]/.test(term) ? "https://" + term.slice(8) : ""
    readonly property var matches: directUrl ? [{title: "Direct link", source: directUrl, url: directUrl}]
        : live ? (term && completedTerm === term ? webRows : [])
        : (term ? fixtures.filter(row => row.title.toLowerCase().includes(term.toLowerCase())) : [])
    readonly property string selectedUrl: matches[results.currentIndex]?.url ?? ""

    Component.onCompleted: input.forceActiveFocus()
    function focusQuery() { input.forceActiveFocus() }
    onMatchesChanged: results.currentIndex = matches.length ? 0 : -1

    TextField {
        id: input
        objectName: "query"
        Layout.fillWidth: true
        Layout.minimumHeight: 44
        leftPadding: 42
        rightPadding: 12
        placeholderText: panel.prefixRequired ? "web: linux" : "Search the web"
        maximumLength: panel.directLinks ? 4096 : 256
        color: panel.foreground
        placeholderTextColor: Qt.tint(panel.foreground, Qt.rgba(panel.surface.r, panel.surface.g, panel.surface.b, 0.22))
        selectionColor: panel.selection
        selectedTextColor: panel.selectionText
        background: Rectangle {
            radius: height / 2
            color: Qt.tint(panel.surface, Qt.rgba(panel.foreground.r, panel.foreground.g, panel.foreground.b, 0.06))
            border.color: input.activeFocus ? panel.foreground : panel.selection
            SearchGlyph {
                anchors.left: parent.left
                anchors.leftMargin: 14
                anchors.verticalCenter: parent.verticalCenter
                color: panel.foreground
            }
        }
        Accessible.name: panel.live ? "Search the web with Mwmbl" : "Search local web fixtures"
        Keys.onDownPressed: if (results.currentIndex < results.count - 1) results.currentIndex++
        Keys.onUpPressed: if (results.currentIndex > 0) results.currentIndex--
        Keys.onEscapePressed: panel.dismissed()
        onAccepted: {
            if (results.currentIndex >= 0)
                panel.openUrl(panel.matches[results.currentIndex].url)
            else if (panel.live && panel.term && !panel.urlInput && panel.term.length <= 256 && !panel.pending)
                panel.lookup(panel.term)
        }
    }

    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: panel.foreground
        visible: panel.matches.length === 0
        text: !panel.live ? (panel.query ? "No fixture results" : "Type web: linux to search five local fixtures")
            : panel.pending ? "Searching Mwmbl…"
            : panel.urlInput ? "Use an HTTPS link without credentials."
            : panel.term.length > 256 ? "Use a shorter search query."
            : panel.term && panel.term === panel.completedTerm ? (panel.error || "No results")
            : panel.prefixRequired ? "Type web: followed by a query and press Enter"
            : "Press Enter to search with Mwmbl"
    }

    ListView {
        id: results
        objectName: "results"
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 5
        model: panel.matches
        onCurrentIndexChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)
        delegate: ItemDelegate {
            id: row
            required property var modelData
            width: ListView.view.width
            padding: 12
            text: modelData.title + " · " + modelData.source
            Accessible.description: modelData.snippet || ""
            readonly property bool activeRow: highlighted || hovered || visualFocus
            readonly property color ink: activeRow ? panel.selectionText : panel.foreground
            background: Rectangle {
                radius: 9
                color: row.activeRow ? panel.selection : "transparent"
                border.color: row.visualFocus ? panel.foreground : "transparent"
            }
            contentItem: ColumnLayout {
                spacing: 4
                Label {
                    Layout.fillWidth: true
                    text: row.modelData.source
                    color: row.ink
                    opacity: 0.84
                    font.pixelSize: 12
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                }
                Label {
                    Layout.fillWidth: true
                    text: row.modelData.title
                    color: row.ink
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                }
                Label {
                    Layout.fillWidth: true
                    visible: text.length > 0
                    text: (row.modelData.snippet || "").replace(/\s+/g, " ").trim()
                    color: row.ink
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
            }
            highlighted: ListView.isCurrentItem
            onClicked: panel.openUrl(modelData.url)
        }
        ScrollBar.vertical: ScrollBar {}
    }
}
