import QtQuick
import QtTest
import "../../web-search"

TestCase {
    name: "SearchProof"
    when: windowShown
    width: 540
    height: 320

    Search { id: panel; anchors.fill: parent }
    SignalSpy { id: handoff; target: panel; signalName: "openUrl" }
    SignalSpy { id: dismissed; target: panel; signalName: "dismissed" }
    SignalSpy { id: lookup; target: panel; signalName: "lookup" }

    function test_keyboard() {
        const input = findChild(panel, "query")
        const results = findChild(panel, "results")
        input.forceActiveFocus()
        keyClick(Qt.Key_Return)
        compare(handoff.count, 0)
        for (const key of "web: linux")
            keyClick(key)
        tryCompare(results, "count", 5)
        keyClick(Qt.Key_Down)
        keyClick(Qt.Key_Down)
        keyClick(Qt.Key_Up)
        compare(handoff.count, 0)
        keyClick(Qt.Key_Return)
        compare(handoff.count, 1)
        compare(handoff.signalArguments[0][0], "https://docs.kernel.org/admin-guide/blockdev/zram.html")
        input.text = "web: no such fixture"
        tryCompare(results, "count", 0)
        keyClick(Qt.Key_Return)
        compare(handoff.count, 1)
        keyClick(Qt.Key_Escape)
        compare(dismissed.count, 1)
    }

    function test_live_search() {
        panel.live = true
        panel.prefixRequired = false
        try {
            const input = findChild(panel, "query")
            input.forceActiveFocus()
            input.text = "MDN"
            compare(lookup.count, 0)
            const before = handoff.count
            keyClick(Qt.Key_Return)
            compare(lookup.count, 1)
            compare(lookup.signalArguments[0][0], "MDN")
            compare(handoff.count, before)
            panel.pending = true
            keyClick(Qt.Key_Return)
            compare(lookup.count, 1)
            panel.pending = false
            panel.completedTerm = "MDN"
            panel.webRows = [{ title: "MDN", source: "developer.mozilla.org", url: "https://developer.mozilla.org/" }]
            keyClick(Qt.Key_Return)
            compare(handoff.count, before + 1)
            input.text = "web: another query"
            keyClick(Qt.Key_Return)
            compare(lookup.count, 2)
            compare(handoff.count, before + 1)
        } finally {
            panel.live = false
            panel.prefixRequired = true
            panel.inputText = ""
        }
    }

    function test_pasted_link_does_not_search() {
        panel.directLinks = true
        panel.live = true
        panel.prefixRequired = false
        try {
            const input = findChild(panel, "query")
            input.forceActiveFocus()
            lookup.clear()
            handoff.clear()
            input.text = "https://example.org/article"
            compare(panel.selectedUrl, input.text)
            keyClick(Qt.Key_Return)
            compare(handoff.count, 1)
            input.text = "https://user@example.org/article"
            keyClick(Qt.Key_Return)
            compare(handoff.count, 1)
            compare(lookup.count, 0)
        } finally {
            panel.directLinks = false
            panel.live = false
            panel.prefixRequired = true
            panel.inputText = ""
        }
    }
}
