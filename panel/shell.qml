pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io

ShellRoot {
    id: root
    property var snapshot: null
    property string error: ""
    readonly property url collectorFile: Qt.resolvedUrl("collect.py")
    readonly property string uiFont: "Liberation Sans"

    component UsageText: Text {
        color: "#ffffff"
        font.family: root.uiFont
        font.pixelSize: 13
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }

    function refresh() {
        if (!collector.running) {
            error = ""
            collector.running = true
            deadline.restart()
        }
    }

    Process {
        id: collector
        command: ["python3", "-B", decodeURIComponent(root.collectorFile.toString().replace(/^file:\/\//, ""))]
        stdout: StdioCollector {
            onStreamFinished: {
                deadline.stop()
                try {
                    root.snapshot = JSON.parse(text)
                } catch (_) {
                    root.snapshot = null
                    root.error = "Usage data unavailable"
                }
            }
        }
        stderr: StdioCollector {
            onStreamFinished: if (text.trim()) console.warn(text.trim())
        }
    }

    Process {
        id: serviceAction
        property string unit: ""
        property string action: ""
        command: ["python3", "-B", decodeURIComponent(root.collectorFile.toString().replace(/^file:\/\//, "")), action, unit]
        stdout: StdioCollector {
            onStreamFinished: {
                serviceAction.running = false
                try {
                    const result = JSON.parse(text)
                    if (result.error) root.error = result.error
                    root.refresh()
                } catch (_) {
                    root.error = "Service action failed"
                }
            }
        }
        stderr: StdioCollector {
            onStreamFinished: if (text.trim()) console.warn(text.trim())
        }
    }

    Timer {
        id: deadline
        interval: 12000
        onTriggered: {
            collector.running = false
            root.snapshot = null
            root.error = "Usage data unavailable"
        }
    }

    Timer {
        interval: 5000
        repeat: true
        running: popup.visible
        onTriggered: root.refresh()
    }

    IpcHandler {
        target: "usage"
        function open(): void { popup.visible = true }
        function close(): void { popup.visible = false }
        function status(): string {
            return JSON.stringify({visible: popup.visible, data: root.snapshot, error: root.error})
        }
        function quit(): void { Qt.quit() }
    }

    PanelWindow {
        id: panel
        anchors { top: true; right: true }
        margins { top: 4; right: 12 }
        exclusionMode: ExclusionMode.Normal
        exclusiveZone: 0
        implicitWidth: trigger.implicitWidth
        implicitHeight: trigger.implicitHeight
        color: "transparent"

        Button {
            id: trigger
            anchors.fill: parent
            text: "Usage"
            checked: popup.visible
            leftPadding: 12
            rightPadding: 12
            implicitHeight: 28
            contentItem: UsageText {
                text: trigger.text
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
            background: Rectangle {
                radius: 6
                color: trigger.down || trigger.checked ? "#344857"
                    : trigger.hovered ? "#293946" : "#1b2731"
                border.color: trigger.visualFocus ? "#ffffff" : "#415362"
            }
            onClicked: popup.visible = !popup.visible
        }

        HyprlandFocusGrab {
            windows: [panel, popup]
            active: popup.visible
            onCleared: popup.visible = false
        }

        PopupWindow {
            id: popup
            anchor.window: panel
            anchor.rect.y: panel.height + 6
            anchor.rect.x: panel.width - implicitWidth
            implicitWidth: Math.min(396, (panel.screen?.width ?? 420) - 24)
            implicitHeight: Math.min(body.implicitHeight + 36, (panel.screen?.height ?? 640) - 100)
            onVisibleChanged: {
                if (visible) root.refresh()
            }

            Rectangle {
                anchors.fill: parent
                color: "#162029"
                border.color: "#384750"
            }

            ScrollView {
                anchors.fill: parent
                anchors.margins: 18
                contentWidth: availableWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                clip: true

                Column {
                    id: body
                    width: popup.implicitWidth - 36
                    spacing: 14

                    UsageText {
                        width: body.width
                        text: "Agent-Lean Usage"
                        font.pixelSize: 22
                        font.bold: true
                    }
                    UsageText {
                        visible: !root.snapshot
                        text: root.error || "Loading…"
                    }

                    Rectangle {
                        id: memoryCard
                        readonly property var memory: root.snapshot?.memory?.data
                        visible: !!root.snapshot
                        width: body.width
                        height: memoryDetails.implicitHeight + 24
                        radius: 8
                        color: "#243440"

                        Column {
                            id: memoryDetails
                            x: 12
                            y: 12
                            width: parent.width - 24
                            spacing: 6

                            UsageText { text: "System RAM"; font.bold: true }
                            UsageText {
                                width: memoryDetails.width
                                text: memoryCard.memory
                                    ? memoryCard.memory.used_mib + " / " + memoryCard.memory.total_mib + " MiB used"
                                    : root.snapshot?.memory?.error || "Unavailable"
                                font.pixelSize: memoryCard.memory ? 20 : 13
                            }
                            Rectangle {
                                id: meter
                                visible: !!memoryCard.memory
                                width: memoryDetails.width
                                height: 5
                                radius: 2
                                color: "#4a5d6c"
                                Rectangle {
                                    width: meter.width * Math.max(0, Math.min(1,
                                        (memoryCard.memory?.used_mib ?? 0) / (memoryCard.memory?.total_mib || 1)))
                                    height: meter.height
                                    radius: meter.radius
                                    color: "#b4d7e8"
                                }
                            }
                            UsageText {
                                visible: !!memoryCard.memory
                                text: memoryCard.memory ? memoryCard.memory.available_mib + " MiB available" : ""
                            }
                        }
                    }

                    Rectangle {
                        id: servicesCard
                        visible: !!root.snapshot
                        width: body.width
                        height: servicesColumn.implicitHeight + 24
                        radius: 8
                        color: "#1e2b35"
                        border.color: "#344552"

                        Column {
                            id: servicesColumn
                            x: 12
                            y: 12
                            width: parent.width - 24
                            spacing: 8

                            UsageText { text: "Optional services"; font.pixelSize: 15; font.bold: true }
                            Rectangle { width: servicesColumn.width; height: 1; color: "#344552" }
                            Repeater {
                                model: root.snapshot?.services?.data ?? []
                                delegate: RowLayout {
                                    required property var modelData
                                    width: servicesColumn.width
                                    spacing: 6

                                    UsageText {
                                        Layout.fillWidth: true
                                        text: modelData.name + " · " + modelData.state
                                            + (modelData.memory_mib === null ? "" : " · " + modelData.memory_mib + " MiB")
                                    }
                                    Button {
                                        text: "Start"
                                        enabled: !modelData.active && !serviceAction.running
                                        onClicked: root.changeService(modelData.unit, "start")
                                    }
                                    Button {
                                        text: "Stop"
                                        enabled: modelData.active && !serviceAction.running
                                        onClicked: root.changeService(modelData.unit, "stop")
                                    }
                                }
                            }
                        }
                    }

                    Repeater {
                        model: root.snapshot ? [
                            ["App memory", "apps"],
                            ["Agent-Lean", "agents"], ["Desktop trims", "trims"],
                            ["Browser-Lean", "browser"]
                        ] : []
                        delegate: Rectangle {
                            id: card
                            required property var modelData
                            width: body.width
                            height: sectionContents.implicitHeight + 24
                            radius: 8
                            color: "#1e2b35"
                            border.color: "#344552"

                            Column {
                                id: sectionContents
                                x: 12
                                y: 12
                                width: card.width - 24
                                spacing: 8

                                UsageText {
                                    width: sectionContents.width
                                    text: card.modelData[0]
                                    font.pixelSize: 15
                                    font.bold: true
                                }
                                Rectangle { width: sectionContents.width; height: 1; color: "#344552" }
                                Repeater {
                                    model: root.rows(card.modelData[1])
                                    delegate: Column {
                                        id: metric
                                        required property var modelData
                                        width: sectionContents.width
                                        spacing: 3

                                        RowLayout {
                                            width: metric.width
                                            spacing: 12
                                            UsageText {
                                                Layout.fillWidth: true
                                                text: metric.modelData.label
                                            }
                                            UsageText {
                                                visible: !!metric.modelData.value
                                                Layout.maximumWidth: metric.width * 0.46
                                                Layout.alignment: Qt.AlignTop
                                                text: metric.modelData.value || ""
                                                horizontalAlignment: Text.AlignRight
                                                font.bold: true
                                            }
                                        }
                                        UsageText {
                                            width: metric.width
                                            visible: !!metric.modelData.detail
                                            text: metric.modelData.detail || ""
                                            font.pixelSize: 12
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            Shortcut { sequence: "Escape"; onActivated: popup.visible = false }
        }
    }

    function rows(key) {
        const section = snapshot[key]
        if (!section?.data) return [{label: section?.error || "Unavailable"}]
        const data = section.data
        switch (key) {
        case "apps":
            return data.length ? data.map(app => ({
                label: app.name + (app.focused ? " · Focused" : ""), value: app.mib + " MiB"
            })) : [{label: "No tracked apps"}]
        case "agents":
            if (!data.length) return [{label: "No agents detected"}]
            const agents = []
            for (const agent of data) {
                agents.push({
                    label: agent.name === "codex" ? "Codex" : agent.name === "claude" ? "Claude" : agent.name,
                    value: agent.pss_mib === null ? "Memory unavailable" : agent.pss_mib + " MiB PSS",
                    detail: agent.sessions + " sessions · " + agent.gateways + " gateways"
                        + (agent.pss_mib !== null && agent.partial ? " · Partial memory" : "")
                })
                const mcp = agent.mcp
                if (mcp) {
                    agents.push(
                        {label: "MCP servers running", value: String(mcp.running)},
                        {label: "MCP idle stops", value: String(mcp.idle_stops)},
                        {label: "Last idle stop", value: mcp.last_idle_stop
                            ? new Date(mcp.last_idle_stop * 1000).toLocaleString() : "None yet"}
                    )
                    if (mcp.reporting < agent.gateways)
                        agents.push({label: "MCP stats from " + mcp.reporting + " of " + agent.gateways + " gateways"})
                } else if (agent.name === "codex" && agent.gateways) {
                    agents.push({label: "MCP stats unavailable for these gateways"})
                }
            }
            return agents
        case "trims":
            const events = [
                {label: data.truncated ? "Trims in recent log" : "Recorded trims", value: String(data.count)},
                {label: "Estimated RAM reclaimed", value: data.reclaimed_mib + " MiB"}
            ]
            if (data.latest) events.push({
                label: "Last trim · " + data.latest.app, value: data.latest.reclaimed_mib + " MiB",
                detail: data.latest.time
            })
            return events
        case "browser":
            return [{
                label: "Tabs asleep", value: data.asleep + " of " + data.total,
                detail: "Updated " + new Date(data.updated_at * 1000).toLocaleTimeString()
                    + (data.stale ? " · Stale" : "")
            }]
        }
        return []
    }

    function changeService(unit, action) {
        if (serviceAction.running) return
        serviceAction.unit = unit
        serviceAction.action = action
        serviceAction.running = true
    }
}
