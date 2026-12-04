# Usage panel

## Omarchy bar

Install from the repository root on Omarchy with its Quickshell bar and Python 3.11+.

```sh
omarchy plugin validate panel
usage_plugin="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/plugins/agentlean-usage"
install -d "$usage_plugin"
install -m 644 panel/manifest.json panel/UsageWidget.qml "$usage_plugin/"
ln -s "$(realpath panel/collect.py)" "$usage_plugin/collect.py"
omarchy-shell shell rescanPlugins
omarchy plugin enable agentlean.usage --section right --before omarchy.network
```

Click the memory-chip icon beside the network indicator. The popup follows Omarchy's active theme. If Omarchy keeps an older QML entry cached after an update, use `omarchy restart shell`. To disable the widget, run `omarchy plugin disable agentlean.usage`.

## Standalone Hyprland panel

Run from the repository root with Python 3.11+, `hyprctl`, and Quickshell 0.3+.

```sh
qs -p panel/shell.qml
```

Click **Usage** near the top-right of the screen. The standalone widget reserves no screen space. If another bar reserves the top edge, the compositor can place Usage below it. To start it with Hyprland, add an `exec-once` line using the absolute path to `panel/shell.qml`. The popover refreshes every five seconds while open. `python3 -B panel/collect.py` prints the same data as JSON.

- **System RAM** uses Linux's available-memory estimate. **App memory** lists the windowed app groups recognized by app-sleep using their cgroup memory. Shared app groups can appear under several names, so the rows should not be summed.
- **Agent-Lean** shows detected Claude and Codex processes and Agent-Lean MCP gateways, with proportional resident memory (PSS) for their process trees. Unreadable process measurements are marked partial.
  Updated Codex-Lean gateways also report running MCP servers, idle stops, and the last stop time. Counts cover the currently reporting gateways since they started. Start a new Codex session after updating to pick up the new gateway.
- **Desktop trims** uses the latest 1 MiB of `desktop/trim.log`. It sums observed drops in cgroup memory right after live trims. Pages can return when apps are used again, and this estimate can include cache or pages moved to swap.
- **Optional services** provides start/stop buttons for MongoDB, Docker, and containerd. It never changes boot enablement and never accepts arbitrary service names. Stopping MongoDB disconnects database clients; stopping Docker can stop containers. Service memory comes from the systemd cgroup when readable.

## Optional Browser-Lean counts

1. Reload the unpacked Browser-Lean extension and copy its ID from the browser's Extensions page.
2. Register the native host for Chromium using the command below. Use `chrome` in place of `chromium` for Google Chrome.
3. Open the Browser-Lean popup, click **Share tab counts with Usage panel**, and allow the permission.

```sh
python3 -B panel/browser_host.py --register chromium EXTENSION_ID
```

The host receives only total and discarded tab counts. It updates the local snapshot about once a minute while the browser is running. The panel marks it stale after three minutes. With multiple reporting profiles, the snapshot shows the most recent report. To stop sharing, revoke the extension's native messaging permission or remove the registration file printed by the command. See [Chrome's native messaging documentation](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging) for host registration details.

Run panel tests with `python3 -B -m unittest discover -s panel`.
