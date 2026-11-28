# app-sleep

Trims the memory of apps you are not using, without closing or freezing them. For Hyprland (tested on Omarchy), cgroups v2 and zram. Early version, tested on one 7.2 GiB machine.

An app is trimmed (`memory.reclaim`) once it has had no focus for 5 minutes, plays and records no sound, stays under 5% CPU and 512 KiB/s disk, and uses at least 200 MiB. Visible but unfocused windows count too.

## Use

Needs Python 3, `hyprctl` and `pactl`.

```bash
python3 app_sleep.py
```

That is a dry run. Add `--live` to trim. `--selftest` checks the rules.

To run it as a service, adjust the path in `app-sleep.service` (it expects `~/Documents/omarchy/app-sleep`), then:

```bash
systemctl --user enable --now "$PWD/app-sleep.service"
```

## Results and limits

See [RESULTS.md](RESULTS.md). Gains are modest and shrink when you use the app again. An app waiting on the network can look idle and may respond slowly afterwards.

## License

GPL-3.0-only. See [LICENSE](LICENSE).
