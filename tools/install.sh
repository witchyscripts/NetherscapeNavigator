#!/usr/bin/env bash
# Install Netherscape Navigator: copy the addon into WoW and set up the background
# server + tray icon as systemd user services that start with your graphical session.
#
#   tools/install.sh               # WoW in the default Lutris/Battle.net prefix
#   NETHERSCAPE_WOW_DIR=/path/to/World\ of\ Warcraft/_forever_ tools/install.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WOW_DIR="${NETHERSCAPE_WOW_DIR:-$HOME/Games/battlenet/drive_c/Program Files (x86)/World of Warcraft/_forever_}"
ADDONS="$WOW_DIR/Interface/AddOns"
UNITS="$HOME/.config/systemd/user"

if [[ ! -d "$ADDONS" ]]; then
    echo "Can't find WoW's AddOns folder at: $ADDONS" >&2
    echo "Set NETHERSCAPE_WOW_DIR to your _forever_ folder and run again." >&2
    exit 1
fi

echo "Installing the addon into $ADDONS"
rm -rf "$ADDONS/NetherscapeNavigator"
cp -r "$REPO/addon/NetherscapeNavigator" "$ADDONS/"

echo "Writing systemd user services to $UNITS"
mkdir -p "$UNITS"
ENV_LINE=""
[[ -n "${NETHERSCAPE_WOW_DIR:-}" ]] && ENV_LINE="Environment=\"NETHERSCAPE_WOW_DIR=$NETHERSCAPE_WOW_DIR\""

cat > "$UNITS/netherscape-navigator.service" <<EOF
[Unit]
Description=Netherscape Navigator: screen reader and web map (http://127.0.0.1:8777/)
PartOf=graphical-session.target
After=graphical-session.target

[Service]
WorkingDirectory=$REPO
ExecStart=/usr/bin/python3 $REPO/mapview.py
$ENV_LINE
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
EOF

cat > "$UNITS/netherscape-navigator-tray.service" <<EOF
[Unit]
Description=Netherscape Navigator tray icon
PartOf=graphical-session.target
After=graphical-session.target netherscape-navigator.service

[Service]
ExecStart=/usr/bin/python3 $REPO/tray/tray.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now netherscape-navigator.service netherscape-navigator-tray.service
echo
echo "Done. Open http://127.0.0.1:8777/ and restart WoW (a full restart, not /reload)."
