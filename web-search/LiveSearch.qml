import Quickshell.Io

Search {
    id: panel
    live: true
    onLookup: term => {
        if (!live || pending || term.length > 256) return
        pending = true
        fetch.term = term
        fetch.command = ["curl", "--disable", "--fail", "--silent", "--show-error",
            "--max-time", "4", "--max-filesize", "131072", "--get", "--data-urlencode",
            "q=" + term, "https://api.mwmbl.org/api/v2/search/"]
        fetch.running = true
    }
    Process {
        id: fetch
        property string term
        stdout: StdioCollector { id: response }
        stderr: StdioCollector { id: diagnostic }
        onExited: code => {
            panel.error = ""
            panel.webRows = []
            panel.completedTerm = term
            try {
                if (code !== 0) throw new Error("curl exit " + code + " " + diagnostic.text.trim())
                const rows = JSON.parse(response.text).results
                const matches = []
                for (const row of rows) {
                    const url = typeof row.url === "string" && /^https?:\/\/([a-z0-9.-]+)(?:[/?#]|$)/i.exec(row.url)
                    if (!url || /[\s\\\u0000-\u001f\u007f]/.test(row.url) || typeof row.title !== "string") continue
                    matches.push({ url: row.url, title: row.title.slice(0, 200), source: url[1],
                        snippet: typeof row.content === "string" ? row.content.slice(0, 300) : "" })
                    if (matches.length === 5) break
                }
                panel.webRows = matches
            } catch (failure) {
                console.warn("Search proof: " + failure.message)
                panel.error = "Search failed. Press Enter to retry."
            }
            panel.pending = false
        }
    }
}
