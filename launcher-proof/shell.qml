import QtQuick
import Quickshell
import Quickshell.Io
import "../web-search"

ShellRoot {
    IpcHandler {
        target: "search-proof"
        function show(): void { window.visible = true }
        function search(query: string): int {
            window.visible = true
            searchPanel.item.inputText = query
            return searchPanel.item.matches.length
        }
        function lookup(query: string): void {
            window.visible = true
            searchPanel.item.inputText = "web: " + query
            searchPanel.item.lookup(query)
        }
        function result(): string {
            const panel = searchPanel.item
            return JSON.stringify({pending: panel.pending, error: panel.error, rows: panel.matches})
        }
        function hide(): void { window.visible = false }
        function quit(): void { Qt.quit() }
    }

    FloatingWindow {
        id: window
        title: "Browser-free search proof"
        implicitWidth: 540
        implicitHeight: 380
        visible: false
        Loader {
            id: searchPanel
            anchors.fill: parent
            anchors.margins: 12
            active: window.visible
            sourceComponent: LiveSearch {
                live: Quickshell.env("SEARCH_PROOF_LIVE") === "1"
                onDismissed: window.visible = false
                onOpenUrl: url => {
                    Quickshell.execDetached(["xdg-open", url])
                    window.visible = false
                }
            }
        }
    }
}
