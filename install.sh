#!/usr/bin/env bash
#
# install.sh - production installer for HomeMenu on Raspberry Pi.
#
# What it does:
#   1. apt-get installs every package HomeMenu can use (groups below)
#   2. copies homemenu.py to ~/.local/share/homemenu/
#   3. adds HomeMenu to the Pi menu and starts it at login (the app's own
#      --install, pointed at the installed copy)
#   4. sets up the 4D HAT backlight: "pwmbl" in /etc/modules plus a udev
#      rule so the brightness file is group-writable ("video")
#   5. verifies the install and prints a feature/tool report
#
# On boards with little RAM (< 700 MB) the autostart entry is rewritten to
# run with HOMEMENU_MAX_TRACKS=2000 (a smaller music-library scan).
#
# Usage:
#   ./install.sh             plan, confirm, install
#   ./install.sh --yes       install without asking
#   ./install.sh --lean      skip heavy extras (LibreOffice)
#   ./install.sh --dry-run   print the plan, change nothing
#   ./install.sh --uninstall remove the app files (keeps system packages)
#   ./install.sh --help
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/homemenu.py"

# ------------------------------------------------------------- package groups
PKG_CORE=(python3-tk python3-pil mpv xdotool wmctrl ffmpeg)
PKG_SYSTEM=(wpasupplicant network-manager bluez udisks2 rfkill
            x11-utils xinput x11-xauth-utils)
PKG_DOCS=(poppler-utils)
PKG_TV=(openbox lxsession dbus)
PKG_FILES=(pcmanfm)
PKG_HEAVY=(libreoffice-writer libreoffice-calc libreoffice-impress)
TERM_CANDIDATES=(lxterminal xterm)          # first one that exists is used
BROWSER_CANDIDATES=(chromium-browser chromium)

INSTALL_DIR_NAME=".local/share/homemenu"

DRY=0; YES=0; LEAN=0; UNINSTALL=0
for arg in "$@"; do
    case "$arg" in
        --dry-run)   DRY=1 ;;
        --yes|-y)    YES=1 ;;
        --lean)      LEAN=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --help|-h)
            sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "unknown option: $arg (see --help)" >&2; exit 1 ;;
    esac
done

[ -f "$SRC" ] || { echo "homemenu.py not found next to install.sh ($HERE)" >&2; exit 1; }

# ------------------------------------------------------------- user & sudo
if [ "$(id -u)" = 0 ]; then
    REAL_USER="${SUDO_USER:-}"
    [ -z "$REAL_USER" ] && REAL_USER="$(logname 2>/dev/null || true)"
    [ -z "$REAL_USER" ] && REAL_USER="root"
    REAL_HOME="$(getent passwd "$REAL_USER" | cut -d: -f6)"
    [ -n "$REAL_HOME" ] || REAL_HOME="/root"
    SUDO=""
else
    REAL_USER="$(id -un)"
    REAL_HOME="$HOME"
    SUDO="sudo"
fi

as_user() {   # run a command as the login user (needed when started via sudo)
    if [ -n "$SUDO" ] && [ "$REAL_USER" != "$(id -un)" ]; then
        "$SUDO" -u "$REAL_USER" env HOME="$REAL_HOME" "$@"
    else
        "$@"
    fi
}

run() {       # run, or just print it in --dry-run mode (drops an empty sudo)
    if [ "$DRY" = 1 ]; then
        printf '  + %s\n' "$*"
    else
        local args=() a
        for a in "$@"; do [ -n "$a" ] && args+=("$a"); done
        "${args[@]}"
    fi
}

pick_pkg() {  # echo the first package that exists in apt, or nothing
    local p
    for p in "$@"; do
        apt-cache show "$p" >/dev/null 2>&1 && { echo "$p"; return 0; }
    done
    return 1
}

# ------------------------------------------------------------- environment
ARCH="$(uname -m)"
RAM_KB="$(awk '/^MemTotal/{print $2}' /proc/meminfo 2>/dev/null || echo 0)"
RAM_MB=$((RAM_KB / 1024))

term_pkg=""; browser_pkg=""
if [ "$DRY" = 0 ]; then
    command -v apt-get >/dev/null 2>&1 || {
        echo "install.sh needs apt-get (Raspberry Pi OS / Debian)." >&2; exit 1; }
    term_pkg="$(pick_pkg "${TERM_CANDIDATES[@]}")" || true
    browser_pkg="$(pick_pkg "${BROWSER_CANDIDATES[@]}")" || true
    [ -n "$term_pkg" ] || echo "note: no terminal package found (Terminal app will not start)"
    [ -n "$browser_pkg" ] || echo "note: no browser package found (Browser app will not start)"
else
    term_pkg="lxterminal (or xterm)"; browser_pkg="chromium-browser (or chromium)"
fi

desktop_files() {  # the .desktop files the app's --install may have written
    local dh="${XDG_DATA_HOME:-$REAL_HOME/.local/share}"
    local ch="${XDG_CONFIG_HOME:-$REAL_HOME/.config}"
    printf '%s\n' \
        "$dh/applications/homemenu.desktop" \
        "$REAL_HOME/.local/share/applications/homemenu.desktop" \
        "$ch/autostart/homemenu.desktop" \
        "$REAL_HOME/.config/autostart/homemenu.desktop"
}

# ------------------------------------------------------------- uninstall
if [ "$UNINSTALL" = 1 ]; then
    while read -r f; do
        if [ "$DRY" = 1 ]; then printf '  - %s\n' "$f"; else rm -f "$f"; fi
    done < <(desktop_files)
    if [ "$DRY" = 0 ]; then rm -rf "$REAL_HOME/$INSTALL_DIR_NAME"; fi
    echo "Removed the app files. System packages, the pwmbl module and the"
    echo "udev rule were kept (remove them by hand if you want)."
    exit 0
fi

# ------------------------------------------------------------- plan
echo "HomeMenu production installer"
echo "  target user : $REAL_USER (home $REAL_HOME)"
echo "  architecture: $ARCH$([ "$ARCH" = armv6l ] || [ "$ARCH" = armv7l ] && echo "  (32-bit - expected for the 4D display drivers)")"
echo "  memory      : ${RAM_MB} MB"
if [ "$RAM_MB" -gt 0 ] && [ "$RAM_MB" -lt 700 ]; then
    echo "  LOW RAM     : autostart will run with HOMEMENU_MAX_TRACKS=2000"
    echo "                (smaller music scan; Chromium/LibreOffice stay heavy)"
fi
echo "Packages:"
echo "  core   : ${PKG_CORE[*]}"
echo "  system : ${PKG_SYSTEM[*]}"
echo "  docs   : ${PKG_DOCS[*]}"
echo "  tv-out : ${PKG_TV[*]}"
echo "  files  : ${PKG_FILES[*]}"
echo "  terminal: $term_pkg"
echo "  browser : $browser_pkg"
if [ "$LEAN" = 0 ]; then
    echo "  heavy  : ${PKG_HEAVY[*]} (--no-install-recommends)"
else
    echo "  heavy  : skipped (--lean)"
fi
echo "Then:"
echo "  + copy homemenu.py to ~/$INSTALL_DIR_NAME/"
echo "  + menu entry + autostart (homemenu.py --install)"
echo "  + pwmbl in /etc/modules, udev rule 99-backlight.rules,"
echo "    brightness files made group-writable"
echo "  + verify tkinter/PIL and report every tool the app can use"

if [ "$DRY" = 0 ] && [ "$YES" = 0 ]; then
    if [ ! -t 0 ]; then echo "not a terminal - rerun with --yes" >&2; exit 1; fi
    printf 'Proceed? [y/N] '
    read -r ans
    case "$ans" in y|Y|yes) ;; *) echo "aborted."; exit 0 ;; esac
fi
[ "$DRY" = 1 ] && { echo "(dry run - nothing changed)"; exit 0; }

# ------------------------------------------------------------- packages
run "$SUDO" apt-get update
ALL=("${PKG_CORE[@]}" "${PKG_SYSTEM[@]}" "${PKG_DOCS[@]}" "${PKG_TV[@]}" "${PKG_FILES[@]}")
[ -n "$term_pkg" ] && ALL+=("$term_pkg")
[ -n "$browser_pkg" ] && ALL+=("$browser_pkg")
run "$SUDO" apt-get install -y "${ALL[@]}"
if [ "$LEAN" = 0 ]; then
    run "$SUDO" apt-get install -y --no-install-recommends "${PKG_HEAVY[@]}"
fi

# ------------------------------------------------------------- the app itself
mkdir -p "$REAL_HOME/$INSTALL_DIR_NAME"
cp "$SRC" "$REAL_HOME/$INSTALL_DIR_NAME/homemenu.py"
as_user python3 "$REAL_HOME/$INSTALL_DIR_NAME/homemenu.py" --install

# low-RAM tuning: cap the music scan through the autostart/menu entries
if [ "$RAM_MB" -gt 0 ] && [ "$RAM_MB" -lt 700 ]; then
    while read -r f; do
        [ -f "$f" ] && ! grep -q HOMEMENU_MAX_TRACKS "$f" && \
            sed -i 's|^Exec=|Exec=env HOMEMENU_MAX_TRACKS=2000 |' "$f"
    done < <(desktop_files)
fi

# ------------------------------------------------------------- backlight hardware
if [ ! -f /etc/udev/rules.d/99-backlight.rules ]; then
    run "$SUDO" tee /etc/udev/rules.d/99-backlight.rules <<'RULE'
SUBSYSTEM=="backlight", RUN+="/bin/chgrp video /sys/class/backlight/%k/brightness", RUN+="/bin/chmod g+w /sys/class/backlight/%k/brightness"
RULE
fi
command -v udevadm >/dev/null 2>&1 && run "$SUDO" udevadm control --reload-rules
for f in /sys/class/backlight/*/brightness; do
    [ -e "$f" ] || continue
    run "$SUDO" chgrp video "$f" || true
    run "$SUDO" chmod g+w "$f" || true
done
if ! grep -qx pwmbl /etc/modules 2>/dev/null; then
    echo pwmbl | run "$SUDO" tee -a /etc/modules
fi
if ! ls /sys/class/backlight 2>/dev/null | grep -q -- '-pwm'; then
    run "$SUDO" modprobe pwmbl || true
fi

# ------------------------------------------------------------- verification
echo ""
echo "Verification"
fail=0
python3 -c 'import tkinter' 2>/dev/null && echo "  ok  tkinter (the whole UI)" \
    || { echo "  MISSING  python3-tk"; fail=1; }
python3 -c 'import PIL' 2>/dev/null && echo "  ok  Pillow (JPEG cover art)" \
    || echo "  note  python3-pil missing - JPEG cover art will not show"

report() {  # report <binary> <feature>
    if command -v "$1" >/dev/null 2>&1; then
        printf '  ok    %-14s %s\n' "$1" "$2"
    else
        printf '  --    %-14s %s (feature unavailable)\n' "$1" "$2"
    fi
}
report mpv           "music, video, TV-out"
report xdotool       "on-screen keyboard typing"
report wmctrl        "HOME closing app windows"
report ffmpeg        "video probing / shrinking"
report wpa_cli       "Wi-Fi (wpa_supplicant)"
report nmcli         "Wi-Fi (NetworkManager)"
report bluetoothctl  "Bluetooth"
report udisksctl     "USB eject"
report rfkill        "Wi-Fi/BT power"
report pdftoppm      "PDF pages (Documents)"
report soffice       "office documents"
report pcmanfm       "Files app"
report lxterminal    "Terminal app"
report xterm         "Terminal app (fallback)"
report chromium-browser "Browser app"
report chromium      "Browser app"
report openbox       "TV-out desktop"
report lxsession     "TV-out desktop"
report xinput        "TV input wake"

echo ""
echo "Backlight: $(ls /sys/class/backlight 2>/dev/null | tr '\n' ' ')"
ls /sys/class/backlight 2>/dev/null | grep -q -- '-pwm' \
    && echo "  ok  dimmable *-pwm device present" \
    || echo "  WARN  no *-pwm device: check jumper J1 on PWM and 'sudo modprobe pwmbl'"

echo ""
if [ "$fail" = 0 ]; then
    echo "Installed. Start it now with:"
    echo "  python3 ~/$INSTALL_DIR_NAME/homemenu.py"
    echo "or log out and back in - it starts at login automatically."
else
    echo "Installed with warnings - see MISSING above."
fi
exit "$fail"