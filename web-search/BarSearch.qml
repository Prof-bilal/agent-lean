import QtQuick
import Quickshell
import qs.Ui

BarWidget {
    id: root
    moduleName: "agentlean.web-search"
    implicitWidth: button.implicitWidth
    implicitHeight: button.implicitHeight

    BarIconButton {
        id: button
        anchors.fill: parent
        bar: root.bar
        tooltipText: "Web Search"
        Accessible.name: "Web Search"
        Accessible.role: Accessible.Button
        iconComponent: SearchGlyph { color: button.foreground }
        onPressed: key => {
            if (key === Qt.LeftButton)
                Quickshell.execDetached(["omarchy-shell", "shell", "toggle", root.moduleName])
        }
    }
}
