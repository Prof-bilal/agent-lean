import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons as Commons
import qs.Ui

Item {
    id: root
    property var shell
    property var manifest
    property bool opened: false
    property string actionUrl: ""
    property string actionError: ""
    property var article: null
    readonly property string helperDir: Quickshell.env("XDG_DATA_HOME")
        ? Quickshell.env("XDG_DATA_HOME") + "/agentlean-web-search/releases/" + manifest?.version
        : Quickshell.env("HOME") + "/.local/share/agentlean-web-search/releases/" + manifest?.version

    function command(action, url) {
        return [helperDir + "/venv/bin/python", helperDir + "/helper.py", action, url]
    }
    function run(action) {
        if (worker.running || !search.selectedUrl) return
        actionError = ""
        actionUrl = search.selectedUrl
        if (action === "play") {
            Quickshell.execDetached(command(action, actionUrl))
            actionError = "Opening in mpv…"
            return
        }
        worker.command = command(action, actionUrl)
        worker.running = true
    }
    function canUseLink() {
        return opened && !article && !worker.running && search.selectedUrl.startsWith("https://")
    }
    function back() {
        article = null
        Qt.callLater(search.focusQuery)
    }

    Process {
        id: worker
        stdout: StdioCollector { id: answer }
        onExited: code => {
            if (!root.opened || !root.actionUrl) return
            try {
                const result = JSON.parse(answer.text)
                root.actionError = result.error || ""
                if (!code && result.blocks) {
                    root.article = result
                    reader.forceActiveFocus()
                }
                if (!code && !result.blocks) root.dismiss()
            } catch (_) {
                root.actionError = "Could not start the reader or PDF helper. Re-run the plugin installer to repair it."
            }
        }
    }

    function open() {
        opened = true
        Qt.callLater(search.focusQuery)
    }
    function close() {
        opened = false
        worker.running = false
    }
    function dismiss() { shell.hide(manifest.id) }
    function browse(url) {
        Quickshell.execDetached(["xdg-open", url])
        dismiss()
    }

    OverlayWindow {
        shown: root.opened
        WlrLayershell.namespace: "agentlean-web-search"

        Shortcut { sequence: "Alt+R"; enabled: root.canUseLink(); onActivated: root.run("read") }
        Shortcut { sequence: "Alt+D"; enabled: root.canUseLink(); onActivated: root.run("pdf") }
        Shortcut { sequence: "Alt+P"; enabled: root.canUseLink(); onActivated: root.run("play") }

        Rectangle {
            anchors.fill: parent
            color: "#99000000"
            MouseArea { anchors.fill: parent; onClicked: root.dismiss() }
        }
        Rectangle {
            width: Math.min(760, parent.width - 32)
            height: Math.min(600, parent.height - 32)
            anchors.centerIn: parent
            radius: 16
            color: Commons.Color.menu.background
            border.color: Commons.Color.menu.border
            MouseArea { anchors.fill: parent }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 20
                spacing: 12
                visible: root.article === null
                Keys.onEscapePressed: root.dismiss()

                LiveSearch {
                    id: search
                    prefixRequired: false
                    directLinks: true
                    foreground: Commons.Color.menu.text
                    surface: Commons.Color.menu.background
                    selection: Commons.Color.menu.selectedBackground
                    selectionText: Commons.Color.menu.selectedText
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    onDismissed: root.dismiss()
                    onOpenUrl: url => root.browse(url)
                    onInputTextChanged: {
                        root.actionUrl = ""
                        root.actionError = ""
                        worker.running = false
                    }
                }
                component ActionButton: Controls.Button {
                    id: button
                    background: Rectangle {
                        radius: 5
                        color: button.hovered || button.visualFocus ? search.selection : search.surface
                        border.color: button.visualFocus ? search.foreground : Commons.Color.menu.border
                    }
                    contentItem: Controls.Label {
                        text: button.text
                        color: button.hovered || button.visualFocus ? search.selectionText : search.foreground
                        opacity: button.enabled ? 1 : 0.6
                    }
                }
                Controls.Label {
                    visible: worker.running || root.actionError !== ""
                    text: worker.running ? "Fetching selected link…" : root.actionError
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: search.foreground
                    Layout.fillWidth: true
                }
                Flow {
                    Layout.fillWidth: true
                    Layout.preferredHeight: childrenRect.height
                    spacing: 6
                    ActionButton {
                        text: "Read here"
                        enabled: root.canUseLink()
                        Accessible.description: "Alt+R"
                        onClicked: root.run("read")
                    }
                    ActionButton {
                        text: "Open PDF"
                        enabled: root.canUseLink()
                        Accessible.description: "Alt+D"
                        onClicked: root.run("pdf")
                    }
                    ActionButton {
                        text: "Play media"
                        enabled: root.canUseLink()
                        Accessible.description: "Alt+P"
                        onClicked: root.run("play")
                    }
                    ActionButton {
                        text: "Open in browser"
                        enabled: search.term.length > 0 && (!search.urlInput || !!search.directUrl)
                        onClicked: root.browse(search.selectedUrl || "https://duckduckgo.com/?q=" + encodeURIComponent(search.term))
                    }
                }
            }
            ColumnLayout {
                id: reader
                anchors.fill: parent
                anchors.margins: 16
                visible: root.article !== null
                Keys.onEscapePressed: root.back()
                RowLayout {
                    ActionButton { text: "Back to results"; onClicked: root.back() }
                    ActionButton { text: "Open original"; onClicked: root.browse(root.actionUrl) }
                }
                Controls.Label {
                    Layout.fillWidth: true
                    color: search.foreground
                    font.bold: true
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: root.article ? root.article.title + " · " + root.article.source : ""
                }
                ListView {
                    id: articleList
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    spacing: 4
                    model: root.article?.blocks ?? []
                    delegate: Loader {
                        id: block
                        required property var modelData
                        width: ListView.view.width
                        sourceComponent: modelData.kind === "link" ? articleLink : articleText
                        Component {
                            id: articleLink
                            ActionButton { text: block.modelData.text; onClicked: root.browse(block.modelData.url) }
                        }
                        Component {
                            id: articleText
                            Controls.TextArea {
                                readOnly: true
                                selectByMouse: true
                                textFormat: TextEdit.PlainText
                                color: search.foreground
                                background: null
                                wrapMode: TextEdit.Wrap
                                font.bold: block.modelData.kind === "head"
                                font.family: block.modelData.kind === "code" ? "monospace" : Qt.application.font.family
                                text: block.modelData.text
                            }
                        }
                    }
                    Controls.ScrollBar.vertical: Controls.ScrollBar {}
                }
            }
        }
    }
}
