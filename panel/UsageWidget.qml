pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import Quickshell.Io
import qs.Commons as Commons
import qs.Ui

BarWidget {
    id: root
    moduleName: "agentlean.usage"
    implicitWidth: trigger.implicitWidth
    implicitHeight: trigger.implicitHeight

    property bool opened: false
    property var snapshot: null
    property string error: ""
    readonly property string collectorPath: decodeURIComponent(
        Qt.resolvedUrl("collect.py").toString().replace(/^(file|qs):\/\//, ""))

    function refresh() {
        if (worker.running) return
        worker.running = true
        timeout.restart()
    }

    function open() {
        if (!bar) return
        opened = true
        refresh()
    }
    function close() { opened = false }

    Commons.ShellIpc {
        target: root.moduleName
        function open(): void { root.open() }
        function close(): void { root.close() }
        function status(): string {
            return JSON.stringify({opened: root.opened, snapshot: root.snapshot, error: root.error})
        }
    }

    Process {
        id: worker
        command: ["python3", "-B", root.collectorPath]
        stdout: StdioCollector {
            onStreamFinished: {
                timeout.stop()
                try {
                    root.snapshot = JSON.parse(text)
                    root.error = ""
                } catch (_) {
                    root.snapshot = null
                    root.error = "Usage data unavailable"
                }
            }
        }
    }
    Process {
        id: serviceAction
        property string unit: ""
        property string action: ""
        command: ["python3", "-B", root.collectorPath, action, unit]
        stdout: StdioCollector {
            onStreamFinished: {
                serviceAction.running = false
                try {
                    const result = JSON.parse(text)
                    root.error = result.error || ""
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
        id: timeout
        interval: 12000
        onTriggered: {
            worker.running = false
            root.snapshot = null
            root.error = "Usage data unavailable"
        }
    }
    Timer {
        interval: 5000
        repeat: true
        running: root.opened
        onTriggered: root.refresh()
    }

    BarIconButton {
        id: trigger
        anchors.fill: parent
        bar: root.bar
        slotSize: Commons.Style.bar.statusSlot
        text: "󰍛"
        tooltipText: "Agent-Lean Usage"
        Accessible.name: tooltipText
        onPressed: button => {
            if (button === Qt.LeftButton) root.opened ? root.close() : root.open()
        }
    }

    component UsageText: Text {
        color: Commons.Color.popups.text
        font.family: Commons.Style.font.family
        font.pixelSize: Commons.Style.font.body
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }

    PopupCard {
        id: popup
        anchorItem: trigger
        bar: root.bar
        owner: root
        open: root.opened
        contentWidth: fittedContentWidth(Commons.Style.space(396))
        // Size before anchoring so the popup stays on the screen after data arrives.
        contentHeight: cappedContentHeight(Commons.Style.space(510))

        ColumnLayout {
            anchors.fill: parent
            spacing: Commons.Style.space(10)

            Shortcut { sequence: "Escape"; enabled: root.opened; onActivated: root.close() }

            UsageText {
                text: "Agent-Lean Usage"
                font.pixelSize: Commons.Style.font.heading
            }

            Controls.ScrollView {
                id: scroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth
                Controls.ScrollBar.horizontal.policy: Controls.ScrollBar.AlwaysOff
                clip: true

                Column {
                    width: scroll.availableWidth
                    spacing: Commons.Style.space(12)

                    UsageText { visible: !root.snapshot; text: root.error || "Loading…" }

                    Column {
                        id: serviceSection
                        width: scroll.availableWidth
                        spacing: Commons.Style.space(4)
                        PanelSeparator { width: parent.width; foreground: Commons.Color.popups.text }
                        PanelSectionHeader {
                            text: "Optional services"
                            foreground: Commons.Color.popups.text
                        }
                        Repeater {
                            model: root.snapshot?.services?.data ?? []
                            delegate: RowLayout {
                                id: serviceRow
                                required property var modelData
                                width: serviceSection.width
                                spacing: Commons.Style.space(6)
                                UsageText {
                                    Layout.fillWidth: true
                                    text: modelData.name + " · " + modelData.state
                                        + (modelData.memory_mib === null ? "" : " · " + modelData.memory_mib + " MiB")
                                }
                                Controls.Switch {
                                    checked: serviceRow.modelData.active
                                    Accessible.name: serviceRow.modelData.name
                                    enabled: serviceRow.modelData.state !== "unavailable"
                                        && !serviceAction.running && !worker.running
                                    onClicked: {
                                        checked = Qt.binding(() => serviceRow.modelData.active)
                                        root.changeService(serviceRow.modelData.unit,
                                                           serviceRow.modelData.active ? "stop" : "start")
                                    }
                                }
                            }
                        }
                    }

                    Repeater {
                        model: root.snapshot ? [
                            ["System RAM", "memory"], ["App memory", "apps"],
                            ["Agent-Lean", "agents"], ["Desktop trims", "trims"],
                            ["Browser-Lean", "browser"]
                        ] : []
                        delegate: Column {
                            id: section
                            required property var modelData
                            width: scroll.availableWidth
                            spacing: Commons.Style.space(4)

                            PanelSeparator { width: section.width; foreground: Commons.Color.popups.text }
                            PanelSectionHeader {
                                text: section.modelData[0]
                                foreground: Commons.Color.popups.text
                            }
                            Repeater {
                                model: root.rows(section.modelData[1])
                                delegate: RowLayout {
                                    id: row
                                    required property var modelData
                                    width: section.width
                                    spacing: Commons.Style.space(8)
                                    UsageText { Layout.fillWidth: true; text: row.modelData[0] }
                                    UsageText {
                                        visible: text !== ""
                                        Layout.maximumWidth: row.width * 0.48
                                        Layout.alignment: Qt.AlignTop
                                        horizontalAlignment: Text.AlignRight
                                        text: row.modelData[1] || ""
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    function rows(key) {
        const section = snapshot?.[key]
        if (!section?.data) return [[section?.error || "Unavailable"]]
        const data = section.data
        switch (key) {
        case "memory":
            return [["Used", data.used_mib + " / " + data.total_mib + " MiB"],
                    ["Available", data.available_mib + " MiB"]]
        case "apps":
            return data.length ? data.map(app => [
                app.name + (app.focused ? " · Focused" : ""), app.mib + " MiB"
            ]) : [["No tracked apps"]]
        case "agents": {
            if (!data.length) return [["No agents detected"]]
            const agents = []
            for (const agent of data) {
                agents.push(
                    [agent.name, agent.pss_mib === null ? "Memory unavailable" : agent.pss_mib + " MiB PSS"],
                    [agent.sessions + " sessions · " + agent.gateways + " gateways"
                        + (agent.partial && agent.pss_mib !== null ? " · Partial memory" : "")]
                )
                if (agent.name === "codex") {
                    const mcp = agent.mcp
                    if (mcp) {
                        agents.push(
                            ["MCP servers running", String(mcp.running)],
                            ["MCP idle stops", String(mcp.idle_stops)],
                            ["Last idle stop", mcp.last_idle_stop
                                ? new Date(mcp.last_idle_stop * 1000).toLocaleString() : "None yet"]
                        )
                        if (mcp.reporting < agent.gateways)
                            agents.push(["MCP stats from " + mcp.reporting + " of " + agent.gateways + " gateways"])
                    } else if (agent.gateways) {
                        agents.push(["MCP stats unavailable for these gateways"])
                    }
                }
            }
            return agents
        }
        case "trims": {
            const events = [
                [data.truncated ? "Trims in recent log" : "Recorded trims", String(data.count)],
                ["Estimated RAM reclaimed", data.reclaimed_mib + " MiB"]
            ]
            if (data.latest) {
                events.push(["Last trim · " + data.latest.app, data.latest.reclaimed_mib + " MiB"],
                            [data.latest.time])
            }
            return events
        }
        case "browser":
            return [["Tabs asleep", data.asleep + " of " + data.total],
                    ["Updated " + new Date(data.updated_at * 1000).toLocaleTimeString()
                        + (data.stale ? " · Stale" : "")]]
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
