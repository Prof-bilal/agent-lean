#!/usr/bin/env bash
set -euo pipefail
umask 077

src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
id=agentlean.web-search
data=${XDG_DATA_HOME:-"$HOME/.local/share"}/agentlean-web-search
plugins=${XDG_CONFIG_HOME:-"$HOME/.config"}/omarchy/plugins
applications=${XDG_DATA_HOME:-"$HOME/.local/share"}/applications
desktop=$applications/agentlean-web-search.desktop

enabled() {
  jq -e --arg id "$id" '.. | objects | select(.id? == $id and .enabled == true)' >/dev/null <<< "$1"
}

find_plugin() {
  local manifest
  for manifest in "$plugins"/*/manifest.json; do
    [[ -f $manifest ]] || continue
    if jq -e --arg id "$id" '.id == $id' "$manifest" >/dev/null; then
      dirname -- "$manifest"
    fi
  done
}

registered() {
  local attempt catalog
  for attempt in {1..30}; do
    if catalog=$(omarchy-shell shell listPlugins) &&
       jq -e --arg id "$id" '.. | objects | select(.id? == $id)' >/dev/null <<< "$catalog"; then
      return 0
    fi
    sleep .25
  done
  return 1
}

restore() {
  local backup=$1 previous
  if [[ -f $backup/previous-path ]]; then
    previous=$(<"$backup/previous-path")
    [[ $(dirname -- "$previous") == "$plugins" && -e $backup/plugin && ! -e $previous && ! -L $previous ]]
    mv -- "$backup/plugin" "$previous"
  fi
  if [[ -e $backup/desktop || -L $backup/desktop ]]; then
    [[ ! -e $desktop && ! -L $desktop ]]
    mv -- "$backup/desktop" "$desktop"
  fi
  omarchy-shell shell rescanPlugins
  if [[ -f $backup/enabled ]]; then
    registered
    omarchy plugin enable "$id"
  fi
}

case ${1:-install} in
  disable) exec omarchy plugin disable "$id" ;;
  rollback)
    backup=$(realpath -e -- "${2:?Pass the backup path printed by install}")
    [[ $(dirname -- "$backup") == "$data" && -f $backup/install-path && ! -e $backup/displaced ]]
    exec 9>"$data/install.lock"
    flock -n 9
    current=$(find_plugin)
    [[ $current == "$(<"$backup/install-path")" ]]
    omarchy plugin disable "$id"
    mkdir -- "$backup/displaced"
    mv -- "$current" "$backup/displaced/plugin"
    if [[ -e $desktop || -L $desktop ]]; then mv -- "$desktop" "$backup/displaced/desktop"; fi
    restore "$backup"
    printf 'Rolled back Web Search. Removed release saved in %s\n' "$backup/displaced"
    exit ;;
  install) ;;
  *) printf 'Usage: bash %s [install|disable|rollback BACKUP]\n' "$0" >&2; exit 2 ;;
esac

for dependency in curl jq omarchy omarchy-shell uv xdg-open; do
  command -v "$dependency" >/dev/null || { printf 'Install %s first.\n' "$dependency" >&2; exit 1; }
done

catalog=$(omarchy-shell shell listPlugins)
omarchy plugin validate "$src"
mkdir -p -- "$plugins" "$applications" "$data/releases"
exec 9>"$data/install.lock"
flock -n 9
current=$(find_plugin)
[[ $current != *$'\n'* ]] || { printf 'More than one Web Search plugin is installed.\n' >&2; exit 1; }
version=$(jq -r .version "$src/manifest.json")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
release=$data/releases/$version
target=$plugins/agentlean-web-search-v$version
if [[ $current == "$target" ]] && cmp -s "$src/Overlay.qml" "$target/Overlay.qml" &&
   cmp -s "$src/BarSearch.qml" "$target/BarSearch.qml" && cmp -s "$src/SearchGlyph.qml" "$target/SearchGlyph.qml" &&
   cmp -s "$src/Search.qml" "$target/Search.qml" && cmp -s "$src/LiveSearch.qml" "$target/LiveSearch.qml" &&
   cmp -s "$src/manifest.json" "$target/manifest.json" && cmp -s "$src/helper.py" "$release/helper.py" &&
   cmp -s "$src/uv.lock" "$release/uv.lock" && cmp -s "$src/agentlean-web-search.desktop" "$desktop"; then
  if ! "$release/venv/bin/python" -c 'import trafilatura'; then
    UV_PROJECT_ENVIRONMENT="$release/venv" uv sync --project "$release" --locked --no-dev --no-managed-python --python /usr/bin/python3
    "$release/venv/bin/python" -c 'import trafilatura'
  fi
  if ! enabled "$catalog"; then omarchy plugin enable "$id"; fi
  printf 'Web Search %s is already installed.\n' "$version"
  exit
fi
[[ ! -e $target && ! -L $target ]] || { printf 'Release path already exists. Roll back before reinstalling.\n' >&2; exit 1; }
if [[ -z $current && ( -e $desktop || -L $desktop ) ]]; then
  printf 'The launcher path is already in use.\n' >&2
  exit 1
fi

mkdir -p -- "$release"
install -m 644 -- "$src"/{helper.py,pyproject.toml,uv.lock} "$release/"
UV_PROJECT_ENVIRONMENT="$release/venv" uv sync --project "$release" --locked --no-dev --no-managed-python --python /usr/bin/python3
"$release/venv/bin/python" -c 'import trafilatura'
backup=$(mktemp -d "$data/backup.XXXXXX")
stage=$(mktemp -d "$(dirname -- "$plugins")/.agentlean-web-search.XXXXXX")
install -m 644 -- "$src"/{manifest.json,Overlay.qml,Search.qml,LiveSearch.qml,BarSearch.qml,SearchGlyph.qml} "$stage/"
printf '%s\n' "$target" > "$backup/install-path"
if enabled "$catalog"; then touch "$backup/enabled"; fi
if [[ -n $current ]]; then
  omarchy-shell shell hide "$id"
  # Drop the old standalone enable record before the overlay moves onto the bar.
  if [[ -f $backup/enabled ]] &&
     ! jq -e '.kinds | index("bar-widget") != null' "$current/manifest.json" >/dev/null &&
     jq -e '.kinds | index("bar-widget") != null' "$src/manifest.json" >/dev/null; then
    omarchy plugin disable "$id"
  fi
  printf '%s\n' "$current" > "$backup/previous-path"
  mv -- "$current" "$backup/plugin"
fi
if [[ -e $desktop || -L $desktop ]]; then mv -- "$desktop" "$backup/desktop"; fi

printf 'Rollback backup: %s\n' "$backup"
if mv -- "$stage" "$target" &&
   install -m 644 -- "$src/agentlean-web-search.desktop" "$desktop" &&
   omarchy-shell shell rescanPlugins && registered && omarchy plugin enable "$id"; then
  printf 'Web Search %s is ready. Open it from the Omarchy app launcher.\n' "$version"
else
  omarchy plugin disable "$id" || true
  if [[ -e $target ]]; then mv -- "$target" "$backup/failed-plugin"; fi
  if [[ -e $desktop ]]; then mv -- "$desktop" "$backup/failed-desktop"; fi
  restore "$backup"
  printf 'Installation failed and the previous setup was restored.\n' >&2
  exit 1
fi
