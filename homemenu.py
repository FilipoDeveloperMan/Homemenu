#!/usr/bin/env python3
"""
HomeMenu - a Nintendo-3DS-style touch launcher for the 4DPi-24-HAT.

* Pure Python 3 + Tkinter (package: python3-tk). No other dependencies.
* Touch only: tap an icon to open it, swipe left/right (or use the arrow
  buttons) to change pages.
* Adapts to the screen it runs on: 320x240 landscape (3 x 2 icons per page)
  or 240x320 portrait (2 x 3 icons per page).
* Built-in apps: Settings (display: brightness, dark mode, accent colour;
  general: 12/24h clock, screen rotation, browser zoom, music screen layout;
  Wi-Fi, Bluetooth, ejecting USB drives), Clock with stopwatch, scientific Calculator, Music,
  a Games folder (Tetris, 2048, Minesweeper, Snake, Flappy, TIC-80 with games
  downloaded from tic80.com), Draw (a screen-sized picture), Gallery (drawings and
  pictures; set one as the home wallpaper), System info, Torch and Power (restart / shut down /
  exit to desktop).
* While an app runs, ⌨ next to HOME opens an on-screen keyboard (Terminal opens
  it by itself). It types with xdotool into the focused window.
* Music plays songs from ~/Music and from USB drives (found automatically when
  plugged in) with cover art, a live bitrate monitor, shuffle and repeat. It
  keeps playing while you use other apps (a note shows in the status bar).
  Needs mpv; cover art from JPEG pictures needs Pillow (python3-pil).
  Songs without a cover get one online (Settings > Music): Apple Music, Deezer,
  MusicBrainz / Cover Art Archive, YouTube video thumbnails, and Spotify with
  your own free API key.
* External apps (Terminal, Files, Browser...) are started as separate
  programs. While one runs, the menu steps aside and a small red HOME button
  floats in the bottom-right corner; tap it to close that app and come back.
* Adding apps: tap the "+" tile at the end of the menu and pick any installed
  desktop application. To remove one you added, hold its tile for a second
  (or tap it again in the "+" list). Apps can also be added by hand in
  ~/.config/homemenu/apps.json, for example
      [{"name": "Thonny", "cmd": ["thonny"], "icon": "letter", "color": "#8e5ad6"}]
  ("cmd" may also be a string, or a list of candidate commands like APPS below).
* Settings are saved in ~/.config/homemenu/settings.json.

Run on the Pi (inside the X session that is shown on the HAT):
    python3 homemenu.py
    python3 homemenu.py --install    # add to the Pi menu + start at login
Production install on a fresh Pi (packages, autostart, backlight setup):
    ./install.sh              # see install.sh --help
Low-RAM boards (< 700 MB): HOMEMENU_MAX_TRACKS=<n> caps the music scan
    (the installer wires 2000 into the autostart entry automatically).
Try it on a normal PC first:
    python3 homemenu.py --windowed            # 320x240 window
    python3 homemenu.py --windowed --size 240x320
Check the backlight hardware on its own (dims the screen in steps):
    python3 homemenu.py --backlight-test
Check sound on its own (lists outputs, plays 4 s of a song):
    python3 homemenu.py --music-test

One-time setup on the Pi:
    sudo apt install python3-tk wmctrl mpv python3-pil xdotool
        (wmctrl is optional but recommended: it lets HOME close app windows
         and lets apps fill the small screen; mpv plays music; python3-pil
         shows JPEG cover art; xdotool lets the on-screen keyboard type)
  Brightness: the 24-HAT has two backlight devices. /sys/class/backlight/4d-hats
  (0..31) can only switch the light on/off on the HATs (its driver turns any
  non-zero value into one on/off bit). Dimming is done by 4D's "pwmbl" module,
  which creates /sys/class/backlight/24-hat-pwm (0..100, DMA-PWM on GPIO22).
  HomeMenu uses that one, so:
    - jumper J1 must be on PWM,
    - "pwmbl" must be loaded: it is listed in /etc/modules by the 4D kernel
      pack; check with  ls /sys/class/backlight  (or: sudo modprobe pwmbl),
    - the program needs write access to the brightness file. Passwordless sudo
      (the default for the first user on Raspberry Pi OS) is used
      automatically; otherwise install this udev rule and reboot:
    echo 'SUBSYSTEM=="backlight", RUN+="/bin/chgrp video /sys/class/backlight/%k/brightness", RUN+="/bin/chmod g+w /sys/class/backlight/%k/brightness"' | sudo tee /etc/udev/rules.d/99-backlight.rules

Adding a new built-in app: subclass Screen, register it in SCREENS at the
bottom of the file and add an entry with screen="<key>" to APPS.
"""

import argparse
import array
import base64
import collections
import ctypes
import ctypes.util
import difflib
import hashlib
import html
import io
import json
import math
import os
import queue
import random
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

# ============================================================== configuration
# Edit this list to change the built-in part of the menu (apps you add with
# the "+" tile are stored separately and appear after these).
#   screen = one of the built-in screens (see SCREENS at the bottom)
#   cmd    = list of candidate commands; the first one that is installed is run.
#            {W} and {H} are replaced with the screen size.
#   folder = [apps...] makes a folder tile (opens like a 3DS folder)
#   icon   = gear | clock | calc | music | tetris | draw | photo | info | bulb | term | folder | globe | power | letter
#            (letter, or any unknown name, draws the first letter of the name)
#            {Z} is the browser zoom from Settings > More (e.g. 0.70).
#   keyboard = True opens the on-screen keyboard with the app
BROWSER_FLAGS = ["--start-maximized", "--force-device-scale-factor={Z}",
                 "--no-first-run", "--noerrdialogs", "--disable-infobars"]
APPS = [
    dict(name="Settings", icon="gear",   color="#4a90d9", screen="settings"),
    dict(name="Clock",    icon="clock",  color="#e8833a", screen="clock"),
    dict(name="Calculator", icon="calc", color="#5b6bd6", screen="calc"),
    dict(name="Music",    icon="music",  color="#d64f8e", screen="music"),
    # a folder, like on the 3DS: its apps open from inside it
    dict(name="Games", icon="folder", color="#e8b53a", folder=[
        dict(name="Tetris", icon="tetris", color="#a05ad6", screen="tetris"),
        dict(name="2048", icon="g2048", color="#d9a32c", screen="g2048"),
        dict(name="Minesweeper", icon="mines", color="#6c7380", screen="mines"),
        dict(name="Snake", icon="snake", color="#43a047", screen="snake"),
        dict(name="Flappy", icon="flappy", color="#2f9fb8", screen="flappy"),
        dict(name="TIC-80", icon="tic80", color="#1a1c2c", screen="tic80")]),
    dict(name="Draw",     icon="draw",   color="#3a9e8f", screen="draw"),
    dict(name="Gallery",  icon="photo",  color="#2f9fb8", screen="gallery"),
    dict(name="Documents", icon="doc",   color="#3a6fc4", screen="docs"),
    dict(name="System",   icon="info",   color="#3fae6a", screen="sysinfo"),
    dict(name="Torch",    icon="bulb",   color="#d4961c", screen="torch"),
    # --no-remote: always start a new lxterminal process, so HOME can close it
    dict(name="Terminal", icon="term",   color="#555b66", keyboard=True,
         cmd=[["lxterminal", "--no-remote", "--geometry=44x14"],
              ["xterm", "-fa", "Monospace", "-fs", "8", "-geometry", "44x14+0+0"]]),
    dict(name="Files",    icon="folder", color="#c8962e", cmd=[["pcmanfm"]]),
    dict(name="Browser",  icon="globe",  color="#2f9fb8",
         cmd=[["chromium-browser"] + BROWSER_FLAGS, ["chromium"] + BROWSER_FLAGS]),
    dict(name="Power",    icon="power",  color="#d9534f", screen="power"),
]

CLOCK_24H = True                                   # default; can be toggled in Settings
BACKLIGHT_ROOT = "/sys/class/backlight"
# Backlights that can only switch on/off. On the 4D HATs the "4d-hats" driver
# maps every non-zero brightness to a single on/off bit; the dimmable light is
# the pwmbl driver's "<model>-pwm" device (e.g. 24-hat-pwm, 0..100).
ONOFF_BACKLIGHTS = ("4d-hats",)
MIN_BRIGHTNESS_PCT = 5                             # never let the screen go fully dark

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or
                          os.path.join(os.path.expanduser("~"), ".config"), "homemenu")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
USER_APPS_FILE = os.path.join(CONFIG_DIR, "apps.json")
DESKTOP_ID = "homemenu.desktop"                    # our own menu entry (see --install)

# Music: folders scanned for songs. USB drives (mounted by the desktop under
# /media/<user>/) are found automatically, as is the desktop's own Music folder.
MUSIC_DIRS = ["~/Music"]
AUDIO_EXTS = (".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".wav", ".wma",
              ".aif", ".aiff", ".ape", ".wv", ".mka")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")
ART_NAMES = ("cover", "folder", "front", "album", "albumart", "artwork")
MAX_TRACKS = 5000
# Low-RAM boards: the installer sets HOMEMENU_MAX_TRACKS (e.g. 2000) to keep
# the music-library scan small. Values are clamped to 100..50000.
_mt = os.environ.get("HOMEMENU_MAX_TRACKS")
if _mt and _mt.isdigit():
    MAX_TRACKS = max(100, min(50000, int(_mt)))
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or
                         os.path.join(os.path.expanduser("~"), ".cache"), "homemenu")
TAG_CACHE = os.path.join(CACHE_DIR, "tags.json")
WALLPAPER_FILE = os.path.join(CONFIG_DIR, "wallpaper.png")
CALIBRATION_FILE = "/etc/X11/xorg.conf.d/99-calibration.conf"
ART_MAX_BYTES = 8 * 1024 * 1024

# colours handed out to apps added from the "+" list
APP_COLORS = ["#4a90d9", "#e8833a", "#3fae6a", "#d4961c", "#8e5ad6",
              "#2f9fb8", "#d9534f", "#c8962e", "#5b6bd6", "#3a9e8f"]

# ================================================================ look & feel
THEMES = {
    "light": dict(BG="#e9ebf0", BAR="#f7f7f9", BAR_LINE="#c9ccd3", INK="#3b3f47",
                  MUTED="#8a909c", DISABLED="#c3c7d0", CARD="#ffffff", CARD_ALT="#f1f2f6",
                  CARD_LINE="#d4d7de", SHADOW="#b9bcc4", RIM="#ffffff",
                  EMPTY="#dfe1e7", EMPTY_LINE="#cdd0d8"),
    "dark":  dict(BG="#1c1e23", BAR="#2a2d34", BAR_LINE="#3b3f48", INK="#e4e6eb",
                  MUTED="#959ba7", DISABLED="#4b505b", CARD="#2b2f37", CARD_ALT="#252830",
                  CARD_LINE="#3d424c", SHADOW="#0f1013", RIM="#5d636e",
                  EMPTY="#24272d", EMPTY_LINE="#3b3f48"),
}
ACCENTS = (("Blue", "#3aa0e0"), ("Teal", "#1fa99c"), ("Green", "#3fae6a"), ("Orange", "#e8833a"),
           ("Red", "#d9534f"), ("Pink", "#d64f8e"), ("Purple", "#8e5ad6"), ("Indigo", "#5b6bd6"))
ACCENT = ACCENTS[0][1]          # changed in Settings > Display > Accent colour
SB = 22          # top status bar height (px)
BB = 38          # bottom bar height (px)
DRAG_PX = 12     # finger movement before a tap becomes a swipe (resistive panels jitter)
TAP_SLOP = 12    # a pressed button stays pressed this far outside its edges
LONG_PRESS_MS = 700
HANDOFF_S = 3.0  # an app that exits sooner than this with status 0 handed off to a running copy
APP_SHOW_S = 6.0  # step aside after this long if a handed-off app shows no new window
APP_WAIT_S = 30.0  # ...or if a normal app shows no window at all (slow start on a Pi 3)


# Themes for Settings > Display > Style. "Stock" is the standard look. A theme
# lists only what it changes: colours for its light and dark versions (any of
# the names in THEMES above) and, if it wants, its own accent colour, e.g.
#   "ocean": dict(name="Ocean", light=dict(BG="#dfeef7", BAR="#eef7fc"),
#                 dark=dict(BG="#0f1d26"), accent="#1fa99c"),
# The 3DS-inspired themes will be added here.
STYLES = {
    "stock": dict(name="Stock", light={}, dark={}, accent=None),
}
STYLE = "stock"


def apply_theme(name):
    """Point the colour constants (BG, INK, CARD...) at the light or dark version
    of the current theme."""
    globals().update(THEMES[name])
    globals().update(STYLES.get(STYLE, STYLES["stock"]).get(name, {}))


# the colour names used below; apply_theme() fills them in
BG = BAR = BAR_LINE = INK = MUTED = DISABLED = CARD = CARD_ALT = CARD_LINE = ""
SHADOW = RIM = EMPTY = EMPTY_LINE = ""
apply_theme("light")


# ================================================================== utilities
def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def shade(color, f):
    """f > 0 lightens towards white, f < 0 darkens towards black."""
    h = color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    if f >= 0:
        r, g, b = (int(v + (255 - v) * f) for v in (r, g, b))
    else:
        r, g, b = (int(v * (1 + f)) for v in (r, g, b))
    return "#%02x%02x%02x" % (r, g, b)


def rrect_pts(x1, y1, x2, y2, r):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1,
            x2, y1 + r, x2, y1 + r, x2, y2 - r, x2, y2 - r, x2, y2,
            x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2,
            x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]


def rrect(c, x1, y1, x2, y2, r, **kw):
    return c.create_polygon(rrect_pts(x1, y1, x2, y2, r), smooth=True, **kw)


def read_file(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def load_json(path, default):
    """(data, ok). A missing file is ok; an unreadable or broken one is not."""
    try:
        with open(path) as f:
            return json.load(f), True
    except FileNotFoundError:
        return default, True
    except (OSError, ValueError) as e:
        print("homemenu: cannot read %s: %s" % (path, e), file=sys.stderr)
        return default, False


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        return True
    except OSError as e:
        print("homemenu: cannot write %s: %s" % (path, e), file=sys.stderr)
        return False


def app_color(name):
    return APP_COLORS[zlib.crc32(name.encode("utf-8")) % len(APP_COLORS)]


def signal_group(proc, sig):
    """Signal the process group of a child started with start_new_session."""
    if proc.poll() is None:          # leader alive -> its pid is still our group id
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass


def cpu_temp():
    v = read_file("/sys/class/thermal/thermal_zone0/temp")
    try:
        return int(v) / 1000.0
    except (TypeError, ValueError):
        return None


def mem_usage():
    """(used_MB, total_MB) or None."""
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        total = info["MemTotal"]
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        return (total - avail) // 1024, total // 1024
    except (OSError, KeyError, ValueError):
        return None


def uptime_text():
    v = read_file("/proc/uptime")
    try:
        s = int(float(v.split()[0]))
    except (AttributeError, ValueError, IndexError):
        return "n/a"
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return "%dd %dh %dm" % (d, h, m)
    if h:
        return "%dh %dm" % (h, m)
    return "%dm %02ds" % (m, s)


def ip_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))        # UDP connect: sends nothing
        return s.getsockname()[0]
    except OSError:
        return "not connected"
    finally:
        s.close()


def network_up():
    try:
        for n in os.listdir("/sys/class/net"):
            if n != "lo" and read_file("/sys/class/net/%s/operstate" % n) == "up":
                return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------------- user apps
def clean_user_app(d):
    """Validate one apps.json entry; returns a menu entry or None."""
    if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not d["name"].strip():
        return None
    name = d["name"].strip()
    icon = d["icon"] if isinstance(d.get("icon"), str) else "letter"
    color = d.get("color")
    if not (isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
        color = app_color(name)
    app = dict(name=name, icon=icon, color=color, user=True)
    if isinstance(d.get("id"), str):
        app["id"] = d["id"]
    if isinstance(d.get("screen"), str) and d["screen"] in SCREENS:
        app["screen"] = d["screen"]
        return app
    cmd = d.get("cmd")
    if isinstance(cmd, str):
        try:
            cmd = [shlex.split(cmd)]
        except ValueError:
            return None
    elif isinstance(cmd, list) and cmd and all(isinstance(a, str) for a in cmd):
        cmd = [cmd]
    if not (isinstance(cmd, list) and cmd and
            all(isinstance(c, list) and c and all(isinstance(a, str) for a in c) for c in cmd)):
        return None
    app["cmd"] = cmd
    return app


def desktop_quote(s):
    """Quote one argument for the Exec= line of a .desktop file."""
    if s and not re.search(r'[\s"\'\\`$<>~|&;*?#()]', s):
        return s
    return '"%s"' % re.sub(r'(["`$\\])', r"\\\1", s)


def desktop_dirs():
    home = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    dirs = [home] + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return [os.path.join(d, "applications") for d in dirs if d]


_EXEC_CODES = set("fFuUdDnNickvm")


def parse_desktop_file(path):
    """Read a .desktop file; returns an "add app" entry or None if unusable."""
    entry, section = {}, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("["):
                    section = line
                elif section == "[Desktop Entry]" and "=" in line:
                    k, v = line.split("=", 1)
                    entry.setdefault(k.strip(), v.strip())
    except OSError:
        return None
    if (entry.get("Type") != "Application" or entry.get("NoDisplay") == "true"
            or entry.get("Hidden") == "true"):
        return None
    name, exe = entry.get("Name"), entry.get("Exec")
    if not name or not exe:
        return None
    if entry.get("TryExec") and not shutil.which(entry["TryExec"]):
        return None
    try:
        raw = shlex.split(exe)
    except ValueError:
        return None
    args = []
    for a in raw:
        if a in ("@@", "@@u"):                         # flatpak markers
            continue
        # drop %f %U ... field codes, turn %% into %
        b = re.sub(r"%(.)", lambda m: "%" if m.group(1) == "%" else
                   ("" if m.group(1) in _EXEC_CODES else m.group(0)), a)
        if b or not a:
            args.append(b)
    if not args or not shutil.which(args[0]):
        return None
    cats = entry.get("Categories", "").split(";")
    icon = ("term" if "TerminalEmulator" in cats else "folder" if "FileManager" in cats
            else "globe" if "WebBrowser" in cats else "letter")
    if entry.get("Terminal") == "true":
        line = " ".join(shlex.quote(a) for a in args)
        cmd = [["lxterminal", "--no-remote", "--command=" + line], ["xterm", "-e"] + args]
    else:
        cmd = [args]
    return dict(id=os.path.basename(path), name=name, icon=icon, color=app_color(name),
                cmd=cmd, exe=os.path.basename(args[0]))


def installed_apps():
    """Every launchable desktop application, sorted by name."""
    seen, out = set(), []
    for d in desktop_dirs():                   # user dir first: it overrides system files
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if not n.endswith(".desktop") or n in seen:
                continue
            seen.add(n)
            if n == DESKTOP_ID:
                continue
            e = parse_desktop_file(os.path.join(d, n))
            if e:
                out.append(e)
    out.sort(key=lambda e: e["name"].lower())
    return out


# ================================================================ calculator
class CalcError(Exception):
    pass


_CALC_TOKEN = re.compile(
    r"(?P<num>(?:\d+\.?\d*|\.\d+)(?:E[-+−]?\d+)?)"
    r"|(?P<fn>sin⁻¹|cos⁻¹|tan⁻¹|sin|cos|tan|ln|log|√|∛)"
    r"|(?P<const>π|Ans|e)"
    r"|(?P<op>ˣ√|[-+−×÷^()!²³])")


class _CalcParser:
    """Recursive-descent evaluator for the calculator (no eval()).

    expr    := term (('+'|'−') term)*
    term    := unary (('×'|'÷') unary | <implicit ×> power)*
    unary   := ('−'|'+') unary | power
    power   := postfix (('^' | 'ˣ√') unary)?  right-associative, 2^−1 works; 3ˣ√27 = 3
    postfix := primary ('!'|'²'|'³')*
    primary := number | π | e | Ans | '(' expr ')' | function '(' expr ')'
    """

    def __init__(self, toks, deg, ans):
        self.t, self.i, self.deg, self.ans = toks, 0, deg, ans

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, want=None):
        tok = self.peek()
        if tok[0] is None or (want is not None and tok[1] != want):
            raise CalcError("Syntax error")
        self.i += 1
        return tok

    def expr(self):
        v = self.term()
        while self.peek()[1] in ("+", "-", "−"):
            op = self.take()[1]
            r = self.term()
            v = v + r if op == "+" else v - r
        return v

    def term(self):
        v = self.unary()
        while True:
            kind, t = self.peek()
            if t in ("×", "÷"):
                self.take()
                r = self.unary()
                if t == "×":
                    v *= r
                elif r == 0:
                    raise CalcError("Can't divide by 0")
                else:
                    v /= r
            elif kind in ("num", "fn", "const") or t == "(":
                v *= self.power()          # implicit multiplication: 2π, 3(4), 2sin(30)
            else:
                return v

    def unary(self):
        if self.peek()[1] in ("+", "-", "−"):
            neg = self.take()[1] != "+"
            v = self.unary()
            return -v if neg else v
        return self.power()

    def power(self):
        v = self.postfix()
        op = self.peek()[1]
        if op == "^":
            self.take()
            v = math.pow(v, self.unary())
        elif op == "ˣ√":
            self.take()
            v = self.root(v, self.unary())
        return v

    @staticmethod
    def root(n, x):
        """n-th root of x (typed as n ˣ√ x). Odd whole roots of negatives work: 3ˣ√−8 = −2."""
        if n == 0:
            raise CalcError("Math error")
        if x < 0:
            if n == int(n) and int(n) % 2:
                return -math.pow(-x, 1.0 / n)
            raise CalcError("Math error")
        return math.pow(x, 1.0 / n)

    def postfix(self):
        v = self.primary()
        while self.peek()[1] in ("!", "²", "³"):
            t = self.take()[1]
            if t == "!":
                if v < 0 or v != int(v) or v > 170:
                    raise CalcError("Math error")
                v = float(math.factorial(int(v)))
            else:
                v = v ** (2 if t == "²" else 3)
        return v

    def primary(self):
        kind, t = self.take()
        if kind == "num":
            return float(t.replace("−", "-"))
        if kind == "const":
            return math.pi if t == "π" else math.e if t == "e" else self.ans
        if t == "(":
            v = self.expr()
            self.take(")")
            return v
        if kind == "fn":
            self.take("(")
            x = self.expr()
            self.take(")")
            return self.func(t, x)
        raise CalcError("Syntax error")

    def func(self, f, x):
        if f in ("sin", "cos", "tan"):
            if self.deg:
                r = x % 360.0
                # exact answers where floating point would leave 1e-16 noise
                if f == "sin" and r % 180 == 0:
                    return 0.0
                if f == "cos" and r % 180 == 90:
                    return 0.0
                if f == "tan" and r % 180 == 0:
                    return 0.0
                if f == "tan" and r % 180 == 90:
                    raise CalcError("Math error")
                x = math.radians(x)
            return getattr(math, f)(x)
        if f.endswith("⁻¹"):
            v = getattr(math, "a" + f[:3])(x)
            return math.degrees(v) if self.deg else v
        if f == "ln":
            return math.log(x)
        if f == "log":
            return math.log10(x)
        if f == "√":
            return math.sqrt(x)
        return math.copysign(abs(x) ** (1.0 / 3), x)       # ∛


def calc_eval(text, deg=True, ans=0.0):
    """Evaluate a calculator expression; raises CalcError with a short message."""
    toks, i = [], 0
    while i < len(text):
        m = _CALC_TOKEN.match(text, i)
        if not m:
            raise CalcError("Syntax error")
        toks.append((m.lastgroup, m.group(m.lastgroup)))
        i = m.end()
    if not toks:
        raise CalcError("Syntax error")
    depth = 0
    for _, t in toks:
        depth += (t == "(") - (t == ")")
        if depth < 0:
            raise CalcError("Syntax error")
    toks += [("op", ")")] * depth              # close brackets the user left open
    p = _CalcParser(toks, deg, ans)
    try:
        v = p.expr()
    except (ValueError, OverflowError, ZeroDivisionError):
        raise CalcError("Math error")
    if p.i != len(toks):
        raise CalcError("Syntax error")
    if math.isnan(v) or math.isinf(v):
        raise CalcError("Math error")
    return v


def calc_format(v):
    if v == 0:
        return "0"
    if abs(v) >= 1e12 or abs(v) < 1e-4:
        m, e = ("%.9E" % v).split("E")
        s = "%sE%d" % (m.rstrip("0").rstrip("."), int(e))
    else:
        s = "%.12g" % v
    return s.replace("-", "−")


def fmt_stopwatch(t):
    ds = int(max(0.0, t) * 10)
    h, ds = divmod(ds, 36000)
    m, ds = divmod(ds, 600)
    s, d = divmod(ds, 10)
    return "%d:%02d:%02d.%d" % (h, m, s, d) if h else "%02d:%02d.%d" % (m, s, d)


# ===================================================================== music
def mpv_args(mpv, sock_path, volume, device):
    """mpv as HomeMenu runs it: no window, controlled through a JSON IPC socket."""
    args = [mpv, "--idle=yes", "--no-video", "--audio-display=no", "--no-terminal",
            "--input-ipc-server=" + sock_path, "--volume=%d" % volume,
            # whatever ~/.config/mpv/mpv.conf says: finish each song (so the next one
            # can start), never loop the list or resume old positions by itself
            "--keep-open=no", "--loop-playlist=no", "--save-position-on-quit=no", "--resume-playback=no"]
    if device != "auto":
        args.append("--audio-device=" + device)
    return args


EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_PRESETS = (("Flat", (0, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
              ("Bass boost", (6, 5, 4, 2, 0, 0, 0, 0, 0, 0)),
              ("Treble boost", (0, 0, 0, 0, 0, 1, 2, 4, 5, 6)),
              ("Vocal", (-2, -2, -1, 1, 3, 4, 3, 1, 0, -1)),
              ("Rock", (4, 3, 2, 0, -1, -1, 1, 3, 4, 4)),
              ("Pop", (-1, 1, 3, 4, 3, 0, -1, -1, 0, 1)),
              ("Jazz", (3, 2, 1, 2, -1, -1, 0, 1, 2, 3)),
              ("Classical", (4, 3, 2, 1, 0, 0, 0, 1, 2, 3)))
EQ_MAX = 12


def eq_filter(gains):
    """mpv "af" value for a 10-band equaliser (ffmpeg's equalizer, one octave wide
    per band), or "" when flat. Boosts lower the overall level so it cannot clip."""
    bands = ["equalizer=f=%d:t=o:w=1:g=%d" % (f, g) for f, g in zip(EQ_BANDS, gains) if g]
    if not bands:
        return ""
    pre = max(gains)
    return "lavfi=[%s]" % ",".join((["volume=-%ddB" % pre] if pre > 0 else []) + bands)


def headphone_device(devices):
    """The Pi's 3.5 mm jack in mpv's audio-device-list (PulseAudio sink first), or None.
    Needed because 4D's config.txt sets hdmi_force_hotplug=1, which makes the Pi
    send sound to HDMI by default even with no HDMI screen attached."""
    jack = []
    for name, desc in devices:
        text = (name + " " + desc).lower()
        if name != "auto" and "hdmi" not in text and (
                "headphones" in text or ("bcm2835" in text and "analog" in text)):
            jack.append(name)
    for prefix in ("pulse/", "pipewire/", "alsa/sysdefault:", "alsa/default:", "alsa/plughw:"):
        for name in jack:
            if name.startswith(prefix):
                return name
    return jack[0] if jack else None


def fmt_time(s):
    s = int(max(0, s))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def music_dirs():
    """Existing local music folders (MUSIC_DIRS + the desktop's own Music folder)."""
    home = os.path.expanduser("~")
    dirs = [os.path.expanduser(d) for d in MUSIC_DIRS]
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    m = re.search(r'^XDG_MUSIC_DIR="(.*)"', read_file(os.path.join(cfg, "user-dirs.dirs"), "") or "", re.M)
    if m:
        dirs.append(m.group(1).replace("$HOME", home))
    out, seen = [], set()
    for d in dirs:
        real = os.path.realpath(d)
        # never scan the whole home folder (XDG_MUSIC_DIR="$HOME" means "not set")
        if real != os.path.realpath(home) and real not in seen and os.path.isdir(real):
            seen.add(real)
            out.append(d)
    return out


def removable_mounts():
    """Mount points of USB drives (the desktop mounts them under /media/<user>/)."""
    out = set()
    for line in (read_file("/proc/mounts", "") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            mp = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1])
            if mp.startswith(("/media/", "/run/media/", "/mnt/")):
                out.add(mp)
    return sorted(out)


def scan_music(sources):
    """[(label, root, kind)] -> track list with tags. Runs in a worker thread.
    Tags are cached in ~/.cache/homemenu/tags.json (by path, size and date)."""
    cache, _ = load_json(TAG_CACHE, {})
    if not isinstance(cache, dict):
        cache = {}
    fresh, tracks = {}, []

    def files():
        for label, root, kind in sources:
            for d, subdirs, names in os.walk(root):
                subdirs[:] = sorted((x for x in subdirs if not x.startswith(".")), key=str.lower)
                for n in sorted(names, key=str.lower):
                    if not n.startswith(".") and n.lower().endswith(AUDIO_EXTS):
                        yield label, root, kind, d, n

    for label, root, kind, d, n in files():
        p = os.path.join(d, n)
        try:
            p.encode("utf-8")                     # mpv needs a valid UTF-8 path
            st = os.stat(p)
        except (UnicodeEncodeError, OSError):
            continue
        stamp = [int(st.st_mtime), st.st_size]
        hit = cache.get(p)
        if isinstance(hit, list) and len(hit) == 2 and hit[0] == stamp and isinstance(hit[1], dict):
            tags = hit[1]
        else:
            tags = read_tags(p)
        fresh[p] = [stamp, tags]

        def tag(k):
            return str(tags.get(k) or "")[:200]
        stem = os.path.splitext(n)[0]
        tracks.append(dict(path=p, name=stem, folder=os.path.basename(d), dir=d, source=label, kind=kind,
                           root=root, title=tag("title") or stem, artist=tag("artist"), album=tag("album"),
                           albumartist=tag("albumartist"), trackno=_leading_int(tag("track")),
                           disc=_leading_int(tag("disc"))))
        if len(tracks) >= MAX_TRACKS:
            break
    if fresh != cache:
        save_json(TAG_CACHE, fresh)
    return tracks


# -- cover art: embedded pictures (MP3/ID3v2, FLAC, MP4/M4A) or a folder image
def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _apic(b, v22):
    """(picture type, image bytes) from an ID3 APIC/PIC frame body."""
    if len(b) < 6:
        return None
    enc = b[0]
    if v22:
        ptype, i = b[4], 5                     # 3-byte image format, then type
    else:
        j = b.find(b"\x00", 1)                 # MIME type
        if j < 0 or j + 1 >= len(b):
            return None
        ptype, i = b[j + 1], j + 2
    if enc in (1, 2):                          # UTF-16 description ends with 00 00
        while i + 1 < len(b) and b[i:i + 2] != b"\x00\x00":
            i += 2
        i += 2
    else:
        j = b.find(b"\x00", i)
        if j < 0:
            return None
        i = j + 1
    return (ptype, b[i:]) if i < len(b) else None


def _id3_picture(f):
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return None
    ver, flags = head[3], head[5]
    tag = f.read(min(_syncsafe(head[6:10]), ART_MAX_BYTES))
    if flags & 0x80 and ver < 4:               # whole-tag unsynchronisation
        tag = tag.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and ver >= 3:              # extended header
        pos = 4 + struct.unpack(">I", tag[:4])[0] if ver == 3 else _syncsafe(tag[:4])
    hdr = 6 if ver == 2 else 10
    best = None
    while pos + hdr <= len(tag):
        if ver == 2:
            fid, size, fflags = tag[pos:pos + 3], int.from_bytes(tag[pos + 3:pos + 6], "big"), 0
        else:
            fid = tag[pos:pos + 4]
            raw = tag[pos + 4:pos + 8]
            size = _syncsafe(raw) if ver == 4 else struct.unpack(">I", raw)[0]
            fflags = tag[pos + 9]
        if not fid.strip(b"\x00"):
            break                              # padding
        body = tag[pos + hdr:pos + hdr + size]
        pos += hdr + size
        if fid not in (b"APIC", b"PIC"):
            continue
        if ver == 3 and fflags & 0xc0:         # compressed / encrypted
            continue
        if ver == 4:
            if fflags & 0x0c:
                continue
            if fflags & 0x01:                  # data length indicator
                body = body[4:]
            if fflags & 0x02:
                body = body.replace(b"\xff\x00", b"\xff")
        pic = _apic(body, ver == 2)
        if pic:
            if pic[0] == 3:                    # front cover
                return pic[1]
            best = best or pic[1]
    return best


def _flac_picture(f):
    if f.read(4) != b"fLaC":
        return None
    best = None
    while True:
        h = f.read(4)
        if len(h) < 4:
            return best
        last, btype, size = h[0] & 0x80, h[0] & 0x7f, int.from_bytes(h[1:4], "big")
        if btype == 6 and size <= ART_MAX_BYTES:
            b = f.read(size)
            ptype, mlen = struct.unpack(">II", b[:8])
            i = 8 + mlen
            i += 4 + struct.unpack(">I", b[i:i + 4])[0] + 16       # description, size, depth
            n = struct.unpack(">I", b[i:i + 4])[0]
            data = b[i + 4:i + 4 + n]
            if data:
                if ptype == 3:
                    return data
                best = best or data
        else:
            f.seek(size, 1)
        if last:
            return best


def _mp4_atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, typ = struct.unpack(">I4s", f.read(8))
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos + hdr, min(pos + size, end)
        pos += size


def _mp4_cover(f):
    f.seek(0, 2)
    start, end = 0, f.tell()
    for want in (b"moov", b"udta", b"meta", b"ilst", b"covr", b"data"):
        for typ, s, e in _mp4_atoms(f, start, end):
            if typ == want:
                start, end = s + (4 if want == b"meta" else 0), e    # meta has version+flags
                break
        else:
            return None
    n = end - start - 8                        # data atom: type + locale, then the image
    if not 0 < n <= ART_MAX_BYTES:
        return None
    f.seek(start + 8)
    return f.read(n)


def embedded_art(path):
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            f.seek(0)
            if head[:3] == b"ID3":
                return _id3_picture(f)
            if head[:4] == b"fLaC":
                return _flac_picture(f)
            if head[4:8] == b"ftyp":
                return _mp4_cover(f)
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return None


def folder_art(path):
    """cover.jpg / folder.png / ... next to the song, else the folder's first image."""
    d = os.path.dirname(path)
    try:
        imgs = sorted((n for n in os.listdir(d) if n.lower().endswith(IMAGE_EXTS)), key=str.lower)
    except OSError:
        return None
    if not imgs:
        return None
    pick = next((n for n in imgs if os.path.splitext(n)[0].lower() in ART_NAMES), imgs[0])
    try:
        with open(os.path.join(d, pick), "rb") as f:
            data = f.read(ART_MAX_BYTES + 1)
    except OSError:
        return None
    return data if len(data) <= ART_MAX_BYTES else None


def _image_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return struct.unpack("<HH", data[6:10])                  # GIF


def art_to_tk(data, size):
    """Image bytes -> (base64 PNG/GIF data for tk.PhotoImage, subsample factor) or None.
    Runs in a worker thread, so it must not touch Tk. JPEG needs Pillow."""
    try:
        from PIL import Image
    except ImportError:
        Image = None
    if Image is not None:
        try:
            im = Image.open(io.BytesIO(data))
            im.draft("RGB", (size * 2, size * 2))           # fast JPEG downscaling
            im = im.convert("RGB")
            w, h = im.size
            s = min(w, h)                                     # centre square crop
            im = im.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
            im = im.resize((size, size), Image.BILINEAR)
            out = io.BytesIO()
            im.save(out, "PNG")
            return base64.b64encode(out.getvalue()).decode("ascii"), 1
        except Exception:          # any broken picture: fall back to the placeholder
            return None
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:6] in (b"GIF87a", b"GIF89a"):
        try:                       # Tk reads these itself but can only shrink by whole steps
            w, h = _image_size(data)
        except struct.error:
            return None
        return base64.b64encode(data).decode("ascii"), max(1, int(math.ceil(max(w, h) / float(size))))
    return None


# -- song tags (title / artist / album / track number), read during the library scan
_ID3_KEYS = {b"TIT2": "title", b"TPE1": "artist", b"TALB": "album", b"TPE2": "albumartist",
             b"TRCK": "track", b"TPOS": "disc", b"TT2": "title", b"TP1": "artist", b"TAL": "album",
             b"TP2": "albumartist", b"TRK": "track", b"TPA": "disc"}
_VORBIS_KEYS = {"TITLE": "title", "ARTIST": "artist", "ALBUM": "album", "ALBUMARTIST": "albumartist",
                "ALBUM ARTIST": "albumartist", "TRACKNUMBER": "track", "DISCNUMBER": "disc"}
_MP4_KEYS = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album", b"aART": "albumartist",
             b"trkn": "track", b"disk": "disc"}


def _id3_text(b):
    if not b:
        return ""
    enc, b = b[0], b[1:]
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be"}.get(enc, "utf-8")
    return b.decode(codec, "replace").split("\x00")[0].strip()     # v2.4: first of several values


def _id3_tags(f):
    head = f.read(10)
    ver, flags, size = head[3], head[5], _syncsafe(head[6:10])
    if flags & 0x80 and ver < 4:               # whole-tag unsynchronisation: work in memory
        data = f.read(min(size, 4 << 20)).replace(b"\xff\x00", b"\xff")
        size = len(data)

        def read(o, n):
            return data[o:o + n]
    else:
        def read(o, n):                        # seek past pictures instead of reading them
            f.seek(10 + o)
            return f.read(n)
    pos = 0
    if flags & 0x40 and ver >= 3:              # extended header
        eh = read(0, 4)
        pos = 4 + struct.unpack(">I", eh)[0] if ver == 3 else _syncsafe(eh)
    hdr = 6 if ver == 2 else 10
    tags = {}
    while pos + hdr <= size:
        h = read(pos, hdr)
        if len(h) < hdr or not h[:3].strip(b"\x00"):
            break                              # end of frames / padding
        if ver == 2:
            fid, fsize, fflags = h[:3], int.from_bytes(h[3:6], "big"), 0
        else:
            fid, fflags = h[:4], h[9]
            fsize = _syncsafe(h[4:8]) if ver == 4 else struct.unpack(">I", h[4:8])[0]
        key = _ID3_KEYS.get(fid)
        if (key and key not in tags and 0 < fsize <= 65536
                and not (ver == 3 and fflags & 0xc0) and not (ver == 4 and fflags & 0x0c)):
            body = read(pos + hdr, fsize)
            if ver == 4:
                if fflags & 0x01:
                    body = body[4:]
                if fflags & 0x02:
                    body = body.replace(b"\xff\x00", b"\xff")
            text = _id3_text(body)
            if text:
                tags[key] = text
        pos += hdr + fsize
    return tags


def _id3v1(f):
    f.seek(0, 2)
    if f.tell() < 128:
        return {}
    f.seek(-128, 2)
    b = f.read(128)
    if b[:3] != b"TAG":
        return {}
    tags = {k: b[a:a + 30].split(b"\x00")[0].decode("latin-1").strip()
            for k, a in (("title", 3), ("artist", 33), ("album", 63))}
    if b[125] == 0 and b[126]:
        tags["track"] = str(b[126])
    return {k: v for k, v in tags.items() if v}


def _vorbis_comments(b, i):
    i += 4 + struct.unpack("<I", b[i:i + 4])[0]          # vendor string
    n = struct.unpack("<I", b[i:i + 4])[0]
    i += 4
    tags = {}
    for _ in range(min(n, 1000)):
        if i + 4 > len(b):
            break
        ln = struct.unpack("<I", b[i:i + 4])[0]
        k, _, v = b[i + 4:i + 4 + ln].decode("utf-8", "replace").partition("=")
        i += 4 + ln
        key = _VORBIS_KEYS.get(k.upper())
        if key and key not in tags and v.strip():
            tags[key] = v.strip()
    return tags


def _flac_tags(f):
    if f.read(4) != b"fLaC":
        return {}
    while True:
        h = f.read(4)
        if len(h) < 4:
            return {}
        last, btype, size = h[0] & 0x80, h[0] & 0x7f, int.from_bytes(h[1:4], "big")
        if btype == 4:
            return _vorbis_comments(f.read(min(size, 1 << 20)), 0)
        f.seek(size, 1)
        if last:
            return {}


def _ogg_tags(f):
    """Vorbis or Opus comments: join the payloads of the first Ogg pages."""
    data, payload, pos = f.read(256 * 1024), b"", 0
    for _ in range(64):
        if data[pos:pos + 4] != b"OggS" or pos + 27 > len(data):
            break
        nseg = data[pos + 26]
        start = pos + 27 + nseg
        end = start + sum(data[pos + 27:start])
        payload += data[start:end]
        pos = end
    for marker in (b"\x03vorbis", b"OpusTags"):
        j = payload.find(marker)
        if j >= 0:
            return _vorbis_comments(payload, j + len(marker))
    return {}


def _mp4_tags(f):
    f.seek(0, 2)
    start, end = 0, f.tell()
    for want in (b"moov", b"udta", b"meta", b"ilst"):
        for typ, s, e in _mp4_atoms(f, start, end):
            if typ == want:
                start, end = s + (4 if want == b"meta" else 0), e
                break
        else:
            return {}
    tags = {}
    for typ, s, e in list(_mp4_atoms(f, start, end)):
        key = _MP4_KEYS.get(typ)
        if not key:
            continue
        for dt, ds, de in list(_mp4_atoms(f, s, e)):
            if dt == b"data" and 8 < de - ds < 65536:
                f.seek(ds + 8)                 # type + locale
                v = f.read(de - ds - 8)
                if key in ("track", "disc"):
                    if len(v) >= 4 and struct.unpack(">H", v[2:4])[0]:
                        tags[key] = str(struct.unpack(">H", v[2:4])[0])
                else:
                    tags[key] = v.decode("utf-8", "replace").strip()
                break
    return tags


def read_tags(path):
    """{title, artist, album, albumartist, track, disc} as text; missing keys are left out."""
    tags = {}
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            f.seek(0)
            if head[:3] == b"ID3":
                tags = _id3_tags(f)
            elif head[:4] == b"fLaC":
                tags = _flac_tags(f)
            elif head[4:8] == b"ftyp":
                tags = _mp4_tags(f)
            elif head[:4] == b"OggS":
                tags = _ogg_tags(f)
            if not tags.get("title") and path.lower().endswith(".mp3"):
                tags = dict(_id3v1(f), **tags)
    except (OSError, struct.error, IndexError, ValueError):
        pass
    return tags


def _leading_int(s):
    m = re.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else 0


# ======================================================== display rotation
def current_rotation():
    """The 4D driver's rotation (0/90/180/270), or None without the driver."""
    try:
        return int(read_file("/sys/module/4d_hats/parameters/rotate")) % 360
    except (TypeError, ValueError):
        return None


def boot_cmdline():
    for p in ("/boot/firmware/cmdline.txt", "/boot/cmdline.txt"):
        if os.path.isfile(p):
            return p
    return None


def set_boot_rotation(deg):
    """Put 4d_hats.rotate=<deg> on the kernel command line (cmdline.txt), as 4D's
    documentation describes; takes effect after a restart. A copy of the old
    file is kept as cmdline.txt.homemenu-backup. Returns an error text, or None."""
    path = boot_cmdline()
    if path is None:
        return "cmdline.txt not found"
    try:
        with open(path) as f:
            old = f.read()
    except OSError:
        return "Cannot read %s" % path
    # cmdline.txt must stay one line; refuse to touch anything unexpected
    if "root=" not in old or len(old.strip().splitlines()) != 1:
        return "cmdline.txt looks unusual - not changed"
    words = [w for w in old.split() if not w.startswith("4d_hats.rotate=")]
    new = " ".join(words + ["4d_hats.rotate=%d" % deg]) + "\n"
    if new == old:
        return None
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    try:
        if subprocess.run(["sudo", "-n", "cp", "-p", path, path + ".homemenu-backup"], **quiet).returncode:
            return "No permission (sudo) to change the rotation"
        r = subprocess.run(["sudo", "-n", "tee", path], input=new.encode(), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
        if r.returncode != 0 or read_file(path) != new.strip():
            subprocess.run(["sudo", "-n", "cp", "-p", path + ".homemenu-backup", path], **quiet)
            return "Could not write cmdline.txt (left unchanged)"
        subprocess.run(["sync"], **quiet)
    except (OSError, subprocess.SubprocessError):
        return "Could not run sudo"
    return None


# ==================================================================== tetris
TETROMINOES = {
    "I": ("#3ec7e0", ((0, 1), (1, 1), (2, 1), (3, 1))),
    "O": ("#f2c43d", ((1, 0), (2, 0), (1, 1), (2, 1))),
    "T": ("#a05ad6", ((1, 0), (0, 1), (1, 1), (2, 1))),
    "S": ("#4fbf5a", ((1, 0), (2, 0), (0, 1), (1, 1))),
    "Z": ("#e05252", ((0, 0), (1, 0), (1, 1), (2, 1))),
    "J": ("#4a78d9", ((0, 0), (0, 1), (1, 1), (2, 1))),
    "L": ("#f0913a", ((2, 0), (0, 1), (1, 1), (2, 1))),
}


class TetrisGame:
    """Rules only (no drawing): 10x20 board, 7-bag pieces, SRS rotation with the
    standard wall kicks (so T-spins work), a lock delay, levels."""
    COLS, ROWS = 10, 20
    LINE_SCORE = (0, 100, 300, 500, 800)
    TSPIN_SCORE = (400, 800, 1200, 1600)       # T-spin with 0..3 lines
    LOCK_DELAY, LOCK_RESETS = 0.5, 15          # seconds on the ground; moves that restart it
    # SRS kick tests (x right, y UP as in the guideline) for rotation state a -> b
    KICKS = {(0, 1): ((0, 0), (-1, 0), (-1, 1), (0, -2), (-1, -2)),
             (1, 0): ((0, 0), (1, 0), (1, -1), (0, 2), (1, 2)),
             (1, 2): ((0, 0), (1, 0), (1, -1), (0, 2), (1, 2)),
             (2, 1): ((0, 0), (-1, 0), (-1, 1), (0, -2), (-1, -2)),
             (2, 3): ((0, 0), (1, 0), (1, 1), (0, -2), (1, -2)),
             (3, 2): ((0, 0), (-1, 0), (-1, -1), (0, 2), (-1, 2)),
             (3, 0): ((0, 0), (-1, 0), (-1, -1), (0, 2), (-1, 2)),
             (0, 3): ((0, 0), (1, 0), (1, 1), (0, -2), (1, -2))}
    KICKS_I = {(0, 1): ((0, 0), (-2, 0), (1, 0), (-2, -1), (1, 2)),
               (1, 0): ((0, 0), (2, 0), (-1, 0), (2, 1), (-1, -2)),
               (1, 2): ((0, 0), (-1, 0), (2, 0), (-1, 2), (2, -1)),
               (2, 1): ((0, 0), (1, 0), (-2, 0), (1, -2), (-2, 1)),
               (2, 3): ((0, 0), (2, 0), (-1, 0), (2, 1), (-1, -2)),
               (3, 2): ((0, 0), (-2, 0), (1, 0), (-2, -1), (1, 2)),
               (3, 0): ((0, 0), (1, 0), (-2, 0), (1, -2), (-2, 1)),
               (0, 3): ((0, 0), (-1, 0), (2, 0), (-1, 2), (2, -1))}

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.reset()

    def reset(self):
        self.board = [[None] * self.COLS for _ in range(self.ROWS)]
        self.bag = []
        self.score = self.lines = 0
        self.level = 1
        self.over = False
        self.events = 0                        # counts line clears / T-spins, for messages
        self.last = None                       # (lines, tspin) of the latest clear
        self.next = self._take()
        self.spawn()

    def _take(self):
        if not self.bag:
            self.bag = sorted(TETROMINOES)
            self.rng.shuffle(self.bag)
        return self.bag.pop()

    def spawn(self):
        self.kind, self.next = self.next, self._take()
        self.cells = list(TETROMINOES[self.kind][1])
        self.x, self.y = 3, -min(cy for _, cy in self.cells)
        self.rot = 0
        self.lock_at, self.resets, self.last_rotate = None, 0, False
        if not self.fits(self.cells, self.x, self.y):
            self.over = True

    def fits(self, cells, x, y):
        for cx, cy in cells:
            bx, by = x + cx, y + cy
            if bx < 0 or bx >= self.COLS or by >= self.ROWS:
                return False
            if by >= 0 and self.board[by][bx] is not None:
                return False
        return True

    def grounded(self):
        return not self.fits(self.cells, self.x, self.y + 1)

    def _moved(self, now):
        """After a successful move/rotation: on the ground, the lock delay starts
        again (a limited number of times); in the air there is nothing to wait for."""
        if not self.grounded():
            self.lock_at = None
        elif self.lock_at is not None and self.resets < self.LOCK_RESETS:
            self.resets += 1
            self.lock_at = (time.time() if now is None else now) + self.LOCK_DELAY

    def move(self, dx, now=None):
        if not self.over and self.fits(self.cells, self.x + dx, self.y):
            self.x += dx
            self.last_rotate = False
            self._moved(now)
            return True
        return False

    def rotate(self, d=1, now=None):
        """d = 1 clockwise, -1 counter-clockwise; SRS kicks let pieces twist into gaps."""
        if self.over or self.kind == "O":
            return False
        n = 4 if self.kind == "I" else 3
        if d == 1:
            turned = [(n - 1 - cy, cx) for cx, cy in self.cells]
        else:
            turned = [(cy, n - 1 - cx) for cx, cy in self.cells]
        new = (self.rot + d) % 4
        for kx, ky in (self.KICKS_I if self.kind == "I" else self.KICKS)[(self.rot, new)]:
            if self.fits(turned, self.x + kx, self.y - ky):      # the table's y points up
                self.cells, self.x, self.y, self.rot = turned, self.x + kx, self.y - ky, new
                self.last_rotate = True
                self._moved(now)
                return True
        return False

    def drop_y(self):
        y = self.y
        while self.fits(self.cells, self.x, y + 1):
            y += 1
        return y

    def soft_drop(self):
        if self.over:
            return
        if self.fits(self.cells, self.x, self.y + 1):
            self.y += 1
            self.score += 1
            self.last_rotate = False
        else:
            self.lock()

    def hard_drop(self):
        if self.over:
            return
        y = self.drop_y()
        if y != self.y:
            self.last_rotate = False
        self.score += 2 * (y - self.y)
        self.y = y
        self.lock()

    def tick(self, now=None):
        """Gravity step. On the ground the piece locks once the lock delay is over."""
        if self.over:
            return
        now = time.time() if now is None else now
        if not self.grounded():
            self.y += 1
            self.last_rotate = False
            self.lock_at = now + self.LOCK_DELAY if self.grounded() else None
        elif self.lock_at is None:
            self.lock_at = now + self.LOCK_DELAY
        elif now >= self.lock_at:
            self.lock()

    def is_tspin(self):
        """3-corner rule: a T that got here by rotating, with 3 of the 4 corners
        around its centre blocked (by walls, the floor or blocks)."""
        if self.kind != "T" or not self.last_rotate:
            return False
        blocked = 0
        for cx, cy in ((0, 0), (2, 0), (0, 2), (2, 2)):
            bx, by = self.x + cx, self.y + cy
            if bx < 0 or bx >= self.COLS or by >= self.ROWS or (by >= 0 and self.board[by][bx] is not None):
                blocked += 1
        return blocked >= 3

    def lock(self):
        tspin = self.is_tspin()
        color = TETROMINOES[self.kind][0]
        for cx, cy in self.cells:
            if self.y + cy < 0:                 # stuck above the top
                self.over = True
                return
            self.board[self.y + cy][self.x + cx] = color
        keep = [row for row in self.board if not all(row)]
        cleared = self.ROWS - len(keep)
        if cleared:
            self.board = [[None] * self.COLS for _ in range(cleared)] + keep
            self.lines += cleared
        if tspin:
            self.score += self.TSPIN_SCORE[min(cleared, 3)] * self.level
        elif cleared:
            self.score += self.LINE_SCORE[cleared] * self.level
        if cleared or tspin:
            self.events += 1
            self.last = (cleared, tspin)
        self.level = 1 + self.lines // 10
        self.spawn()

    def interval(self):
        """Milliseconds between gravity steps at this level."""
        return max(60, int(800 * 0.84 ** (self.level - 1)))


# ===================================================== system: cpu, wifi, bluetooth, usb
def cpu_times():
    """{core: (busy, total)} jiffies from /proc/stat ("cpu0".."cpu3")."""
    out = {}
    for line in (read_file("/proc/stat", "") or "").splitlines():
        parts = line.split()
        if parts and parts[0].startswith("cpu") and parts[0] != "cpu":
            try:
                v = [int(x) for x in parts[1:9]]
            except ValueError:
                continue
            v += [0] * (8 - len(v))
            idle = v[3] + v[4]                   # idle + iowait
            out[parts[0]] = (sum(v) - idle, sum(v))
    return out


def _run(args, timeout=15, input=None):
    """(exit code, output) of a command; (None, error text) if it cannot run."""
    try:
        r = subprocess.run(args, input=input.encode() if input else None,
                           stdin=None if input else subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)


def _rfkill(kind, block):
    """Turn a radio ("wifi" / "bluetooth") on or off; plain rfkill first, then sudo."""
    if not shutil.which("rfkill"):
        return "rfkill is not installed"
    for cmd in (["rfkill"], ["sudo", "-n", "rfkill"]):
        code, _ = _run(cmd + ["block" if block else "unblock", kind])
        if code == 0:
            return None
    return "No permission to switch %s" % kind


def _rfkill_blocked(kind):
    """True/False if a radio of this kind ("wlan"/"bluetooth") is blocked, None if there is none."""
    found = None
    try:
        for n in os.listdir("/sys/class/rfkill"):
            d = os.path.join("/sys/class/rfkill", n)
            if read_file(os.path.join(d, "type")) == kind:
                found = bool(found) or read_file(os.path.join(d, "soft")) == "1" or \
                    read_file(os.path.join(d, "hard")) == "1"
    except OSError:
        pass
    return found


def _wpa_unescape(s):
    """wpa_cli prints SSIDs with \\xNN escapes."""
    try:
        raw = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)
        return raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _nm_fields(line):
    """Split one line of `nmcli -t` output (':' separated, '\\:' escaped)."""
    return [f.replace("\\:", ":").replace("\\\\", "\\") for f in re.split(r"(?<!\\):", line)]


class Wifi:
    """Wi-Fi through NetworkManager (nmcli, Raspberry Pi OS Bookworm) or
    wpa_supplicant (wpa_cli, Bullseye). All methods block: run them in the
    background (Launcher.run_bg)."""

    def __init__(self):
        self.kind = None
        if shutil.which("nmcli") and _run(["nmcli", "-t", "-f", "RUNNING", "general"], 5)[1].strip() == "running":
            self.kind = "nm"
        elif shutil.which("wpa_cli"):
            self.kind = "wpa"
        self.iface = next((n for n in sorted(os.listdir("/sys/class/net"))
                           if os.path.isdir("/sys/class/net/%s/wireless" % n)), "wlan0") \
            if os.path.isdir("/sys/class/net") else "wlan0"

    def wpa(self, *args, timeout=10):
        return _run(["wpa_cli", "-i", self.iface] + list(args), timeout)

    # -- state ---------------------------------------------------------------
    def status(self):
        """{"on": bool, "ssid": str or None, "ip": str or None}"""
        if self.kind == "nm":
            on = _run(["nmcli", "-t", "-f", "WIFI", "radio"], 5)[1].strip() == "enabled"
            ssid = None
            for line in _run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], 10)[1].splitlines():
                f = _nm_fields(line)
                if len(f) >= 2 and f[0] == "yes":
                    ssid = f[1]
        else:
            code, out = self.wpa("status")
            on = _rfkill_blocked("wlan") is not True and code == 0     # the interface answers
            st = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
            ssid = _wpa_unescape(st["ssid"]) if st.get("wpa_state") == "COMPLETED" and "ssid" in st else None
        ip = ip_address() if ssid else None
        return dict(on=on, ssid=ssid, ip=ip if ip and ip[0].isdigit() else None)

    def scan(self):
        """Networks, strongest first: [{"ssid", "signal" 0-100, "secure", "known", "current"}]."""
        nets = {}
        if self.kind == "nm":
            known = self.known()
            out = _run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list",
                        "--rescan", "yes"], 30)[1]
            for line in out.splitlines():
                f = _nm_fields(line)
                if len(f) < 4 or not f[1]:
                    continue
                try:
                    sig = int(f[2])
                except ValueError:
                    sig = 0
                n = dict(ssid=f[1], signal=sig, secure=f[3] not in ("", "--"), known=f[1] in known,
                         current=f[0] == "*")
                if f[1] not in nets or sig > nets[f[1]]["signal"]:
                    nets[f[1]] = dict(n, current=n["current"] or nets.get(f[1], {}).get("current", False))
        else:
            self.wpa("scan")
            time.sleep(3)                           # results arrive over a few seconds
            known = self.known()
            cur = self.status()["ssid"]
            for line in self.wpa("scan_results")[1].splitlines()[1:]:
                f = line.split("\t")
                if len(f) < 5 or not f[4]:
                    continue
                ssid = _wpa_unescape(f[4])
                try:
                    sig = int(clamp(2 * (int(f[2]) + 100), 0, 100))   # dBm -> %
                except ValueError:
                    sig = 0
                if ssid not in nets or sig > nets[ssid]["signal"]:
                    nets[ssid] = dict(ssid=ssid, signal=sig, secure=any(k in f[3] for k in ("WPA", "WEP", "SAE")),
                                      known=ssid in known, current=ssid == cur)
        return sorted(nets.values(), key=lambda n: (not n["current"], -n["signal"], n["ssid"].lower()))

    def known(self):
        """{ssid: id} of saved networks."""
        if self.kind == "nm":
            out = _run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"], 10)[1]
            return {f[0]: f[0] for f in map(_nm_fields, out.splitlines())
                    if len(f) >= 2 and f[1] == "802-11-wireless"}
        out = {}
        for line in self.wpa("list_networks")[1].splitlines()[1:]:
            f = line.split("\t")
            if len(f) >= 2:
                out[_wpa_unescape(f[1])] = f[0]
        return out

    # -- actions (return an error text, or None) -------------------------------
    def set_power(self, on):
        if self.kind == "nm":
            code, out = _run(["nmcli", "radio", "wifi", "on" if on else "off"])
            return None if code == 0 else (out.strip() or "Could not switch Wi-Fi")
        return _rfkill("wifi", not on)

    def connect(self, ssid, password=None):
        if self.kind == "nm":
            known = self.known()
            if ssid in known and password is None:
                code, out = _run(["nmcli", "connection", "up", "id", known[ssid]], 60)
            else:
                args = ["nmcli", "dev", "wifi", "connect", ssid]
                if password is not None:
                    args += ["password", password]
                code, out = _run(args, 60)
            if code == 0:
                return None
            return "Wrong password?" if "secrets" in out.lower() or "802-1x" in out.lower() else \
                (out.strip().splitlines() or ["Could not connect"])[-1][:80]
        known = self.known()
        new = None
        if ssid in known and password is None:
            nid = known[ssid]
        else:
            if ssid in known:                       # new password for a saved network
                self.wpa("remove_network", known[ssid])
            nid = new = self.wpa("add_network")[1].strip().splitlines()[-1]
            if not nid.isdigit():
                return "wpa_supplicant refused a new network"
            self.wpa("set_network", nid, "ssid", ssid.encode("utf-8").hex())
            if password:                            # the hashed key avoids quoting problems
                psk = hashlib.pbkdf2_hmac("sha1", password.encode("utf-8"), ssid.encode("utf-8"), 4096, 32).hex()
                self.wpa("set_network", nid, "psk", psk)
            else:
                self.wpa("set_network", nid, "key_mgmt", "NONE")
            self.wpa("enable_network", nid)
        self.wpa("select_network", nid)
        self.wpa("enable_network", "all")          # select_network disabled the others
        end = time.time() + 25
        while time.time() < end:
            time.sleep(1)
            if self.status()["ssid"] == ssid:
                self.wpa("save_config")
                return None
        if new is not None:                         # do not keep a network that failed
            self.wpa("remove_network", new)
            self.wpa("save_config")
        self.wpa("reconnect")
        return "Could not connect - wrong password?" if password else "Could not connect"

    def disconnect(self):
        if self.kind == "nm":
            code, out = _run(["nmcli", "dev", "disconnect", self.iface])
        else:
            code, out = self.wpa("disconnect")
        return None if code == 0 else "Could not disconnect"

    def forget(self, ssid):
        known = self.known()
        if ssid not in known:
            return None
        if self.kind == "nm":
            code, _ = _run(["nmcli", "connection", "delete", "id", known[ssid]])
            return None if code == 0 else "Could not forget it"
        self.wpa("remove_network", known[ssid])
        self.wpa("save_config")
        self.wpa("reconnect")
        return None


class Bluetooth:
    """Bluetooth through bluetoothctl. While the Bluetooth page is open, a
    bluetoothctl session scans and acts as a "no input, no output" pairing
    agent; everything else is one-shot commands (blocking: run them in the
    background)."""

    def __init__(self):
        self.ok = bool(shutil.which("bluetoothctl"))
        self.session = None

    def ctl(self, *args, timeout=15):
        return _run(["bluetoothctl"] + list(args), timeout)

    def start_scan(self):
        if not self.ok or self.session is not None:
            return
        try:
            self.session = subprocess.Popen(["bluetoothctl"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL, start_new_session=True)
            self.session.stdin.write(b"agent NoInputNoOutput\ndefault-agent\nscan on\n")
            self.session.stdin.flush()
        except OSError:
            self.session = None

    def stop_scan(self):
        s, self.session = self.session, None
        if s is not None:
            try:
                s.stdin.write(b"scan off\nquit\n")
                s.stdin.close()
                s.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                signal_group(s, signal.SIGKILL)

    def powered(self):
        return "Powered: yes" in self.ctl("show", timeout=5)[1]

    def set_power(self, on):
        if on and _rfkill_blocked("bluetooth"):
            err = _rfkill("bluetooth", False)
            if err:
                return err
            time.sleep(1)
        code, out = self.ctl("power", "on" if on else "off")
        return None if code == 0 and "succeeded" in out else "Could not switch Bluetooth"

    def devices(self):
        """[{"mac", "name", "paired", "connected"}] - paired ones first."""
        def listing(*args):
            found = {}
            for line in self.ctl(*args, timeout=5)[1].splitlines():
                m = re.match(r"\s*Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.*)$", line.strip())
                if m:
                    found[m.group(1)] = m.group(2).strip()
            return found
        alld = listing("devices")
        paired = listing("paired-devices")
        if not paired:
            paired = listing("devices", "Paired")      # newer bluez
        out = []
        for mac, name in alld.items():
            if mac in paired:
                info = self.ctl("info", mac, timeout=5)[1]
                out.append(dict(mac=mac, name=name, paired=True, connected="Connected: yes" in info))
            elif name and name.replace("-", ":") != mac:     # skip nameless devices
                out.append(dict(mac=mac, name=name, paired=False, connected=False))
        return sorted(out, key=lambda d: (not d["paired"], not d["connected"], d["name"].lower()))

    def pair(self, mac):
        code, out = self.ctl("pair", mac, timeout=40)
        if "Pairing successful" not in out and "AlreadyExists" not in out:
            return "Pairing failed"
        self.ctl("trust", mac)
        return self.connect(mac)

    def connect(self, mac):
        out = self.ctl("connect", mac, timeout=30)[1]
        return None if "Connection successful" in out else "Could not connect"

    def disconnect(self, mac):
        out = self.ctl("disconnect", mac)[1]
        return None if "Successful disconnected" in out or "not connected" in out.lower() else "Could not disconnect"

    def forget(self, mac):
        out = self.ctl("remove", mac)[1]
        return None if "Device has been removed" in out or "not available" in out else "Could not forget it"


def drive_info(mount):
    """(device, label, total bytes, free bytes) of a mounted drive."""
    dev = None
    for line in (read_file("/proc/mounts", "") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1]) == mount:
            dev = parts[0]
    try:
        st = os.statvfs(mount)
        total, free = st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize
    except OSError:
        total = free = 0
    return dev, os.path.basename(mount), total, free


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return ("%.0f %s" if n >= 100 or unit == "B" else "%.1f %s") % (n, unit)
        n /= 1000.0


def eject_drive(mount):
    """Unmount a USB drive and power it off so it can be pulled out safely.
    Returns an error text, or None. Blocks: run it in the background."""
    dev = drive_info(mount)[0]
    _run(["sync"], 60)
    if shutil.which("udisksctl") and dev and dev.startswith("/dev/"):
        code, out = _run(["udisksctl", "unmount", "-b", dev], 30)
        if code != 0 and "busy" in out.lower():
            return "The drive is busy - close files that are open on it"
        if code == 0:
            disk = re.sub(r"(?<=\d)p\d+$|(?<=[a-z])\d+$", "", dev)     # /dev/sda1 -> /dev/sda
            _run(["udisksctl", "power-off", "-b", disk], 30)
            return None
    code, out = _run(["umount", mount], 30)
    if code != 0:
        code, out = _run(["sudo", "-n", "umount", mount], 30)
    if code != 0:
        return "The drive is busy - close files that are open on it" if "busy" in out.lower() \
            else "Could not eject the drive"
    return None


# -- online cover art: Apple Music (iTunes Search API), Deezer, MusicBrainz +
#    Cover Art Archive, YouTube video thumbnails, and Spotify (needs your own
#    free API key). Covers are cached in ~/.cache/homemenu/covers; "not found"
#    is remembered for a week.
COVER_DIR = os.path.join(CACHE_DIR, "covers")
COVER_SOURCES = (("apple", "Apple Music"), ("deezer", "Deezer"), ("musicbrainz", "MusicBrainz"),
                 ("youtube", "YouTube"), ("spotify", "Spotify"))
COVER_RETRY_S = 7 * 24 * 3600
USER_AGENT = "HomeMenu/1.0 (personal Raspberry Pi music player)"
_cover_lock = threading.Lock()                 # the cache index is shared by worker threads
_mb_lock = threading.Lock()                    # MusicBrainz allows one request per second
_mb_last = [0.0]
_spotify_token = {}


class NetError(Exception):
    """The network or a service failed (so "not found" must not be cached)."""


def _norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))     # Björk -> bjork
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)          # (Remastered 2011), [Deluxe Edition]
    s = re.sub(r"[^\w]+", " ", s, flags=re.U).strip()
    return re.sub(r"^the ", "", s)


def _same(a, b, artist=False):
    """Close enough to be the same name. Artists must really match ("Pink" is not
    "Pink Floyd"; one name of a "feat." / "&" credit is fine); album and song
    titles may carry extras like "Remastered 2011"."""
    if artist:
        parts = lambda s: {_norm(x) for x in re.split(r",|&|\+|/| and | feat\.? | ft\.? | featuring | with | x ",
                                                      " %s " % (s or "").lower()) if _norm(x)}
        na, nb = _norm(a), _norm(b)
        return bool(na and nb) and (na == nb or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9
                                    or bool(parts(a) & parts(b)))
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    short, long_ = sorted((a, b), key=len)
    # whole words only: "abbey road" fits "abbey road remastered", "queen" does not fit "queens of..."
    return a == b or (len(short) >= 4 and re.search(r"\b%s\b" % re.escape(short), long_) is not None) or \
        difflib.SequenceMatcher(None, a, b).ratio() >= 0.85


def _q(s):
    """Search words without "(Remastered 2011)" / "[Deluxe]" parts, which hurt searches."""
    return re.sub(r"\s+", " ", re.sub(r"\(.*?\)|\[.*?\]", " ", s or "")).strip() or (s or "")


def _http(url, data=None, headers=None, limit=4 << 20):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json, image/*"}
    h.update(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=10) as r:
            body = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None                            # simply not there
        raise NetError("HTTP %d from %s" % (e.code, urllib.parse.urlsplit(url).netloc))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise NetError(str(e))
    if len(body) > limit:
        raise NetError("answer too large")
    return body


def _json(url, **kw):
    body = _http(url, **kw)
    try:
        return json.loads(body.decode("utf-8")) if body else {}
    except ValueError:
        raise NetError("bad answer from %s" % urllib.parse.urlsplit(url).netloc)


def _cover_apple(artist, album, title, creds):
    q = {"term": "%s %s" % (_q(artist), _q(album or title)), "media": "music", "limit": 10,
         "entity": "album" if album else "song"}
    for r in _json("https://itunes.apple.com/search?" + urllib.parse.urlencode(q)).get("results", []):
        name = r.get("collectionName" if album else "trackName", "")
        if _same(artist, r.get("artistName", ""), True) and _same(album or title, name) and r.get("artworkUrl100"):
            return r["artworkUrl100"].replace("100x100bb", "600x600bb")
    return None


def _cover_deezer(artist, album, title, creds):
    # plain words: Deezer's artist:"" album:"" syntax misses many albums; _same() checks the hits
    url = "https://api.deezer.com/search/%s?%s" % ("album" if album else "track", urllib.parse.urlencode(
        {"q": "%s %s" % (_q(artist), _q(album or title)), "limit": 15}))
    d = _json(url)
    if "error" in d:
        raise NetError("Deezer: %s" % d["error"].get("message", "error") if isinstance(d["error"], dict) else "Deezer")
    for r in d.get("data", []):
        if _same(artist, (r.get("artist") or {}).get("name", ""), True) and _same(album or title, r.get("title", "")):
            cover = r.get("cover_big") if album else (r.get("album") or {}).get("cover_big")
            if cover:
                return cover
    return None


def _cover_musicbrainz(artist, album, title, creds):
    def esc(s):
        return re.sub(r'([\\"])', r"\\\1", s)
    if album:
        q, kind = 'releasegroup:"%s" AND artist:"%s"' % (esc(_q(album)), esc(_q(artist))), "release-group"
    else:
        q, kind = 'recording:"%s" AND artist:"%s"' % (esc(_q(title)), esc(_q(artist))), "recording"
    with _mb_lock:                                 # be polite: one request per second
        wait = 1.1 - (time.time() - _mb_last[0])
        if wait > 0:
            time.sleep(wait)
        _mb_last[0] = time.time()
        d = _json("https://musicbrainz.org/ws/2/%s/?%s" % (kind, urllib.parse.urlencode(
            {"query": q, "fmt": "json", "limit": 5})))
    for r in d.get(kind + "s", []):
        credit = " ".join(a.get("name", "") for a in r.get("artist-credit", []) if isinstance(a, dict))
        if not _same(artist, credit, True) or not _same(album or title, r.get("title", "")):
            continue
        groups = [r["id"]] if album else [rel["release-group"]["id"] for rel in r.get("releases", [])
                                          if isinstance(rel.get("release-group"), dict)]
        for gid in groups[:3]:
            data = _http("https://coverartarchive.org/release-group/%s/front-500" % gid)
            if data is not None:                        # 404: no cover for this one
                return data
    return None


def _cover_spotify(artist, album, title, creds):
    cid, secret = creds or ("", "")
    if not cid or not secret:
        return None
    tok = _spotify_token.get(cid)
    if not tok or tok[1] < time.time() + 30:
        d = _json("https://accounts.spotify.com/api/token", data=b"grant_type=client_credentials",
                  headers={"Authorization": "Basic " + base64.b64encode(("%s:%s" % (cid, secret)).encode()).decode(),
                           "Content-Type": "application/x-www-form-urlencoded"})
        if "access_token" not in d:
            raise NetError("Spotify: the client ID or secret is wrong")
        tok = _spotify_token[cid] = (d["access_token"], time.time() + int(d.get("expires_in", 3600)))
    kind = "album" if album else "track"
    q = ('album:"%s" artist:"%s"' % (_q(album), _q(artist)) if album else
         'track:"%s" artist:"%s"' % (_q(title), _q(artist)))
    d = _json("https://api.spotify.com/v1/search?" + urllib.parse.urlencode({"q": q, "type": kind, "limit": 10}),
              headers={"Authorization": "Bearer " + tok[0]})
    for r in (d.get(kind + "s") or {}).get("items", []):
        names = " ".join(a.get("name", "") for a in r.get("artists", []))
        images = r.get("images") if album else (r.get("album") or {}).get("images")
        if _same(artist, names, True) and _same(album or title, r.get("name", "")) and images:
            return images[0]["url"]
    return None


def _cover_youtube(artist, album, title, creds):
    """YouTube has no album-art API: search its public results page, keep videos
    whose title really matches, and return the video thumbnail as the cover."""
    q = "%s %s" % (_q(artist), _q(album or title))
    body = _http("https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": q}),
                 headers={"Accept": "text/html"})
    if not body:
        return None
    text = body.decode("utf-8", "replace")
    idx = text.find("ytInitialData")
    if idx < 0:
        return None                                        # not a results page
    try:
        tree, _ = json.JSONDecoder().raw_decode(text, text.find("{", idx))
    except ValueError:
        return None
    found, artist_n = {}, _norm(artist)

    def walk(node):                                        # any node with a videoId + title
        if isinstance(node, dict):
            vid = node.get("videoId")
            if isinstance(vid, str) and re.fullmatch(r"[\w-]{11}", vid):
                t = node.get("title")
                name = ""
                if isinstance(t, dict):
                    if isinstance(t.get("content"), str):
                        name = t["content"]
                    elif isinstance(t.get("simpleText"), str):
                        name = t["simpleText"]
                    elif isinstance(t.get("runs"), list):
                        name = "".join(r.get("text", "") for r in t["runs"] if isinstance(r, dict))
                prev = found.get(vid)
                if prev is None or (not prev and name):     # keep the titled copy
                    found[vid] = name
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(tree)
    for vid, vtitle in found.items():
        if not _same(album or title, vtitle):
            continue
        if artist_n and artist_n not in _norm(vtitle):
            continue
        for suffix in ("maxresdefault", "hqdefault", "sddefault"):
            img = _http("https://i.ytimg.com/vi/%s/%s.jpg" % (vid, suffix))
            if img is not None and _is_image(img):
                return img
    return None


COVER_FETCHERS = {"apple": _cover_apple, "deezer": _cover_deezer, "musicbrainz": _cover_musicbrainz,
                  "youtube": _cover_youtube, "spotify": _cover_spotify}


def _is_image(data):
    return bool(data) and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n")


def fetch_cover(artist, album, title, sources, creds=None):
    """Cover image bytes for a song from the cache or the first source that has
    it, or None. Blocks for a few seconds: call it from a worker thread."""
    key = hashlib.sha1(("%s\n%s\n%s" % (_norm(artist), _norm(album), "" if album else _norm(title)))
                       .encode("utf-8")).hexdigest()
    index_path = os.path.join(COVER_DIR, "index.json")
    with _cover_lock:
        index, _ = load_json(index_path, {})
        entry = index.get(key) if isinstance(index, dict) else None
    if isinstance(entry, dict):
        if entry.get("file"):
            try:
                with open(os.path.join(COVER_DIR, entry["file"]), "rb") as f:
                    return f.read()
            except OSError:
                pass                                       # deleted: fetch it again
        elif time.time() - entry.get("t", 0) < COVER_RETRY_S:
            return None                                    # looked recently, nothing found
    failed = False
    for src in sources:
        fetch = COVER_FETCHERS.get(src)
        if fetch is None:
            continue
        try:
            got = fetch(artist, album, title, creds if src == "spotify" else None)   # URL or image
            data = got if isinstance(got, bytes) else (_http(got) if got else None)
        except NetError as e:
            print("homemenu: %s cover lookup: %s" % (src, e), file=sys.stderr)
            failed = True
            continue
        if _is_image(data):
            name = key + (".png" if data[:4] == b"\x89PNG" else ".jpg")
            try:
                os.makedirs(COVER_DIR, exist_ok=True)
                with open(os.path.join(COVER_DIR, name), "wb") as f:
                    f.write(data)
            except OSError:
                return data
            _cover_remember(index_path, key, {"t": time.time(), "file": name, "src": src})
            return data
    if not failed:                                         # every source answered: none has it
        _cover_remember(index_path, key, {"t": time.time(), "file": None})
    return None


def _cover_remember(index_path, key, entry):
    with _cover_lock:
        index, ok = load_json(index_path, {})
        if not ok or not isinstance(index, dict):
            index = {}
        index[key] = entry
        save_json(index_path, index)


def cover_cache_size():
    """(number of downloaded covers, bytes)."""
    n = size = 0
    try:
        for name in os.listdir(COVER_DIR):
            if name != "index.json":
                n += 1
                size += os.path.getsize(os.path.join(COVER_DIR, name))
    except OSError:
        pass
    return n, size


def clear_cover_cache():
    with _cover_lock:
        try:
            for name in os.listdir(COVER_DIR):
                os.remove(os.path.join(COVER_DIR, name))
        except OSError:
            pass


# ================================================================== hardware
def find_backlight():
    """Pick the backlight that can dim: a pwmbl "*-pwm" device first, then any
    other dimmable one, and an on/off-only one ("4d-hats") as the last resort."""
    try:
        names = sorted(os.listdir(BACKLIGHT_ROOT))
    except OSError:
        return None
    for good in (lambda n: n.endswith("-pwm"),
                 lambda n: n not in ONOFF_BACKLIGHTS,
                 lambda n: True):
        for n in names:
            if good(n) and os.path.exists(os.path.join(BACKLIGHT_ROOT, n, "brightness")):
                return os.path.join(BACKLIGHT_ROOT, n)
    return None


class Backlight:
    """Wrapper for the backlight chosen by find_backlight() (24-hat-pwm: 0..100).

    The brightness file belongs to root. It is written directly when a udev
    rule made it writable, otherwise through `sudo -n tee`. Sudo writes run in
    the background (one at a time, newest value wins) so the slider stays
    smooth on a Pi 3.
    """

    def __init__(self):
        d = find_backlight()
        self.name = os.path.basename(d) if d else None
        self.path = os.path.join(d, "brightness") if d else None
        self.available = bool(self.path) and os.path.exists(self.path)
        mx = read_file(os.path.join(d, "max_brightness"), "") if d else ""
        self.max = int(mx) if mx.isdigit() and int(mx) > 0 else 31
        cur = read_file(self.path, "") if self.available else ""
        self.level = int(clamp(int(cur), 0, self.max)) if cur.isdigit() else self.max
        self.min = min(self.max, max(1, int(math.ceil(self.max * MIN_BRIGHTNESS_PCT / 100.0))))
        # "4d-hats" only switches the light on/off, whatever its max says
        self.onoff = self.name in ONOFF_BACKLIGHTS
        self.dimmable = self.available and self.max >= 4 and not self.onoff
        self.mode = self._find_mode() if self.available else None
        self.writable = self.mode is not None
        self.failed = False
        self._proc = None
        self._queued = None

    def _find_mode(self):
        if os.access(self.path, os.W_OK):
            return "direct"
        if shutil.which("sudo"):
            try:
                r = subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                if r.returncode == 0:
                    return "sudo"
            except (OSError, subprocess.SubprocessError):
                pass
        return None

    def set(self, level):
        level = int(clamp(level, self.min, self.max))
        self.level = level
        if not self.available:
            return False
        if self.mode == "sudo":
            return self._sudo_write(level)
        try:
            with open(self.path, "w") as f:
                f.write("%d\n" % level)
            return True
        except OSError:
            self.failed = True
            return False

    def _sudo_write(self, level):
        if self._proc is not None:
            if self._proc.poll() is None:      # previous write still running
                self._queued = level
                return True
            if self._proc.returncode != 0:
                self.failed = True
            self._proc = None
        self._queued = None
        try:
            p = subprocess.Popen(["sudo", "-n", "tee", self.path], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.failed = True
            return False
        try:
            p.stdin.write(b"%d\n" % level)
            p.stdin.close()
        except OSError:
            pass                               # sudo already quit; its exit code tells why
        self._proc = p
        return True

    def poll(self):
        """Finish background writes. Returns True while one is still pending."""
        p = self._proc
        if p is not None:
            if p.poll() is None:
                return True
            if p.returncode != 0:
                self.failed = True
            self._proc = None
        if self._queued is not None:
            level, self._queued = self._queued, None
            self._sudo_write(level)
            return True
        return False

    def finish(self, timeout=3.0):
        end = time.time() + timeout
        while self.poll() and time.time() < end:
            time.sleep(0.05)


class WindowList:
    """Top-level X windows, used to follow apps that hand off to a running copy.

    wmctrl does everything (list, close, maximise); xprop (x11-utils) can only
    list. Without either, apps are followed by their process alone.
    """

    def __init__(self):
        self.wmctrl = shutil.which("wmctrl")
        self.xprop = shutil.which("xprop")
        self.xwininfo = shutil.which("xwininfo")
        self.xdotool = shutil.which("xdotool")

    def _run(self, args):
        try:
            r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=2)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None

    def ids(self):
        """Set of managed window ids, or None if they cannot be listed."""
        try:
            if self.wmctrl:
                out = self._run([self.wmctrl, "-l"])
                if out is not None:
                    return {int(l.split()[0], 16) for l in out.splitlines() if l.strip()}
            if self.xprop:
                out = self._run([self.xprop, "-root", "_NET_CLIENT_LIST"])
                if out is not None and "(WINDOW)" in out:
                    return {int(h, 16) for h in re.findall(r"0x[0-9a-fA-F]+", out)}
        except (ValueError, IndexError):
            pass
        return None

    def extents(self, wid):
        """Title bar and borders: (left, right, top, bottom)."""
        if self.xprop:
            out = self._run([self.xprop, "-id", wid, "_NET_FRAME_EXTENTS"]) or ""
            m = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", out)
            if m:
                return tuple(int(v) for v in m.groups())
        return (0, 0, 0, 0)

    def geometry(self, wid):
        """Where the window's inside really is on screen: (x, y, w, h), or None."""
        if not self.xwininfo:
            return None
        out = self._run([self.xwininfo, "-id", wid]) or ""
        vals = [re.search(r"%s:\s*(-?\d+)" % k, out) for k in
                ("Absolute upper-left X", "Absolute upper-left Y", "Width", "Height")]
        return tuple(int(m.group(1)) for m in vals) if all(vals) else None

    def place_top(self, ids, width, height):
        """Game window across the top of the screen, without a title bar (the
        touch gamepad goes underneath). If the window manager keeps the title
        bar, the game is made shorter so it still ends at `height`."""
        if not (self.wmctrl or self.xdotool):
            return
        for i in ids:
            wid = "0x%08x" % i
            if self.xprop:                          # Motif hint: no decorations
                self._run([self.xprop, "-id", wid, "-f", "_MOTIF_WM_HINTS", "32c", "-set", "_MOTIF_WM_HINTS",
                           "2, 0, 0, 0, 0"])
            left, right, top, bottom = self.extents(wid)
            w, h = max(50, width - left - right), max(50, height - top - bottom)
            if self.wmctrl:
                self._run([self.wmctrl, "-i", "-r", wid, "-b", "remove,maximized_vert,maximized_horz,fullscreen"])
                self._run([self.wmctrl, "-i", "-r", wid, "-e", "0,0,0,%d,%d" % (w, h)])
            else:
                self._run([self.xdotool, "windowsize", wid, str(w), str(h)])
                self._run([self.xdotool, "windowmove", wid, "0", "0"])
        if self.wmctrl:
            self._run([self.wmctrl, "-i", "-a", "0x%08x" % max(ids)])
        else:
            self._run([self.xdotool, "windowactivate", "0x%08x" % max(ids)])

    def off_top(self, ids, width, height):
        """True if a game window pokes out of the top area (into the gamepad),
        False if all fit, None if that cannot be checked."""
        for i in ids:
            g = self.geometry("0x%08x" % i)
            if g is None:
                return None
            x, y, w, h = g
            if x < -1 or y < -1 or x + w > width + 1 or y + h > height + 1:
                return True
        return False

    def fit(self, ids):
        """Maximise new app windows so they fit the small screen."""
        if self.wmctrl:
            for i in ids:
                self._run([self.wmctrl, "-i", "-r", "0x%08x" % i, "-b",
                           "add,maximized_vert,maximized_horz"])
            self._run([self.wmctrl, "-i", "-a", "0x%08x" % max(ids)])

    def shrink(self, win, width, height):
        """Make an app window fit above the on-screen keyboard."""
        if not self.wmctrl:
            return
        wid = "0x%08x" % win
        left = right = top = bottom = 0
        if self.xprop:                              # title bar and borders
            out = self._run([self.xprop, "-id", wid, "_NET_FRAME_EXTENTS"]) or ""
            m = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", out)
            if m:
                left, right, top, bottom = (int(v) for v in m.groups())
        self._run([self.wmctrl, "-i", "-r", wid, "-b", "remove,maximized_vert,maximized_horz"])
        self._run([self.wmctrl, "-i", "-r", wid, "-e", "0,0,0,%d,%d" % (
            max(50, width - left - right), max(50, height - top - bottom))])

    def close(self, ids):
        if self.wmctrl:
            for i in ids:
                self._run([self.wmctrl, "-i", "-c", "0x%08x" % i])


class Spectrum:
    """Bars for the Music visualiser. A second, silent mpv decodes the playing
    song to low-rate mono PCM - only as fast as the bars use it, because it
    blocks on the pipe - and each bar is the level of one frequency band in a
    short window around the playback position. Uses numpy when available,
    otherwise a small pure-Python FFT (at a lower frame rate)."""
    SR, N, BANDS = 11025, 512, 16
    LO, HI = 50.0, 5000.0

    def __init__(self, mpv):
        self.mpv = mpv
        self.proc = None
        self.path = None
        self.base = 0.0                # song time of the first decoded sample
        self.buf = bytearray()         # s16 samples from sample index buf_start on
        self.buf_start = 0
        try:
            import numpy
            self.np = numpy
        except ImportError:
            self.np = None
        # log-spaced bands; each gets its own FFT bins (no sharing at the low end)
        edges = [self.LO * (self.HI / self.LO) ** (i / float(self.BANDS)) for i in range(self.BANDS + 1)]
        cuts = []
        for f in edges:
            b = max(1, int(round(f * self.N / self.SR)))
            cuts.append(max(b, cuts[-1] + 1) if cuts else b)
        self.bins = [(a, b, math.sqrt(lo * hi)) for a, b, lo, hi in zip(cuts, cuts[1:], edges, edges[1:])]
        self.top_bin = cuts[-1]
        self.window = [0.5 - 0.5 * math.cos(2 * math.pi * i / (self.N - 1)) for i in range(self.N)]
        self.frame_ms = 70 if self.np is not None else 110
        if self.np is not None:
            self.np_window = self.np.array(self.window, dtype=self.np.float32)
        else:                          # tables for the pure-Python FFT
            bits = self.N.bit_length() - 1
            self.bitrev = [int(format(i, "0%db" % bits)[::-1], 2) for i in range(self.N)]
            self.twiddle = [complex(math.cos(-2 * math.pi * k / self.N), math.sin(-2 * math.pi * k / self.N))
                            for k in range(self.N // 2)]

    def stop(self):
        p, self.proc, self.path = self.proc, None, None
        if p is not None:
            signal_group(p, signal.SIGKILL)
            p.stdout.close()
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass

    def _start(self, path, t):
        self.stop()
        t = max(0.0, t)
        try:
            self.proc = subprocess.Popen(
                [self.mpv, "--no-config", "--no-video", "--no-terminal", "--audio-display=no",
                 "--ao=pcm", "--ao-pcm-file=/dev/stdout", "--ao-pcm-waveheader=no", "--audio-format=s16",
                 "--audio-samplerate=%d" % self.SR, "--audio-channels=mono", "--start=%.3f" % t, "--", path],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True)
        except OSError:
            self.proc = None
            return
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.path, self.base = path, t
        self.buf, self.buf_start = bytearray(), 0

    def levels(self, path, t):
        """BANDS levels (0..1) at song time t, or None while the decoder catches up."""
        if self.mpv is None:
            return None
        have = self.buf_start + len(self.buf) // 2
        if path != self.path or t < self.base or t > self.base + have / float(self.SR) + 3:
            self._start(path, t - 0.1)           # new song, or a seek; start a little early
        if self.proc is None:
            return None
        # window centred on t (at the very start of a song: the first N samples)
        end = max(self.N, int((t - self.base) * self.SR) + self.N // 2)
        fd = self.proc.stdout.fileno()
        while self.buf_start + len(self.buf) // 2 < end:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                break
            except OSError:
                chunk = b""
            if not chunk:
                break                            # decoded to the end of the song
            self.buf += chunk
        i0 = end - self.N - self.buf_start
        if self.buf_start + len(self.buf) // 2 < end or i0 < 0:
            return None
        frame = bytes(self.buf[i0 * 2:(i0 + self.N) * 2])
        if i0 > self.N:                          # keep one window back for small time jitter
            drop = i0 - self.N
            del self.buf[:drop * 2]
            self.buf_start += drop
        return self._bands(frame)

    def _fft(self, x):
        """Iterative radix-2 FFT of N real samples (used when numpy is missing)."""
        n, a = self.N, [complex(x[i]) for i in self.bitrev]
        size = 2
        while size <= n:
            half, step = size // 2, n // size
            tw = self.twiddle[::step][:half]
            for start in range(0, n, size):
                for k in range(half):
                    i, j = start + k, start + k + half
                    v = a[j] * tw[k]
                    a[i], a[j] = a[i] + v, a[i] - v
            size *= 2
        return a

    def _bands(self, frame):
        if self.np is not None:
            np = self.np
            x = np.frombuffer(frame, dtype="<i2").astype(np.float32) * self.np_window
            spec = np.abs(np.fft.rfft(x))
            mags = [float(spec[a:b].max()) for a, b, _ in self.bins]
        else:
            xs = array.array("h")
            xs.frombytes(frame)
            if sys.byteorder != "little":
                xs.byteswap()
            spec = self._fft([xs[i] * self.window[i] for i in range(self.N)])
            mags = [max(abs(spec[k]) for k in range(a, b)) for a, b, _ in self.bins]
        full = self.N / 4.0 * 32768            # a full-scale sine after the Hann window
        out = []
        for (_, _, fc), mag in zip(self.bins, mags):
            db = 20 * math.log10(mag / full + 1e-9) + 3.0 * math.log2(fc / 100.0)   # +3 dB/octave tilt
            out.append(clamp((db + 54) / 54.0, 0.0, 1.0))
        return out


def runtime_file(name):
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(), name)


def kill_stray_mpv(markers, proc_dir="/proc"):
    """Kill mpv processes an earlier HomeMenu left running when it crashed: they
    would go on playing and keep the sound card busy. markers: command-line
    arguments that only our own mpv processes have (their IPC sockets)."""
    if not os.path.isdir(proc_dir):
        return 0
    killed = 0
    for pid in os.listdir(proc_dir):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            if os.stat(os.path.join(proc_dir, pid)).st_uid != os.getuid():
                continue
            with open(os.path.join(proc_dir, pid, "cmdline"), "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if args and os.path.basename(args[0]) == b"mpv" and any(m in args for m in markers):
            try:
                os.kill(int(pid), signal.SIGKILL)
                killed += 1
            except OSError:
                pass
    return killed


class MusicPlayer:
    """The Music app's engine. Plays with mpv (driven over its JSON IPC socket)
    and keeps the library: ~/Music plus any USB drive the desktop mounts.
    It lives as long as the menu, so music keeps playing on other screens."""
    POLL_MS = 250
    HANG_S = 8                 # no answer from mpv this long while playing = it hangs
    CRASH_WINDOW = 120         # s: crashes counted together
    ASOUND = "/proc/asound"    # the sound cards there are now

    def __init__(self, ui):
        self.ui = ui
        st = ui.settings
        self.shuffle = st.get("music_shuffle") is True
        self.loop = st.get("music_loop") if st.get("music_loop") in ("off", "all", "one") else "off"
        v = st.get("music_volume")
        self.volume = int(clamp(v, 0, 100)) if isinstance(v, (int, float)) and not isinstance(v, bool) else 70
        dev = st.get("music_device")
        self.device = dev if isinstance(dev, str) and dev else None    # None: use the headphone jack
        self.auto_device = None    # the jack, picked for this session when device is None
        self.devices = None        # [(name, description)] from mpv once it has started
        self.ao_warned = False
        self.moved_at = 0.0        # when time-pos last changed (stall detection)
        self.stall_warned = False
        self.log_path = os.path.join(os.environ.get("XDG_CACHE_HOME") or
                                     os.path.join(os.path.expanduser("~"), ".cache"), "homemenu", "mpv.log")
        eq = st.get("music_eq")
        self.eq = [int(clamp(g, -EQ_MAX, EQ_MAX)) for g in eq] if isinstance(eq, list) and len(eq) == 10 and \
            all(isinstance(g, int) and not isinstance(g, bool) for g in eq) else [0] * 10
        self.eq_on = st.get("music_eq_on") is not False
        self.eq_preset = st.get("music_eq_preset") if isinstance(st.get("music_eq_preset"), str) else "Flat"
        self.pending_seek = None
        self.loaded, self.unavailable = False, 0
        self.restarted_for = None        # restart a stuck mpv by itself once per song
        self.mpv = shutil.which("mpv")
        self.spectrum = Spectrum(self.mpv)
        self.time_at = 0.0         # when time_pos was last updated (to interpolate)
        self.proc = None
        self.sock = None
        self.sock_path = runtime_file("homemenu-mpv-%d.sock" % os.getuid())
        stray = kill_stray_mpv([("--input-ipc-server=" + p).encode() for p in
                                (self.sock_path, runtime_file("homemenu-video-%d.sock" % os.getuid()))])
        if stray:
            self._log("stopped %d mpv left running by an earlier HomeMenu" % stray)
        # failsafes
        desc = st.get("music_device_desc")
        self.device_desc = desc if isinstance(desc, str) else None
        self.fallback = self.fallback_why = None   # used instead of the chosen output while it is gone/broken
        self.changed = None        # (when, device, fallback) just before the user picked an output
        self.failover_at = 0.0     # the last automatic output change
        self.ao_failed_at = 0.0    # when mpv last said it could not open the output
        self.crashes = []          # when mpv died lately (to stop a crash loop)
        self.crash_track = None    # the song it died on last time
        self.last_rx = 0.0         # when mpv last said anything (a hung mpv says nothing)
        self.dead = False          # the socket broke: mpv is gone (handled on the next poll)
        self.rbuf = b""
        self.outbox = []
        self.t_start = 0.0
        self.req = 0
        self.req_names = {}
        self.stale_req = 0         # time-pos answers up to this request predate a seek/new song
        self.entry = None          # mpv playlist entry of the current file ("pending" while loading)
        self.closed = False
        self.n = 0
        # library
        self.results = queue.Queue()               # answers from worker threads
        self.tracks, self.sources = [], []
        self.scanning = self.rescan = False
        self.mounts = removable_mounts()
        # playback
        self.queue, self.order, self.pos = [], [], -1
        self.track = None
        self.state = "stopped"                     # stopped | playing | paused
        self.time_pos, self.duration = 0.0, None
        self.bitrate, self.hist, self.hist_n = None, [], 0
        self.meta, self.params = {}, {}
        self.errors = 0
        self.art, self.art_cache = None, {}
        self.meta_lookup = False
        self.ejected = set()                       # drives ejected from Settings (no "removed" toast)
        self.start_scan()
        ui.root.after(self.POLL_MS, self.poll)

    # ------------------------------------------------------------ library
    def start_scan(self):
        if self.scanning:
            self.rescan = True
            return
        self.scanning = True
        sources = [(os.path.basename(d.rstrip(os.sep)) or d, d, "local") for d in music_dirs()]
        sources += [(os.path.basename(p), p, "usb") for p in self.mounts]

        def work():
            self.results.put(("scan", sources, scan_music(sources)))
        threading.Thread(target=work, daemon=True).start()

    def check_mounts(self):
        now = removable_mounts()
        if now == self.mounts:
            return
        added = [p for p in now if p not in self.mounts]
        gone = [p for p in self.mounts if p not in now]
        self.mounts = now
        if gone:
            def on_gone(path):
                return any(path.startswith(g + os.sep) for g in gone)
            if self.track is not None and on_gone(self.track["path"]):
                self.stop()
                self.track, self.art = None, None
            cur = self.track
            keep = [t for t in self.queue if not on_gone(t["path"])]
            if len(keep) != len(self.queue):
                self.queue = keep
                if cur is not None and any(t is cur for t in keep):
                    self._make_order(next(i for i, t in enumerate(keep) if t is cur))
                else:
                    self.queue, self.order, self.pos = [], [], -1
            if not all(g in self.ejected for g in gone):
                self.ui.toast("USB drive removed")
            self.ejected -= set(gone)
        if added:
            self.ui.toast("USB drive %s connected" % self.ui.fit(os.path.basename(added[0]), 12, True, 150))
        self.start_scan()
        self.ui.music_changed(track=True)

    # --------------------------------------------------------------- loop
    def poll(self):
        if self.closed:
            return
        try:
            self.n += 1
            self._drain()
            if self.n % 8 == 0:
                self.check_mounts()
                self.check_output()
            if self.proc is not None:
                self._io()
            if (self.proc is not None and self.sock is not None and self.state != "stopped" and self.req_names
                    and time.time() - self.last_rx > self.HANG_S):
                self._crashed("mpv stopped answering")
            if self.state == "playing" and self.sock is not None:
                self.get("time-pos")
                still = time.time() - self.moved_at if self.moved_at else 0
                if (self.duration and self.entry != "pending" and still > 3
                        and self.time_pos >= self.duration - 0.6):
                    # sitting at the very end of the song: it is over
                    self._log("song stayed at its end; playing the next one")
                    self.next(auto=True)
                elif (not self.stall_warned and self.duration and self.moved_at and still > 6
                      and self.time_pos < self.duration - 0.6):     # the very end is handled above
                    # mpv has the song open but its clock does not move
                    self.stall_warned = True
                    self._log("stalled at %.2f s on audio device %s" % (self.time_pos, self.output()))
                    if self.restarted_for != self.track["path"]:
                        self.restarted_for = self.track["path"]
                        self.restart(auto=True)           # usually enough
                    elif self.output() != "auto":         # still stuck: probably the output
                        self.failover("stuck")
                    else:
                        self.ui.toast("Song is stuck - try Settings > Music > Restart, "
                                      "or pick another output", 5000)
                if self.n % 2 == 0 and self.bitrate is not None:   # bitrate monitor: 2 samples/s
                    self.hist = (self.hist + [self.bitrate])[-60:]
                    self.hist_n += 1
            self.ui.music_changed()
        finally:
            if not self.closed:
                self.ui.root.after(self.POLL_MS, self.poll)

    def _drain(self):
        while True:
            try:
                item = self.results.get_nowait()
            except queue.Empty:
                return
            if item[0] == "scan":
                self.sources, self.tracks = item[1], item[2]
                self.scanning = False
                if self.rescan:
                    self.rescan = False
                    self.start_scan()
                self.ui.music_changed(library=True)
            else:
                _, path, res = item
                img = self._photo(res)
                if len(self.art_cache) >= 40:
                    self.art_cache.pop(next(iter(self.art_cache)))
                self.art_cache[path] = img
                if self.track is not None and self.track["path"] == path:
                    self.art = img
                    self.ui.music_changed(art=True)

    def _photo(self, res):
        if res is None:
            return None
        data, k = res
        try:
            img = tk.PhotoImage(master=self.ui.root, data=data)
            return img.subsample(k) if k > 1 else img
        except tk.TclError:
            return None

    def online_args(self, artist, album, title, stem):
        """What to look up online for a song, or None (switched off / too little to go on)."""
        ui = self.ui
        if not ui.cover_fetch or not ui.cover_sources:
            return None
        if not artist and " - " in stem:              # "Artist - Title.mp3"
            artist, title = (x.strip() for x in stem.split(" - ", 1))
            artist = re.sub(r"^\d+[\s.]*", "", artist)  # "01 Artist"
        if not artist or not (album or title):
            return None
        return artist, album, title, list(ui.cover_sources), ui.spotify_creds()

    def _load_art(self):
        t = self.track
        path = t["path"]
        self.meta_lookup = False
        if path in self.art_cache:
            self.art = self.art_cache[path]
            return
        self.art = None
        size = self.ui.art_px
        online = self.online_args(t["artist"], t["album"], t["title"] if t["title"] != t["name"] else "", t["name"])

        def work():
            try:
                data = embedded_art(path) or folder_art(path)
                if not data and online:                 # nothing on disk: ask the internet
                    data = fetch_cover(*online)
                res = art_to_tk(data, size) if data else None
            except Exception as e:     # a strange file must never break the player
                print("homemenu: cover art of %s: %s" % (path, e), file=sys.stderr)
                res = None
            self.results.put(("art", path, res))
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- mpv
    def output(self):
        """The audio device mpv should use ("auto" = the system default). While
        the chosen one is unplugged or broken, a fallback is used instead."""
        return self.fallback or self.device or self.auto_device or "auto"

    def device_label(self, name):
        for n, d in self.devices or []:
            if n == name:
                return d
        if name == "auto":
            return "the system default"
        return self.device_desc if name == self.device and self.device_desc else name

    def device_present(self, name):
        """Is this output there? ALSA cards are looked up in /proc/asound (mpv's
        list of them does not change when one is unplugged); others (PulseAudio,
        PipeWire, Bluetooth) by mpv's list, which it keeps up to date."""
        if not name or name == "auto":
            return True
        card = re.search(r"CARD=([^,]+)", name)
        if name.startswith("alsa/") and card and os.path.isdir(self.ASOUND):
            return os.path.exists(os.path.join(self.ASOUND, card.group(1)))
        if self.devices:
            return name in {n for n, _ in self.devices}
        return True

    def fallback_for(self, bad):
        """Where the sound goes when `bad` does not work: the headphone jack, or
        else the system default."""
        jack = headphone_device(self.devices or [])
        if jack and jack != bad and self.device_present(jack):
            return jack
        return "auto"

    def set_device(self, name, desc=None):
        self.changed = (time.time(), self.device, self.fallback)
        self.device = name
        self.device_desc = desc
        self.fallback = self.fallback_why = None
        self.ao_warned = self.stall_warned = False
        self.moved_at = time.time()
        self.send("set_property", "audio-device", self.output())
        self.ui.save_settings()
        self.ui.music_changed(library=True)

    def _apply_output(self, resume=None):
        """Use output() now: a fresh mpv carrying on where it was (switching a
        broken output in place can hang), or just the setting when stopped.
        resume: (position, paused) when mpv has just died mid-song."""
        if resume is not None:
            self._load(start=resume[0], paused=resume[1])
            return
        if self.proc is None:
            return
        if self.state != "stopped" and self.track is not None:
            self.restart(quiet=True)
        else:
            self.send("set_property", "audio-device", self.output())

    def failover(self, why, resume=None):
        """The output does not work (why: "gone", "failed", "stuck", "crash"):
        go back to the output that worked if the user has just changed it,
        otherwise play through the headphone jack or the system default."""
        now = time.time()
        if now - self.failover_at < 5:             # one change at a time
            return False
        self.failover_at = now
        bad = self.output()
        if why != "gone" and self.changed is not None and now - self.changed[0] < 30:
            _, dev, fb = self.changed
            self.changed = None
            if (fb or dev or self.auto_device or "auto") != bad:
                self.device, self.fallback = dev, fb
                self.fallback_why = "failed" if fb else None
                self._log("audio output %s %s; back to %s" % (bad, why, self.output()))
                self.ui.toast("Couldn't play through %s - back to %s" % (
                    self.ui.fit(self.device_label(bad), 12, True, 100),
                    self.ui.fit(self.device_label(self.output()), 12, True, 100)), 4500)
                self.ui.save_settings()
                self._apply_output(resume)
                self.ui.music_changed(library=True)
                return True
        fb = self.fallback_for(bad)
        if fb == bad:
            self._log("audio output %s %s and there is nothing else to try" % (bad, why))
            if why != "gone":
                self.stop()
                self.ui.toast("No working audio output - check Music > Output", 5000)
            return False
        self.fallback, self.fallback_why = fb, ("gone" if why == "gone" else "failed")
        self._log("audio output %s %s; using %s" % (bad, why, fb))
        self.ui.toast("%s %s - playing through %s" % (
            self.ui.fit(self.device_label(bad), 12, True, 100),
            "isn't connected" if why == "gone" else "isn't working",
            self.ui.fit(self.device_label(fb), 12, True, 100)), 4500)
        self._apply_output(resume)
        self.ui.music_changed(library=True)
        return True

    def check_output(self):
        """Every 2 s: has the chosen output gone (or come back)?"""
        want = self.device or self.auto_device
        if not want or want == "auto":
            return
        if not self.device_present(want):
            if self.fallback is None:
                self.failover("gone")
            elif self.fallback_why == "failed":
                self.fallback_why = "gone"          # unplugged after failing: welcome it back later
        elif self.fallback is not None and self.fallback_why == "gone":
            self.fallback = self.fallback_why = None
            self._log("audio output %s is back" % want)
            self.ui.toast("Back to %s" % self.ui.fit(self.device_label(want), 12, True, 180), 3000)
            self._apply_output()
            self.ui.music_changed(library=True)

    def _log(self, line):
        """mpv's warnings and errors go to ~/.cache/homemenu/mpv.log."""
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a") as f:
                f.write(time.strftime("%H:%M:%S ") + line + "\n")
        except OSError:
            pass

    def _start(self):
        """Make sure mpv is running. Returns False (and says why) if it can't."""
        if self.proc is not None and self.proc.poll() is not None:
            self._lost()
        if self.proc is not None:
            return True
        if not self.mpv:
            self.ui.toast("Install mpv: sudo apt install mpv", 3500)
            return False
        want = self.device or self.auto_device
        if self.fallback is None and want and not self.device_present(want):
            self.fallback, self.fallback_why = self.fallback_for(want), "gone"
            self._log("audio output %s is not there; starting with %s" % (want, self.fallback))
            self.ui.toast("%s isn't connected - playing through %s" % (
                self.ui.fit(self.device_label(want), 12, True, 100),
                self.ui.fit(self.device_label(self.fallback), 12, True, 100)), 4500)
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass
        try:                                           # keep the log, but not forever
            if os.path.getsize(self.log_path) > 256 * 1024:
                open(self.log_path, "w").close()
        except OSError:
            pass
        self._log("starting mpv on %s" % self.output())
        try:
            err = open(self.log_path, "ab")             # anything mpv prints when it dies goes in the log
        except OSError:
            err = subprocess.DEVNULL
        try:
            self.proc = subprocess.Popen(
                mpv_args(self.mpv, self.sock_path, self.volume, self.output()),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                start_new_session=True)
        except OSError:
            self.proc = None
            self.ui.toast("Could not start mpv")
            return False
        finally:
            if err is not subprocess.DEVNULL:
                err.close()
        self.sock, self.rbuf, self.outbox, self.req_names = None, b"", [], {}
        self.t_start = self.last_rx = time.time()
        self.dead = False
        for i, prop in enumerate(("pause", "duration", "metadata", "audio-params", "audio-bitrate",
                                  "audio-device-list", "idle-active"), 1):
            self.send("observe_property", i, prop)
        self.send("request_log_messages", "warn")
        self.send("set_property", "loop-file", "inf" if self.loop == "one" else "no")
        self.apply_eq()
        return True

    # ---------------------------------------------------------- equaliser
    def apply_eq(self):
        self.send("set_property", "af", eq_filter(self.eq) if self.eq_on else "")

    def set_eq(self, gains=None, on=None, preset=None):
        if gains is not None:
            self.eq = [int(clamp(g, -EQ_MAX, EQ_MAX)) for g in gains]
            names = [n for n, g in EQ_PRESETS if list(g) == self.eq]
            self.eq_preset = preset or (names[0] if names else "Custom")
        if on is not None:
            self.eq_on = on
        self.apply_eq()
        self.ui.save_settings()

    # ------------------------------------------------------------ restart
    def restart(self, auto=False, quiet=False):
        """Start mpv afresh (it can get stuck) and carry on with the same song,
        from where it was."""
        t, pos, state = self.track, self.now(), self.state
        self.spectrum.stop()
        p, s = self.proc, self.sock
        self.proc = self.sock = None
        self.outbox = []
        if s is not None:
            s.close()
        if p is not None:
            signal_group(p, signal.SIGKILL)
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        self.state = "stopped"
        self._log("restarted mpv%s" % (" (stuck)" if auto else ""))
        if t is not None and state != "stopped" and self.order:
            self._load(start=pos, paused=state == "paused")
        elif self.mpv:
            self._start()
        if not quiet:
            self.ui.toast("Music player restarted" + (" - it was stuck" if auto else ""), 3000)
        self.ui.music_changed(track=True)

    def send(self, *cmd):
        self._queue({"command": list(cmd)})

    def get(self, prop):
        self.req += 1
        self.req_names[self.req] = prop
        self._queue({"command": ["get_property", prop], "request_id": self.req})

    def _queue(self, msg):
        if self.proc is None:
            return
        self.outbox.append(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")
        self._flush()

    def _flush(self):
        while self.sock is not None and self.outbox:
            try:
                n = self.sock.send(self.outbox[0])
            except BlockingIOError:
                return
            except OSError:                        # mpv is gone; the next poll deals with it
                self.dead = True
                self.sock.close()
                self.sock = None
                return
            if n < len(self.outbox[0]):
                self.outbox[0] = self.outbox[0][n:]
                return
            self.outbox.pop(0)

    def _io(self):
        if self.dead or self.proc.poll() is not None:
            self._crashed("mpv quit")
            return
        if self.sock is None:                      # mpv still starting up
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.sock_path)
            except OSError:
                s.close()
                if time.time() - self.t_start > 8:
                    self._crashed("mpv did not start")
                return
            s.setblocking(False)
            self.sock = s
            self.last_rx = time.time()
        self._flush()
        while self.sock is not None:
            try:
                chunk = self.sock.recv(65536)
            except BlockingIOError:
                break
            except OSError:
                chunk = b""
            if not chunk:
                self._crashed("mpv closed its connection")
                return
            self.rbuf += chunk
            self.last_rx = time.time()
        lines = self.rbuf.split(b"\n")
        self.rbuf = lines.pop()
        for line in lines:
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(msg, dict):
                self._handle(msg)

    def _crashed(self, why):
        """mpv died, hangs or never started: start it again and carry on with
        the song (or skip a song it keeps dying on), and stop trying when it
        keeps crashing - after trying another output."""
        t, pos, state = self.track, self.now(), self.state
        p = self.proc
        code = p.poll() if p is not None else None
        self._log("%s%s" % (why, "" if code is None else " (exit code %s)" % code))
        self._lost()
        if self.closed or t is None or state == "stopped" or not self.order:
            return                                 # nothing was playing: mpv starts again when needed
        now = time.time()
        self.crashes = [x for x in self.crashes if now - x < self.CRASH_WINDOW] + [now]
        n, again = len(self.crashes), self.crash_track == t["path"]
        self.crash_track = t["path"]
        if n >= 5:
            self.ui.toast("The music player keeps crashing - see Settings > Music", 5000)
            self._log("crashed %d times in %d s; giving up" % (n, self.CRASH_WINDOW))
            return
        if again and n >= 2:                       # it dies on this song: skip it
            self._log("crash %d, again on %s: skipping it" % (n, t["name"]))
            self.ui.toast("Skipped %s - the player crashed on it" % self.ui.fit(t["name"], 12, True, 130), 3500)
            self.next(auto=True)
            return
        if n >= 3 and self.output() != "auto" and self.failover("crash", (pos, state == "paused")):
            return                                 # (it carries on, through another output)
        self._log("crash %d: carrying on with %s at %.1f s" % (n, t["name"], pos))
        self.ui.toast("The music player stopped - carrying on", 2500)
        self._load(start=pos, paused=state == "paused")

    def _lost(self, msg=None):
        if self.sock is not None:
            self.sock.close()
        self.sock = None
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            signal_group(p, signal.SIGKILL)
        self.outbox, self.req_names, self.dead = [], {}, False
        self.spectrum.stop()
        if self.state != "stopped" and msg:
            self.ui.toast(msg)
        self.state = "stopped"
        self.ui.music_changed()

    def _handle(self, msg):
        ev = msg.get("event")
        if ev == "property-change":
            self._prop(msg.get("name"), msg.get("data"))
        elif ev == "start-file":
            self.entry = msg.get("playlist_entry_id")
        elif ev == "end-file":
            # only the file we are showing; ignore the one a new loadfile replaced.
            # Some mpv versions leave the entry id out: a missing id counts as a match.
            eid = msg.get("playlist_entry_id")
            if self.state == "stopped":
                return                             # (a late message about a song the user stopped)
            if self.entry != "pending" and (eid is None or self.entry is None or eid == self.entry):
                if msg.get("reason") == "eof":
                    self.next(auto=True)
                elif msg.get("reason") == "error":
                    if "audio output" in str(msg.get("file_error", "")).lower() or \
                            time.time() - self.ao_failed_at < 5:
                        self._output_failed()      # the output, not the song
                    else:
                        self._failed()
        elif ev == "file-loaded":
            self.errors = 0
            self.loaded, self.unavailable = True, 0
            if self.pending_seek:                 # after a restart: back to where it was
                self.send("seek", self.pending_seek, "absolute")
                self.time_pos, self.time_at = self.pending_seek, time.time()
                self.stale_req = self.req
                self.pending_seek = None
        elif ev == "log-message":
            prefix, level = str(msg.get("prefix", "")), str(msg.get("level", ""))
            text = str(msg.get("text", "")).strip()
            self._log("[%s] %s: %s" % (prefix, level, text))
            if re.search(r"Could not open/initialize audio device", text):
                self._output_failed()              # mpv has no sound at all
            elif (prefix.startswith("ao") and level in ("warn", "error", "fatal") and self.output() != "auto" and
                  re.search(r"device lost|no such device|disconnected|unplugged|broken pipe|"
                            r"input/output error|resource busy", text, re.I)):
                self._output_failed()              # the chosen output went wrong
        elif ev is None and msg.get("request_id") in self.req_names:
            name = self.req_names.pop(msg["request_id"])
            if name == "time-pos" and msg["request_id"] <= self.stale_req:
                return
            if name == "time-pos":
                # no position while a loaded song should be playing = mpv has finished
                # it (a missed end-of-file event, or a song shorter than it claimed)
                if msg.get("error") == "success":
                    self.unavailable = 0
                elif self.loaded and self.state == "playing" and self.entry != "pending":
                    self.unavailable += 1
                    if self.unavailable >= 3:
                        self._log("no playback position any more; playing the next song")
                        self.next(auto=True)
                    return
            if msg.get("error") == "success":
                self._prop(name, msg.get("data"))

    def _prop(self, name, data):
        num = isinstance(data, (int, float)) and not isinstance(data, bool)
        if name == "pause" and isinstance(data, bool):
            if self.state != "stopped":
                self.state = "paused" if data else "playing"
        elif name == "time-pos":
            if num:
                if abs(float(data) - self.time_pos) > 0.01:
                    self.moved_at = time.time()
                self.time_pos = float(data)
                self.time_at = time.time()
        elif name == "duration":
            self.duration = float(data) if num and data > 0 else None
        elif name == "metadata":
            self.meta = {str(k).lower(): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
            self._meta_cover()
        elif name == "audio-params":
            self.params = data if isinstance(data, dict) else {}
        elif name == "audio-bitrate":
            self.bitrate = float(data) if num and data > 0 else None
        elif name == "idle-active":
            # mpv went idle although we are playing: the song ended and the
            # end-of-file event was missed - move on rather than sit there
            if data is True and self.state == "playing" and self.entry != "pending":
                self._log("mpv went idle at the end of a song; playing the next one")
                self.next(auto=True)
        elif name == "audio-device-list" and isinstance(data, list):
            self.devices = [(d["name"], str(d.get("description") or d["name"])) for d in data
                            if isinstance(d, dict) and isinstance(d.get("name"), str)]
            if self.device is None and self.auto_device is None:
                jack = headphone_device(self.devices)
                if jack:
                    self.auto_device = jack
                    self.send("set_property", "audio-device", jack)
            self.ui.root.after(0, self.check_output)   # a Bluetooth speaker / USB card may have gone
            self.ui.music_changed(library=True)

    def release_drive(self, mount):
        """Before ejecting: stop playing from that drive and close its files."""
        self.ejected.add(mount)
        if self.track is not None and self.track["path"].startswith(mount + os.sep):
            self.stop()
        self.spectrum.stop()

    def now(self):
        """Playback position right now (time-pos arrives 4 times a second)."""
        t = self.time_pos
        if self.state == "playing" and self.time_at and time.time() - self.moved_at < 1.5:   # (not if stuck)
            t += min(1.0, time.time() - self.time_at)
        return min(t, self.duration) if self.duration else t

    def _meta_cover(self):
        """Songs without tags: once mpv reports artist/title, try the online lookup."""
        t, meta = self.track, self.meta
        if t is None or self.art is not None or self.meta_lookup or t["artist"] or not meta.get("artist"):
            return
        online = self.online_args(meta.get("artist", ""), meta.get("album", ""), meta.get("title", ""), t["name"])
        if not online:
            return
        self.meta_lookup = True
        path, size = t["path"], self.ui.art_px

        def work():
            try:
                data = fetch_cover(*online)
                res = art_to_tk(data, size) if data else None
            except Exception as e:     # never break the player over a cover
                print("homemenu: cover lookup: %s" % e, file=sys.stderr)
                res = None
            if res is not None:
                self.results.put(("art", path, res))
        threading.Thread(target=work, daemon=True).start()

    def _output_failed(self):
        self.ao_failed_at = time.time()
        if self.state != "stopped":                # after this message has been handled
            self.ui.root.after(0, lambda: self.state != "stopped" and self.failover("failed"))
        elif not self.ao_warned:                   # nothing playing: just say so
            self.ao_warned = True
            self.ui.toast("Couldn't open %s - try another output" %
                          self.ui.fit(self.device_label(self.output()), 12, True, 150), 4000)

    def _failed(self):
        self.errors += 1
        if self.errors >= len(self.order):
            self.stop()
            self.ui.toast("Can't play these files")
            return
        self.ui.toast("Can't play %s" % self.ui.fit(self.track["name"], 12, True, 170))
        self.next(auto=True)

    # ----------------------------------------------------------- controls
    def play_list(self, tracks, start=0):
        if not tracks or not self._start():
            return
        self.queue = list(tracks)
        self._make_order(start)
        self._load()

    def _make_order(self, first):
        n = len(self.queue)
        if self.shuffle:
            rest = [i for i in range(n) if i != first]
            random.shuffle(rest)
            self.order, self.pos = [first] + rest, 0
        else:
            self.order, self.pos = list(range(n)), first

    def _load(self, start=0.0, paused=False):
        if not self._start():
            return
        self.track = self.queue[self.order[self.pos]]
        self.state = "paused" if paused else "playing"
        self.pending_seek = start if start > 0.5 else None
        self.loaded, self.unavailable = False, 0
        self.time_pos, self.duration, self.bitrate = 0.0, None, None
        self.time_at = time.time()
        self.hist, self.meta, self.params = [], {}, {}
        self.entry = "pending"
        self.stale_req = self.req
        self.moved_at, self.stall_warned = time.time(), False
        self.send("loadfile", self.track["path"], "replace")
        self.send("set_property", "pause", paused)
        self._load_art()
        self.ui.music_changed(track=True)

    def toggle(self):
        if self.state == "playing":
            self.state = "paused"
            self.send("set_property", "pause", True)
        elif self.state == "paused":
            self.state = "playing"
            self.moved_at = time.time()
            self.send("set_property", "pause", False)
        elif self.order:
            self._load()
        elif self.tracks:
            self.play_list(self.tracks, random.randrange(len(self.tracks)) if self.shuffle else 0)
        else:
            self.ui.toast("No music found")
        self.ui.music_changed()

    def next(self, auto=False):
        if not self.order:
            return
        if self.pos + 1 < len(self.order):
            self.pos += 1
        elif self.loop != "off":
            self.pos = 0
        else:
            self.pos = 0                    # play starts the list again
            self.stop()
            if not auto:
                self.ui.toast("End of the playlist")
            return
        self._load()

    def prev(self):
        if not self.order:
            return
        if self.state != "stopped" and self.time_pos > 3:
            self.seek(0)
            return
        if self.pos > 0:
            self.pos -= 1
        elif self.loop != "off":
            self.pos = len(self.order) - 1
        self._load()

    def stop(self):
        self.send("stop")
        self.spectrum.stop()
        self.state = "stopped"
        self.time_pos, self.bitrate, self.hist = 0.0, None, []
        self.ui.music_changed()

    def seek(self, t):
        if self.state != "stopped":
            self.send("seek", float(t), "absolute")
            self.time_pos = float(t)
            self.time_at = time.time()
            self.stale_req = self.req
            self.moved_at = time.time()
            self.ui.music_changed()

    def change_volume(self, d):
        self.volume = int(clamp(self.volume + d, 0, 100))
        self.send("set_property", "volume", self.volume)
        self.ui.save_settings()
        self.ui.music_changed()

    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        if self.order:
            self._make_order(self.order[self.pos])
        self.ui.save_settings()
        self.ui.toast("Shuffle on" if self.shuffle else "Shuffle off", 1200)
        self.ui.music_changed()

    def cycle_loop(self):
        self.loop = {"off": "all", "all": "one", "one": "off"}[self.loop]
        self.send("set_property", "loop-file", "inf" if self.loop == "one" else "no")
        self.ui.save_settings()
        self.ui.toast({"off": "Repeat off", "all": "Repeat all", "one": "Repeat one"}[self.loop], 1200)
        self.ui.music_changed()

    def shutdown(self):
        self.closed = True
        self.spectrum.stop()
        p, s = self.proc, self.sock
        self.proc = self.sock = None
        if s is not None:
            try:
                s.setblocking(True)
                s.settimeout(0.5)
                s.sendall(b'{"command": ["quit"]}\n')
            except OSError:
                pass
            s.close()
        if p is not None:
            if s is None:
                signal_group(p, signal.SIGTERM)
            try:
                p.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                signal_group(p, signal.SIGKILL)
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass


class Button:
    """A tappable rectangle. `paged` buttons move with the page carousel."""

    def __init__(self, rect, cb=None, body=None, color=None, paged=False, tile=None, app=None):
        self.rect, self.cb, self.body, self.color = rect, cb, body, color
        self.paged, self.tile, self.app = paged, tile, app
        self.label = None        # text item, set by Launcher.make_button
        self.enabled = True
        self.down = False

    def press(self, canvas, down):
        if down == self.down:
            return
        self.down = down
        if self.body is not None and self.color:
            canvas.itemconfig(self.body, fill=shade(self.color, -0.18) if down else self.color)

    def recolor(self, canvas, color):
        self.color = color
        if self.body is not None:
            canvas.itemconfig(self.body, fill=color)


class ListView:
    """Touch-scrolled list for screens, with momentum: a flick keeps it gliding.
    Only the rows on screen are drawn, so a music library with thousands of
    songs stays quick on a Pi 3.
    draw_row(i, y, pressed) draws row i at y using tags ("scr", "list")."""
    FRICTION = 0.94          # speed kept per 16 ms while gliding
    MIN_FLING = 250          # px/s needed to start gliding

    def __init__(self, ui, top, bottom, count, row_h, draw_row, on_tap, scroll=0):
        self.ui, self.top, self.bottom = ui, top, bottom
        self.row_h, self.draw_row, self.on_tap = row_h, draw_row, on_tap
        self.owner = ui.screen
        self.scroll = scroll
        self.touch = None
        self.pressed = None
        self.last_x = 0
        self.v = 0.0
        self._fling = None
        self.set_count(count)

    def set_count(self, count):
        self.count = count
        self.min_scroll = min(0, (self.bottom - self.top) - count * self.row_h)
        self.scroll = clamp(self.scroll, self.min_scroll, 0)
        self.redraw()

    def redraw(self):
        ui, c, R = self.ui, self.ui.c, self.row_h
        c.delete("list")
        first = max(0, int(-self.scroll // R))
        last = min(self.count, int((self.bottom - self.top - self.scroll) // R) + 1)
        for i in range(first, last):
            self.draw_row(i, self.top + self.scroll + i * R, i == self.pressed)
        if self.min_scroll < 0:                             # scroll indicator
            view = self.bottom - self.top
            bh = max(24.0, view * view / float(self.count * R))
            y = self.top + (self.scroll / float(self.min_scroll)) * (view - bh)
            rrect(c, ui.W - 5, y, ui.W - 1, y + bh, 2, fill=MUTED, outline="", tags=("scr", "list"))
        for tag in ("chrome", "dlg", "toast"):              # rows slide under the bars
            c.tag_raise(tag)

    def scroll_to(self, s):
        s = clamp(s, self.min_scroll, 0)
        if s != self.scroll:
            self.scroll = s
            self.redraw()
            return True
        return False

    def stop(self):
        if self._fling is not None:
            self.ui.root.after_cancel(self._fling)
            self._fling = None

    def _glide(self):
        self._fling = None
        if self.ui.screen is not self.owner:              # screen closed meanwhile
            return
        now = time.time()
        dt = min(0.1, now - self._t)
        self._t = now
        self.v *= self.FRICTION ** (dt / 0.016)
        if abs(self.v) < 30 or not self.scroll_to(self.scroll + self.v * dt):
            return                                         # slowed down, or hit an end
        self._fling = self.ui.root.after(20, self._glide)

    def press(self, x, y):
        gliding = self._fling is not None
        self.stop()
        self.last_x = x
        if not self.count or not (self.top <= y < self.bottom):
            return
        i = int((y - self.top - self.scroll) // self.row_h)
        row = i if 0 <= i < self.count and not gliding else None    # a tap only stops a glide
        self.touch = dict(y0=y, s0=self.scroll, moved=False, row=row, samples=[(time.time(), y)])
        if row is not None:
            self.pressed = row
            self.redraw()

    def motion(self, x, y):
        t = self.touch
        if t is None:
            return
        t["samples"] = (t["samples"] + [(time.time(), y)])[-6:]
        if not t["moved"] and abs(y - t["y0"]) > DRAG_PX:
            t["moved"] = True
            if self.pressed is not None:
                self.pressed = None
                self.redraw()
        if t["moved"]:
            self.scroll_to(t["s0"] + (y - t["y0"]))

    def release(self, x, y):
        t, self.touch = self.touch, None
        if t is None:
            return
        if self.pressed is not None:
            self.pressed = None
            self.redraw()
        if t["moved"]:
            t1, y1 = t["samples"][-1]
            t0, y0 = next((s for s in t["samples"] if t1 - s[0] <= 0.12), t["samples"][0])
            self.v = (y1 - y0) / (t1 - t0) if t1 > t0 else 0.0
            if abs(self.v) >= self.MIN_FLING:
                self._t = time.time()
                self._fling = self.ui.root.after(16, self._glide)
        elif t["row"] is not None:
            self.on_tap(t["row"])


# ===================================================================== screens
def drop_images(obj):
    """Let go of the Tk images a closed screen holds - here, in the main
    thread. Screens sit in reference cycles (their buttons call back into
    them), so Python's cycle collector frees them later, in whichever thread
    it happens to run; Tk can't delete an image from a worker thread, and the
    picture (a document page can be megabytes) would be lost memory."""
    for k, v in list(vars(obj).items()):
        if isinstance(v, tk.PhotoImage):
            setattr(obj, k, None)
        elif isinstance(v, (dict, list, tuple, set)):
            items = v.values() if isinstance(v, dict) else v
            if any(isinstance(x, tk.PhotoImage) for x in items):
                setattr(obj, k, None)       # (not .clear(): it may be shared, e.g. ui.thumbs)


class Screen:
    """Base class for built-in full-screen apps."""
    title = ""
    chrome = True        # title bar + Back button

    def __init__(self, ui):
        self.ui = ui
        self.buttons = []
        self._timers = {}

    def build(self, top, bottom): pass
    def tick(self): pass
    def on_press(self, x, y): pass
    def on_motion(self, x, y): pass
    def on_release(self, x, y): pass
    def close(self): pass

    def bar_actions(self):
        """Extra buttons for the bottom bar, next to Back: [(label, callback)]."""
        return []

    def back(self):
        """The Back button; screens with pages override it to go up a level."""
        self.ui.close_screen()

    def repeat(self, ms, fn, key="main"):
        """Call fn every ms milliseconds while this screen is open."""
        def run():
            if self.ui.screen is self:
                fn()
                self._timers[key] = self.ui.root.after(ms, run)
        self._timers[key] = self.ui.root.after(ms, run)

    def later(self, ms, fn, key):
        """Call fn once after ms milliseconds, unless the screen closes first."""
        self.cancel(key)

        def run():
            self._timers.pop(key, None)
            if self.ui.screen is self:
                fn()
        self._timers[key] = self.ui.root.after(ms, run)

    def cancel(self, key):
        job = self._timers.pop(key, None)
        if job is not None:
            self.ui.root.after_cancel(job)

    def cancel_timers(self):
        for job in self._timers.values():
            self.ui.root.after_cancel(job)
        self._timers.clear()


class SettingsScreen(Screen):
    """Settings: a menu (like the 3DS System Settings) with pages for Display,
    General, Wi-Fi, Bluetooth and USB drives. Back goes up to the menu."""
    MENU = (("display", "Display", "sun", "#e8833a"), ("general", "General", "gear", "#6c7380"),
            ("music", "Music", "music", "#d64f8e"), ("games", "Games", "gamepad", "#e05252"),
            ("tv", "TV", "tv", "#7a5cc4"),
            ("wifi", "Wi-Fi", "wifi", "#2f9fb8"), ("bluetooth", "Bluetooth", "bluetooth", "#4a78d9"),
            ("usb", "USB drives", "usb", "#3fae6a"))

    PARENT = {"style": "display", "tic_browse": "games", "tic_installed": "games"}   # the rest: under the menu

    def __init__(self, ui):
        Screen.__init__(self, ui)
        pages = {k: name for k, name, _, _ in self.MENU}
        pages.update(style="Style", tic_browse="tic80.com", tic_installed="Downloaded games")
        self.page = ui.settings_page if ui.settings_page in pages else "menu"
        self.title = pages.get(self.page, "Settings")

    def back(self):
        if self.page == "menu":
            self.ui.close_screen()
        elif self.page == "tic_browse" and self.ui.tic_path:        # up one folder on tic80.com
            self.ui.tic_path.pop()
            self.go("tic_browse")
        else:
            self.ui.settings_page = self.PARENT.get(self.page, "menu")
            self.ui.open_screen(SettingsScreen)

    def go(self, page):
        self.ui.settings_page = page
        self.list = None
        self.ui.open_screen(SettingsScreen)

    def build(self, top, bottom):
        self.top, self.bottom = top, bottom
        self.drag = False
        self.pending = None
        self.job = None
        self.list = None
        self.busy = False
        getattr(self, "build_" + self.page)(top, bottom)

    def close(self):
        if self.job is not None:
            self.ui.root.after_cancel(self.job)
            self.job = None
        self.commit()
        self.ui.save_settings()
        if self.ui.tvdesk.on_change == self.tv_desk_changed:
            self.ui.tvdesk.on_change = None
        if self.page == "bluetooth" and self.ui.bt is not None:
            self.ui.run_bg(self.ui.bt.stop_scan)        # it waits for bluetoothctl to quit

    # -- shared pieces --------------------------------------------------------
    def card(self, y, h):
        return rrect(self.ui.c, 10, y, self.ui.W - 10, y + h, 10, fill=CARD, outline=CARD_LINE, width=1, tags="scr")

    def switch_row(self, y, label, get, toggle, h=44):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        row = self.card(y, h)
        ui.text(22, y + h / 2, label, 13, True, INK, "w", "scr")
        m = y + h / 2
        sw = dict(get=get, geom=(W - 72, m - 12, W - 24, m + 12))
        sw["track"] = rrect(c, W - 72, m - 12, W - 24, m + 12, 12, fill=DISABLED, outline="", tags="scr")
        sw["knob"] = c.create_oval(0, 0, 1, 1, fill="#ffffff", outline="", tags="scr")

        def tap():
            toggle()
            if ui.screen is self:          # dark mode / accent rebuild the screen
                self.show_switch(sw)
        self.buttons.append(Button((10, y, W - 10, y + h), tap, row, CARD))
        self.show_switch(sw)
        return sw

    def show_switch(self, sw):
        c = self.ui.c
        x1, y1, x2, y2 = sw["geom"]
        on = sw["get"]()
        c.itemconfig(sw["track"], fill="#3fae6a" if on else DISABLED)
        kx = x2 - 12 if on else x1 + 12
        c.coords(sw["knob"], kx - 9, (y1 + y2) / 2 - 9, kx + 9, (y1 + y2) / 2 + 9)

    def value_row(self, y, label, value, cb, h=44, enabled=True):
        ui, W = self.ui, self.ui.W
        row = self.card(y, h)
        ui.text(22, y + h / 2, label, 13, True, INK, "w", "scr")
        t = ui.text(W - 22, y + h / 2, value + ("  ›" if enabled else ""), 12, enabled,
                    INK if enabled else MUTED, "e", "scr")
        self.buttons.append(Button((10, y, W - 10, y + h), cb, row, CARD))
        return t

    def stepper_row(self, y, label, minus, plus, h=44):
        ui, W = self.ui, self.ui.W
        self.card(y, h)
        ui.text(22, y + h / 2, label, 13, True, INK, "w", "scr")
        m = y + h / 2
        ui.make_button(self.buttons, (W - 118, m - 15, W - 86, m + 15), "−", ACCENT, minus, "scr", px=18)
        t = ui.text(W - 66, m, "", 12, True, INK, "center", "scr")
        ui.make_button(self.buttons, (W - 46, m - 15, W - 14, m + 15), "+", ACCENT, plus, "scr", px=18)
        return t

    def status_line(self, y):
        self.status_t = self.ui.text(self.ui.W / 2, y, "", 11, False, MUTED, "center", "scr")

    def set_status(self, text):
        self.ui.c.itemconfig(self.status_t, text=self.ui.fit(text, 11, False, self.ui.W - 20))

    def mine(self):
        """Still on screen? (answers from background jobs can arrive late)"""
        return self.ui.screen is self

    # -- menu, with the brightness slider on top ---------------------------------
    def build_menu(self, top, bottom):
        y = self.brightness_bar(top)
        self.list = ListView(self.ui, y, bottom, len(self.MENU), 38, self.draw_menu_row, self.tap_menu)

    def brightness_bar(self, top):
        """− [slider] 45% + ; returns where the space below it starts."""
        ui, c, W, bl = self.ui, self.ui.c, self.ui.W, self.ui.backlight
        self.ty = top + 22
        self.tx1, self.tx2 = 54, W - 112
        c.create_rectangle(0, top, W, top + 44, fill=BAR, outline="", tags="scr")
        c.create_line(0, top + 44, W, top + 44, fill=BAR_LINE, tags="scr")
        self.pct = ui.text(W - 70, self.ty, "", 12, True, MUTED, "center", "scr")
        if bl.dimmable:
            step = max(1, int(round((bl.max - bl.min) / 10.0)))
            ui.make_button(self.buttons, (8, self.ty - 15, 42, self.ty + 15), "−", ACCENT,
                           lambda: self.nudge(-step), "scr", px=18)
            ui.make_button(self.buttons, (W - 42, self.ty - 15, W - 8, self.ty + 15), "+", ACCENT,
                           lambda: self.nudge(step), "scr", px=18)
            rrect(c, self.tx1, self.ty - 4, self.tx2, self.ty + 4, 4, fill=DISABLED, outline="", tags="scr")
            self.fill = rrect(c, self.tx1, self.ty - 4, self.tx1 + 1, self.ty + 4, 4,
                              fill=ACCENT, outline="", tags="scr")
            self.knob = c.create_oval(0, 0, 1, 1, fill="#ffffff", width=3, outline=ACCENT, tags="scr")
            self.show_level(bl.level)
            if not bl.writable:
                ui.root.after_idle(lambda: ui.toast("No permission to change brightness"))
        else:
            ui.draw_glyph("sun", 24, self.ty, 28, BAR, tag="scr")
            msg = ("Backlight control not found" if not bl.available else
                   "PWM backlight driver not loaded" if bl.onoff else
                   "This backlight cannot dim")
            ui.text(W / 2, self.ty, msg, 12, False, MUTED, "center", "scr")
        return top + 46

    def draw_menu_row(self, i, y, pressed):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        key, name, icon, color = self.MENU[i]
        tags = ("scr", "list")
        c.create_rectangle(0, y, W, y + 38, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        rrect(c, 10, y + 5, 38, y + 33, 7, fill=color, outline="", tags=tags)
        ui.draw_glyph(icon, 24, y + 19, 28, color, name, tags)
        ui.text(48, y + 19, name, 13, True, INK, "w", tags)
        ui.text(W - 14, y + 19, "›", 18, True, MUTED, "e", tags)

    def tap_menu(self, i):
        self.go(self.MENU[i][0])

    # -- display: style, screen rotation ---------------------------------------
    def build_display(self, top, bottom):
        rot = current_rotation()
        self.value_row(top + 6, "Style", STYLES.get(STYLE, STYLES["stock"])["name"], lambda: self.go("style"))
        self.value_row(top + 56, "Screen rotation", ("%d°" % rot) if rot is not None else "not available",
                       self.pick_rotation, enabled=rot is not None)
        self.ui.text(self.ui.W / 2, top + 122, "Style: theme, dark mode, accent colour, wallpaper",
                     11, False, MUTED, "center", "scr")

    # -- style: theme, dark mode, accent colour, wallpaper ---------------------
    def build_style(self, top, bottom):
        ui, c = self.ui, self.ui.c
        h = int(min(44, (bottom - top - 8) / 4.0 - 4))
        y = [top + 6 + i * (h + 4) for i in range(4)]
        self.value_row(y[0], "Theme", STYLES.get(STYLE, STYLES["stock"])["name"], self.pick_style, h)
        self.switch_row(y[1], "Dark mode", lambda: ui.dark, ui.toggle_dark, h)
        name = next((n for n, col in ACCENTS if col == ACCENT), "Custom")
        t = self.value_row(y[2], "Accent colour", name, self.pick_accent, h)
        bb = c.bbox(t)
        if bb:                                          # a swatch left of the name
            m = y[2] + h / 2
            c.create_oval(bb[0] - 20, m - 8, bb[0] - 4, m + 8, fill=ACCENT, outline="", tags="scr")
        self.value_row(y[3], "Wallpaper", "Picture" if ui.wallpaper_on() else "None", self.pick_wallpaper, h)

    def pick_style(self):
        self.ui.choose("Theme", [(st["name"], key) for key, st in STYLES.items()], STYLE, self.ui.set_style)

    def pick_wallpaper(self):
        ui = self.ui
        opts = [("Choose in Gallery", "pick")] + ([("Remove", "remove")] if ui.wallpaper_on() else [])

        def act(v):
            if v == "remove":
                ui.set_wallpaper(None)
                ui.open_screen(SettingsScreen)
            else:
                ui.gallery_view = "grid"
                ui.open_screen(GalleryScreen)
                ui.toast("Open a picture, then tap Wallpaper", 3500)
        ui.choose("Wallpaper", opts, None, act)

    def pick_accent(self):
        self.ui.choose("Accent colour", [(n, col, col) for n, col in ACCENTS], ACCENT, self.ui.set_accent, cols=4)

    def level_to_frac(self, level):
        bl = self.ui.backlight
        return clamp((level - bl.min) / float(max(1, bl.max - bl.min)), 0, 1)

    def show_level(self, level):
        c, bl = self.ui.c, self.ui.backlight
        kx = self.tx1 + self.level_to_frac(level) * (self.tx2 - self.tx1)
        c.coords(self.fill, *rrect_pts(self.tx1, self.ty - 4, max(kx, self.tx1 + 1), self.ty + 4, 4))
        c.coords(self.knob, kx - 13, self.ty - 13, kx + 13, self.ty + 13)
        c.itemconfig(self.pct, text="%d%%" % round(100.0 * level / bl.max))

    def nudge(self, d):
        bl = self.ui.backlight
        level = int(clamp(bl.level + d, bl.min, bl.max))
        self.show_level(level)
        self.ui.set_brightness(level)

    def move_to(self, x):
        bl = self.ui.backlight
        frac = clamp((x - self.tx1) / float(self.tx2 - self.tx1), 0, 1)
        level = int(round(bl.min + frac * (bl.max - bl.min)))
        self.show_level(level)
        self.pending = level
        if self.job is None:                       # write to sysfs at most ~8x/s
            self.job = self.ui.root.after(120, self.commit)

    def commit(self):
        self.job = None
        if self.pending is not None:
            level, self.pending = self.pending, None
            self.ui.set_brightness(level)

    # -- general: clock, browser zoom ---------------------------------------
    def build_general(self, top, bottom):
        ui = self.ui
        self.switch_row(top + 6, "24-hour clock", lambda: ui.h24, ui.toggle_clock)
        self.zoom_t = self.stepper_row(top + 56, "Browser zoom", lambda: self.zoom(-10), lambda: self.zoom(10))
        self.show_zoom()
        side = ui.side
        jobs = ", ".join("S%d %s" % (n, HW_NAMES.get(a, a)) for n, a in sorted(HW_BUTTONS.items()))
        self.value_row(top + 106, "Side buttons", "Working" if side.ok else "Not found",
                       lambda: ui.toast(jobs if side.ok else
                                        "Side buttons: %s - touch buttons are used" % (side.error or "?"), 4500))

    # -- music: layout, online cover art, restarting mpv ---------------------
    def build_music(self, top, bottom):
        ui = self.ui
        h = int(min(44, (bottom - top - 8) / 5.0 - 4))
        y = [top + 6 + i * (h + 4) for i in range(5)]
        self.value_row(y[0], "Now Playing", "Classic" if ui.music_layout == "classic" else "Visualiser",
                       self.pick_layout, h)
        self.switch_row(y[1], "Online cover art", lambda: ui.cover_fetch, self.toggle_covers, h)
        names = dict(COVER_SOURCES)
        srcs = ", ".join(names[k] for k in ui.cover_sources) or "none"
        self.value_row(y[2], "Sources", ui.fit(srcs, 12, True, ui.W - 150), self.pick_sources, h)
        n, size = cover_cache_size()
        self.value_row(y[3], "Downloaded", "%d · %s" % (n, fmt_size(size)), self.ask_clear_covers, h)
        self.value_row(y[4], "Restart music player", "", self.restart_mpv, h)

    def restart_mpv(self):
        m = self.ui.music
        if not m.mpv:
            self.ui.toast("mpv is not installed")
            return
        m.restart()

    def toggle_covers(self):
        self.ui.cover_fetch = not self.ui.cover_fetch
        self.ui.save_settings()

    def pick_sources(self):
        """Tap a source to switch it on or off; the dialog stays until Done."""
        ui = self.ui
        opts = [(("✓ " if k in ui.cover_sources else "") + name, k) for k, name in COVER_SOURCES]

        def flip(k):
            if k in ui.cover_sources:
                ui.cover_sources.remove(k)
            elif k == "spotify" and not ui.spotify_creds():
                self.setup_spotify()
                return
            else:
                order = [x for x, _ in COVER_SOURCES]
                ui.cover_sources = sorted(ui.cover_sources + [k], key=order.index)
            ui.save_settings()
            ui.open_screen(SettingsScreen)          # show the new list
            self.ui.screen.pick_sources()
        ui.choose("Cover art sources", opts, None, flip, cancel="Done")

    def setup_spotify(self):
        ui = self.ui
        def got_id(cid):
            if not cid.strip():
                return

            def got_secret(secret):
                if not secret.strip():
                    return
                ui.settings.update(spotify_id=cid.strip(), spotify_secret=secret.strip())
                if "spotify" not in ui.cover_sources:
                    ui.cover_sources.append("spotify")
                ui.save_settings()
                ui.open_screen(SettingsScreen)
                ui.toast("Spotify added")
            ui.ask_text("Spotify client secret", got_secret, secret=True)
        ui.ask_text("Spotify client ID", got_id)
        ui.toast("Free key: developer.spotify.com > Dashboard > Create app", 6000)

    def ask_clear_covers(self):
        n, size = cover_cache_size()
        if not n:
            self.ui.toast("No downloaded covers")
            return

        def clear():
            clear_cover_cache()
            self.ui.music.art_cache.clear()
            self.ui.open_screen(SettingsScreen)
            self.ui.toast("Downloaded covers deleted")
        self.ui.confirm("Delete %d downloaded covers (%s)?" % (n, fmt_size(size)), "Delete", clear)

    def zoom(self, d):
        self.ui.browser_zoom = int(clamp(self.ui.browser_zoom + d, 30, 100))
        self.ui.save_settings()
        self.show_zoom()

    def show_zoom(self):
        self.ui.c.itemconfig(self.zoom_t, text="%d%%" % self.ui.browser_zoom)

    def pick_layout(self):
        self.ui.choose("Music: Now Playing", [("Visualiser", "visualiser"), ("Classic", "classic")],
                       self.ui.music_layout, self.ui.set_music_layout)

    def pick_rotation(self):
        rot = current_rotation()
        if rot is None:
            self.ui.toast("Needs the 4D display driver")
            return
        self.ui.choose("Screen rotation", [("%d°" % d, d) for d in (0, 90, 180, 270)], rot,
                       self.ask_rotation)

    def ask_rotation(self, deg):
        if deg == current_rotation():
            return
        msg = ("Turn the screen to %d°? The Pi restarts. If touch is wrong afterwards, "
               "just wait: it switches back after 15 s." % deg)
        if os.path.exists(CALIBRATION_FILE):
            msg += " Touch calibration may need redoing."
        self.ui.confirm(msg, "Restart", lambda: self.ui.rotate_screen(deg), color=ACCENT)

    # -- Wi-Fi ----------------------------------------------------------------
    def build_wifi(self, top, bottom):
        ui = self.ui
        self.sw = self.switch_row(top + 4, "Wi-Fi", lambda: bool(ui.wifi_state and ui.wifi_state["on"]),
                                  self.toggle_wifi, 40)
        self.status_line(top + 55)
        self.nets = []
        self.list = ListView(ui, top + 66, bottom, 0, 36, self.draw_net, self.tap_net)
        self.show_wifi()
        self.refresh_wifi()
        self.repeat(10000, self.refresh_wifi)

    def refresh_wifi(self):
        if self.busy:
            return
        self.busy = True
        ui = self.ui

        def job():
            if ui.wlan is None:
                ui.wlan = Wifi()
            if ui.wlan.kind is None:
                return None
            st = ui.wlan.status()
            st["nets"] = ui.wlan.scan() if st["on"] else []
            return st
        ui.run_bg(job, self.wifi_done)

    def wifi_done(self, res):
        self.busy = False
        if not self.mine():
            return
        if isinstance(res, Exception):
            self.set_status("Wi-Fi error: %s" % res)
        elif res is None:
            self.ui.wifi_state = None
            self.set_status("Wi-Fi tools not found (wpa_cli or nmcli)")
        else:
            self.ui.wifi_state = res
            self.show_wifi()

    def show_wifi(self):
        st = self.ui.wifi_state
        self.show_switch(self.sw)
        if st is None:
            self.set_status("Looking for networks…")
            self.nets = []
        elif not st["on"]:
            self.set_status("Wi-Fi is off")
            self.nets = []
        else:
            self.set_status("Connected to %s · %s" % (st["ssid"], st["ip"] or "getting an address…")
                            if st["ssid"] else "Not connected - pick a network")
            self.nets = st["nets"] + [None]                # None: "join other network"
        self.list.set_count(len(self.nets))

    def toggle_wifi(self):
        st = self.ui.wifi_state
        if st is None or self.ui.wlan is None:
            return
        on = not st["on"]
        self.set_status("Turning Wi-Fi %s…" % ("on" if on else "off"))
        self.ui.run_bg(lambda: self.ui.wlan.set_power(on), self.after_action)

    def after_action(self, err):
        if err:
            self.ui.toast(str(err), 3500)
        if self.mine():
            self.busy = False
            self.refresh_wifi() if self.page == "wifi" else self.refresh_bt()

    def draw_net(self, i, y, pressed):
        ui, c, W, R = self.ui, self.ui.c, self.ui.W, 36
        n = self.nets[i]
        tags = ("scr", "list")
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        if n is None:
            ui.text(14, y + R / 2, "+  Join another network", 13, True, ACCENT, "w", tags)
            return
        ui.text(14, y + 12, ui.fit(n["ssid"], 13, True, W - 80), 13, True, ACCENT if n["current"] else INK, "w", tags)
        sub = ("Connected" if n["current"] else "Saved" if n["known"] else
               "Secured" if n["secure"] else "Open")
        ui.text(14, y + 26, sub, 10, False, MUTED, "w", tags)
        for k in range(4):                              # signal strength bars
            x = W - 36 + k * 6
            c.create_rectangle(x, y + 26 - 4 - 3 * k, x + 4, y + 26,
                               fill=INK if n["signal"] > k * 25 else DISABLED, outline="", tags=tags)
        if n["secure"]:                                 # a small lock
            lx = W - 52
            c.create_rectangle(lx - 5, y + 18, lx + 5, y + 26, fill=MUTED, outline="", tags=tags)
            c.create_arc(lx - 4, y + 11, lx + 4, y + 23, start=0, extent=180, style="arc",
                         outline=MUTED, width=2, tags=tags)

    def tap_net(self, i):
        ui, n = self.ui, self.nets[i]
        if n is None:
            ui.ask_text("Network name", lambda name: name.strip() and ui.ask_text(
                "Password (leave empty if open)", lambda pw: self.wifi_connect(name.strip(), pw or None),
                secret=True))
        elif n["current"]:
            ui.choose(n["ssid"], [("Disconnect", "off"), ("Forget", "forget")], None,
                      lambda v: self.wifi_act(v, n["ssid"]))
        elif n["known"]:
            ui.choose(n["ssid"], [("Connect", "on"), ("Forget", "forget")], None,
                      lambda v: self.wifi_act(v, n["ssid"]))
        elif n["secure"]:
            ui.ask_text("Password for %s" % n["ssid"], lambda pw: self.wifi_connect(n["ssid"], pw),
                        secret=True, min_len=8)
        else:
            self.wifi_connect(n["ssid"], None)

    def wifi_connect(self, ssid, password):
        ui = self.ui
        ui.toast("Connecting to %s…" % ui.fit(ssid, 12, True, 150), 30000)

        def done(err):
            ui.toast(err or "Connected to %s" % ui.fit(ssid, 12, True, 150), 3000)
            self.after_action(None)
        ui.run_bg(lambda: ui.wlan.connect(ssid, password), done)

    def wifi_act(self, what, ssid):
        ui = self.ui
        if what == "on":
            self.wifi_connect(ssid, None)
        elif what == "off":
            ui.run_bg(ui.wlan.disconnect, self.after_action)
        else:
            ui.run_bg(lambda: ui.wlan.forget(ssid), self.after_action)

    # -- Bluetooth ------------------------------------------------------------
    def build_bluetooth(self, top, bottom):
        ui = self.ui
        if ui.bt is None:
            ui.bt = Bluetooth()
        self.sw = self.switch_row(top + 4, "Bluetooth", lambda: bool(ui.bt_state and ui.bt_state["on"]),
                                  self.toggle_bt, 40)
        self.status_line(top + 55)
        self.devs = []
        self.list = ListView(ui, top + 66, bottom, 0, 36, self.draw_dev, self.tap_dev)
        if not ui.bt.ok:
            self.set_status("bluetoothctl not found (sudo apt install bluez)")
            return
        self.show_bt()
        self.refresh_bt()
        self.repeat(3000, self.refresh_bt)

    def refresh_bt(self):
        if self.busy or not self.ui.bt.ok:
            return
        self.busy = True
        bt = self.ui.bt

        def job():
            on = bt.powered()
            if on:
                bt.start_scan()
            return dict(on=on, devs=bt.devices() if on else [])
        self.ui.run_bg(job, self.bt_done)

    def bt_done(self, res):
        self.busy = False
        if not self.mine():
            return
        if isinstance(res, Exception):
            self.set_status("Bluetooth error: %s" % res)
            return
        self.ui.bt_state = res
        self.show_bt()

    def show_bt(self):
        st = self.ui.bt_state
        self.show_switch(self.sw)
        if st is None:
            self.set_status("Starting Bluetooth…")
            self.devs = []
        elif not st["on"]:
            self.set_status("Bluetooth is off")
            self.devs = []
        else:
            self.devs = st["devs"]
            self.set_status("Tap a device to pair it" if any(not d["paired"] for d in self.devs)
                            else "Looking for devices…")
        self.list.set_count(len(self.devs))

    def toggle_bt(self):
        st = self.ui.bt_state
        if st is None:
            return
        on = not st["on"]
        self.set_status("Turning Bluetooth %s…" % ("on" if on else "off"))
        if not on:
            self.ui.run_bg(self.ui.bt.stop_scan)
        self.ui.run_bg(lambda: self.ui.bt.set_power(on), self.after_action)

    def draw_dev(self, i, y, pressed):
        ui, c, W, R = self.ui, self.ui.c, self.ui.W, 36
        d = self.devs[i]
        tags = ("scr", "list")
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        ui.text(14, y + 12, ui.fit(d["name"], 13, True, W - 28), 13, True, ACCENT if d["connected"] else INK,
                "w", tags)
        ui.text(14, y + 26, "Connected" if d["connected"] else "Paired" if d["paired"] else "Nearby - tap to pair",
                10, False, MUTED, "w", tags)

    def tap_dev(self, i):
        ui, d = self.ui, self.devs[i]
        bt = ui.bt

        def act(what):
            msg = {"pair": "Pairing with", "on": "Connecting to"}.get(what)
            if msg:
                ui.toast("%s %s…" % (msg, ui.fit(d["name"], 12, True, 150)), 30000)
            fn = {"pair": bt.pair, "on": bt.connect, "off": bt.disconnect, "forget": bt.forget}[what]

            def done(err):
                ui.toast(err or {"pair": "Paired with %s", "on": "Connected to %s", "off": "Disconnected %s",
                                 "forget": "Forgot %s"}[what] % ui.fit(d["name"], 12, True, 150), 3000)
                self.after_action(None)
            ui.run_bg(lambda: fn(d["mac"]), done)
        if not d["paired"]:
            act("pair")
        else:
            ui.choose(d["name"], [("Disconnect" if d["connected"] else "Connect", "off" if d["connected"] else "on"),
                                  ("Forget", "forget")], None, act)

    # -- USB drives -----------------------------------------------------------
    def build_usb(self, top, bottom):
        self.status_line(top + 12)
        self.drives = []
        self.mounts = None
        self.list = ListView(self.ui, top + 24, bottom, 0, 44, self.draw_drive, self.tap_drive)
        self.refresh_usb()
        self.repeat(2000, self.refresh_usb)

    def refresh_usb(self):
        mounts = removable_mounts()
        if mounts == self.mounts:
            return
        self.mounts = mounts
        self.drives = [(m,) + drive_info(m) for m in mounts]
        self.set_status("Tap a drive to eject it safely" if mounts else "No USB drives plugged in")
        self.list.set_count(len(self.drives))

    def draw_drive(self, i, y, pressed):
        ui, c, W, R = self.ui, self.ui.c, self.ui.W, 44
        mount, dev, label, total, free = self.drives[i]
        tags = ("scr", "list")
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        rrect(c, 10, y + 8, 38, y + 36, 7, fill="#3fae6a", outline="", tags=tags)
        ui.draw_glyph("usb", 24, y + 22, 28, "#3fae6a", label, tags)
        ui.text(48, y + 15, ui.fit(label, 13, True, W - 130), 13, True, INK, "w", tags)
        ui.text(48, y + 30, "%s · %s free" % (fmt_size(total), fmt_size(free)) if total else mount,
                10, False, MUTED, "w", tags)
        rrect(c, W - 72, y + 10, W - 12, y + 34, 12, fill=ACCENT, outline="", tags=tags)
        ui.text(W - 42, y + 22, "Eject", 12, True, "#ffffff", "center", tags)

    def tap_drive(self, i):
        ui = self.ui
        mount, dev, label = self.drives[i][:3]
        ui.confirm("Eject %s? Music playing from it stops." % ui.fit(label, 13, True, 140), "Eject",
                   lambda: self.eject(mount, label), color=ACCENT)

    def eject(self, mount, label):
        ui = self.ui
        ui.music.release_drive(mount)
        if ui.shrinking is not None and ui.shrinking["path"].startswith(mount + os.sep):
            ui.stop_shrink()                        # (ffmpeg reading from it would keep it busy)
        ui.toast("Ejecting %s…" % ui.fit(label, 12, True, 150), 30000)

        def done(err):
            ui.toast(err or "%s can be removed now" % ui.fit(label, 12, True, 150), 3500)
            if self.mine():
                self.mounts = None
                self.refresh_usb()
        ui.run_bg(lambda: eject_drive(mount), done)

    # -- the TV on the HDMI port --------------------------------------------------
    def build_tv(self, top, bottom):
        ui = self.ui
        h, step = 38, 44
        y = [top + 4 + i * step for i in range(4)]
        self.tv_t = self.value_row(y[0], "TV", self.tv_text(), self.tv_recheck, h=h)
        self.switch_row(y[1], "Show on TV", lambda: ui.tv_auto, self.toggle_tv_auto, h=h)
        self.desk_sw = self.switch_row(y[2], "Desktop on TV", lambda: ui.tvdesk.running, self.toggle_tv_desk, h=h)
        self.value_row(y[3], "Trackpad", "", lambda: ui.open_screen(TrackpadScreen), h=h)
        ui.tvdesk.on_change = self.tv_desk_changed
        if not (ui.tvdesk.running or ui.tvout.running):
            self.tv_recheck(quiet=True)             # what is plugged in now

    def tv_text(self):
        ui, info = self.ui, self.ui.tv_info
        if ui.tvdesk.running:
            return "Desktop on it"
        if info is None:
            return "Check"
        if info.get("present"):
            return "%d×%d" % (info["w"], info["h"]) if info.get("w") else "Found"
        return "None found" if info.get("present") is False else "Unknown"

    def tv_recheck(self, quiet=False):
        ui = self.ui
        if ui.tvdesk.running:
            ui.toast("The desktop is on the TV", 2000)
            return
        ui.c.itemconfig(self.tv_t, text="Checking…  ›")

        def done(info):
            if self.mine() and self.page == "tv":
                ui.c.itemconfig(self.tv_t, text=self.tv_text() + "  ›")
                if info.get("present") is None and not quiet:
                    ui.toast("Can't tell: %s" % info.get("why", "?"), 3500)
        ui.tv_check(done)

    def toggle_tv_auto(self):
        self.ui.tv_auto = not self.ui.tv_auto
        self.ui.save_settings()

    def toggle_tv_desk(self):
        ui = self.ui
        if ui.tvdesk.running:
            ui.tvdesk.stop()
        elif ui.tvdesk.start():
            ui.toast("Starting the desktop on the TV…", 3000)
            ui.open_screen(TrackpadScreen)
        else:
            ui.toast(ui.tvdesk.error, 4500)

    def tv_desk_changed(self):
        ui = self.ui
        if self.mine() and self.page == "tv":
            self.show_switch(self.desk_sw)
            ui.c.itemconfig(self.tv_t, text=self.tv_text() + "  ›")
        if ui.tvdesk.error:
            ui.toast(ui.tvdesk.error, 4500)

    # -- games: TIC-80 and its game downloader ----------------------------------
    def build_games(self, top, bottom):
        ui = self.ui
        ver = tic80_version()
        self.value_row(top + 6, "TIC-80", ("v" + ver if ver[0].isdigit() else ver) if ver else "Not installed",
                       self.tic_menu)
        self.value_row(top + 56, "Get games from tic80.com", "", lambda: self.go("tic_browse"))
        self.value_row(top + 106, "Downloaded games", str(len(tic_installed())), lambda: self.go("tic_installed"))
        ui.text(ui.W / 2, top + 166, "Games are made by the TIC-80 community (tic80.com)", 10, False, MUTED,
                "center", "scr")

    def tic_menu(self):
        ui = self.ui
        if not tic80_binary():
            ui.tic_install(self)
        elif not os.path.isfile(TIC_BIN):
            ui.toast("TIC-80 was installed by the system")
        else:
            def act(v):
                if v == "re":
                    ui.tic_install(self)
                else:
                    ui.confirm("Remove TIC-80? Your downloaded games stay.", "Remove",
                               lambda: (tic80_remove(), ui.open_screen(SettingsScreen)))
            ui.choose("TIC-80", [("Reinstall", "re"), ("Remove", "rm")], None, act)

    def build_tic_browse(self, top, bottom):
        ui = self.ui
        self.status_line(top + 10)
        self.entries = []
        self.have = {c["id"] for c in tic_installed()}
        self.list = ListView(ui, top + 22, bottom, 0, 42, self.draw_tic, self.tap_tic)
        path = "/".join(ui.tic_path)
        if path in ui.tic_cache:
            self.tic_loaded(ui.tic_cache[path])
        else:
            self.set_status("Loading tic80.com…")
            ui.run_bg(lambda: tic_dir(path), lambda res: self.tic_loaded(res, path))

    def tic_loaded(self, res, path=None):
        ui = self.ui
        if not self.mine():
            return
        if isinstance(res, Exception):
            self.set_status("Can't reach tic80.com - %s" % res)
            return
        if path is not None:
            ui.tic_cache[path] = res
        folders, carts = res
        self.entries = ([("up", None)] if ui.tic_path else []) + [("folder", f) for f in folders] + \
            [("cart", c) for c in carts]
        where = " / ".join(["tic80.com"] + ui.tic_path)
        self.set_status("%s · %d games" % (where, len(carts)) if carts else where)
        self.list.set_count(len(self.entries))

    def draw_tic(self, i, y, pressed):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        kind, data = self.entries[i]
        tags, R = ("scr", "list"), 42
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        if kind == "up":
            ui.text(14, y + R / 2, "◀  Back", 13, True, ACCENT, "w", tags)
        elif kind == "folder":
            c.create_polygon(16, y + 11, 27, y + 11, 30, y + 14, 46, y + 14, 46, y + 31, 16, y + 31,
                             fill="#e8b53a", outline="", tags=tags)           # a folder
            ui.text(58, y + R / 2, ui.fit(data, 13, True, W - 90), 13, True, INK, "w", tags)
            ui.text(W - 14, y + R / 2, "›", 18, True, MUTED, "e", tags)
        else:
            ui.tic_cover_item(data, 8, y + 4, tags)
            ui.text(78, y + R / 2, ui.fit(data["name"], 12, True, W - 150), 12, True, INK, "w", tags)
            if data["id"] in self.have:
                ui.text(W - 12, y + R / 2, "✓ Got it", 11, True, MUTED, "e", tags)
            else:
                rrect(c, W - 62, y + 9, W - 10, y + R - 9, 11, fill=ACCENT, outline="", tags=tags)
                ui.text(W - 36, y + R / 2, "Get", 12, True, "#ffffff", "center", tags)

    def tap_tic(self, i):
        ui = self.ui
        kind, data = self.entries[i]
        if kind == "up":
            self.back()
        elif kind == "folder":
            ui.tic_path.append(data)
            self.go("tic_browse")
        elif data["id"] in self.have:
            ui.toast("Already downloaded - play it in Games > TIC-80")
        else:
            def get():
                ui.toast("Downloading %s…" % ui.fit(data["name"], 12, True, 150), 30000)

                def done(err):
                    ui.toast(err or "%s is in Games > TIC-80" % ui.fit(data["name"], 12, True, 140), 3500)
                    if not err and self.mine():
                        self.have.add(data["id"])
                        self.list.redraw()
                ui.run_bg(lambda: tic_download(data), done)
            ui.confirm("Download %s?" % ui.fit(data["name"], 13, True, 170), "Download", get, color=ACCENT)

    def build_tic_installed(self, top, bottom):
        self.carts = tic_installed()
        if not self.carts:
            self.ui.text(self.ui.W / 2, (top + bottom) / 2, "No games downloaded yet", 13, False, MUTED, "center", "scr")
            return
        self.list = ListView(self.ui, top, bottom, len(self.carts), 44, self.draw_installed, self.tap_installed)

    def draw_installed(self, i, y, pressed):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        cart, tags = self.carts[i], ("scr", "list")
        c.create_rectangle(0, y, W, y + 44, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        ui.tic_cover_item(cart, 8, y + 5, tags)
        ui.text(78, y + 22, ui.fit(cart["name"], 13, True, W - 90), 13, True, INK, "w", tags)

    def tap_installed(self, i):
        ui, cart = self.ui, self.carts[i]

        def act(v):
            if v == "play":
                ui.launch_tic80(cart)
            else:
                ui.confirm("Delete %s?" % ui.fit(cart["name"], 13, True, 180), "Delete",
                           lambda: (tic_delete(cart["id"]), ui.open_screen(SettingsScreen)))
        ui.choose(cart["name"], [("Play", "play"), ("Delete", "del")], None, act)

    def covers_ready(self):
        if self.list is not None and self.page in ("tic_browse", "tic_installed"):
            self.list.redraw()

    # -- touch (the brightness slider) ------------------------------------------
    def on_press(self, x, y):
        if self.list is not None and not (self.page == "menu" and y < self.list.top):
            self.list.press(x, y)
        elif (self.page == "menu" and self.ui.backlight.dimmable and abs(y - self.ty) <= 22
              and self.tx1 - 14 <= x <= self.tx2 + 14):
            self.drag = True
            self.move_to(x)

    def on_motion(self, x, y):
        if self.drag:                           # the brightness slider has the finger
            self.move_to(x)
        elif self.list is not None:
            self.list.motion(x, y)

    def on_release(self, x, y):
        if not self.drag and self.list is not None:
            self.list.release(x, y)
        elif self.drag:
            self.drag = False
            if self.job is not None:
                self.ui.root.after_cancel(self.job)
                self.job = None
            self.commit()


class InfoScreen(Screen):
    title = "System"
    ROWS = ("Host", "IP address", "Network", "CPU temp", "Memory", "CPU", "Uptime")

    def build(self, top, bottom):
        ui, W = self.ui, self.ui.W
        n = len(self.ROWS)
        rh = int(min(26, (bottom - top - 8) // n))
        y0 = top + (bottom - top - rh * n) // 2
        self.vals, self.cache, self.n = [], [None] * n, 0
        self.cpu_prev = cpu_times()
        for i, name in enumerate(self.ROWS):
            y = y0 + i * rh
            ui.c.create_rectangle(8, y, W - 8, y + rh, fill=CARD if i % 2 == 0 else CARD_ALT,
                                  outline="", tags="scr")
            ui.text(16, y + rh / 2, name, 12, True, MUTED, "w", "scr")
            self.vals.append(ui.text(W - 16, y + rh / 2, "", 12, False, INK, "e", "scr"))
        self.refresh()

    def tick(self):
        self.n += 1
        if self.n % 2 == 0:
            self.refresh()

    def refresh(self):
        t = cpu_temp()
        m = mem_usage()
        now = cpu_times()                  # usage of each core since the last refresh
        pct = []
        for core in sorted(now, key=lambda k: int(k[3:]) if k[3:].isdigit() else 0):
            b0, t0 = self.cpu_prev.get(core, (0, 0))
            b1, t1 = now[core]
            pct.append("%d%%" % round(100.0 * (b1 - b0) / (t1 - t0)) if t1 > t0 else "…")
        self.cpu_prev = now
        load = "  ".join(pct) if pct else "n/a"
        values = [socket.gethostname(), ip_address(),
                  "Connected" if network_up() else "Offline",
                  "%.1f °C" % t if t is not None else "n/a",
                  "%d / %d MB" % m if m else "n/a", load, uptime_text()]
        for i, v in enumerate(values):
            if self.cache[i] != v:
                self.cache[i] = v
                self.ui.c.itemconfig(self.vals[i], text=v)


class TorchScreen(Screen):
    title = "Torch"
    chrome = False

    def build(self, top, bottom):
        ui = self.ui
        ui.c.create_rectangle(0, 0, ui.W, ui.H, fill="#ffffff", outline="", tags="scr")
        ui.text(ui.W / 2, ui.H - 14, "Tap anywhere to close", 11, False, "#b0b4bd", "center", "scr")
        self.prev = ui.backlight.level
        ui.set_brightness(ui.backlight.max)

    def on_release(self, x, y):
        self.ui.close_screen()

    def close(self):
        self.ui.set_brightness(self.prev)


class PowerScreen(Screen):
    title = "Power"

    def build(self, top, bottom):
        ui, W = self.ui, self.ui.W
        bw, bh, eh, gap = (W - 48) // 2, 72, 44, 12
        y1 = top + (bottom - top - bh - gap - eh) // 2
        ui.make_button(self.buttons, (16, y1, 16 + bw, y1 + bh), "Restart", "#e8833a",
                       lambda: ui.confirm("Restart the Pi?", "Restart", lambda: ui.power("reboot")),
                       "scr", px=14)
        ui.make_button(self.buttons, (W - 16 - bw, y1, W - 16, y1 + bh), "Shut down", "#d9534f",
                       lambda: ui.confirm("Shut down the Pi?", "Shut down", lambda: ui.power("poweroff")),
                       "scr", px=14)
        ey = y1 + bh + gap
        ui.make_button(self.buttons, (16, ey, W - 16, ey + eh), "Exit to desktop", "#6c7380",
                       lambda: ui.confirm("Close the menu and go to the desktop?", "Exit",
                                          ui.exit_to_desktop, color=ACCENT),
                       "scr", px=14)


class AddAppScreen(Screen):
    """Scrollable list of installed desktop apps; tap one to add it to the menu."""
    title = "Add app"
    ROW = 40

    def build(self, top, bottom):
        ui = self.ui
        self.entries = installed_apps()
        self.status = [ui.in_menu(e) for e in self.entries]
        self.list = None
        if not self.entries:
            ui.text(ui.W / 2, (top + bottom) / 2, "No desktop apps found", 13, False, MUTED, "center", "scr")
            return
        self.list = ListView(ui, top, bottom, len(self.entries), self.ROW, self.draw_row,
                             lambda i: self.pick(self.entries[i]), ui.addapp_scroll)

    def close(self):
        if self.list is not None:
            self.ui.addapp_scroll = self.list.scroll

    def draw_row(self, i, y, pressed):
        ui, c, W, R = self.ui, self.ui.c, self.ui.W, self.ROW
        e, have, tags = self.entries[i], self.status[i], ("scr", "list")
        fill = ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT)
        c.create_rectangle(0, y, W, y + R, fill=fill, outline="", tags=tags)
        rrect(c, 8, y + 6, 36, y + 34, 7, fill=e["color"], outline="", tags=tags)
        ui.draw_glyph(e["icon"], 22, y + R / 2, 28, e["color"], e["name"], tags)
        ui.text(44, y + R / 2, ui.fit(e["name"], 13, True, W - 44 - 76), 13, True, INK, "w", tags)
        if have is None:
            rrect(c, W - 64, y + 8, W - 12, y + 32, 12, fill=ACCENT, outline="", tags=tags)
            ui.text(W - 38, y + R / 2, "Add", 12, True, "#ffffff", "center", tags)
        else:
            ui.text(W - 12, y + R / 2, "✓ Added" if have.get("user") else "In menu",
                    12, True, MUTED, "e", tags)

    def on_press(self, x, y):
        if self.list is not None:
            self.list.press(x, y)

    def on_motion(self, x, y):
        if self.list is not None:
            self.list.motion(x, y)

    def on_release(self, x, y):
        if self.list is not None:
            self.list.release(x, y)

    def pick(self, e):
        ui = self.ui
        have = ui.in_menu(e)
        if have is None:
            ui.add_user_app(e)
        elif have.get("user"):
            ui.ask_remove(have)
        else:
            ui.toast("%s is already on the menu" % ui.fit(have["name"], 12, True, 160))


class ClockScreen(Screen):
    """Clock, and a stopwatch (switch with the button next to Back).
    The stopwatch keeps running while you use other apps."""

    def __init__(self, ui):
        Screen.__init__(self, ui)
        self.stopwatch = ui.clock_mode == "stopwatch"
        self.title = "Stopwatch" if self.stopwatch else "Clock"

    def bar_actions(self):
        return [("Clock" if self.stopwatch else "Stopwatch", self.switch)]

    def switch(self):
        self.ui.clock_mode = "clock" if self.stopwatch else "stopwatch"
        self.ui.open_screen(ClockScreen)

    def build(self, top, bottom):
        if self.stopwatch:
            self.build_stopwatch(top, bottom)
            return
        ui, W = self.ui, self.ui.W
        self.fmt = "%H:%M:%S" if ui.h24 else "%I:%M:%S %p"
        sample = "88:88:88" if ui.h24 else "88:88:88 AM"
        px = 64
        while px > 16 and ui.font(px, True).measure(sample) > W - 24:
            px -= 2
        cy = (top + bottom) / 2
        self.t = ui.text(W / 2, cy - 12, "", px, True, INK, "center", "scr")
        self.wd = ui.text(W / 2, cy + px / 2 + 8, "", 16, True, ACCENT, "center", "scr")
        self.dt = ui.text(W / 2, cy + px / 2 + 28, "", 13, False, MUTED, "center", "scr")
        self.last = [None, None, None]
        self.tick()

    def tick(self):
        if self.stopwatch:
            return
        lt = time.localtime()
        vals = [time.strftime(self.fmt, lt), time.strftime("%A", lt),
                "%d %s" % (lt.tm_mday, time.strftime("%B %Y", lt))]
        for i, (item, v) in enumerate(zip((self.t, self.wd, self.dt), vals)):
            if self.last[i] != v:
                self.last[i] = v
                self.ui.c.itemconfig(item, text=v)

    # -- stopwatch --------------------------------------------------------
    def elapsed(self):
        sw = self.ui.sw
        return sw["acc"] + (time.monotonic() - sw["t0"] if sw["run"] else 0.0)

    def build_stopwatch(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        px = 44
        while px > 16 and ui.font(px, True).measure("8:88:88.8") > W - 24:
            px -= 2
        self.t = ui.text(W / 2, top + 10 + px / 2, "", px, True, INK, "center", "scr")
        by1, by2 = bottom - 48, bottom - 6
        ly, rh = top + 18 + px, 20                 # lap rows, newest first
        self.lap_rows = []
        for i in range(max(0, int((by1 - 6 - ly) // rh))):
            y = ly + i * rh
            self.lap_rows.append((
                c.create_rectangle(10, y, W - 10, y + rh, fill=CARD if i % 2 == 0 else CARD_ALT,
                                   outline="", tags="scr"),
                ui.text(20, y + rh / 2, "", 12, True, MUTED, "w", "scr"),
                ui.text(W / 2, y + rh / 2, "", 12, False, INK, "center", "scr"),
                ui.text(W - 20, y + rh / 2, "", 12, False, MUTED, "e", "scr")))
        bw = (W - 16 - 10) / 2.0
        self.left = ui.make_button(self.buttons, (8, by1, 8 + bw, by2), "Lap", "#6c7380",
                                   self.press_left, "scr", px=15)
        self.right = ui.make_button(self.buttons, (W - 8 - bw, by1, W - 8, by2), "Start", "#3fae6a",
                                    self.press_right, "scr", px=15)
        self.shown = {}
        self.update_buttons()
        self.refresh()
        self.repeat(100, self.refresh)

    def press_left(self):
        sw = self.ui.sw
        if sw["run"]:
            if len(sw["laps"]) < 999:
                sw["laps"].append(self.elapsed())
        else:
            sw.update(acc=0.0, laps=[])             # Reset
        self.update_buttons()
        self.refresh()

    def press_right(self):
        sw = self.ui.sw
        if sw["run"]:
            sw.update(acc=self.elapsed(), run=False)
        else:
            sw.update(t0=time.monotonic(), run=True)
        self.update_buttons()
        self.refresh()

    def update_buttons(self):
        c, sw = self.ui.c, self.ui.sw
        run, used = sw["run"], self.elapsed() > 0
        self.left.enabled = run or used
        self.left.recolor(c, "#6c7380" if self.left.enabled else DISABLED)
        c.itemconfig(self.left.label, text="Lap" if run or not used else "Reset")
        self.right.recolor(c, "#d9534f" if run else "#3fae6a")
        c.itemconfig(self.right.label, text="Stop" if run else "Start")

    def refresh(self):
        c, laps = self.ui.c, self.ui.sw["laps"]
        txt = fmt_stopwatch(self.elapsed())
        if self.shown.get("t") != txt:
            self.shown["t"] = txt
            c.itemconfig(self.t, text=txt)
        if self.shown.get("laps") != len(laps):
            self.shown["laps"] = len(laps)
            for i, (bg, name, delta, total) in enumerate(self.lap_rows):
                k = len(laps) - 1 - i
                state = "normal" if k >= 0 else "hidden"
                for item in (bg, name, delta, total):
                    c.itemconfig(item, state=state)
                if k >= 0:
                    c.itemconfig(name, text="Lap %d" % (k + 1))
                    c.itemconfig(delta, text="+" + fmt_stopwatch(laps[k] - (laps[k - 1] if k else 0.0)))
                    c.itemconfig(total, text=fmt_stopwatch(laps[k]))


class CalcScreen(Screen):
    """Scientific calculator. 2nd turns sin/cos/tan/ln/log/√/x²/xʸ into their inverses
    (xʸ becomes ˣ√y: type 5 ˣ√ 32 for the 5th root of 32)."""
    title = "Calculator"
    chrome = False
    LAND = (("2nd", "DEG", "sin", "cos", "tan", "AC", "DEL"),
            ("x²", "xʸ", "√", "7", "8", "9", "÷"),
            ("ln", "log", "!", "4", "5", "6", "×"),
            ("(", ")", "π", "1", "2", "3", "−"),
            ("e", "EXP", "Ans", "0", ".", "=", "+"))
    PORT = (("2nd", "DEG", "AC", "DEL", "÷"),
            ("sin", "cos", "tan", "(", ")"),
            ("x²", "xʸ", "√", "ln", "log"),
            ("7", "8", "9", "×", "!"),
            ("4", "5", "6", "−", "π"),
            ("1", "2", "3", "+", "e"),
            ("0", ".", "EXP", "Ans", "="))
    SECOND = {"sin": "sin⁻¹", "cos": "cos⁻¹", "tan": "tan⁻¹", "ln": "eˣ", "log": "10ˣ",
              "√": "∛", "x²": "x³", "xʸ": "ˣ√y"}
    INSERT = {"sin": "sin(", "cos": "cos(", "tan": "tan(", "sin⁻¹": "sin⁻¹(", "cos⁻¹": "cos⁻¹(",
              "tan⁻¹": "tan⁻¹(", "ln": "ln(", "log": "log(", "eˣ": "e^(", "10ˣ": "10^(",
              "√": "√(", "∛": "∛(", "x²": "²", "x³": "³", "xʸ": "^", "ˣ√y": "ˣ√", "EXP": "E"}
    CONTINUE = ("+", "−", "×", "÷", "^", "ˣ√", "²", "³", "!")   # these carry on from the last answer

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        rows = self.PORT if W < H else self.LAND
        dh = 58 if W < H else 50                       # display height
        c.create_rectangle(0, 0, W, H, fill=BG, outline="", tags="scr")
        c.create_rectangle(0, 0, W, dh, fill=BAR, outline="", tags="scr")
        c.create_line(0, dh, W, dh, fill=BAR_LINE, tags="scr")
        ui.make_button(self.buttons, (4, 5, 40, dh - 5), "", ACCENT, ui.close_screen, "scr")
        cy = dh / 2
        c.create_polygon(16, cy, 27, cy - 9, 27, cy + 9, fill="#ffffff", outline="", tags="scr")
        self.mode_t = ui.text(48, 14, "", 10, True, MUTED, "w", "scr")
        self.second_t = ui.text(48, dh - 14, "", 10, True, "#8e5ad6", "w", "scr")
        self.text_w = W - 8 - 80                       # room right of the indicators
        self.expr_t = ui.text(W - 8, 14, "", 12, False, MUTED, "e", "scr")
        self.res_t = ui.text(W - 8, dh - 17, "", 22, True, INK, "e", "scr")
        g = 3
        nr, nc = len(rows), len(rows[0])
        kw = (W - (nc + 1) * g) / float(nc)
        kh = (H - dh - (nr + 1) * g) / float(nr)
        self.keys = {}
        for r, row in enumerate(rows):
            for col, key in enumerate(row):
                x1, y1 = g + col * (kw + g), dh + g + r * (kh + g)
                if len(key) == 1 and key in "0123456789.":
                    color, fg = CARD, INK
                else:
                    color, fg = {"+": ACCENT, "−": ACCENT, "×": ACCENT, "÷": ACCENT, "=": "#3fae6a",
                                 "AC": "#d9534f", "DEL": "#e8833a", "2nd": "#8e5ad6"}.get(key, "#5f6672"), "#ffffff"
                self.keys[key] = ui.make_button(self.buttons, (x1, y1, x1 + kw, y1 + kh), key, color,
                                                (lambda k=key: self.press_key(k)), "scr",
                                                px=15 if len(key) <= 2 else 12, r=8, fg=fg)
        self.refresh()

    def press_key(self, key):
        st = self.ui.calc
        if key == "2nd":
            st["second"] = not st["second"]
        elif key == "DEG":
            st["deg"] = not st["deg"]
        elif key == "AC":
            st.update(tokens=[], result="", fresh=False)
        elif key == "DEL":
            if st["fresh"]:
                st.update(fresh=False, result="")      # back to editing the expression
            elif st["tokens"]:
                st["tokens"].pop()
        elif key == "=":
            self.evaluate()
        else:
            if st["second"] and key in self.SECOND:
                key = self.SECOND[key]
                st["second"] = False
            self.insert(self.INSERT.get(key, key))
        self.refresh()

    def insert(self, tok):
        st = self.ui.calc
        if st["fresh"]:
            st["tokens"] = ["Ans"] if tok in self.CONTINUE else []
            st.update(fresh=False, result="")
        toks = st["tokens"]
        tail = "".join(toks)[-32:]
        if tok == ".":
            if re.search(r"E[-−]?\d*$", tail) or "." in re.search(r"[\d.]*$", tail).group():
                return                                 # one point per number, none in exponents
        elif tok == "E":
            if not re.search(r"\d$", tail) or re.search(r"E[-−]?\d+$", tail):
                return                                 # EXP needs a number before it, once
        elif tok == "10^(" and re.search(r"[\d.]$", tail):
            tok = "×10^("                              # 2 then 10ˣ means 2×10^(, not 210^(
        if len(toks) < 64:
            toks.append(tok)

    def evaluate(self):
        st = self.ui.calc
        text = "".join(st["tokens"])
        if not text or st["fresh"]:
            return
        try:
            v = calc_eval(text, st["deg"], st["ans"])
            st["ans"], st["result"] = v, calc_format(v)
        except CalcError as e:
            st["result"] = str(e)
        st["fresh"] = True

    def fit_tail(self, text, px, bold, maxw):
        """Keep the end of a long expression visible: '…3+sin(30)'."""
        return self.ui.fit_tail(text, px, bold, maxw)

    def refresh(self):
        ui, c, st = self.ui, self.ui.c, self.ui.calc
        for k, alt in self.SECOND.items():
            c.itemconfig(self.keys[k].label, text=alt if st["second"] else k)
        self.keys["2nd"].recolor(c, shade("#8e5ad6", 0.4) if st["second"] else "#8e5ad6")
        c.itemconfig(self.keys["DEG"].label, text="DEG" if st["deg"] else "RAD")
        c.itemconfig(self.mode_t, text="DEG" if st["deg"] else "RAD")
        c.itemconfig(self.second_t, text="2nd" if st["second"] else "")
        expr = "".join(st["tokens"])
        if st["fresh"]:
            res, col = st["result"], INK
            expr += " ="
        else:
            res, col = "", MUTED                       # live preview while typing
            if expr:
                try:
                    res = calc_format(calc_eval(expr, st["deg"], st["ans"]))
                except CalcError:
                    pass
            elif not st["tokens"]:
                res = "0"
        c.itemconfig(self.expr_t, text=self.fit_tail(expr, 12, False, self.text_w))
        px = 22
        while px > 14 and ui.font(px, True).measure(res) > self.text_w:
            px -= 2
        c.itemconfig(self.res_t, text=self.fit_tail(res, px, True, self.text_w),
                     font=ui.font(px, True), fill=col)


class MusicScreen(Screen):
    """Music: "Playing" (cover, song info, bitrate monitor, controls) and "Library"."""
    title = "Music"
    ROW = 34
    WEIGHT = {"shuffle": 1.0, "prev": 1.1, "play": 1.4, "next": 1.1, "loop": 1.0,
              "vol-": 0.9, "vol+": 0.9, None: 2.6}

    VIEWS = (("playing", "Playing"), ("library", "Library"), ("output", "Output"))

    def bar_actions(self):
        # the equaliser is opened from Output; from it, Playing and Output are offered
        cur = "library" if self.ui.music_view == "eq" else self.ui.music_view
        return [(label, lambda v=v: self.show(v)) for v, label in self.VIEWS if v != cur]

    def show(self, view):
        self.ui.music_view = view
        self.ui.open_screen(MusicScreen)

    def build(self, top, bottom):
        self.top, self.bottom = top, bottom
        self.m = self.ui.music
        self.shown = {}
        self.list = None
        self.seek = None
        self.view = self.ui.music_view
        if self.ui.music_view == "library":
            self.build_library()
        elif self.ui.music_view == "output":
            self.build_output()
        elif self.ui.music_view == "eq":
            self.build_eq()
        else:
            self.build_playing()

    def close(self):
        if self.list is not None and self.view == "library":
            self.ui.music_scroll = self.list.scroll
        self.m.spectrum.stop()                  # only decode for the bars while they are visible

    # -- now playing --------------------------------------------------------
    def build_playing(self):
        ui, c, W, top, m = self.ui, self.ui.c, self.ui.W, self.top, self.m
        A = ui.art_px
        # panel: visualiser bars (vy1..vy2) above the bitrate graph (gx/gy: the line's area);
        # "classic" is the earlier screen: a bigger cover and the bitrate graph only
        classic = ui.music_layout == "classic"
        if ui.W < ui.H and classic:     # portrait: cover on top, text centred, volume on its own row
            L = dict(ax=(W - A) // 2, ay=top + 4, tx=W / 2, anchor="center", tw=W - 20,
                     ty=(top + 88, top + 104, top + 119, top + 134),
                     panel=(84, top + 143, W - 10, top + 161), gx1=87, gx2=W - 13, gy1=top + 146, gy2=top + 158,
                     rate=(10, top + 152, "w", 12), py=top + 176,
                     rows=((top + 188, top + 222, ("shuffle", "prev", "play", "next", "loop")),
                           (top + 226, top + 256, ("vol-", None, "vol+"))))
        elif ui.W < ui.H:
            L = dict(ax=(W - A) // 2, ay=top + 4, tx=W / 2, anchor="center", tw=W - 20,
                     ty=(top + 80, top + 95, top + 109, top + 122),
                     panel=(8, top + 130, W - 8, top + 171), vy1=top + 133, vy2=top + 155,
                     gx1=12, gx2=W - 66, gy1=top + 158, gy2=top + 168, rate=(W - 12, top + 163, "e", 11),
                     py=top + 183,
                     rows=((top + 195, top + 227, ("shuffle", "prev", "play", "next", "loop")),
                           (top + 231, top + 258, ("vol-", None, "vol+"))))
        elif classic:
            tx = 10 + A + 12
            L = dict(ax=10, ay=top + 6, tx=tx, anchor="w", tw=W - tx - 10,
                     ty=(top + 14, top + 32, top + 48, top + 64),
                     panel=(tx + 70, top + 77, W - 10, top + 95), gx1=tx + 73, gx2=W - 13, gy1=top + 80,
                     gy2=top + 92, rate=(tx, top + 86, "w", 12), py=top + 112,
                     rows=((top + 126, top + 170,
                            ("shuffle", "prev", "play", "next", "loop", "vol-", "vol+")),))
        else:
            tx = 8 + A + 10
            L = dict(ax=8, ay=top + 4, tx=tx, anchor="w", tw=W - tx - 8,
                     ty=(top + 12, top + 28, top + 43, top + 58),
                     panel=(8, top + 79, W - 8, top + 120), vy1=top + 82, vy2=top + 104,
                     gx1=12, gx2=W - 66, gy1=top + 107, gy2=top + 117, rate=(W - 12, top + 112, "e", 11),
                     py=top + 132,
                     rows=((top + 144, top + 178,
                            ("shuffle", "prev", "play", "next", "loop", "vol-", "vol+")),))
        self.L = L
        self.draw_art()
        fonts = ((13, True, INK), (12, False, INK), (11, False, MUTED), (11, False, MUTED))
        self.lines = [ui.text(L["tx"], y, "", px, b, col, L["anchor"], "scr")
                      for y, (px, b, col) in zip(L["ty"], fonts)]
        # one panel: visualiser on top, bitrate monitor (last 30 s + current value) below
        c.create_rectangle(*L["panel"], fill=CARD_ALT, outline=CARD_LINE, tags="scr")
        rx, ry, ranchor, rpx = L["rate"]
        self.rate = ui.text(rx, ry, "", rpx, True, ACCENT, ranchor, "scr")
        self.graph = c.create_line(0, 0, 1, 1, fill=ACCENT, width=2, tags="scr")
        self.bars = []
        if classic:
            self.build_controls()
            return
        B = Spectrum.BANDS
        bw = (W - 24) / float(B)
        self.bars = []
        for i in range(B):
            f = i / float(B - 1)                        # blue -> pink across the bars
            col = "#%02x%02x%02x" % tuple(int(a + (b - a) * f) for a, b in ((0x3a, 0xd6), (0xa0, 0x4f), (0xe0, 0x8e)))
            x1 = 12 + i * bw
            self.bars.append((c.create_rectangle(x1 + 1, L["vy2"], x1 + bw - 1, L["vy2"], fill=col, outline="", tags="scr"),
                              c.create_line(x1 + 1, L["vy2"], x1 + bw - 1, L["vy2"], fill=col, tags="scr"), x1))
        self.bw, self.vis, self.caps, self.vis_shown = bw, [0.0] * B, [0.0] * B, None
        self.repeat(m.spectrum.frame_ms, self.vis_frame)
        self.build_controls()

    def build_controls(self):
        """Progress bar and buttons (below the panel)."""
        ui, c, W, L, m = self.ui, self.ui.c, self.ui.W, self.L, self.m
        # progress bar (drag to seek)
        py = L["py"]
        self.px1, self.px2 = 52, W - 52
        self.t_el = ui.text(10, py, "", 11, False, MUTED, "w", "scr")
        self.t_rem = ui.text(W - 10, py, "", 11, False, MUTED, "e", "scr")
        rrect(c, self.px1, py - 3, self.px2, py + 3, 3, fill=DISABLED, outline="", tags="scr")
        self.bar = rrect(c, self.px1, py - 3, self.px1 + 1, py + 3, 3, fill=ACCENT, outline="", tags="scr")
        self.knob = c.create_oval(0, 0, 1, 1, fill="#ffffff", outline=ACCENT, width=2, tags="scr")
        # controls
        acts = {"shuffle": m.toggle_shuffle, "prev": m.prev, "play": m.toggle, "next": m.next,
                "loop": m.cycle_loop, "vol-": lambda: m.change_volume(-5), "vol+": lambda: m.change_volume(5)}
        self.ctl, self.vol_t, gap = {}, None, 4
        for y1, y2, keys in L["rows"]:
            unit = (W - 16 - gap * (len(keys) - 1)) / sum(self.WEIGHT[k] for k in keys)
            x = 8
            for k in keys:
                x2 = x + unit * self.WEIGHT[k]
                if k is None:                          # portrait volume read-out
                    self.vol_t = ui.text((x + x2) / 2, (y1 + y2) / 2, "", 12, True, MUTED, "center", "scr")
                else:
                    self.ctl[k] = ui.make_button(self.buttons, (x, y1, x2, y2), "",
                                                 ACCENT if k == "play" else "#6c7380", acts[k], "scr")
                    self.draw_control(k, (x + x2) / 2, (y1 + y2) / 2)
                x = x2 + gap
        self.music_update()

    def draw_control(self, key, cx, cy):
        ui, c, w, t = self.ui, self.ui.c, "#ffffff", "scr"
        if key == "play":
            self.g_play = c.create_polygon(cx - 6, cy - 9, cx - 6, cy + 9, cx + 9, cy, fill=w, outline="", tags=t)
            self.g_pause = [c.create_rectangle(cx - 7, cy - 8, cx - 2, cy + 8, fill=w, outline="", tags=t),
                            c.create_rectangle(cx + 2, cy - 8, cx + 7, cy + 8, fill=w, outline="", tags=t)]
        elif key in ("prev", "next"):
            d = 1 if key == "next" else -1
            c.create_polygon(cx - 6 * d, cy - 8, cx - 6 * d, cy + 8, cx + 5 * d, cy, fill=w, outline="", tags=t)
            c.create_rectangle(min(cx + 5 * d, cx + 8 * d), cy - 8, max(cx + 5 * d, cx + 8 * d), cy + 8,
                               fill=w, outline="", tags=t)
        elif key == "shuffle":
            ui.text(cx, cy, "⇄", 18, True, w, "center", t)
        elif key == "loop":
            ui.text(cx, cy, "↻", 18, True, w, "center", t)
            self.g_one = ui.text(cx + 10, cy + 8, "", 9, True, w, "center", t)
        else:                                          # volume: speaker + sign
            sx = cx - 4
            c.create_rectangle(sx - 6, cy - 3, sx - 3, cy + 3, fill=w, outline="", tags=t)
            c.create_polygon(sx - 3, cy - 3, sx + 2, cy - 7, sx + 2, cy + 7, sx - 3, cy + 3,
                             fill=w, outline="", tags=t)
            ui.text(cx + 8, cy, "+" if key == "vol+" else "−", 13, True, w, "center", t)

    def draw_art(self):
        ui, c, L, m = self.ui, self.ui.c, self.L, self.m
        c.delete("art")
        A, x, y, tags = ui.art_px, L["ax"], L["ay"], ("scr", "art")
        if m.art is not None:
            c.create_image(x + A / 2, y + A / 2, image=m.art, tags=tags)
        else:                                          # placeholder cover
            col = app_color(m.track["folder"]) if m.track else "#6c7380"
            rrect(c, x, y, x + A, y + A, 10, fill=col, outline="", tags=tags)
            ui.draw_glyph("music", x + A / 2, y + A / 2, A, col, tag=tags)

    def tech_line(self):
        m, parts = self.m, []
        ext = os.path.splitext(m.track["path"])[1][1:]
        if ext:
            parts.append(ext.upper())
        p = m.params if isinstance(m.params, dict) else {}
        sr, ch = p.get("samplerate"), p.get("channel-count")
        if isinstance(sr, (int, float)) and sr > 0:
            parts.append(("%.1f" % (sr / 1000.0)).rstrip("0").rstrip(".") + " kHz")
        if isinstance(ch, int) and ch > 0:
            parts.append({1: "mono", 2: "stereo"}.get(ch, "%d ch" % ch))
        if self.vol_t is None:
            parts.append("vol %d%%" % m.volume)
        return " · ".join(parts)

    def set(self, key, item, value, **kw):
        if self.shown.get(key) != value:
            self.shown[key] = value
            self.ui.c.itemconfig(item, text=value, **kw)

    def music_update(self, track=False, art=False, library=False):
        if self.view == "eq":
            return                                     # nothing on the equaliser follows playback
        if self.list is not None:
            if library:
                if self.ui.music_view == "output":
                    self.refresh_output()
                else:
                    self.refresh_library()
            elif track:
                self.list.redraw()
            return
        ui, c, m, L = self.ui, self.ui.c, self.m, self.L
        if track or art:
            self.draw_art()
        t, meta = m.track, m.meta
        if t is not None:
            lines = [meta.get("title") or t["title"],
                     meta.get("artist") or meta.get("album_artist") or meta.get("albumartist")
                     or t["artist"] or t["folder"],
                     meta.get("album") or t["album"] or (("USB · " if t["kind"] == "usb" else "") + t["source"]),
                     self.tech_line()]
        elif not m.mpv:
            lines = ["Music", "mpv is needed to play music:", "sudo apt install mpv", ""]
        elif m.tracks:
            lines = ["Nothing playing", "%d songs" % len(m.tracks), "Press play, or pick from Library", ""]
        elif m.scanning:
            lines = ["Music", "Looking for songs…", "", ""]
        else:
            lines = ["No music found", "Copy songs to ~/Music", "or plug in a USB drive", ""]
        for i, (txt, (px, b)) in enumerate(zip(lines, ((13, True), (12, False), (11, False), (11, False)))):
            self.set("l%d" % i, self.lines[i], ui.fit(txt, px, b, L["tw"]))
        # bitrate monitor
        rate = ("%d kbps" % round(m.bitrate / 1000.0)) if m.bitrate else ("– kbps" if t else "")
        self.set("rate", self.rate, rate)
        if self.shown.get("g") != (m.hist_n, len(m.hist)):
            self.shown["g"] = (m.hist_n, len(m.hist))
            gx1, gx2, gy1, gy2 = L["gx1"], L["gx2"], L["gy1"], L["gy2"]
            pts = [gx1, gy2, gx2, gy2]
            if len(m.hist) >= 2:
                peak = max(m.hist) * 1.15 or 1.0
                step = (gx2 - gx1) / 59.0
                x0 = gx2 - step * (len(m.hist) - 1)
                pts = []
                for i, v in enumerate(m.hist):
                    pts += [x0 + i * step, gy2 - (gy2 - gy1) * v / peak]
            c.coords(self.graph, *pts)
        # progress
        dur = m.duration if m.state != "stopped" else None
        pos = m.time_pos if m.state != "stopped" else 0.0
        if self.seek is not None and dur:
            pos = self.seek * dur
        self.set("el", self.t_el, fmt_time(pos) if t else "")
        self.set("rem", self.t_rem, ("-" + fmt_time(max(0.0, dur - pos))) if dur else ("--:--" if t else ""))
        frac = clamp(pos / dur, 0, 1) if dur else 0.0
        kx = int(self.px1 + frac * (self.px2 - self.px1))
        if self.shown.get("kx") != (kx, bool(dur)):
            self.shown["kx"] = (kx, bool(dur))
            py = L["py"]
            c.coords(self.bar, *rrect_pts(self.px1, py - 3, max(kx, self.px1 + 1), py + 3, 3))
            c.coords(self.knob, kx - 7, py - 7, kx + 7, py + 7)
            c.itemconfig(self.knob, state="normal" if dur else "hidden")
        # controls
        playing = m.state == "playing"
        if self.shown.get("play") != playing:
            self.shown["play"] = playing
            c.itemconfig(self.g_play, state="hidden" if playing else "normal")
            for item in self.g_pause:
                c.itemconfig(item, state="normal" if playing else "hidden")
        if self.shown.get("mode") != (m.shuffle, m.loop):
            self.shown["mode"] = (m.shuffle, m.loop)
            self.ctl["shuffle"].recolor(c, ACCENT if m.shuffle else "#6c7380")
            self.ctl["loop"].recolor(c, ACCENT if m.loop != "off" else "#6c7380")
            c.itemconfig(self.g_one, text="1" if m.loop == "one" else "")
        if self.vol_t is not None:
            self.set("vol", self.vol_t, "Volume %d%%" % m.volume)

    def vis_frame(self):
        """About 14 times a second: bars jump up to the music and fall back smoothly."""
        m, c, L = self.m, self.ui.c, self.L
        lv = None
        if m.state == "playing" and m.track is not None:
            lv = m.spectrum.levels(m.track["path"], m.now())
        h = L["vy2"] - L["vy1"]
        shown = []
        for i, (bar, cap, x1) in enumerate(self.bars):
            v = lv[i] if lv else 0.0
            self.vis[i] = v if v > self.vis[i] else max(v, self.vis[i] - 0.08)
            self.caps[i] = max(self.caps[i] - 0.025, self.vis[i])
            shown.append((int(self.vis[i] * h), int(self.caps[i] * h)))
        if shown == self.vis_shown:
            return                                     # nothing moved (silence, pause)
        self.vis_shown = shown
        y2 = L["vy2"]
        for (bar, cap, x1), (bh, ch) in zip(self.bars, shown):
            c.coords(bar, x1 + 1, y2 - bh, x1 + self.bw - 1, y2)
            c.coords(cap, x1 + 1, y2 - ch - 1, x1 + self.bw - 1, y2 - ch - 1)

    def seek_frac(self, x):
        return clamp((x - self.px1) / float(self.px2 - self.px1), 0, 1)

    # -- library ------------------------------------------------------------
    TABS = (("songs", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("folders", "Folders"))
    TAB_H = 32

    def build_library(self):
        ui, c, W, top = self.ui, self.ui.c, self.ui.W, self.top
        # tab strip; tagged "chrome" so scrolled rows slide under it
        chrome = ("scr", "chrome")
        c.create_rectangle(0, top, W, top + self.TAB_H, fill=BG, outline="", tags=chrome)
        gap = 4
        tw = (W - 12 - gap * (len(self.TABS) - 1)) / float(len(self.TABS))
        for i, (key, label) in enumerate(self.TABS):
            x1 = 6 + i * (tw + gap)
            ui.make_button(self.buttons, (x1, top + 4, x1 + tw, top + self.TAB_H - 3), label,
                           ACCENT if ui.music_tab == key else "#6c7380",
                           (lambda k=key: self.pick_tab(k)), chrome, px=12, r=8)
        self.lib_rows = self.library_rows()
        self.list = ListView(ui, top + self.TAB_H, self.bottom, len(self.lib_rows), self.ROW,
                             self.draw_row, self.tap_row, ui.music_scroll)
        self.library_message()

    def pick_tab(self, key):
        ui = self.ui
        ui.music_tab, ui.music_group, ui.music_scroll = key, None, 0
        self.list = None                    # so close() does not save this list's position
        ui.open_screen(MusicScreen)

    def refresh_library(self):
        self.lib_rows = self.library_rows()
        self.list.set_count(len(self.lib_rows))
        self.library_message()

    def groups(self, tab):
        """{key: (title, subtitle, tracks)} for the Albums / Artists / Folders tabs."""
        g = {}
        for t in self.m.tracks:
            if tab == "albums":
                # untagged songs: one "album" per folder
                key = ((t["album"].lower(), (t["albumartist"] or t["artist"]).lower()) if t["album"]
                       else ("", t["dir"]))
                title = t["album"] or t["folder"]
            elif tab == "artists":
                name = t["artist"] or t["albumartist"] or "Unknown artist"
                key, title = name.lower(), name
            else:
                key, title = t["dir"], t["folder"]
            g.setdefault(key, [title, t, []])[2].append(t)
        out = {}
        for key, (title, first, ts) in g.items():
            if tab == "albums":
                ts.sort(key=lambda t: (t["disc"], t["trackno"] or 9999, t["title"].lower()))
                who = first["albumartist"] or first["artist"]
                sub = "%s%d songs" % (who + " · " if who else "", len(ts))
            elif tab == "artists":
                ts.sort(key=lambda t: (t["album"].lower(), t["disc"], t["trackno"] or 9999, t["title"].lower()))
                albums = len({t["album"].lower() or t["dir"] for t in ts})
                sub = "%d songs · %d album%s" % (len(ts), albums, "" if albums == 1 else "s")
            else:
                ts.sort(key=lambda t: t["path"].lower())
                rel = os.path.relpath(first["dir"], first["root"])
                where = ("USB · " if first["kind"] == "usb" else "") + first["source"]
                sub = "%s%s · %d songs" % (where, "" if rel == "." else "/" + rel, len(ts))
            out[key] = (title, sub, ts)
        return out

    def library_rows(self):
        ui, m, rows = self.ui, self.m, []
        tab = ui.music_tab
        if tab == "songs":
            ts = sorted(m.tracks, key=lambda t: (t["title"].lower(), t["artist"].lower()))
            if ts:
                rows.append(("shuffle", None))
            rows += [("track", (t, ts, i)) for i, t in enumerate(ts)]
        else:
            groups = self.groups(tab)
            if ui.music_group is not None and ui.music_group not in groups:
                ui.music_group = None                  # it went away (USB drive removed)
            if ui.music_group is None:
                order = sorted(groups.items(), key=lambda kv: (
                    tab == "folders" and kv[1][2][0]["kind"] == "usb", kv[1][0].lower()))
                rows += [("group", (key, title, sub, len(ts))) for key, (title, sub, ts) in order]
            else:
                title, sub, ts = groups[ui.music_group]
                rows.append(("up", dict(self.TABS)[tab]))
                rows.append(("playall", (title, ts)))
                rows += [("track", (t, ts, i)) for i, t in enumerate(ts)]
        if m.scanning and m.tracks:
            rows.append(("info", "Looking for more songs…"))
        return rows

    def library_message(self):
        ui, c = self.ui, self.ui.c
        c.delete("libmsg")
        if not self.lib_rows:
            msg = ("Looking for songs…" if self.m.scanning else
                   "No music found.\nCopy songs to ~/Music\nor plug in a USB drive.")
            ui.text(ui.W / 2, (self.top + self.TAB_H + self.bottom) / 2, msg, 13, False, MUTED, "center",
                    ("scr", "libmsg"), justify="center")

    def draw_row(self, i, y, pressed):
        ui, c, W, R, m = self.ui, self.ui.c, self.ui.W, self.ROW, self.m
        kind, data = self.lib_rows[i]
        tags = ("scr", "list")
        fill = BAR if kind in ("up", "playall") else (CARD if i % 2 == 0 else CARD_ALT)
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else fill, outline="", tags=tags)
        if kind == "shuffle":
            ui.text(14, y + R / 2, ui.fit("⇄  Shuffle all (%d songs)" % len(m.tracks), 13, True, W - 28),
                    13, True, ACCENT, "w", tags)
        elif kind == "up":
            ui.text(14, y + R / 2, "◀  All " + data.lower(), 13, True, ACCENT, "w", tags)
        elif kind == "playall":
            title, ts = data
            ui.text(14, y + R / 2, ui.fit("▶  Play %s (%d)" % (title, len(ts)), 13, True, W - 28),
                    13, True, ACCENT, "w", tags)
        elif kind == "group":
            key, title, sub, n = data
            ui.text(14, y + 12, ui.fit(title, 13, True, W - 44), 13, True, INK, "w", tags)
            ui.text(14, y + 26, ui.fit(sub, 10, False, W - 44), 10, False, MUTED, "w", tags)
            ui.text(W - 12, y + R / 2, "›", 18, True, MUTED, "e", tags)
        elif kind == "track":
            t = data[0]
            cur = m.track is not None and t["path"] == m.track["path"]
            if ui.music_tab == "albums" and ui.music_group is not None and t["trackno"]:
                head = "%d. " % t["trackno"]
            else:
                head = "♪ " if cur else ""
            sub = " · ".join(x for x in (t["artist"], t["album"]) if x) or t["folder"]
            ui.text(14, y + 12, ui.fit(head + t["title"], 13, True, W - 28),
                    13, True, ACCENT if cur else INK, "w", tags)
            ui.text(14, y + 26, ui.fit(sub, 10, False, W - 28), 10, False, MUTED, "w", tags)
        else:
            ui.text(W / 2, y + R / 2, data, 11, False, MUTED, "center", tags)

    def tap_row(self, i):
        ui, m = self.ui, self.m
        kind, data = self.lib_rows[i]
        if kind == "group":                            # open an album / artist / folder
            ui.music_group, ui.music_saved_scroll, ui.music_scroll = data[0], self.list.scroll, 0
            self.list = None
            ui.open_screen(MusicScreen)
            return
        if kind == "up":
            ui.music_group, ui.music_scroll = None, ui.music_saved_scroll
            self.list = None
            ui.open_screen(MusicScreen)
            return
        if kind == "shuffle":
            if not m.shuffle:
                m.toggle_shuffle()
            m.play_list(m.tracks, random.randrange(len(m.tracks)))
        elif kind == "playall":
            ts = data[1]
            m.play_list(ts, random.randrange(len(ts)) if m.shuffle else 0)
        elif kind == "track":
            m.play_list(data[1], data[2])
        else:
            return
        if m.state != "stopped":                       # started: show it, like the 3DS
            ui.music_view = "playing"
            ui.open_screen(MusicScreen)

    # -- audio output -------------------------------------------------------
    def build_output(self):
        m = self.m
        if m.devices is None and m.mpv:
            m._start()                                 # mpv lists the outputs once it runs
        self.out_rows = self.output_rows()
        self.list = ListView(self.ui, self.top, self.bottom, len(self.out_rows), 40,
                             self.draw_output_row, self.tap_output_row)
        self.output_message()

    def refresh_output(self):
        self.out_rows = self.output_rows()
        self.list.set_count(len(self.out_rows))
        self.output_message()

    def output_rows(self):
        m = self.m
        rows = [("eq", "Equaliser"), ("auto", "Automatic (system default)")]
        for name, desc in m.devices or []:
            # one entry per real output: PulseAudio/PipeWire sinks and each ALSA card
            if name != "auto" and (name.startswith(("pulse/", "pipewire/", "alsa/sysdefault:"))
                                   or name == m.output()):
                rows.append((name, desc))
        if m.device and m.device != "auto" and m.device not in [r[0] for r in rows]:
            rows.append((m.device, m.device_desc or m.device))     # chosen, but not there now
        return rows

    def output_message(self):
        ui, c, m = self.ui, self.ui.c, self.m
        c.delete("libmsg")
        msg = ("mpv is not installed" if not m.mpv else
               "Looking for audio outputs…" if m.devices is None else "")
        if msg:
            ui.text(ui.W / 2, self.bottom - 30, msg, 12, False, MUTED, "center", ("scr", "libmsg"))

    def draw_output_row(self, i, y, pressed):
        ui, c, W, m = self.ui, self.ui.c, self.ui.W, self.m
        name, desc = self.out_rows[i]
        tags, R = ("scr", "list"), 40
        if name == "eq":
            c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else BAR, outline="", tags=tags)
            ui.text(14, y + R / 2, "Equaliser", 13, True, INK, "w", tags)
            ui.text(W - 14, y + R / 2, "%s  ›" % (ui.fit(m.eq_preset, 12, False, 110) if m.eq_on else "Off"),
                    12, False, MUTED, "e", tags)
            return
        on = name == m.output()
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        if on:
            ui.text(12, y + R / 2, "✓", 15, True, ACCENT, "w", tags)
        if name == m.auto_device and m.device is None:
            desc += " (auto)"
        if name == m.device and m.fallback is not None:
            desc += " (not connected)" if m.fallback_why == "gone" else " (not working)"
        ui.text(34, y + 13, ui.fit(desc, 12, True, W - 44), 12, True, ACCENT if on else INK, "w", tags)
        ui.text(34, y + 28, ui.fit(name, 10, False, W - 44), 10, False, MUTED, "w", tags)

    def tap_output_row(self, i):
        name, desc = self.out_rows[i]
        if name == "eq":
            self.list = None
            self.show("eq")
            return
        self.m.set_device(name, None if name == "auto" else desc)
        self.ui.toast("Output: %s" % self.ui.fit(desc, 12, True, 200))

    # -- equaliser ----------------------------------------------------------
    def build_eq(self):
        ui, c, W, top, bottom = self.ui, self.ui.c, self.ui.W, self.top, self.bottom
        bw = (W - 24) / 3.0
        self.eq_on_b = ui.make_button(self.buttons, (6, top + 4, 6 + bw, top + 30), "", ACCENT,
                                      self.eq_toggle, "scr", px=12, r=8)
        self.eq_pre_b = ui.make_button(self.buttons, (12 + bw, top + 4, 12 + 2 * bw, top + 30), "", "#6c7380",
                                       self.eq_presets, "scr", px=12, r=8)
        ui.make_button(self.buttons, (18 + 2 * bw, top + 4, W - 6, top + 30), "Reset", "#6c7380",
                       lambda: self.eq_set([0] * 10), "scr", px=12, r=8)
        self.eq_y1, self.eq_y2 = top + 48, bottom - 20          # slider travel
        self.eq_cw = (W - 12) / 10.0
        mid = (self.eq_y1 + self.eq_y2) / 2.0
        c.create_line(6, mid, W - 6, mid, fill=CARD_LINE, dash=(3, 3), tags="scr")       # 0 dB
        self.eq_items = []
        for i, f in enumerate(EQ_BANDS):
            cx = 6 + (i + 0.5) * self.eq_cw
            c.create_line(cx, self.eq_y1, cx, self.eq_y2, fill=DISABLED, width=4, capstyle="round", tags="scr")
            fill = c.create_line(cx, mid, cx, mid, fill=ACCENT, width=4, capstyle="round", tags="scr")
            knob = c.create_oval(0, 0, 1, 1, fill="#ffffff", outline=ACCENT, width=2, tags="scr")
            ui.text(cx, self.eq_y2 + 12, ("%dk" % (f // 1000)) if f >= 1000 else str(f), 9, True, MUTED,
                    "center", "scr")
            self.eq_items.append((cx, fill, knob))
        self.eq_label = ui.text(W / 2, top + 39, "", 10, True, INK, "center", "scr")
        self.eq_drag = None
        self.eq_show()

    def eq_y(self, g):
        return self.eq_y1 + (EQ_MAX - g) / (2.0 * EQ_MAX) * (self.eq_y2 - self.eq_y1)

    def eq_show(self, band=None):
        c, m = self.ui.c, self.m
        mid = self.eq_y(0)
        for i, (cx, fill, knob) in enumerate(self.eq_items):
            y = self.eq_y(m.eq[i])
            c.coords(fill, cx, mid, cx, y)
            c.coords(knob, cx - 7, y - 7, cx + 7, y + 7)
            c.itemconfig(fill, fill=ACCENT if m.eq_on else DISABLED)
            c.itemconfig(knob, outline=ACCENT if m.eq_on else DISABLED)
        self.eq_on_b.recolor(c, ACCENT if m.eq_on else "#6c7380")
        c.itemconfig(self.eq_on_b.label, text="EQ on" if m.eq_on else "EQ off")
        c.itemconfig(self.eq_pre_b.label, text=self.ui.fit(m.eq_preset, 12, True, self.eq_cw * 3 - 8))
        if band is not None:
            f = EQ_BANDS[band]
            c.itemconfig(self.eq_label, text="%s Hz: %+d dB" % (("%dk" % (f // 1000)) if f >= 1000 else f,
                                                                   m.eq[band]))
        else:
            c.itemconfig(self.eq_label, text="Drag a band up or down (±%d dB)" % EQ_MAX)

    def eq_toggle(self):
        self.m.set_eq(on=not self.m.eq_on)
        self.eq_show()

    def eq_presets(self):
        self.ui.choose("Equaliser preset", [(n, n) for n, _ in EQ_PRESETS], self.m.eq_preset,
                       lambda n: self.eq_set(dict(EQ_PRESETS)[n], n))

    def eq_set(self, gains, name=None):
        self.m.set_eq(gains=list(gains), on=True, preset=name)
        if self.ui.screen is self:
            self.eq_show()

    def eq_touch(self, x, y, final=False):
        if self.eq_drag is None:
            self.eq_drag = int(clamp((x - 6) // self.eq_cw, 0, 9))
        band = self.eq_drag
        g = int(round(clamp(EQ_MAX - (y - self.eq_y1) / float(self.eq_y2 - self.eq_y1) * 2 * EQ_MAX,
                            -EQ_MAX, EQ_MAX)))
        m = self.m
        if m.eq[band] != g or final:
            m.eq[band] = g
            if final:                          # mpv rebuilds its filters: only on release
                m.set_eq(gains=list(m.eq), on=True)
            self.eq_show(band)

    # -- touch --------------------------------------------------------------
    def on_press(self, x, y):
        if self.ui.music_view == "eq" and self.list is None:
            if self.eq_y1 - 14 <= y <= self.eq_y2 + 14:
                self.eq_drag = None
                self.eq_touch(x, y)
            return
        if self.list is not None:
            self.list.press(x, y)
        elif (self.m.duration and self.m.state != "stopped" and abs(y - self.L["py"]) <= 12
              and self.px1 - 12 <= x <= self.px2 + 12):
            self.seek = self.seek_frac(x)
            self.music_update()

    def on_motion(self, x, y):
        if self.ui.music_view == "eq" and self.list is None:
            if self.eq_drag is not None:
                self.eq_touch(x, y)
            return
        if self.list is not None:
            self.list.motion(x, y)
        elif self.seek is not None:
            self.seek = self.seek_frac(x)
            self.music_update()

    def on_release(self, x, y):
        if self.ui.music_view == "eq" and self.list is None:
            if self.eq_drag is not None:
                self.eq_touch(x, y, final=True)
                self.eq_drag = None
            return
        if self.list is not None:
            self.list.release(x, y)
        elif self.seek is not None:
            if self.m.duration:
                self.m.seek(self.seek * self.m.duration)
            self.seek = None
            self.music_update()


class TetrisScreen(Screen):
    """Tetris, played upright. On a landscape screen everything is drawn turned
    by 90° (hold the Pi sideways); the ⇅ button flips which way."""
    title = "Tetris"
    chrome = False
    EMPTY, GRID = "#15171c", "#23262e"
    CONTROLS = ("left", "right", "rotate", "down", "drop")
    REPEAT = ("left", "right", "down")

    def build(self, top, bottom):
        ui, c = self.ui, self.ui.c
        st = ui.tetris
        if st is None:
            best = ui.settings.get("tetris_best")
            st = ui.tetris = dict(game=TetrisGame(), paused=False,
                                  best=best if isinstance(best, int) and not isinstance(best, bool) else 0)
        self.st, self.g = st, st["game"]
        self.turned = ui.W > ui.H
        VW, VH = (ui.H, ui.W) if self.turned else (ui.W, ui.H)
        c.create_rectangle(0, 0, ui.W, ui.H, fill=BG, outline="", tags="scr")
        # layout in upright ("virtual") coordinates
        cs = int(min((VH - 30 - 52) / 20.0, (VW - 100) / 10.0))
        self.cs, self.bx, self.by = cs, 6, 28
        px = self.bx + 10 * cs + 8                        # side panel
        self.ctl = {}
        # top bar: back, title, flip, pause
        self.ctl["back"] = (4, 2, 52, 24)
        self.ctl["pause"] = (VW - 40, 2, VW - 4, 24)
        if self.turned:
            self.ctl["flip"] = (VW - 80, 2, VW - 44, 24)
        self.label((4 + 52) / 2.0 + 1, 13, "✕ Back", 11, True, "#ffffff", body=ACCENT, box=self.ctl["back"])
        self.label(VW - 22, 13, "II", 11, True, "#ffffff", body="#6c7380", box=self.ctl["pause"])
        if self.turned:
            self.label(VW - 62, 13, "⇅", 13, True, "#ffffff", body="#6c7380", box=self.ctl["flip"])
        self.label((52 + (VW - 84 if self.turned else VW - 44)) / 2.0, 13, "TETRIS", 13, True, INK)
        # board
        self.rect(self.bx - 2, self.by - 2, self.bx + 10 * cs + 2, self.by + 20 * cs + 2, fill=self.GRID, outline="")
        xl = self.bx + 10 * cs + 4                    # 1 px divider: play area | score panel
        self.divider = self.rect(xl, self.by - 2, xl + 1, self.by + 20 * cs + 2, fill="#8a909c", outline="")
        self.cells = [[self.rect(self.bx + col * cs, self.by + row * cs, self.bx + (col + 1) * cs - 1,
                                 self.by + (row + 1) * cs - 1, fill=self.EMPTY, outline=self.EMPTY)
                       for col in range(10)] for row in range(20)]
        self.shown_cells = [[None] * 10 for _ in range(20)]
        # next piece + numbers
        pw = VW - 6 - px
        self.label(px + pw / 2.0, self.by + 8, "NEXT", 11, True, MUTED)
        ns = min(12, int(pw / 4.5))
        nx, ny = px + (pw - 4 * ns) / 2.0, self.by + 18
        self.next_cells = [[self.rect(nx + col * ns, ny + row * ns, nx + (col + 1) * ns - 1, ny + (row + 1) * ns - 1,
                                      fill=BG, outline=BG) for col in range(4)] for row in range(2)]
        self.vals = {}
        for i, (key, name) in enumerate((("score", "SCORE"), ("lines", "LINES"), ("level", "LEVEL"), ("best", "BEST"))):
            y = ny + 2 * ns + 20 + i * 38
            self.label(px + pw / 2.0, y, name, 10, True, MUTED)
            self.vals[key] = self.label(px + pw / 2.0, y + 15, "", 14, True, INK)
        # controls along the bottom
        y1, y2 = self.by + 20 * cs + 8, VH - 4
        gap = 4
        w = (VW - 8 - gap * 4) / 5.0
        glyph = {"left": "◀", "right": "▶", "rotate": "↻", "down": "▼", "drop": "⇊"}
        self.bodies = {}
        for i, key in enumerate(self.CONTROLS):
            x1 = 4 + i * (w + gap)
            self.ctl[key] = (x1, y1, x1 + w, y2)
            self.bodies[key] = self.label(x1 + w / 2.0, (y1 + y2) / 2.0, glyph[key], 17, True, "#ffffff",
                                          body="#5f6672", box=self.ctl[key], want_body=True)
        self.ctl["board"] = (self.bx, self.by, self.bx + 10 * cs, self.by + 20 * cs)
        self.msg = self.label(px + pw / 2.0, self.by + 20 * cs - 10, "", 10, True, ACCENT)
        self.shown_events = self.g.events
        self.overlay = []
        self.shown = {}
        self.held = None
        self.render()
        if not st["paused"] and not self.g.over:
            self.later(self.g.interval(), self.fall, "fall")

    # -- upright coordinates -> canvas ----------------------------------------
    def pt(self, vx, vy):
        ui = self.ui
        if not self.turned:
            return vx, vy
        if ui.tetris_flip:
            return vy, ui.H - vx           # top of the game at the canvas's left edge
        return ui.W - vy, vx               # top of the game at the canvas's right edge

    def unpt(self, x, y):
        ui = self.ui
        if not self.turned:
            return x, y
        if ui.tetris_flip:
            return ui.H - y, x
        return y, ui.W - x

    def rect(self, x1, y1, x2, y2, **kw):
        (ax, ay), (bx, by) = self.pt(x1, y1), self.pt(x2, y2)
        return self.ui.c.create_rectangle(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), tags="scr", **kw)

    def label(self, x, y, text, px, bold, fill, body=None, box=None, want_body=False):
        ui = self.ui
        b = None
        if body is not None:
            (ax, ay), (bx, by) = self.pt(box[0], box[1]), self.pt(box[2], box[3])
            b = rrect(ui.c, min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), 7, fill=body,
                      outline=shade(body, -0.25), tags="scr")
        cx, cy = self.pt(x, y)
        angle = 0 if not self.turned else (90 if ui.tetris_flip else 270)
        t = ui.c.create_text(cx, cy, text=text, font=ui.font(px, bold), fill=fill, angle=angle, tags="scr")
        return (b, body) if want_body else t

    # -- drawing --------------------------------------------------------------
    def render(self):
        c, g = self.ui.c, self.g
        want = [[(row[col] or self.EMPTY, row[col] and shade(row[col], -0.3) or self.EMPTY)
                 for col in range(10)] for row in g.board]
        if not g.over:
            color = TETROMINOES[g.kind][0]
            gy = g.drop_y()
            for cx, cy in g.cells:                 # ghost: where a drop would land
                r, col = gy + cy, g.x + cx
                if 0 <= r < 20:
                    want[r][col] = (self.EMPTY, color)
            for cx, cy in g.cells:
                r, col = g.y + cy, g.x + cx
                if 0 <= r < 20:
                    want[r][col] = (color, shade(color, -0.3))
        for r in range(20):
            for col in range(10):
                if self.shown_cells[r][col] != want[r][col]:
                    self.shown_cells[r][col] = want[r][col]
                    c.itemconfig(self.cells[r][col], fill=want[r][col][0], outline=want[r][col][1])
        if self.shown.get("next") != g.next:
            self.shown["next"] = g.next
            color, shape = TETROMINOES[g.next]
            on = {(cx, cy) for cx, cy in shape}
            for r in range(2):
                for col in range(4):
                    f = color if (col, r) in on else BG
                    c.itemconfig(self.next_cells[r][col], fill=f, outline=shade(color, -0.3) if (col, r) in on else BG)
        for key in ("score", "lines", "level", "best"):
            v = str(max(self.st["best"], g.score) if key == "best" else getattr(g, key))
            if self.shown.get(key) != v:
                self.shown[key] = v
                c.itemconfig(self.vals[key], text=v)
        state = "over" if g.over else "paused" if self.st["paused"] else None
        if self.shown.get("state") != state:
            self.shown["state"] = state
            for item in self.overlay:
                c.delete(item)
            self.overlay = []
            if state:
                bx1, by1, bx2, by2 = self.ctl["board"]
                cy = (by1 + by2) / 2.0
                self.overlay.append(self.rect(bx1, cy - 34, bx2, cy + 34, fill="#000000", outline=""))
                self.overlay.append(self.label((bx1 + bx2) / 2.0, cy - 12, "GAME OVER" if state == "over"
                                               else "PAUSED", 15, True, "#ffffff"))
                self.overlay.append(self.label((bx1 + bx2) / 2.0, cy + 14, "Tap to play again" if state == "over"
                                               else "Tap to continue", 11, False, "#c9ccd3"))

    # -- game loop ------------------------------------------------------------
    def next_fall(self):
        """Milliseconds to the next gravity step (sooner while a lock delay runs)."""
        g = self.g
        if g.lock_at is not None:
            return int(clamp((g.lock_at - time.time()) * 1000 + 5, 20, g.interval()))
        return g.interval()

    def fall(self):
        g = self.g
        if self.st["paused"] or g.over:
            return
        g.tick(time.time())
        self.after_move()
        if not g.over:
            self.later(self.next_fall(), self.fall, "fall")

    def after_move(self):
        g = self.g
        if g.events != self.shown_events:          # "T-SPIN DOUBLE", "TETRIS" ...
            self.shown_events = g.events
            lines, tspin = g.last
            text = ("T-SPIN " if tspin else "") + {0: "", 1: "SINGLE", 2: "DOUBLE", 3: "TRIPLE",
                                                   4: "TETRIS"}[lines] if tspin or lines >= 2 else ""
            if text:
                self.ui.c.itemconfig(self.msg, text=text.strip())
                self.later(1500, lambda: self.ui.c.itemconfig(self.msg, text=""), "msg")
        if g.over and g.score > self.st["best"]:
            self.st["best"] = g.score
            self.ui.settings["tetris_best"] = g.score
            self.ui.save_settings()
        self.render()

    def act(self, key):
        g = self.g
        if key == "left":
            g.move(-1)
        elif key == "right":
            g.move(1)
        elif key == "rotate":
            g.rotate(1)
        elif key == "board":                        # tap the board: the other way round
            g.rotate(-1)
        elif key == "down":
            g.soft_drop()
        elif key == "drop":
            g.hard_drop()
        self.after_move()
        if not g.over and key in ("left", "right", "rotate", "board") and g.lock_at is not None:
            self.later(self.next_fall(), self.fall, "fall")     # the lock delay was extended

    def resume(self):
        g = self.g
        if g.over:
            g.reset()
        self.st["paused"] = False
        self.render()
        self.later(g.interval(), self.fall, "fall")

    def hit(self, vx, vy):
        for key, (x1, y1, x2, y2) in self.ctl.items():
            if x1 - 3 <= vx <= x2 + 3 and y1 - 3 <= vy <= y2 + 3:
                return key
        return None

    def on_press(self, x, y):
        ui = self.ui
        key = self.hit(*self.unpt(x, y))
        if key == "back":
            ui.close_screen()
        elif key == "flip":
            ui.tetris_flip = not ui.tetris_flip
            ui.settings["tetris_flip"] = ui.tetris_flip
            ui.save_settings()
            self.st["paused"] = not self.g.over or self.st["paused"]
            ui.open_screen(TetrisScreen)
        elif key == "pause":
            if self.g.over:
                return
            self.st["paused"] = not self.st["paused"]
            if self.st["paused"]:
                self.cancel("fall")
                self.render()
            else:
                self.resume()
        elif self.st["paused"] or self.g.over:
            if key == "board":
                self.resume()
        elif key in self.CONTROLS or key == "board":
            self.held = key
            if key in self.bodies:
                b, color = self.bodies[key]
                ui.c.itemconfig(b, fill=shade(color, -0.25))
            self.act(key)
            if key in self.REPEAT:                  # hold to repeat, like a game pad
                self.later(170, self.repeat_held, "held")

    def repeat_held(self):
        if self.held in self.REPEAT and not self.st["paused"] and not self.g.over:
            self.act(self.held)
            self.later(45 if self.held == "down" else 60, self.repeat_held, "held")

    def on_release(self, x, y):
        if self.held in self.bodies:
            b, color = self.bodies[self.held]
            self.ui.c.itemconfig(b, fill=color)
        self.held = None
        self.cancel("held")

    def close(self):
        if not self.g.over:
            self.st["paused"] = True               # pick up where you left off


class DrawScreen(Screen):
    """A simple drawing app. The picture is the size of the screen; the toolbar
    folds away (▴) so every pixel can be drawn on, and the tab in the corner
    brings it back. Save writes a PNG to ~/Pictures/HomeMenu (needs Pillow)."""
    title = "Draw"
    chrome = False
    PAPER = "#ffffff"
    COLORS = ("#1b1b1f", "#e05252", "#f0913a", "#f2c43d", "#4fbf5a", "#3aa0e0", "#8e5ad6", "#8b5a2b")
    SIZES = (2, 4, 8, 14)
    TB = 58                          # toolbar height (two rows)

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        st = ui.drawing
        if st is None:
            st = ui.drawing = dict(strokes=[], color=self.COLORS[0], size=4, eraser=False, bar=True)
        self.st = st
        self.cur = None                                 # stroke being drawn
        c.create_rectangle(0, 0, W, H, fill=self.PAPER, outline="", tags="scr")
        for s in st["strokes"]:                         # redraw the picture
            s["items"] = self.paint(s)
        self.draw_toolbar()

    # -- picture ----------------------------------------------------------------
    def paint(self, s):
        """Canvas items for one stroke: a dot, or a round-capped line."""
        c, w, pts = self.ui.c, s["size"], s["points"]
        if len(pts) == 1:
            x, y = pts[0]
            return [c.create_oval(x - w / 2.0, y - w / 2.0, x + w / 2.0, y + w / 2.0, fill=s["color"],
                                  outline="", tags=("scr", "ink"))]
        flat = [v for p in pts for v in p]
        return [c.create_line(*flat, fill=s["color"], width=w, capstyle="round", joinstyle="round",
                              tags=("scr", "ink"))]

    def on_press(self, x, y):
        if self.on_toolbar(x, y):
            return
        st = self.st
        self.cur = dict(points=[(x, y)], size=st["size"] * (3 if st["eraser"] else 1),
                        color=self.PAPER if st["eraser"] else st["color"])
        self.cur["items"] = self.paint(self.cur)
        self.ui.c.tag_raise("tool")

    def on_motion(self, x, y):
        s = self.cur
        if s is None:
            return
        x = clamp(x, 0, self.ui.W - 1)
        y = clamp(y, 0, self.ui.H - 1)
        lx, ly = s["points"][-1]
        if abs(x - lx) + abs(y - ly) < 2:               # ignore touch jitter
            return
        s["points"].append((x, y))
        c = self.ui.c
        if len(s["points"]) == 2:                       # the dot becomes a line
            c.delete(s["items"][0])
            s["items"] = self.paint(s)
        else:
            c.coords(s["items"][0], *[v for p in s["points"] for v in p])
        c.tag_raise("tool")

    def on_release(self, x, y):
        if self.cur is not None:
            self.st["strokes"].append(self.cur)
            self.cur = None

    # -- toolbar ----------------------------------------------------------------
    def on_toolbar(self, x, y):
        if self.st["bar"]:
            return y < self.TB
        return x > self.ui.W - 34 and y < 22              # the small "show" tab

    def draw_toolbar(self):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        c.delete("tool")
        self.buttons = []
        tag = ("scr", "tool")
        if not self.st["bar"]:
            self.tab = ui.make_button(self.buttons, (W - 34, -8, W - 2, 20), "▾", "#6c7380",
                                      self.toggle_bar, tag, px=13, r=6)
            return
        c.create_rectangle(0, 0, W, self.TB, fill=BAR, outline="", tags=tag)
        c.create_line(0, self.TB, W, self.TB, fill=BAR_LINE, tags=tag)
        row1 = (("✕ Back", ACCENT, self.ui.close_screen), ("Undo", "#6c7380", self.undo),
                ("Clear", "#d9534f", self.ask_clear), ("Save", "#3fae6a", self.save), ("▴", "#6c7380", self.toggle_bar))
        weights = (1.3, 1, 1, 1, 0.6)
        unit = (W - 8 - 4 * 4) / sum(weights)
        x = 4
        for (label, color, cb), wgt in zip(row1, weights):
            ui.make_button(self.buttons, (x, 3, x + unit * wgt, 27), label, color, cb, tag, px=11, r=6)
            x += unit * wgt + 4
        n = len(self.COLORS) + 2                        # colours, eraser, size
        cw = (W - 8 - (n - 1) * 3) / float(n)
        for i, col in enumerate(self.COLORS):
            x1 = 4 + i * (cw + 3)
            on = col == self.st["color"] and not self.st["eraser"]
            b = ui.make_button(self.buttons, (x1, 31, x1 + cw, 55), "✓" if on else "", col,
                               (lambda k=col: self.pick(k)), tag, px=12, r=6,
                               fg="#000000" if col in ("#f2c43d",) else "#ffffff")
            if on:
                c.itemconfig(b.body, outline=INK, width=2)
        x1 = 4 + len(self.COLORS) * (cw + 3)
        ui.make_button(self.buttons, (x1, 31, x1 + cw, 55), "⌫", ACCENT if self.st["eraser"] else "#6c7380",
                       self.toggle_eraser, tag, px=12, r=6)
        x1 += cw + 3
        ui.make_button(self.buttons, (x1, 31, x1 + cw, 55), "", "#6c7380", self.next_size, tag, r=6)
        d = self.st["size"] / 2.0 + 1                   # brush size preview
        cx = x1 + cw / 2.0
        c.create_oval(cx - d, 43 - d, cx + d, 43 + d, fill="#ffffff", outline="", tags=tag)

    def toggle_bar(self):
        self.st["bar"] = not self.st["bar"]
        self.draw_toolbar()

    def pick(self, col):
        self.st.update(color=col, eraser=False)
        self.draw_toolbar()

    def toggle_eraser(self):
        self.st["eraser"] = not self.st["eraser"]
        self.draw_toolbar()

    def next_size(self):
        sizes = self.SIZES
        self.st["size"] = sizes[(sizes.index(self.st["size"]) + 1) % len(sizes)] if self.st["size"] in sizes else 4
        self.draw_toolbar()

    def undo(self):
        if self.st["strokes"]:
            for item in self.st["strokes"].pop()["items"]:
                self.ui.c.delete(item)

    def ask_clear(self):
        if self.st["strokes"]:
            self.ui.confirm("Clear the whole picture?", "Clear", self.clear)

    def clear(self):
        self.ui.c.delete("ink")
        self.st["strokes"] = []

    def save(self):
        """Render the strokes again with Pillow, at exactly the screen size."""
        ui = self.ui
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            ui.toast("Saving needs Pillow: sudo apt install python3-pil", 4000)
            return
        img = Image.new("RGB", (ui.W, ui.H), self.PAPER)
        d = ImageDraw.Draw(img)
        for s in self.st["strokes"]:
            w, pts = s["size"], s["points"]
            if len(pts) > 1:
                d.line(pts, fill=s["color"], width=w)
            r = w / 2.0
            for x, y in (pts if len(pts) > 1 else pts[:1]):    # round caps and joins
                d.ellipse((x - r, y - r, x + r, y + r), fill=s["color"])
        folder = os.path.join(os.path.expanduser("~"), "Pictures", "HomeMenu")
        path = os.path.join(folder, time.strftime("drawing-%Y%m%d-%H%M%S.png"))
        try:
            os.makedirs(folder, exist_ok=True)
            img.save(path)
        except OSError as e:
            ui.toast("Could not save: %s" % e, 4000)
            return
        ui.toast("Saved to Pictures/HomeMenu", 3000)
        self.last_saved = path


# ==================================================================== gallery
PICTURE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")
THUMB_DIR = os.path.join(CACHE_DIR, "thumbs")
MAX_PICTURES = 3000


def picture_places():
    """(folder, depth): ~/Pictures (with the drawings), ~/Videos, Desktop, Downloads, USB drives."""
    home = os.path.expanduser("~")
    places = [(os.path.join(home, "Pictures"), 4), (os.path.join(home, "Videos"), 4),
              (os.path.join(home, "Desktop"), 1), (os.path.join(home, "Downloads"), 1)]
    return places + [(m, 4) for m in removable_mounts()]


def scan_pictures():
    """Pictures and videos, newest first. Runs in the background."""
    found = []
    for root, depth in picture_places():
        root = root.rstrip(os.sep)
        for d, subdirs, files in os.walk(root):
            if d[len(root):].count(os.sep) >= depth:
                subdirs[:] = []
            subdirs[:] = [x for x in subdirs if not x.startswith(".")]
            for n in files:
                if not n.startswith(".") and n.lower().endswith(PICTURE_EXTS + VIDEO_EXTS):
                    p = os.path.join(d, n)
                    try:
                        found.append((os.path.getmtime(p), p))
                    except OSError:
                        pass
            if len(found) >= MAX_PICTURES:
                break
    have = {small_key(p) for _, p in found if is_video(p)}
    for name, info in small_index().items():
        copy = os.path.join(SMALL_DIR, name)
        if name[:-4] not in have and os.path.isfile(copy):
            mt = info.get("mtime") if isinstance(info, dict) else None
            found.append((mt if isinstance(mt, (int, float)) else os.path.getmtime(copy), copy))
    found.sort(reverse=True)
    return [p for _, p in found[:MAX_PICTURES]]


def open_picture(path, size=None):
    """Pillow image, turned the right way up (phone photos), in RGB. With size,
    JPEGs are decoded at a lower resolution that is still at least that big."""
    from PIL import Image, ImageOps
    im = Image.open(path)
    if size:
        im.draft("RGB", size)
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:            # broken EXIF data: show it as it is
        pass
    return im.convert("RGB")


def png_b64(im):
    out = io.BytesIO()
    im.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def make_thumb(path, w, h):
    """base64 PNG of the picture cut to fill w x h; cached in ~/.cache/homemenu/thumbs."""
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None
    key = hashlib.sha1(("%s|%s|%d|%d" % (path, mt, w, h)).encode("utf-8", "surrogateescape")).hexdigest()
    cached = os.path.join(THUMB_DIR, key + ".png")
    try:
        with open(cached, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    except OSError:
        pass
    from PIL import ImageOps
    if is_video(path):
        frame = video_frame(path, w * 2, h * 2)
        if frame is None:
            return None
        im = ImageOps.fit(frame, (w, h))
    else:
        im = ImageOps.fit(open_picture(path, (w * 2, h * 2)), (w, h))
    data = png_b64(im)
    try:
        os.makedirs(THUMB_DIR, exist_ok=True)
        with open(cached, "wb") as f:
            f.write(base64.b64decode(data))
    except OSError:
        pass
    return data


def have_pillow():
    import importlib.util
    return importlib.util.find_spec("PIL") is not None


# ===================================================================== videos
VIDEO_EXTS = (".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".mpg", ".mpeg", ".ogv", ".3gp", ".wmv", ".flv")
# Small copies are kept for good on the SD card (not in the cache), also those
# of videos on USB drives: they can be watched with the drive unplugged.
SMALL_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                         "homemenu", "small-videos")
SMALL_INDEX = os.path.join(SMALL_DIR, "index.json")      # copy file -> {name, src, size, mtime, made}
OLD_SMALL_DIR = os.path.join(CACHE_DIR, "videos")        # where earlier versions kept them
SMALL_MIN_FREE = 200 * 1024 * 1024                       # leave this much room on the SD card


def is_video(path):
    return path.lower().endswith(VIDEO_EXTS)


def fit_filter(w, h):
    """ffmpeg scale filter: fit inside w x h keeping the shape, never make it
    bigger, even sizes (needed by the video formats)."""
    return "scale=w='trunc(min(iw,min(%d,%d*iw/ih))/2)*2':h=-2" % (w, h)


def video_frame(path, w, h):
    """A Pillow image of a frame near the start of a video, at most w x h
    (for thumbnails), or None. Uses ffmpeg, or mpv when there is no ffmpeg."""
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    tmp = tempfile.mkdtemp(prefix="homemenu-frame-")
    try:
        ff = shutil.which("ffmpeg")
        if ff:
            out = os.path.join(tmp, "frame.png")
            for ss in ("2", "0"):                   # 2 s in skips a black start; short clips: the start
                try:
                    subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-hwaccel", "none", "-ss", ss, "-i", path,
                                    "-frames:v", "1", "-vf", fit_filter(w, h), out], **quiet)
                except (OSError, subprocess.SubprocessError):
                    break
                if os.path.isfile(out) and os.path.getsize(out):
                    return open_picture(out)
        mpv = shutil.which("mpv")
        if mpv:
            try:
                subprocess.run([mpv, "--no-config", "--really-quiet", "--no-audio", "--hwdec=no", "--frames=1",
                                "--start=10%",
                                "--vf=lavfi=[%s]" % fit_filter(w, h), "--vo=image", "--vo-image-format=png",
                                "--vo-image-outdir=" + tmp, "--", path], **quiet)
            except (OSError, subprocess.SubprocessError):
                pass
            pngs = sorted(n for n in os.listdir(tmp) if n.endswith(".png"))
            if pngs:
                return open_picture(os.path.join(tmp, pngs[0]))
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def probe_video(path):
    """{codec, w, h, fps, dur} of a video's first picture stream, read from
    ffmpeg's description of the file; None if it cannot be read."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-nostdin", "-i", path], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    text = r.stderr.decode("utf-8", "replace")
    info = None
    for line in text.splitlines():
        if "Video:" in line and "attached pic" not in line:      # (not an mp3's cover)
            m = re.search(r"Video: (\w+)", line)
            size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            fps = re.search(r"([\d.]+) fps", line) or re.search(r"([\d.]+)k? tbr", line)
            if m and size:
                info = dict(codec=m.group(1), w=int(size.group(1)), h=int(size.group(2)),
                            fps=float(fps.group(1)) if fps else 0.0, dur=None)
                break
    if info is not None:
        d = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
        if d:
            info["dur"] = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    return info


def is_small_copy(path):
    return os.path.dirname(os.path.abspath(path)) == os.path.abspath(SMALL_DIR)


def small_key(path):
    """The same video has the same name, size and date wherever it is (a USB
    drive may be mounted somewhere else next time); an edited one does not."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return hashlib.sha1(("%s|%d|%d" % (os.path.basename(path), st.st_size, int(st.st_mtime)))
                        .encode("utf-8", "surrogateescape")).hexdigest()


def small_index():
    try:
        with open(SMALL_INDEX) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def small_index_add(src, copy):
    idx = small_index()
    try:
        st = os.stat(src)
    except OSError:
        return
    idx[os.path.basename(copy)] = dict(name=os.path.basename(src), src=src, size=st.st_size, mtime=st.st_mtime,
                                       made=time.time())
    save_json(SMALL_INDEX, idx)


def small_index_remove(copy):
    idx = small_index()
    if idx.pop(os.path.basename(copy), None) is not None:
        save_json(SMALL_INDEX, idx)


def video_name(path):
    """What to call a video: a small copy is named after its original."""
    if is_small_copy(path):
        info = small_index().get(os.path.basename(path))
        if isinstance(info, dict) and info.get("name"):
            return "%s (small copy)" % info["name"]
    return os.path.basename(path)


def small_copy_path(path):
    """Where the small copy of a video is, or goes (a small copy is its own).
    One made by an earlier version (in the cache) is moved here first."""
    if is_small_copy(path):
        return path
    key = small_key(path)
    if key is None:
        return None
    dst = os.path.join(SMALL_DIR, key + ".mp4")
    if not os.path.exists(dst):
        try:
            old = os.path.join(OLD_SMALL_DIR, hashlib.sha1(("%s|%s" % (path, os.path.getmtime(path)))
                                                          .encode("utf-8", "surrogateescape")).hexdigest() + ".mp4")
            if os.path.isfile(old):
                os.makedirs(SMALL_DIR, exist_ok=True)
                shutil.move(old, dst)
                small_index_add(path, dst)
        except OSError:
            pass
    return dst


def small_copy_cmd(ffmpeg, src, dst, size, fps=None):
    """ffmpeg command for a small copy: fits in size x size, H.264 + AAC, which the
    Pi decodes easily. Progress goes to stdout (-progress). Decoding the big video
    is the slow part, so its deblocking (invisible once shrunk) is skipped, and
    with fps fast videos are halved (60 -> 30 frames a second)."""
    vf = ("fps=%g," % fps if fps else "") + fit_filter(size, size)
    return [ffmpeg, "-nostdin", "-y", "-hwaccel", "none", "-skip_loop_filter", "all", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", "-f", "mp4", dst]


class VideoPlayer:
    """mpv playing a video inside one of our windows (--wid), driven over its
    JSON IPC socket. The picture is made screen-sized by a filter before it is
    drawn, so the Pi never pushes full-size frames around."""
    POLL_MS = 200

    def __init__(self, ui, on_change):
        self.ui, self.on_change = ui, on_change
        self.proc = self.sock = self._job = None
        self.rbuf, self.outbox = b"", []
        self.pos, self.dur, self.paused, self.eof = 0.0, None, False, False
        self.started, self.error, self.t0 = False, None, 0.0
        self.sock_path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(),
                                      "homemenu-video-%d.sock" % os.getuid())
        self.log_path = os.path.join(CACHE_DIR, "video.log")

    STALL_S = 8                    # no progress this long while playing = stuck

    def args(self, mpv, path, wid, w, h, start):
        m = self.ui.music
        a = [mpv, "--no-config", "--no-terminal", "--wid=%d" % wid, "--input-ipc-server=" + self.sock_path,
             "--keep-open=yes", "--idle=no", "--osc=no", "--osd-level=0", "--input-cursor=no",
             "--input-vo-keyboard=no", "--no-input-default-bindings", "--cursor-autohide=always",
             "--vo=x11,gpu,", "--hwdec=no", "--vd-lavc-skiploopfilter=all", "--vd-lavc-fast",   # software only
             "--demuxer-max-bytes=24MiB", "--demuxer-max-back-bytes=8MiB",     # 512 MB of memory
             "--framedrop=vo", "--sws-scaler=fast-bilinear", "--vf=lavfi=[%s]" % fit_filter(w, h),
             "--volume=%d" % m.volume, "--start=%.1f" % max(0.0, start)]
        if m.output() != "auto":
            a.append("--audio-device=" + m.output())
        return a + ["--", path]

    def start(self, path, wid, w, h, start=0.0):
        self.stop()
        mpv = shutil.which("mpv")
        if not mpv:
            self.error = "Videos need mpv: sudo apt install mpv"
            return False
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass
        self.pos, self.dur, self.paused, self.eof = start, None, False, False
        self.started, self.error, self.t0 = False, None, time.time()
        self.moved_at, self.stalled = time.time(), False
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            log = open(self.log_path, "wb")
        except OSError:
            log = subprocess.DEVNULL
        try:
            self.proc = subprocess.Popen(self.args(mpv, path, wid, w, h, start), stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=log, start_new_session=True)
        except OSError as e:
            self.error = "Could not start mpv: %s" % e
            return False
        finally:
            if log is not subprocess.DEVNULL:
                log.close()
        self._job = self.ui.root.after(self.POLL_MS, self.poll)
        return True

    def send(self, *cmd):
        if self.proc is None:
            return
        self.outbox.append(json.dumps({"command": list(cmd)}).encode("utf-8") + b"\n")
        self._flush()

    def _flush(self):
        while self.sock is not None and self.outbox:
            try:
                n = self.sock.send(self.outbox[0])
            except BlockingIOError:
                return
            except OSError:
                return
            self.outbox[0] = self.outbox[0][n:]
            if not self.outbox[0]:
                self.outbox.pop(0)

    def poll(self):
        self._job = None
        p = self.proc
        if p is None:
            return
        if p.poll() is not None:
            self._close()
            if not self.started:
                self.error = "Can't play this video"
            self.on_change()
            return
        if self.sock is None:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.sock_path)
            except OSError:
                s.close()
                if time.time() - self.t0 > 15:
                    self.stop()
                    self.error = "mpv did not start"
                    self.on_change()
                    return
            else:
                s.setblocking(False)
                self.sock = s
                for i, prop in enumerate(("time-pos", "duration", "pause", "eof-reached"), 1):
                    self.send("observe_property", i, prop)
        changed = False
        while self.sock is not None:
            try:
                chunk = self.sock.recv(65536)
            except BlockingIOError:
                break
            except OSError:
                chunk = b""
            if not chunk:
                break                               # mpv is quitting: seen next time
            self.rbuf += chunk
        lines = self.rbuf.split(b"\n")
        self.rbuf = lines.pop()
        for line in lines:
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(msg, dict) or msg.get("event") != "property-change":
                continue
            name, data = msg.get("name"), msg.get("data")
            if name == "time-pos" and isinstance(data, (int, float)):
                if float(data) != self.pos:
                    self.moved_at = time.time()
                self.pos, self.started = float(data), True
            elif name == "duration" and isinstance(data, (int, float)):
                self.dur, self.started = float(data), True
            elif name == "pause":
                self.paused = data is True
                self.moved_at = time.time()
            elif name == "eof-reached":
                self.eof = data is True
            changed = True
        self._flush()
        if not (self.paused or self.eof) and time.time() - self.moved_at > self.STALL_S + (0 if self.pos else 4):
            self.stalled, changed = True, True     # e.g. a decoder that never gives a picture
        if changed:
            self.on_change()
        if self.proc is not None and not self.stalled:
            self._job = self.ui.root.after(self.POLL_MS, self.poll)

    def toggle(self):
        if self.eof:                                # at the end: play again from the start
            self.send("seek", 0, "absolute")
            self.send("set_property", "pause", False)
        else:
            self.send("cycle", "pause")

    def seek(self, t):
        self.send("seek", max(0.0, t), "absolute")
        self.pos = max(0.0, t)
        self.moved_at = time.time()

    def log_tail(self):
        """mpv's last complaint, to show when a video will not play."""
        try:
            with open(self.log_path, "rb") as f:
                lines = [l.strip() for l in f.read()[-4000:].decode("utf-8", "replace").splitlines() if l.strip()]
        except OSError:
            return ""
        bad = [l for l in lines if re.search(r"error|fail|cannot|could not|not supported|unsupported", l, re.I)]
        return (bad or lines or [""])[-1][:90]

    def _close(self):
        if self._job is not None:
            self.ui.root.after_cancel(self._job)
            self._job = None
        if self.sock is not None:
            self.sock.close()
        self.sock, self.proc, self.outbox, self.rbuf = None, None, [], b""

    def stop(self):
        p, s = self.proc, self.sock
        if s is not None:
            try:
                s.setblocking(True)
                s.settimeout(0.3)
                s.sendall(b'{"command": ["quit"]}\n')
            except OSError:
                pass
        self._close()
        if p is not None and p.poll() is None:
            signal_group(p, signal.SIGTERM)
            self.ui.root.after(1500, lambda: p.poll() is None and signal_group(p, signal.SIGKILL))


class VideoScreen(Screen):
    """A video from the Gallery, played small: mpv decodes it in software (the
    Pi's hardware decoder is too unreliable) and shrinks every frame to the
    screen before drawing it. "Small" makes a screen-sized copy with ffmpeg that
    plays much more easily; it is kept on the SD card, also for USB videos.
    Tap the picture for full screen, and again for the buttons."""
    title = "Video"
    chrome = False
    TB, BH = 30, 38

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.create_rectangle(0, 0, W, H, fill="#000000", outline="", tags="scr")
        self.pics = ui.pictures or []
        self.k = int(clamp(ui.gallery_index, 0, max(0, len(self.pics) - 1)))
        self.path = self.pics[self.k] if self.pics else None
        self.full, self.seek_x, self.stop_tap = False, None, 0.0
        self._note = None
        self.using_small, self.del_tap, self.probing = False, 0.0, False
        self.msg = ui.text(W / 2, (self.TB + H - self.BH) / 2, "", 12, False, "#9aa0ac", "center", "scr",
                           justify="center")
        c.itemconfig(self.msg, width=W - 20)
        self.frame = tk.Frame(c, bg="#000000", highlightthickness=0, bd=0)
        self.frame.bind("<ButtonRelease-1>", lambda e: self.toggle_full())
        self.win = c.create_window(0, self.TB, anchor="nw", window=self.frame, width=W,
                                   height=H - self.TB - self.BH, tags="scr")
        self.player = VideoPlayer(ui, self.update)
        self.draw_bars()
        if self.path is None:
            self.fail("No video")
            return
        if ui.music.state == "playing":
            ui.music.toggle()                       # one sound at a time
        start = 0.0
        if ui.video_resume and ui.video_resume[0] == self.path:     # back from the TV: where it was
            start = ui.video_resume[1]
        ui.video_resume = None
        if ui.tv_auto and self.path not in ui.tv_here and not ui.tvdesk.running:
            self.tv_start = start
            c.itemconfig(self.msg, text="Opening…")
            ui.tv_check(self.tv_found)              # a TV on the HDMI port: play it there
        else:
            self.play(start)

    # -- the TV ----------------------------------------------------------------
    def tv_found(self, info):
        if self.ui.screen is not self:
            return
        if info.get("present"):
            self.to_tv(self.tv_start)
        else:
            self.play(self.tv_start)

    def to_tv(self, pos):
        ui = self.ui
        ui.tv_here.discard(self.path)
        self.player.stop()
        ui.tv_video = dict(path=self.path, pos=pos)
        ui.open_screen(TVVideoScreen)

    def tv_button(self):
        ui = self.ui
        if ui.tvdesk.running:
            self.note("The desktop is on the TV (Settings > TV)")
            return
        ui.tv_check(lambda info: self.ui.screen is self and (
            self.to_tv(self.player.pos) if info.get("present") else self.note("No TV found")))

    # -- playing ---------------------------------------------------------------
    def play(self, start):
        """The small copy if there is one, else the video itself."""
        ui = self.ui
        small = small_copy_path(self.path)
        self.using_small = bool(small and os.path.isfile(small))
        ui.c.itemconfig(self.win, state="normal")
        ui.c.itemconfig(self.msg, text="")
        ui.root.update_idletasks()                  # mpv needs our window to exist
        if not self.player.start(small if self.using_small else self.path, self.frame.winfo_id(),
                                 ui.W, ui.H, start):
            self.fail(self.player.error)
        self.refresh()

    def fail(self, text):
        self.ui.c.itemconfig(self.win, state="hidden")      # show the message under it
        self.ui.c.itemconfig(self.msg, text=text)
        if self.full:
            self.toggle_full()

    def update(self):
        p = self.player
        if p.stalled:
            tail = p.log_tail()
            p.stop()
            self.fail("This video gets stuck here.%s\nTap Small for a copy the Pi can play." %
                      ("\n(" + tail + ")" if tail else ""))
            return
        if p.error:
            tail = p.log_tail() if p.error == "Can't play this video" else ""
            self.fail(p.error + ("\n(" + tail + ")" if tail else ""))
        if self.ui.screen is self:
            self.refresh()

    def toggle_full(self):
        ui, c = self.ui, self.ui.c
        self.full = not self.full
        if self.full:
            c.coords(self.win, 0, 0)
            c.itemconfig(self.win, width=ui.W, height=ui.H)
        else:
            c.coords(self.win, 0, self.TB)
            c.itemconfig(self.win, width=ui.W, height=ui.H - self.TB - self.BH)
            self.refresh()

    # -- bars ------------------------------------------------------------------
    def bar_box(self):
        W, H = self.ui.W, self.ui.H
        return 50, H - 16, W - 70, H - 6

    def draw_bars(self):
        """The bars and buttons, made once; refresh() keeps them up to date."""
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        self.buttons = []
        tag = ("scr", "vbar")
        c.create_rectangle(0, 0, W, self.TB, fill=BAR, outline="", tags=tag)
        c.create_rectangle(0, H - self.BH, W, H, fill=BAR, outline="", tags=tag)
        ui.make_button(self.buttons, (4, 3, 66, self.TB - 3), "✕ Back", ACCENT, self.back, tag, px=11)
        self.tv_b = None
        if (ui.tv_info or {}).get("present") and not ui.tvdesk.running:
            self.tv_b = ui.make_button(self.buttons, (70, 3, 106, self.TB - 3), "TV", "#7a5cc4", self.tv_button,
                                       tag, px=11)
        self.top_t = ui.text(W - 8, self.TB / 2, "", 11, False, MUTED, "e", tag)
        self.play_b = ui.make_button(self.buttons, (4, H - 34, 44, H - 4), "▶", ACCENT, self.toggle, tag, px=13)
        x1, y1, x2, y2 = self.bar_box()
        self.time_t = ui.text(x1, H - 27, "", 10, False, MUTED, "w", tag)
        c.create_rectangle(x1, y1 + 3, x2, y2 - 3, fill=CARD_ALT, outline="", tags=tag)
        self.fill_r = c.create_rectangle(x1, y1 + 3, x1, y2 - 3, fill=ACCENT, outline="", tags=tag)
        self.knob = c.create_oval(x1 - 5, y1, x1 + 5, y2, fill="#ffffff", outline=ACCENT, tags=tag, state="hidden")
        self.small_b = ui.make_button(self.buttons, (W - 64, H - 34, W - 4, H - 4), "Small", "#6c7380", self.small,
                                      tag, px=11)
        self.refresh()

    def refresh(self):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        if self._note:
            c.itemconfig(self.top_t, text=self._note[0], fill=INK, font=ui.font(11, True))
        else:
            c.itemconfig(self.top_t, text=ui.fit(video_name(self.path or ""), 11, False, W - (124 if self.tv_b else 80)),
                         fill=MUTED,
                         font=ui.font(11, False))
        p = self.player
        c.itemconfig(self.play_b.label, text="▶" if (p.paused or p.eof or p.proc is None) else "❚❚")
        x1, y1, x2, y2 = self.bar_box()
        dur, pos = p.dur or 0.0, p.pos
        if self.seek_x is not None and dur:
            pos = dur * clamp((self.seek_x - x1) / float(x2 - x1), 0.0, 1.0)
        c.itemconfig(self.time_t, text="%s / %s" % (fmt_time(pos), fmt_time(dur) if dur else "–:––"))
        fx = x1 + (x2 - x1) * clamp(pos / dur, 0.0, 1.0) if dur else x1
        c.coords(self.fill_r, x1, y1 + 3, fx, y2 - 3)
        c.coords(self.knob, fx - 5, y1, fx + 5, y2)
        c.itemconfig(self.knob, state="normal" if dur else "hidden")
        job = ui.shrinking
        if job is not None and job["path"] == self.path:
            label, col = "%d%%" % job["pct"], "#6c7380"
        elif self.using_small:
            label, col = "Small ✓", "#3fae6a"
        else:
            label, col = "Small", "#6c7380"
        c.itemconfig(self.small_b.label, text=label)
        if self.small_b.color != col:
            self.small_b.recolor(c, col)

    def note(self, text, ms=3000):
        """Messages go in the top bar: a toast would be under the video."""
        if self._note is not None:
            self.ui.root.after_cancel(self._note[1])
        self._note = (text, self.ui.root.after(ms, self._note_off))
        if self.full:
            self.toggle_full()
        else:
            self.refresh()

    def _note_off(self):
        self._note = None
        if self.ui.screen is self:
            self.refresh()

    # -- buttons ---------------------------------------------------------------
    def back(self):
        self.ui.open_screen(GalleryScreen)

    def toggle(self):
        if self.player.proc is None:
            if self.path:
                self.play(0.0)
        else:
            self.player.toggle()

    def small(self):
        ui = self.ui
        job = ui.shrinking
        if self.using_small:
            if time.time() - self.del_tap < 3:
                self.delete_small()
            else:
                self.del_tap = time.time()
                self.note("Small copy, kept on the SD card - tap again to delete it", 3000)
        elif job is not None and job["path"] == self.path:
            if time.time() - self.stop_tap < 3:
                ui.stop_shrink()
                self.note("Stopped")
            else:
                self.stop_tap = time.time()
                self.note("Making a small copy - tap again to stop")
        elif job is not None:
            self.note("Busy making another small copy")
        elif not self.probing:
            self.probing = True                     # its frame rate first (60 fps copies become 30)
            path = self.path

            def go(info):
                self.probing = False
                if ui.screen is not self:
                    return
                err = ui.shrink_video(path, info if isinstance(info, dict) else None)
                self.note(err or "Making a small copy - keep watching", 4500 if err else 3000)
            ui.run_bg(lambda: probe_video(path), go)

    def delete_small(self):
        ui = self.ui
        copy = small_copy_path(self.path)
        pos = self.player.pos
        self.player.stop()
        try:
            os.remove(copy)
        except OSError:
            pass
        small_index_remove(copy)
        self.del_tap = 0.0
        if is_small_copy(self.path):                # its original is not here: nothing left to play
            if ui.pictures and self.path in ui.pictures:
                ui.pictures.remove(self.path)
            ui.open_screen(GalleryScreen)
            ui.toast("Small copy deleted", 2500)
        else:
            self.play(pos)
            self.note("Small copy deleted - playing the original")

    def shrink_progress(self):
        self.refresh()

    def shrink_done(self, path, ok):
        if path != self.path:
            return
        if ok:                                      # carry on from here, in the small copy
            self.play(self.player.pos if self.player.proc is not None else 0.0)
            self.note("Now playing the small copy (kept on the SD card)")
        else:
            self.note("Could not make a small copy")

    # -- the seek bar ----------------------------------------------------------
    def in_bar(self, x, y):
        x1, y1, x2, y2 = self.bar_box()
        return x1 - 6 <= x <= x2 + 6 and y >= self.ui.H - self.BH

    def on_press(self, x, y):
        if self.in_bar(x, y) and self.player.dur:
            self.seek_x = x
            self.refresh()

    def on_motion(self, x, y):
        if self.seek_x is not None:
            self.seek_x = x
            self.refresh()

    def on_release(self, x, y):
        if self.seek_x is None:
            return
        x1, _, x2, _ = self.bar_box()
        self.seek_x = None
        if self.player.dur:
            self.player.seek(self.player.dur * clamp((x - x1) / float(x2 - x1), 0.0, 1.0))
        self.refresh()

    def close(self):
        if self._note is not None:
            self.ui.root.after_cancel(self._note[1])
            self._note = None
        self.player.stop()
        self.frame.destroy()


# ================================================================== documents
# The Documents app only shows documents (no editing). PDFs are drawn page by
# page with poppler (pdftoppm) or MuPDF (mutool); everything else - Word, Excel,
# PowerPoint, LibreOffice's ODT/ODS/ODP, RTF, text - is first turned into a PDF
# by LibreOffice (headless), once: the PDF is kept for next time.
DOC_TYPES = {                  # extension -> (badge, colour)
    ".pdf": ("PDF", "#d9534f"),
    ".odt": ("ODT", "#2b78c5"), ".doc": ("DOC", "#2b5797"), ".docx": ("DOC", "#2b5797"),
    ".rtf": ("RTF", "#2b5797"), ".txt": ("TXT", "#6c7380"), ".md": ("TXT", "#6c7380"),
    ".ods": ("ODS", "#2e9e4f"), ".xls": ("XLS", "#1e7145"), ".xlsx": ("XLS", "#1e7145"), ".csv": ("CSV", "#1e7145"),
    ".odp": ("ODP", "#d9762c"), ".ppt": ("PPT", "#c8562c"), ".pptx": ("PPT", "#c8562c"),
    ".pps": ("PPS", "#c8562c"), ".ppsx": ("PPS", "#c8562c"), ".odg": ("ODG", "#9b59b6"),
}
DOC_DIR = os.path.join(CACHE_DIR, "docs")            # office files as PDF, kept for next time
DOC_KEEP = 40                                        # converted PDFs kept (the newest)
DOC_CONVERT_S = 600                                  # LibreOffice on a Pi 3 can be slow
MAX_DOCS = 2000
DOC_ZOOMS = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0)     # x the screen width


def doc_places():
    home = os.path.expanduser("~")
    return [(os.path.join(home, "Documents"), 4), (os.path.join(home, "Desktop"), 1),
            (os.path.join(home, "Downloads"), 1)] + [(m, 4) for m in removable_mounts()]


def scan_documents():
    """Documents, newest first. Runs in the background."""
    found = []
    for root, depth in doc_places():
        root = root.rstrip(os.sep)
        for d, subdirs, files in os.walk(root):
            if d[len(root):].count(os.sep) >= depth:
                subdirs[:] = []
            subdirs[:] = [x for x in subdirs if not x.startswith(".")]
            for n in files:
                if not n.startswith((".", "~$")) and os.path.splitext(n)[1].lower() in DOC_TYPES:
                    p = os.path.join(d, n)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    found.append((st.st_mtime, p, st.st_size))
            if len(found) >= MAX_DOCS:
                break
    found.sort(reverse=True)
    return [dict(path=p, mtime=mt, size=sz) for mt, p, sz in found[:MAX_DOCS]]


def pdf_tool():
    """("poppler", pdftoppm, pdfinfo) or ("mupdf", mutool) or None."""
    a, b = shutil.which("pdftoppm"), shutil.which("pdfinfo")
    if a and b:
        return ("poppler", a, b)
    m = shutil.which("mutool")
    return ("mupdf", m) if m else None


def office_tool():
    return shutil.which("soffice") or shutil.which("libreoffice")


def doc_key(path):
    """Same document = same name, size and date (wherever it is)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return hashlib.sha1(("%s|%d|%d" % (os.path.basename(path), st.st_size, int(st.st_mtime)))
                        .encode("utf-8", "surrogateescape")).hexdigest()


def _tool_run(args, timeout):
    """(returncode, text output) of a helper program."""
    try:
        r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, "took too long"
    except OSError as e:
        return -1, str(e)
    return r.returncode, r.stdout.decode("utf-8", "replace")


def pdf_pages(pdf):
    """Number of pages; raises RuntimeError with a reason."""
    tool = pdf_tool()
    if tool is None:
        raise RuntimeError("Showing documents needs poppler-utils:\nsudo apt install poppler-utils")
    rc, out = _tool_run([tool[2], pdf] if tool[0] == "poppler" else [tool[1], "info", pdf], 60)
    m = re.search(r"^Pages:\s*(\d+)", out, re.M)
    if rc == 0 and m and int(m.group(1)) > 0:
        return int(m.group(1))
    if re.search(r"password", out, re.I):
        raise RuntimeError("This PDF is locked with a password")
    raise RuntimeError("Can't read this PDF")


def render_page(pdf, page, width, out_png, pages=None, box=None):
    """Draw page (1 = first) to out_png, `width` pixels wide - or, with box,
    with its longest side `box` pixels. Raises RuntimeError.
    pages: how many there are (MuPDF quietly draws the last one for a page too far)."""
    if page < 1 or (pages is not None and page > pages):
        raise RuntimeError("Can't draw page %d" % page)
    tool = pdf_tool()
    if tool is None:
        raise RuntimeError("Showing documents needs poppler-utils:\nsudo apt install poppler-utils")
    if tool[0] == "poppler":
        size = ["-scale-to", str(int(box))] if box else ["-scale-to-x", str(int(width)), "-scale-to-y", "-1"]
        args = [tool[1], "-f", str(page), "-l", str(page), "-png", "-singlefile"] + size + [pdf, out_png[:-4]]
    else:
        size = ["-w", str(int(box)), "-h", str(int(box))] if box else ["-w", str(int(width))]
        args = [tool[1], "draw", "-q", "-o", out_png, "-F", "png"] + size + [pdf, str(page)]
    rc, out = _tool_run(args, 120)
    if rc != 0 or not os.path.isfile(out_png) or not os.path.getsize(out_png):
        raise RuntimeError("Can't draw page %d" % page)


def convert_to_pdf(src, holder):
    """A PDF of an office document, made by LibreOffice once and kept in
    DOC_DIR. holder["proc"] is the running LibreOffice (to stop it)."""
    key = doc_key(src)
    if key is None:
        raise RuntimeError("The document has gone")
    out = os.path.join(DOC_DIR, key + ".pdf")
    if os.path.isfile(out):
        os.utime(out)                               # (recently used: kept longest)
        return out
    lo = office_tool()
    if not lo:
        raise RuntimeError("Opening %s files needs LibreOffice:\nsudo apt install libreoffice" %
                           os.path.splitext(src)[1].lstrip(".").upper())
    os.makedirs(DOC_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="homemenu-doc-")
    try:
        # its own profile: works even while LibreOffice is open on the desktop
        profile = "file://" + urllib.parse.quote(os.path.join(DOC_DIR, "lo-profile"))
        cmd = [lo, "-env:UserInstallation=" + profile, "--headless", "--norestore", "--nolockcheck",
               "--nologo", "--nodefault", "--convert-to", "pdf", "--outdir", tmp, src]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=True)
        holder["proc"] = p
        try:
            text = p.communicate(timeout=DOC_CONVERT_S)[0].decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            signal_group(p, signal.SIGKILL)
            p.communicate()
            raise RuntimeError("LibreOffice took too long")
        if holder.get("cancelled"):
            raise RuntimeError("cancelled")
        pdfs = [n for n in os.listdir(tmp) if n.lower().endswith(".pdf")]
        if not pdfs:
            why = [l for l in text.splitlines() if l.strip()]
            raise RuntimeError("LibreOffice could not open it" + ("\n(%s)" % why[-1][:80] if why else ""))
        shutil.move(os.path.join(tmp, pdfs[0]), out + ".part")
        os.replace(out + ".part", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:                                            # keep the newest DOC_KEEP
        kept = sorted((os.path.getmtime(os.path.join(DOC_DIR, n)), n) for n in os.listdir(DOC_DIR)
                      if n.endswith(".pdf"))
        for _, n in kept[:-DOC_KEEP]:
            os.remove(os.path.join(DOC_DIR, n))
    except OSError:
        pass
    return out


class DocsScreen(Screen):
    """The Documents app: documents in Documents, Desktop, Downloads and on
    USB drives, newest first. Tap one to read it."""
    title = "Documents"
    ROW = 44

    def build(self, top, bottom):
        ui = self.ui
        self.top, self.bottom = top, bottom
        self.msg = ui.text(ui.W / 2, (top + bottom) / 2, "Looking for documents…", 13, False, MUTED, "center",
                           "scr", justify="center")
        ui.c.itemconfig(self.msg, width=ui.W - 24)
        self.list = ListView(ui, top, bottom, 0, self.ROW, self.draw_row, self.tap_row, ui.docs_scroll)
        if ui.docs is not None:
            self.show()
        ui.run_bg(scan_documents, self.scanned)

    def scanned(self, res):
        if isinstance(res, list):
            self.ui.docs = res
        if self.ui.screen is self:
            self.show()

    def show(self):
        docs = self.ui.docs or []
        self.ui.c.itemconfig(self.msg, text="" if docs else
                             "No documents yet.\nPDF, Word, Excel, PowerPoint and LibreOffice files in "
                             "Documents, Desktop, Downloads or on USB show here.")
        self.list.set_count(len(docs))

    def draw_row(self, i, y, pressed):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        d, tags, R = self.ui.docs[i], ("scr", "list"), self.ROW
        c.create_rectangle(0, y, W, y + R, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        badge, col = DOC_TYPES.get(os.path.splitext(d["path"])[1].lower(), ("DOC", "#6c7380"))
        rrect(c, 8, y + 7, 44, y + R - 7, 5, fill=col, outline="", tags=tags)
        ui.text(26, y + R / 2, badge, 10, True, "#ffffff", "center", tags)
        ui.text(54, y + 14, ui.fit(os.path.basename(d["path"]), 12, True, W - 62), 12, True, INK, "w", tags)
        where = os.path.basename(os.path.dirname(d["path"])) or "/"
        if any(d["path"].startswith(m + os.sep) for m in removable_mounts()):
            where = "USB · " + where
        day = time.strftime("%d %b %Y", time.localtime(d["mtime"])).lstrip("0")
        ui.text(54, y + 31, ui.fit("%s · %s · %s" % (where, fmt_size(d["size"]), day), 10, False, W - 62),
                10, False, MUTED, "w", tags)

    def tap_row(self, i):
        docs = self.ui.docs or []
        if i < len(docs):
            self.ui.doc_path = docs[i]["path"]
            self.ui.docs_scroll = self.list.scroll
            self.list = None
            self.ui.open_screen(DocViewScreen)

    def close(self):
        if self.list is not None:
            self.ui.docs_scroll = self.list.scroll

    def on_press(self, x, y):
        if self.list is not None:
            self.list.press(x, y)

    def on_motion(self, x, y):
        if self.list is not None:
            self.list.motion(x, y)

    def on_release(self, x, y):
        if self.list is not None:
            self.list.release(x, y)


class DocViewScreen(Screen):
    """Reading one document: drag to move around the page, S3 / S4 (or + / −)
    to zoom in and out around the middle of the screen, ◀ ▶ (or a sideways
    swipe when the page fits the width) for the other pages, tap for the bars."""
    title = "Document"
    chrome = False
    TB, BH = 30, 38
    BG = "#525659"

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.create_rectangle(0, 0, W, H, fill=self.BG, outline="", tags="scr")
        self.path = ui.doc_path
        self.key = doc_key(self.path) if self.path else None
        pos = ui.doc_pos.get(self.key) or {}
        self.page = pos.get("page", 1)
        self.z = int(clamp(pos.get("zoom", 0), 0, len(DOC_ZOOMS) - 1))
        self.pdf, self.pages = None, 0
        self.img = self.item = None
        self.ox = self.oy = 0.0
        self.cache = collections.OrderedDict()     # (page, width) -> PhotoImage (a few, for paging back)
        self.rendering, self.want, self.center = False, None, None
        self.drag = None
        self.holder = {}
        self.t0 = time.time()
        self.msg = ui.text(W / 2, H / 2, "", 12, False, "#e8e8e8", "center", "scr", justify="center")
        c.itemconfig(self.msg, width=W - 24)
        self.zoom_t = None
        self.draw_bars()
        if not self.path:
            c.itemconfig(self.msg, text="No document")
            return
        ext = os.path.splitext(self.path)[1].lower()
        path, holder = self.path, self.holder
        if ext != ".pdf" and not os.path.isfile(os.path.join(DOC_DIR, (self.key or "") + ".pdf")):
            self.converting = True
            self.repeat(1000, self.progress)
            self.progress()
        else:
            self.converting = False
            c.itemconfig(self.msg, text="Opening…")

        def prepare():
            pdf = path if ext == ".pdf" else convert_to_pdf(path, holder)
            return pdf, pdf_pages(pdf)
        ui.run_bg(prepare, self.prepared)

    def progress(self):
        if self.converting:
            self.ui.c.itemconfig(self.msg, text="Getting it ready with LibreOffice… %d s\n"
                                 "The first time can take a minute or two." % (time.time() - self.t0))

    def prepared(self, res):
        if self.ui.screen is not self:
            return
        self.converting = False
        self.cancel("main")
        if isinstance(res, Exception):
            self.ui.c.itemconfig(self.msg, text=str(res))
            return
        self.pdf, self.pages = res
        self.page = int(clamp(self.page, 1, self.pages))
        self.ui.c.itemconfig(self.msg, text="")
        self.request()
        self.draw_bars()
        ui = self.ui
        if ui.tv_auto and self.key not in ui.tv_here and not ui.tvdesk.running:
            ui.tv_check(self.tv_found)              # a TV on the HDMI port: show it there

    # -- the TV ----------------------------------------------------------------
    def tv_found(self, info):
        if self.ui.screen is not self:
            return
        if info.get("present") and self.pdf is not None:
            self.to_tv()
        else:
            self.draw_bars()

    def to_tv(self):
        ui = self.ui
        ui.tv_here.discard(self.key)
        ui.tv_doc = dict(path=self.path, pdf=self.pdf, pages=self.pages, key=self.key, page=self.page)
        ext = os.path.splitext(self.path)[1].lower()
        ui.open_screen(TVSlidesScreen if ext in PRESENTATION_EXTS else TVScrollScreen)

    def tv_button(self):
        ui = self.ui
        if ui.tvdesk.running:
            ui.toast("The desktop is on the TV (Settings > TV)", 3000)
            return
        ui.tv_check(lambda info: self.ui.screen is self and (
            self.to_tv() if info.get("present") and self.pdf is not None else ui.toast("No TV found", 2500)))

    # -- drawing pages ---------------------------------------------------------
    def width(self):
        return int(self.ui.W * DOC_ZOOMS[self.z])

    def request(self, center=None):
        """Show self.page at the current zoom; center: the point of the page
        (fractions) to keep in the middle of the screen."""
        want = (self.page, self.width())
        if center is not None:
            self.center = center
        img = self.cache.get(want)
        if img is not None:
            self.cache.move_to_end(want)
            self.show(want, img)
            return
        self.want = want
        if self.rendering:
            return                                   # it is drawn when the current one is done
        self.rendering = True
        pdf, pages, (page, width) = self.pdf, self.pages, want
        fd, png = tempfile.mkstemp(prefix="homemenu-page-", suffix=".png")
        os.close(fd)

        def work():
            render_page(pdf, page, width, png, pages)
            return png

        def done(res):
            self.rendering = False
            try:
                if self.ui.screen is not self:
                    return
                if isinstance(res, Exception):
                    self.ui.c.itemconfig(self.msg, text=str(res))
                    return
                try:
                    img = tk.PhotoImage(master=self.ui.root, file=png)
                except tk.TclError:
                    self.ui.c.itemconfig(self.msg, text="Can't show page %d" % page)
                    return
                self.cache[(page, width)] = img
                while len(self.cache) > 4:
                    self.cache.popitem(last=False)
                if self.want == (page, width):
                    self.show((page, width), img)
                else:
                    self.request()                   # the reader moved on meanwhile
            finally:
                try:
                    os.remove(png)
                except OSError:
                    pass
        self.ui.run_bg(work, done)

    def show(self, key, img):
        c, W, H = self.ui.c, self.ui.W, self.ui.H
        new_page = self.img is None or key[0] != getattr(self, "shown_page", None)
        old = (self.img.width(), self.img.height()) if self.img is not None else None
        self.img, self.shown_page = img, key[0]
        iw, ih = img.width(), img.height()
        if self.center is not None:                  # zoomed: keep that point in the middle
            fx, fy = self.center
            self.ox, self.oy = W / 2.0 - fx * iw, H / 2.0 - fy * ih
            self.center = None
        elif new_page or old is None:
            self.ox, self.oy = 0.0, -1e9 if getattr(self, "from_end", False) else 1e9    # top (or bottom)
            self.from_end = False
        self.clamp()
        if self.item is None:
            self.item = c.create_image(self.ox, self.oy, image=img, anchor="nw", tags="scr")
        else:
            c.itemconfig(self.item, image=img)
            c.coords(self.item, self.ox, self.oy)
        c.tag_raise("dbar")
        c.tag_raise("dzoom")
        c.itemconfig(self.msg, text="")
        self.draw_bars()

    def margins(self):
        return (self.TB, self.BH) if self.ui.doc_bars else (0, 0)

    def clamp(self):
        """Keep the page on the screen (centred when it is smaller)."""
        if self.img is None:
            return
        W, H = self.ui.W, self.ui.H
        iw, ih = self.img.width(), self.img.height()
        mt, mb = self.margins()
        if iw <= W:
            self.ox = (W - iw) / 2.0
        else:
            self.ox = clamp(self.ox, W - iw, 0)
        if ih <= H - mt - mb:
            self.oy = mt + (H - mt - mb - ih) / 2.0
        else:
            self.oy = clamp(self.oy, H - mb - ih, mt)

    def place(self):
        self.clamp()
        if self.item is not None:
            self.ui.c.coords(self.item, self.ox, self.oy)

    # -- zoom and pages ----------------------------------------------------------
    def zoom_by(self, d):
        """S3 (+1) / S4 (-1), or the + / − buttons."""
        z = int(clamp(self.z + d, 0, len(DOC_ZOOMS) - 1))
        if self.pdf is None or z == self.z:
            self.flash_zoom()
            return
        center = None
        if self.img is not None:
            W, H = self.ui.W, self.ui.H
            center = ((W / 2.0 - self.ox) / self.img.width(), (H / 2.0 - self.oy) / self.img.height())
        self.z = z
        self.flash_zoom()
        self.request(center)

    def flash_zoom(self):
        """The zoom, for a moment (also when the bars are hidden)."""
        c, W = self.ui.c, self.ui.W
        c.delete("dzoom")
        t = self.ui.text(W - 10, self.TB + 16, "%d%%" % round(DOC_ZOOMS[self.z] * 100), 13, True, "#ffffff", "e",
                         ("scr", "dzoom"))
        bb = c.bbox(t)
        if bb:
            c.tag_lower(rrect(c, bb[0] - 8, bb[1] - 4, bb[2] + 8, bb[3] + 4, 8, fill="#000000", outline="",
                              tags=("scr", "dzoom")), t)
        self.later(900, lambda: self.ui.c.delete("dzoom"), "zoomflash")
        if self.zoom_t is not None:
            c.itemconfig(self.zoom_t, text="%d%%" % round(DOC_ZOOMS[self.z] * 100))

    def go_page(self, n, from_end=False):
        if self.pdf is None:
            return
        n = int(clamp(n, 1, self.pages))
        if n != self.page:
            self.page, self.from_end = n, from_end
            self.request()
            self.draw_bars()

    # -- bars ------------------------------------------------------------------
    def draw_bars(self):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.delete("dbar")
        self.buttons, self.zoom_t = [], None
        if not ui.doc_bars:
            return
        tag = ("scr", "dbar")
        c.create_rectangle(0, 0, W, self.TB, fill=BAR, outline="", tags=tag)
        c.create_rectangle(0, H - self.BH, W, H, fill=BAR, outline="", tags=tag)
        ui.make_button(self.buttons, (4, 3, 66, self.TB - 3), "✕ Back", ACCENT, self.back, tag, px=11)
        pages = "%d / %d" % (self.page, self.pages) if self.pages else ""
        pw = ui.font(11, True).measure(pages) + 6 if pages else 0
        ui.text(W - 8, self.TB / 2, pages, 11, True, INK, "e", tag)
        nx = 74
        if (ui.tv_info or {}).get("present") and self.pdf is not None and not ui.tvdesk.running:
            ui.make_button(self.buttons, (70, 3, 106, self.TB - 3), "TV", "#7a5cc4", self.tv_button, tag, px=11)
            nx = 112
        ui.text(nx, self.TB / 2, ui.fit(os.path.basename(self.path or ""), 11, False, W - nx - 16 - pw), 11, False,
                MUTED, "w", tag)
        y1, y2 = H - 34, H - 4
        bw = (W - 8 - 4 * 4) / 5.0
        xs = [4 + i * (bw + 4) for i in range(5)]
        on = self.pdf is not None
        ui.make_button(self.buttons, (xs[0], y1, xs[0] + bw, y2), "◀", "#6c7380" if on and self.page > 1 else
                       DISABLED, lambda: self.go_page(self.page - 1), tag, px=14)
        ui.make_button(self.buttons, (xs[1], y1, xs[1] + bw, y2), "−", ACCENT, lambda: self.zoom_by(-1), tag, px=18)
        self.zoom_t = ui.text(xs[2] + bw / 2, (y1 + y2) / 2, "%d%%" % round(DOC_ZOOMS[self.z] * 100), 12, True, INK,
                              "center", tag)
        ui.make_button(self.buttons, (xs[3], y1, xs[3] + bw, y2), "+", ACCENT, lambda: self.zoom_by(1), tag, px=18)
        ui.make_button(self.buttons, (xs[4], y1, xs[4] + bw, y2), "▶", "#6c7380" if on and self.page < self.pages
                       else DISABLED, lambda: self.go_page(self.page + 1), tag, px=14)
        c.tag_raise("dzoom")

    def back(self):
        self.ui.open_screen(DocsScreen)

    # -- touch -----------------------------------------------------------------
    def on_bar(self, x, y):
        return any(b.rect[0] <= x <= b.rect[2] and b.rect[1] <= y <= b.rect[3] for b in self.buttons)

    def on_press(self, x, y):
        self.drag = None if self.on_bar(x, y) else (x, y, self.ox, self.oy)

    def on_motion(self, x, y):
        if self.drag is None or self.img is None:
            return
        x0, y0, ox, oy = self.drag
        self.ox, self.oy = ox + x - x0, oy + y - y0
        self.place()

    def on_release(self, x, y):
        if self.drag is None:
            return
        x0, y0, _, _ = self.drag
        self.drag = None
        dx, dy = x - x0, y - y0
        if abs(dx) < DRAG_PX and abs(dy) < DRAG_PX:          # a tap: bars on / off
            self.ui.doc_bars = not self.ui.doc_bars
            self.draw_bars()
            self.place()
        elif self.img is not None and self.img.width() <= self.ui.W and abs(dx) > 50 and abs(dx) > 1.5 * abs(dy):
            self.go_page(self.page + (1 if dx < 0 else -1))  # page fits the width: swipe = next / previous

    def close(self):
        self.holder["cancelled"] = True
        p = self.holder.get("proc")
        if p is not None and p.poll() is None:              # stop LibreOffice if it is still converting
            signal_group(p, signal.SIGKILL)
        if self.key and self.pdf is not None:
            self.ui.doc_pos[self.key] = dict(page=self.page, zoom=self.z)


# ======================================================================== TV
# A TV on the HDMI port. HomeMenu shows presentations, documents and videos on
# it with mpv - straight to the HDMI output (DRM/KMS), no desktop needed - and
# the small screen becomes the remote. Or ("Desktop on the TV" in Settings)
# the TV shows a second, normal Raspberry Pi desktop and the small screen is
# its trackpad. A Pi 3 drives 1080p at most, and its graphics chip takes
# pictures of at most 2048 x 2048: pages for the TV are drawn that big at most.
TV_CONNECTOR = "HDMI-A-1"
TV_CARD = "/dev/dri/card0"
TV_SYS = "/sys/class/drm/card0-HDMI-A-1"
TV_MAX = (1920, 1080)
TV_TEX = 2040                                        # longest side of a page picture for the TV
TV_HWDEC = ("mmal-copy", "v4l2m2m-copy", "no")       # video decoders, tried in turn when one gets stuck
TV_DIR = os.path.join(CACHE_DIR, "tv")
PRESENTATION_EXTS = (".odp", ".ppt", ".pptx", ".pps", ".ppsx")
DRM_MODE_CONNECTOR_HDMIA = 11
DRM_MODE_FLAG_INTERLACE = 1 << 4


class _DrmModeInfo(ctypes.Structure):
    _fields_ = [("clock", ctypes.c_uint32), ("hdisplay", ctypes.c_uint16), ("hsync_start", ctypes.c_uint16),
                ("hsync_end", ctypes.c_uint16), ("htotal", ctypes.c_uint16), ("hskew", ctypes.c_uint16),
                ("vdisplay", ctypes.c_uint16), ("vsync_start", ctypes.c_uint16), ("vsync_end", ctypes.c_uint16),
                ("vtotal", ctypes.c_uint16), ("vscan", ctypes.c_uint16), ("vrefresh", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("type", ctypes.c_uint32), ("name", ctypes.c_char * 32)]


class _DrmConnector(ctypes.Structure):
    _fields_ = [("connector_id", ctypes.c_uint32), ("encoder_id", ctypes.c_uint32),
                ("connector_type", ctypes.c_uint32), ("connector_type_id", ctypes.c_uint32),
                ("connection", ctypes.c_int), ("mmWidth", ctypes.c_uint32), ("mmHeight", ctypes.c_uint32),
                ("subpixel", ctypes.c_int), ("count_modes", ctypes.c_int), ("modes", ctypes.POINTER(_DrmModeInfo)),
                ("count_props", ctypes.c_int), ("props", ctypes.POINTER(ctypes.c_uint32)),
                ("prop_values", ctypes.POINTER(ctypes.c_uint64)), ("count_encoders", ctypes.c_int),
                ("encoders", ctypes.POINTER(ctypes.c_uint32))]


class _DrmResources(ctypes.Structure):
    _fields_ = [("count_fbs", ctypes.c_int), ("fbs", ctypes.POINTER(ctypes.c_uint32)),
                ("count_crtcs", ctypes.c_int), ("crtcs", ctypes.POINTER(ctypes.c_uint32)),
                ("count_connectors", ctypes.c_int), ("connectors", ctypes.POINTER(ctypes.c_uint32)),
                ("count_encoders", ctypes.c_int), ("encoders", ctypes.POINTER(ctypes.c_uint32)),
                ("min_width", ctypes.c_uint32), ("max_width", ctypes.c_uint32),
                ("min_height", ctypes.c_uint32), ("max_height", ctypes.c_uint32)]


def tv_best_mode(modes):
    """Index of the mode to use: the biggest of at most 1920x1080, not
    interlaced, at most 60 Hz (then the highest rate). None if none fits.
    modes: [(width, height, Hz, interlaced)] in the connector's order."""
    best, key = None, None
    for i, (w, h, hz, interlaced) in enumerate(modes):
        if interlaced or w > TV_MAX[0] or h > TV_MAX[1] or hz > 61:
            continue
        k = (w * h, hz)
        if key is None or k > key:
            best, key = i, k
    return best


def tv_probe(card=TV_CARD, sysdir=TV_SYS):
    """Is there a TV on the HDMI port, and which mode should mpv use? Asking
    the connector for its modes makes the Pi read the TV's EDID afresh (it may
    have been plugged in after the Pi started; hdmi_force_hotplug means the
    port always says "connected", so the EDID is what tells). Returns
    dict(present=True/False, mode=index for --drm-mode, w, h, hz) or
    dict(present=None, why=...) when it cannot be told."""
    try:
        drm = ctypes.CDLL(ctypes.util.find_library("drm") or "libdrm.so.2")
        drm.drmModeGetResources.restype = ctypes.POINTER(_DrmResources)
        drm.drmModeGetResources.argtypes = [ctypes.c_int]
        drm.drmModeFreeResources.argtypes = [ctypes.POINTER(_DrmResources)]
        drm.drmModeGetConnector.restype = ctypes.POINTER(_DrmConnector)
        drm.drmModeGetConnector.argtypes = [ctypes.c_int, ctypes.c_uint32]
        drm.drmModeFreeConnector.argtypes = [ctypes.POINTER(_DrmConnector)]
    except (OSError, AttributeError):
        return dict(present=None, why="libdrm is missing")
    try:
        fd = os.open(card, os.O_RDWR | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        return dict(present=None, why="cannot open %s (%s)" % (card, e.strerror))
    modes = None
    try:
        res = drm.drmModeGetResources(fd)
        if res:
            ids = [res.contents.connectors[i] for i in range(res.contents.count_connectors)]
            drm.drmModeFreeResources(res)
            for cid in ids:
                con = drm.drmModeGetConnector(fd, cid)
                if not con:
                    continue
                c = con.contents
                if c.connector_type == DRM_MODE_CONNECTOR_HDMIA and modes is None:
                    modes = [(c.modes[i].hdisplay, c.modes[i].vdisplay, c.modes[i].vrefresh,
                              bool(c.modes[i].flags & DRM_MODE_FLAG_INTERLACE)) for i in range(c.count_modes)]
                drm.drmModeFreeConnector(con)
    finally:
        os.close(fd)
    if modes is None:
        return dict(present=None, why="no HDMI port found")
    try:
        with open(os.path.join(sysdir, "edid"), "rb") as f:
            edid = len(f.read())
    except OSError:
        edid = 0
    i = tv_best_mode(modes)
    info = dict(present=edid > 0, mode=i, modes=modes)
    if i is not None:
        info.update(w=modes[i][0], h=modes[i][1], hz=modes[i][2])
    return info


def png_size(path):
    """(width, height) of a PNG, from its header."""
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return struct.unpack(">II", head[16:24])


def tv_page(pdf, page, pages, box, key):
    """A page drawn for the TV (longest side `box`), kept in TV_DIR while the
    document is shown. Raises RuntimeError."""
    out = os.path.join(TV_DIR, "%s-%d-%d.png" % (key, box, page))
    if not os.path.isfile(out):
        os.makedirs(TV_DIR, exist_ok=True)
        part = out[:-4] + ".part.png"
        render_page(pdf, page, box, part, pages, box=box)
        os.replace(part, out)
    return out


def tv_thumbs(pdf, key, box):
    """Small pictures of all pages, made in one go: {page: png path}."""
    d = os.path.join(TV_DIR, "%s-thumbs-%d" % (key, box))
    if not (os.path.isdir(d) and os.listdir(d)):
        tool = pdf_tool()
        if tool is None:
            raise RuntimeError("Showing documents needs poppler-utils:\nsudo apt install poppler-utils")
        part = d + ".part"
        shutil.rmtree(part, ignore_errors=True)
        os.makedirs(part)
        if tool[0] == "poppler":
            args = [tool[1], "-png", "-scale-to", str(box), pdf, os.path.join(part, "t")]
        else:
            args = [tool[1], "draw", "-q", "-o", os.path.join(part, "t-%d.png"), "-F", "png", "-w", str(box),
                    "-h", str(box), pdf]
        rc, out = _tool_run(args, 600)
        if rc != 0 or not os.listdir(part):
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError("Can't draw the slides")
        shutil.rmtree(d, ignore_errors=True)
        os.replace(part, d)
    found = {}
    for n in os.listdir(d):
        m = re.search(r"-(\d+)\.png$", n)
        if m:
            found[int(m.group(1))] = os.path.join(d, n)
    return found


def tv_clean():
    """Pictures made for the TV are only kept while a document is shown."""
    shutil.rmtree(TV_DIR, ignore_errors=True)


class TVOut:
    """mpv showing pictures or a video on the TV, straight to the HDMI output
    (no desktop), driven over its IPC socket by the screen that has the TV."""
    POLL_MS = 150
    STALL_S = 8                    # a playing video that does not move this long is stuck

    def __init__(self, ui):
        self.ui = ui
        self.proc = self.sock = self._job = None
        self.rbuf, self.outbox = b"", []
        self.on_change = None
        self.sock_path = runtime_file("homemenu-tv-%d.sock" % os.getuid())
        self.log_path = os.path.join(CACHE_DIR, "tv.log")
        self.error = None
        self.reset()

    def reset(self):
        self.pos, self.dur, self.paused, self.eof, self.started = 0.0, None, False, False, False
        self.video, self.moved_at, self.stalled = False, time.time(), False

    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def args(self, mpv, mode, volume):
        a = [mpv, "--no-config", "--no-terminal", "--vo=gpu,drm", "--gpu-context=drm",
             "--drm-connector=" + TV_CONNECTOR, "--idle=yes", "--force-window=yes", "--keep-open=yes",
             "--image-display-duration=inf", "--input-ipc-server=" + self.sock_path, "--osd-level=0", "--osc=no",
             "--no-input-default-bindings", "--input-vo-keyboard=no", "--cursor-autohide=always", "--hwdec=no",
             "--demuxer-max-bytes=24MiB", "--demuxer-max-back-bytes=8MiB", "--volume=%d" % volume]
        if mode is not None:
            a.append("--drm-mode=%d" % mode)
        out = self.ui.music.output()
        if out != "auto":
            a.append("--audio-device=" + out)
        return a

    def start(self, mode=None, volume=100):
        """mpv on the TV (black until something is loaded). False if it can't."""
        if self.running:
            return True
        self.stop()
        mpv = shutil.which("mpv")
        if not mpv:
            self.error = "Showing things on the TV needs mpv"
            return False
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass
        self.error = None
        self.reset()
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            log = open(self.log_path, "wb")
        except OSError:
            log = subprocess.DEVNULL
        try:
            self.proc = subprocess.Popen(self.args(mpv, mode, volume), stdin=subprocess.DEVNULL, stdout=log,
                                         stderr=log, start_new_session=True)
        except OSError as e:
            self.error = "Could not start mpv: %s" % e
            return False
        finally:
            if log is not subprocess.DEVNULL:
                log.close()
        self.t0 = time.time()
        for i, prop in enumerate(("time-pos", "duration", "pause", "eof-reached"), 1):
            self.send("observe_property", i, prop)
        self._job = self.ui.root.after(self.POLL_MS, self.poll)
        return True

    def send(self, *cmd):
        if self.proc is None:
            return
        self.outbox.append(json.dumps({"command": list(cmd)}).encode("utf-8") + b"\n")
        self._flush()

    def set(self, prop, value):
        self.send("set_property", prop, value)

    def _flush(self):
        while self.sock is not None and self.outbox:
            try:
                n = self.sock.send(self.outbox[0])
            except BlockingIOError:
                return
            except OSError:
                return
            self.outbox[0] = self.outbox[0][n:]
            if not self.outbox[0]:
                self.outbox.pop(0)

    def show_image(self, path):
        self.reset()
        self.send("loadfile", path, "replace")

    def play_video(self, path, start=0.0, hwdec="no"):
        self.reset()
        self.video, self.pos = True, max(0.0, start)
        self.send("loadfile", path, "replace", "start=%.2f,hwdec=%s,pause=no" % (max(0.0, start), hwdec))

    def poll(self):
        self._job = None
        p = self.proc
        if p is None:
            return
        if p.poll() is not None:
            self._close()
            self.error = "The TV picture stopped" + (" (%s)" % self.log_tail() if self.log_tail() else "")
            self._changed()
            return
        if self.sock is None:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.sock_path)
            except OSError:
                s.close()
                if time.time() - self.t0 > 15:
                    self.stop()
                    self.error = "mpv did not start on the TV"
                    self._changed()
                    return
            else:
                s.setblocking(False)
                self.sock = s
        changed = False
        while self.sock is not None:
            try:
                chunk = self.sock.recv(65536)
            except BlockingIOError:
                break
            except OSError:
                chunk = b""
            if not chunk:
                break
            self.rbuf += chunk
        lines = self.rbuf.split(b"\n")
        self.rbuf = lines.pop()
        for line in lines:
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(msg, dict) or msg.get("event") != "property-change":
                continue
            name, data = msg.get("name"), msg.get("data")
            if name == "time-pos" and isinstance(data, (int, float)):
                if abs(float(data) - self.pos) > 0.01:
                    self.moved_at = time.time()
                self.pos, self.started = float(data), True
            elif name == "duration" and isinstance(data, (int, float)):
                self.dur = float(data)
            elif name == "pause":
                self.paused = data is True
                self.moved_at = time.time()
            elif name == "eof-reached":
                self.eof = data is True
            changed = True
        self._flush()
        if self.video and not (self.paused or self.eof or self.stalled) and \
                time.time() - self.moved_at > self.STALL_S + (0 if self.started else 4):
            self.stalled, changed = True, True     # e.g. a hardware decoder that never gives a picture
        if changed:
            self._changed()
        if self.proc is not None:
            self._job = self.ui.root.after(self.POLL_MS, self.poll)

    def _changed(self):
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception as e:                 # a screen must not stop the TV
                print("homemenu: TV screen error: %s" % e, file=sys.stderr)

    def log_tail(self):
        try:
            with open(self.log_path, "rb") as f:
                lines = [l.strip() for l in f.read()[-4000:].decode("utf-8", "replace").splitlines() if l.strip()]
        except OSError:
            return ""
        bad = [l for l in lines if re.search(r"error|fail|cannot|could not|not supported", l, re.I)]
        return (bad or [""])[-1][:90]

    def _close(self):
        if self._job is not None:
            self.ui.root.after_cancel(self._job)
            self._job = None
        if self.sock is not None:
            self.sock.close()
        self.sock, self.proc, self.outbox, self.rbuf = None, None, [], b""

    def stop(self):
        """Off the TV (it shows the Pi's text console again)."""
        p, s = self.proc, self.sock
        if s is not None:
            try:
                s.setblocking(True)
                s.settimeout(0.3)
                s.sendall(b'{"command": ["quit"]}\n')
            except OSError:
                pass
        self._close()
        if p is not None and p.poll() is None:
            signal_group(p, signal.SIGTERM)
            self.ui.root.after(1500, lambda: p.poll() is None and signal_group(p, signal.SIGKILL))


# The pointer of the TV desktop is moved by this little program (run with the
# TV's DISPLAY): if that X server goes away, only this helper dies - an X
# connection that breaks inside HomeMenu would end HomeMenu itself.
TV_POINTER_HELPER = r'''
import ctypes, ctypes.util, sys
x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
xt = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
x11.XFlush.argtypes = [ctypes.c_void_p]
xt.XTestFakeRelativeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
xt.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
d = x11.XOpenDisplay(None)
if not d:
    sys.exit(3)
for line in sys.stdin:
    a = line.split()
    if len(a) == 3 and a[0] == "m":
        xt.XTestFakeRelativeMotionEvent(d, int(a[1]), int(a[2]), 0)
    elif len(a) == 3 and a[0] == "b":
        xt.XTestFakeButtonEvent(d, int(a[1]), int(a[2]), 0)
    x11.XFlush(d)
'''


class TVDesktop:
    """The normal Raspberry Pi desktop on the TV, as a second X display (:1)
    next to HomeMenu's (:0, the small screen), with the small screen as its
    trackpad. X is started with sudo (on Buster only root may start it from
    here) with its own settings: the TV through the modesetting driver at up
    to 1080p, the touchscreen left to the small screen. Meanwhile the small
    screen's X ignores the USB keyboard and mouse, so they work the TV."""
    DISPLAY = ":1"
    XSOCK = "/tmp/.X11-unix/X1"
    XLOCK = "/tmp/.X1-lock"
    DRIVERS = "/usr/lib/xorg/modules/drivers"
    START_S = 25

    def __init__(self, ui):
        self.ui = ui
        self.dir = os.path.join(CACHE_DIR, "tvdesktop")
        self.cookie = os.path.join(self.dir, "Xauthority")
        self.xproc = self.session = self.helper = None
        self.state = "off"                          # off | starting | on
        self.disabled = []                          # input devices of the small screen turned off meanwhile
        self.error = None
        self.on_change = None
        self._job = None

    @property
    def running(self):
        return self.state != "off"

    def xorg(self):
        for p in ("/usr/lib/xorg/Xorg", shutil.which("Xorg")):
            if p and os.path.exists(p):
                return p
        return None

    def problem(self):
        """Why it can't start, or None."""
        if not self.xorg():
            return "X (Xorg) is not installed"
        if not os.path.exists(os.path.join(self.DRIVERS, "modesetting_drv.so")):
            return "The modesetting X driver is missing"
        for tool in ("sudo", "xauth"):
            if not shutil.which(tool):
                return "%s is not installed" % tool
        if not ((shutil.which("dbus-run-session") and shutil.which("lxsession")) or shutil.which("openbox")):
            return "The desktop (lxsession) is not installed"
        return None

    def env(self):
        e = dict(os.environ, DISPLAY=self.DISPLAY, XAUTHORITY=self.cookie, HOMEMENU_TV="1")
        e.pop("DBUS_SESSION_BUS_ADDRESS", None)    # its own session bus
        return e

    def config(self):
        info = self.ui.tv_info or {}
        mode = "%dx%d" % (info["w"], info["h"]) if info.get("w") else "%dx%d" % TV_MAX
        return '''# HomeMenu: the desktop on the TV (made afresh each time)
Section "ServerFlags"
    Option "DontVTSwitch" "true"
    Option "BlankTime" "0"
EndSection
Section "ServerLayout"
    Identifier "HomeMenuTV"
    Screen 0 "TVScreen"
EndSection
Section "Device"
    Identifier "TVCard"
    Driver "modesetting"
    Option "kmsdev" "%s"
EndSection
Section "Monitor"
    Identifier "TVMonitor"
    Option "PreferredMode" "%s"
EndSection
Section "Screen"
    Identifier "TVScreen"
    Device "TVCard"
    Monitor "TVMonitor"
    DefaultDepth 24
EndSection
Section "InputClass"
    Identifier "HomeMenu: the touchscreen stays with the small screen"
    MatchProduct "AR1020"
    Option "Ignore" "on"
EndSection
''' % (TV_CARD, mode)

    @staticmethod
    def vt_of_display0():
        """The VT the small screen's X runs on (the TV's X shares it)."""
        try:
            for pid in os.listdir("/proc"):
                if pid.isdigit():
                    try:
                        with open("/proc/%s/cmdline" % pid, "rb") as f:
                            args = [a.decode("utf-8", "replace") for a in f.read().split(b"\0")]
                    except OSError:
                        continue
                    if args and os.path.basename(args[0]) in ("Xorg", "X") and ":0" in args:
                        for a in args:
                            if re.match(r"^vt\d+$", a):
                                return a
        except OSError:
            pass
        return "vt7"

    def start(self):
        """Start X on the TV, then the desktop. False (and .error) if it can't."""
        if self.running:
            return True
        self.error = self.problem()
        if self.error:
            return False
        self.ui.tvout.stop()
        try:
            os.makedirs(self.dir, exist_ok=True)
            conf, confdir = os.path.join(self.dir, "xorg.conf"), os.path.join(self.dir, "xorg.conf.d")
            shutil.rmtree(confdir, ignore_errors=True)
            os.makedirs(confdir)                    # empty: not the small screen's settings from /etc/X11
            with open(conf, "w") as f:
                f.write(self.config())
            try:
                os.remove(self.cookie)
            except OSError:
                pass
            rc, out = _tool_run([shutil.which("xauth"), "-q", "-f", self.cookie, "add", self.DISPLAY,
                                 "MIT-MAGIC-COOKIE-1", hashlib.md5(os.urandom(32)).hexdigest()], 10)
            if rc != 0:
                self.error = "xauth failed: %s" % out.strip()[:80]
                return False
            log = open(os.path.join(self.dir, "start.log"), "wb")
        except OSError as e:
            self.error = "Can't prepare the TV desktop: %s" % e
            return False
        try:
            self.xproc = subprocess.Popen(
                ["sudo", "-n", self.xorg(), self.DISPLAY, "-config", conf, "-configdir", confdir, "-layout",
                 "HomeMenuTV", "-auth", self.cookie, "-nolisten", "tcp", "-noreset", "-novtswitch", "-sharevts",
                 self.vt_of_display0(), "-logfile", os.path.join(self.dir, "Xorg.1.log")],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        except OSError as e:
            self.error = "Could not start X: %s" % e
            return False
        finally:
            log.close()
        self.state, self.t0 = "starting", time.time()
        self._changed()
        self._job = self.ui.root.after(300, self.poll)
        return True

    def x_ready(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(self.XSOCK)
            return True
        except OSError:
            return False
        finally:
            s.close()

    def tail(self):
        for name in ("start.log", "Xorg.1.log"):
            try:
                with open(os.path.join(self.dir, name), "rb") as f:
                    lines = [l.strip() for l in f.read()[-6000:].decode("utf-8", "replace").splitlines()
                             if l.strip()]
            except OSError:
                continue
            bad = [l for l in lines if re.search(r"\(EE\)|error|fatal|sudo", l, re.I)]
            if bad:
                return bad[-1][:100]
        return ""

    def poll(self):
        self._job = None
        if self.state == "off":
            return
        if self.xproc is not None and self.xproc.poll() is not None:
            tail = self.tail()
            self.stop()
            self.error = ("The TV desktop did not start" if self.state == "starting" else
                          "The TV desktop stopped") + (" (%s)" % tail if tail else "")
            self._changed()
            return
        if self.state == "starting":
            if self.x_ready():
                self.start_session()
                if self.state == "off":
                    return
            elif time.time() - self.t0 > self.START_S:
                self.stop()
                self.error = "X did not start on the TV"
                self._changed()
                return
        elif self.session is not None and self.session.poll() is not None:
            self.stop()                             # logged out on the TV
            self.error = None
            self._changed()
            return
        if self.state == "on":
            self.quiet_inputs()
        self._job = self.ui.root.after(400 if self.state == "starting" else 2000, self.poll)

    def start_session(self):
        env = self.env()
        drs, lxs = shutil.which("dbus-run-session"), shutil.which("lxsession")
        if drs and lxs:
            cmd = [drs, "--", lxs, "-s", "LXDE-pi", "-e", "LXDE"]
        else:
            cmd = ["sh", "-c", "openbox & (command -v lxpanel >/dev/null && lxpanel --profile LXDE-pi &); "
                               "exec pcmanfm --desktop --profile LXDE-pi"]
        try:
            log = open(os.path.join(self.dir, "session.log"), "wb")
            self.session = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env,
                                            start_new_session=True)
            log.close()
        except OSError as e:
            self.stop()
            self.error = "Could not start the desktop: %s" % e
            self._changed()
            return
        self.start_helper()
        self.state = "on"
        self.quiet_inputs()
        self._changed()

    def start_helper(self):
        try:
            self.helper = subprocess.Popen([sys.executable, "-c", TV_POINTER_HELPER], stdin=subprocess.PIPE,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env())
        except OSError:
            self.helper = None

    def send(self, line):
        """A pointer command for the helper ("m dx dy" / "b button 1|0")."""
        if self.state != "on":
            return
        if self.helper is None or self.helper.poll() is not None:
            self.start_helper()
        try:
            self.helper.stdin.write((line + "\n").encode("ascii"))
            self.helper.stdin.flush()
        except (OSError, AttributeError, ValueError):
            self.helper = None

    def move(self, dx, dy):
        if dx or dy:
            self.send("m %d %d" % (dx, dy))

    def button(self, b, down):
        self.send("b %d %d" % (b, 1 if down else 0))

    def click(self, b):
        self.button(b, True)
        self.button(b, False)

    # -- the small screen's X leaves the USB keyboard and mouse to the TV ------
    def quiet_inputs(self):
        xinput = shutil.which("xinput")
        if not xinput:
            return
        rc, out = _tool_run([xinput, "list", "--short"], 5)
        if rc != 0:
            return
        for m in re.finditer(r"↳\s*(.+?)\s+id=(\d+)\s+\[slave\s+(pointer|keyboard)", out):
            name, dev = m.group(1).strip(), m.group(2)
            if re.search(r"Virtual core|XTEST|AR1020", name) or dev in self.disabled:
                continue
            if _tool_run([xinput, "disable", dev], 5)[0] == 0:
                self.disabled.append(dev)

    def wake_inputs(self):
        xinput = shutil.which("xinput")
        for dev in self.disabled:
            if xinput:
                _tool_run([xinput, "enable", dev], 5)
        self.disabled = []

    def stop(self):
        """The TV desktop off; the keyboard and mouse back to the small screen."""
        if self._job is not None:
            self.ui.root.after_cancel(self._job)
            self._job = None
        h, self.helper = self.helper, None
        if h is not None:
            try:
                h.stdin.close()
            except OSError:
                pass
            if h.poll() is None:
                h.kill()
        s, self.session = self.session, None
        if s is not None and s.poll() is None:
            signal_group(s, signal.SIGTERM)
            self.ui.root.after(2000, lambda: s.poll() is None and signal_group(s, signal.SIGKILL))
        x, self.xproc = self.xproc, None
        if x is not None and x.poll() is None:
            pid = None
            try:
                with open(self.XLOCK) as f:
                    pid = int(f.read().strip())
            except (OSError, ValueError):
                pass
            if pid:                                 # X runs as root: stop it through sudo
                _tool_run(["sudo", "-n", "kill", "-TERM", str(pid)], 5)
            else:
                signal_group(x, signal.SIGTERM)
        self.wake_inputs()
        was = self.state
        self.state = "off"
        if was != "off":
            self._changed()

    def _changed(self):
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception as e:
                print("homemenu: TV desktop screen error: %s" % e, file=sys.stderr)


class TVScreen(Screen):
    """Base of the screens that show something on the TV, the small screen
    being the remote. Leaving one takes the picture off the TV."""

    def bar_actions(self):
        return [("Show here", self.show_here)]

    def start_tv(self):
        ui = self.ui
        tv_clean() if not ui.tvout.running else None
        ok = ui.tvout.start((ui.tv_info or {}).get("mode"), ui.tv_volume)
        ui.tvout.on_change = self.tv_changed
        return ok

    def tv_changed(self):
        pass

    def status(self, text):
        """One line under the controls (measured at 11 px, the biggest used)."""
        ui = self.ui
        ui.c.itemconfig(self.status_t, text=ui.fit(" ".join((text or "").split()), 11, False, ui.W - 16))

    def close(self):
        self.ui.tvout.on_change = None
        self.ui.tvout.stop()


class TVSlidesScreen(TVScreen):
    """A presentation on the TV. The small screen: every slide as a small
    picture to pick from (drag the row along), and Previous / Next."""
    TB = 96                                         # thumbnail box (longest side)
    GAP = 8

    def __init__(self, ui):
        TVScreen.__init__(self, ui)
        self.title = ui.fit(os.path.basename(ui.tv_doc["path"]), 13, True, ui.W - 110)

    def build(self, top, bottom):
        ui, W = self.ui, self.ui.W
        d = ui.tv_doc
        self.path, self.pdf, self.pages, self.key = d["path"], d["pdf"], d["pages"], d["key"]
        self.page = int(clamp(d.get("page", 1), 1, self.pages))
        self.thumbs, self.files = {}, {}
        self.sx, self.drag, self.shown = 0.0, None, None
        self.jobs, self.busy = [], False
        self.sy = top + 8                           # the row of slides
        self.th = int(self.TB * 9 / 16)             # their height (16:9 slides fill it)
        y = self.sy + self.th + 22
        self.info_t = ui.text(W / 2, y + 8, "", 15, True, INK, "center", "scr")
        self.status_t = ui.text(W / 2, y + 28, "", 11, False, MUTED, "center", "scr")
        bh = int(min(52, bottom - (y + 44) - 8))
        by = bottom - bh - 8
        bw = (W - 24) / 2.0
        self.prev_b = ui.make_button(self.buttons, (8, by, 8 + bw, by + bh), "◀  Previous", "#6c7380",
                                     lambda: self.go(self.page - 1), "scr", px=14)
        self.next_b = ui.make_button(self.buttons, (16 + bw, by, W - 8, by + bh), "Next  ▶", ACCENT,
                                     lambda: self.go(self.page + 1), "scr", px=14)
        if not self.start_tv():
            self.status(ui.tvout.error)
        self.center_on(self.page)
        self.refresh()
        self.show_slide()
        pdf, key = self.pdf, self.key
        box = self.TB
        ui.run_bg(lambda: tv_thumbs(pdf, key, box), self.thumbs_made)

    # -- the slides on the TV --------------------------------------------------
    def go(self, n):
        n = int(clamp(n, 1, self.pages))
        if n != self.page:
            self.page = n
            self.ui.tv_doc["page"] = n
            self.center_on(n)
            self.refresh()
            self.show_slide()

    def show_slide(self):
        self.want(self.page, first=True)
        if self.page < self.pages:
            self.want(self.page + 1)                # ready for "Next"

    def want(self, n, first=False):
        if n in self.files:
            if n == self.page:
                self.put_on_tv(n)
            return
        if n in self.jobs:
            self.jobs.remove(n)
        self.jobs.insert(0 if first else len(self.jobs), n)
        if n == self.page:
            self.status("Drawing slide %d…" % n)
        self.next_job()

    def next_job(self):
        if self.busy or not self.jobs:
            return
        n = self.jobs.pop(0)
        self.busy = True
        pdf, pages, key = self.pdf, self.pages, self.key

        def done(res):
            self.busy = False
            if self.ui.screen is not self:
                return
            if isinstance(res, Exception):
                self.status(str(res))
            else:
                self.files[n] = res
                if n == self.page:
                    self.put_on_tv(n)
            self.next_job()
        self.ui.run_bg(lambda: tv_page(pdf, n, pages, TV_MAX[0], key), done)

    def put_on_tv(self, n):
        if self.shown != n:
            self.shown = n
            self.ui.tvout.show_image(self.files[n])
        self.status("On the TV" if self.ui.tvout.running else (self.ui.tvout.error or ""))

    def tv_changed(self):
        if self.ui.tvout.error:
            self.status(self.ui.tvout.error)

    # -- the row of slides -----------------------------------------------------
    def thumbs_made(self, res):
        if self.ui.screen is not self:
            return
        if isinstance(res, Exception):
            self.status(str(res))
            return
        for n, path in res.items():
            try:
                self.thumbs[n] = tk.PhotoImage(master=self.ui.root, file=path)
            except tk.TclError:
                pass
        self.draw_row()

    def x_of(self, n):
        return self.GAP + (n - 1) * (self.TB + self.GAP) - self.sx

    def max_sx(self):
        return max(0.0, self.pages * (self.TB + self.GAP) + self.GAP - self.ui.W)

    def center_on(self, n):
        x = self.x_of(n) + self.sx
        self.sx = clamp(x + self.TB / 2.0 - self.ui.W / 2.0, 0, self.max_sx())

    def draw_row(self):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        c.delete("slides")
        tags = ("scr", "slides")
        y1, y2 = self.sy, self.sy + self.th
        for n in range(1, self.pages + 1):
            x = self.x_of(n)
            if x + self.TB < 0 or x > W:
                continue
            on = n == self.page
            c.create_rectangle(x, y1, x + self.TB, y2, fill="#000000", outline="", tags=tags)
            img = self.thumbs.get(n)
            if img is not None:
                c.create_image(x + self.TB / 2.0, (y1 + y2) / 2.0, image=img, tags=tags)
            c.create_rectangle(x - 1, y1 - 1, x + self.TB + 1, y2 + 1, outline=ACCENT if on else CARD_LINE,
                               width=3 if on else 1, tags=tags)
            ui.text(x + self.TB / 2.0, y2 + 9, str(n), 11, on, ACCENT if on else MUTED, "center", tags)

    def refresh(self):
        c = self.ui.c
        c.itemconfig(self.info_t, text="Slide %d of %d" % (self.page, self.pages))
        self.prev_b.recolor(c, "#6c7380" if self.page > 1 else DISABLED)
        self.next_b.recolor(c, ACCENT if self.page < self.pages else DISABLED)
        self.draw_row()

    def in_row(self, y):
        return self.sy - 4 <= y <= self.sy + self.th + 18

    def on_press(self, x, y):
        self.drag = (x, self.sx, False) if self.in_row(y) else None

    def on_motion(self, x, y):
        if self.drag is None:
            return
        x0, sx0, moved = self.drag
        if moved or abs(x - x0) > DRAG_PX:
            self.drag = (x0, sx0, True)
            self.sx = clamp(sx0 - (x - x0), 0, self.max_sx())
            self.draw_row()

    def on_release(self, x, y):
        if self.drag is None:
            return
        moved = self.drag[2]
        self.drag = None
        if not moved:                               # a tap on a slide: show it
            n = int((x + self.sx - self.GAP / 2.0) // (self.TB + self.GAP)) + 1
            if 1 <= n <= self.pages:
                self.go(n)

    def show_here(self):
        ui = self.ui
        ui.tv_here.add(self.key)
        ui.doc_pos[self.key] = dict(page=self.page, zoom=0)
        ui.doc_path = self.path
        ui.open_screen(DocViewScreen)

    def back(self):
        self.ui.doc_pos[self.key] = dict(page=self.page, zoom=0)
        self.ui.open_screen(DocsScreen)


class TVScrollScreen(TVScreen):
    """A document on the TV, the small screen its scroll wheel: drag up and
    down (or flick) to move through a page - on past its end to the next one -
    and S3 / S4 (or + / −) to zoom; when zoomed, drag sideways too."""
    ZOOMS = (1.0, 1.25, 1.5, 2.0, 2.5)
    GAIN = 5.0                                      # TV pixels per pixel dragged here
    OVER = 90                                       # dragging this far past a page's end turns the page
    RIDGE = 12

    def __init__(self, ui):
        TVScreen.__init__(self, ui)
        self.title = ui.fit(os.path.basename(ui.tv_doc["path"]), 13, True, ui.W - 110)

    def build(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        d = ui.tv_doc
        self.path, self.pdf, self.pages, self.key = d["path"], d["pdf"], d["pages"], d["key"]
        self.page = int(clamp(d.get("page", 1), 1, self.pages))
        info = ui.tv_info or {}
        self.tw, self.th = info.get("w") or TV_MAX[0], info.get("h") or TV_MAX[1]
        self.z, self.f, self.ax = 0, 0.0, 0.0
        self.size, self.files, self.busy, self.pending = None, {}, False, None
        self.over, self.spun, self.drag, self.v, self.sent, self.push_due = 0.0, 0.0, None, 0.0, {}, False
        self.turned = False
        # rows: page (◀ n / N ▶) and zoom (− % +): one line when wide, two when narrow
        wide = W >= 300
        r1 = top + 6
        r2 = r1 if wide else r1 + 34
        bs = 30
        ui.make_button(self.buttons, (8, r1, 8 + bs, r1 + bs), "◀", "#6c7380", lambda: self.go(self.page - 1),
                       "scr", px=13)
        self.page_t = ui.text(8 + bs + 52, r1 + bs / 2, "", 12, True, INK, "center", "scr")
        ui.make_button(self.buttons, (8 + bs + 104, r1, 8 + 2 * bs + 104, r1 + bs), "▶", "#6c7380",
                       lambda: self.go(self.page + 1), "scr", px=13)
        zx = W - 8 - (2 * bs + 56)
        ui.make_button(self.buttons, (zx, r2, zx + bs, r2 + bs), "−", ACCENT, lambda: self.zoom_by(-1), "scr", px=18)
        self.zoom_t = ui.text(zx + bs + 28, r2 + bs / 2, "", 12, True, INK, "center", "scr")
        ui.make_button(self.buttons, (zx + bs + 56, r2, zx + 2 * bs + 56, r2 + bs), "+", ACCENT,
                       lambda: self.zoom_by(1), "scr", px=18)
        self.wheel = (12, r2 + bs + 10, W - 46, bottom - 22)
        self.track = (W - 34, r2 + bs + 10, W - 18, bottom - 22)
        self.status_t = ui.text(W / 2, bottom - 10, "", 10, False, MUTED, "center", "scr")
        x1, y1, x2, y2 = self.wheel
        rrect(c, x1, y1, x2, y2, 12, fill=CARD, outline=CARD_LINE, width=1, tags="scr")
        rrect(c, *self.track, 6, fill=CARD_ALT, outline="", tags="scr")
        self.thumb = rrect(c, 0, 0, 1, 1, 6, fill=ACCENT, outline="", tags="scr")
        if not self.start_tv():
            self.status(ui.tvout.error)
        self.load()
        self.draw()

    # -- pages on the TV -------------------------------------------------------
    def load(self):
        """Draw the page for the TV (in the background) and show it there."""
        n = self.page
        if n in self.files:
            self.on_tv(n)
            return
        self.status("Drawing page %d…" % n)
        if self.busy:
            return                                  # picked up when the current one is done
        self.busy = True
        pdf, pages, key = self.pdf, self.pages, self.key

        def done(res):
            self.busy = False
            if self.ui.screen is not self:
                return
            if isinstance(res, Exception):
                self.status(str(res))
                return
            self.files[n] = res
            if self.page == n:
                self.on_tv(n)
            else:
                self.load()
        self.ui.run_bg(lambda: tv_page(pdf, n, pages, TV_TEX, key), done)

    def on_tv(self, n):
        try:
            self.size = png_size(self.files[n])
        except (OSError, ValueError):
            self.status("Can't show page %d" % n)
            return
        self.sent = {}
        self.push(now=True)
        self.ui.tvout.show_image(self.files[n])
        self.status("On the TV" if self.ui.tvout.running else (self.ui.tvout.error or ""))
        self.draw()

    def geometry(self):
        """(zoom for mpv, shown width, shown height) of the page on the TV:
        zoom 100% = the page as wide as the TV."""
        iw, ih = self.size
        fit = min(self.tw / float(iw), self.th / float(ih))           # how mpv fits it
        width = self.tw / float(iw) * self.ZOOMS[self.z]               # how we want it
        return math.log(width / fit, 2), iw * width, ih * width

    def push(self, now=False):
        """Send the zoom and position to mpv (at most 30 times a second)."""
        if self.size is None:
            self.push_due = False                   # (sent when the page is shown)
            return
        zoom, _, _ = self.geometry()
        want = {"video-zoom": round(zoom, 4), "video-align-x": round(self.ax, 4),
                "video-align-y": round(2 * self.f - 1, 4)}
        if now:
            self.cancel("push")
            self.push_due = False
            for k, v in want.items():
                if self.sent.get(k) != v:
                    self.ui.tvout.set(k, v)
            self.sent = want
        elif not self.push_due:                     # throttled, not postponed: it moves while you drag
            self.push_due = True
            self.later(33, lambda: self.push(now=True), "push")

    # -- scrolling -------------------------------------------------------------
    def scroll(self, dx, dy, turn=True):
        """Dragged by dx, dy here: move the page on the TV."""
        if self.size is None:
            return
        _, sw, sh = self.geometry()
        self.spun += dy
        if sw > self.tw and dx:
            self.ax = clamp(self.ax - dx * self.GAIN * 2.0 / (sw - self.tw), -1.0, 1.0)
        room = sh - self.th
        f = self.f - dy * self.GAIN / room if room > 0 else self.f
        if room > 0 and 0.0 <= f <= 1.0:
            self.f, self.over = f, 0.0
        else:
            self.f = clamp(f, 0.0, 1.0)
            if turn and dy:                         # pushing on past the end of the page
                self.over = self.over - dy if (self.over - dy) * self.over >= 0 else -dy
                if self.over > self.OVER and self.page < self.pages:
                    self.go(self.page + 1, top=True)
                    return
                if self.over < -self.OVER and self.page > 1:
                    self.go(self.page - 1, top=False)
                    return
        self.push()
        self.draw()

    def go(self, n, top=True):
        n = int(clamp(n, 1, self.pages))
        if n != self.page:
            self.page, self.over, self.v, self.turned = n, 0.0, 0.0, True
            self.cancel("glide")
            self.ui.tv_doc["page"] = n
            self.f = 0.0 if top else 1.0
            self.size = None
            self.load()
            self.draw()

    def zoom_by(self, d):
        """S3 (+1) / S4 (-1), or + / −."""
        z = int(clamp(self.z + d, 0, len(self.ZOOMS) - 1))
        if z != self.z:
            self.z = z
            if z == 0:
                self.ax = 0.0
            self.push()
            self.draw()

    # -- the wheel here --------------------------------------------------------
    def draw(self):
        c = self.ui.c
        c.itemconfig(self.page_t, text="%d / %d" % (self.page, self.pages))
        c.itemconfig(self.zoom_t, text="%d%%" % round(self.ZOOMS[self.z] * 100))
        c.delete("ridge")
        x1, y1, x2, y2 = self.wheel
        mid, half = (y1 + y2) / 2.0, (y2 - y1) / 2.0 - 8
        phase = self.spun % self.RIDGE
        y = y1 + 8 + phase
        while y < y2 - 8:
            d = abs(y - mid) / half                 # 0 in the middle, 1 at the ends: like a wheel
            if d < 1:
                inset = 10 + 14 * d * d
                c.create_line(x1 + inset, y, x2 - inset, y, fill=shade(CARD_LINE, 0.3 * (1 - d)),
                              width=2, tags=("scr", "ridge"))
            y += self.RIDGE
        tx1, ty1, tx2, ty2 = self.track
        vis, top = 1.0, 0.0
        if self.size is not None:
            _, _, sh = self.geometry()
            vis = min(1.0, self.th / sh)
            top = self.f * (1 - vis)
        h = ty2 - ty1
        c.coords(self.thumb, *rrect_pts(tx1, ty1 + top * h, tx2, ty1 + (top + vis) * h, 6))

    def on_press(self, x, y):
        x1, y1, x2, y2 = self.wheel
        self.cancel("glide")
        self.v, self.turned = 0.0, False
        self.drag = (x, y, [(time.time(), y)]) if (x1 <= x <= self.track[2] and y1 <= y <= y2) else None

    def on_motion(self, x, y):
        if self.drag is None:
            return
        lx, ly, samples = self.drag
        samples.append((time.time(), y))
        del samples[:-5]
        self.drag = (x, y, samples)
        self.scroll(x - lx, y - ly)

    def on_release(self, x, y):
        if self.drag is None:
            return
        samples = self.drag[2]
        self.drag = None
        if self.turned:                             # this drag turned the page: no flick onto the new one
            return
        if len(samples) >= 2 and samples[-1][0] - samples[0][0] > 0:
            v = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
            if abs(v) > 250:                        # a flick: keep turning, slowing down
                self.v = v
                self.glide()

    def glide(self):
        if abs(self.v) < 40:
            self.v = 0.0
            return
        self.scroll(0, self.v * 0.03, turn=False)
        self.v *= 0.9
        self.later(30, self.glide, "glide")

    def show_here(self):
        ui = self.ui
        ui.tv_here.add(self.key)
        ui.doc_pos[self.key] = dict(page=self.page, zoom=0)
        ui.doc_path = self.path
        ui.open_screen(DocViewScreen)

    def back(self):
        self.ui.doc_pos[self.key] = dict(page=self.page, zoom=0)
        self.ui.open_screen(DocsScreen)


class TVVideoScreen(TVScreen):
    """A video on the TV. The small screen: the timeline, 5 seconds back /
    play-pause / 5 seconds on, and the volume. It is decoded by the Pi's
    hardware (the CPU is too slow for big videos); a decoder that gets stuck
    is swapped for the next one, the CPU last."""
    SKIP = 5

    def __init__(self, ui):
        TVScreen.__init__(self, ui)
        self.title = ui.fit(video_name(ui.tv_video["path"]), 13, True, ui.W - 110)

    def build(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        d = ui.tv_video
        self.path, self.hw, self.seek_x = d["path"], 0, None
        self.time_t = ui.text(W / 2, top + 16, "", 13, True, INK, "center", "scr")
        self.bar = (16, top + 34, W - 16, top + 50)
        x1, y1, x2, y2 = self.bar
        c.create_rectangle(x1, y1 + 5, x2, y2 - 5, fill=CARD_ALT, outline="", tags="scr")
        self.fill_r = c.create_rectangle(x1, y1 + 5, x1, y2 - 5, fill=ACCENT, outline="", tags="scr")
        self.knob = c.create_oval(x1 - 7, y1, x1 + 7, y2, fill="#ffffff", outline=ACCENT, tags="scr")
        by, bh = top + 62, 46
        bw = (W - 32) / 3.0
        ui.make_button(self.buttons, (8, by, 8 + bw, by + bh), "−5 s", "#6c7380", lambda: self.skip(-self.SKIP),
                       "scr", px=14)
        self.play_b = ui.make_button(self.buttons, (16 + bw, by, 16 + 2 * bw, by + bh), "❚❚", ACCENT, self.toggle,
                                     "scr", px=16)
        ui.make_button(self.buttons, (24 + 2 * bw, by, W - 8, by + bh), "+5 s", "#6c7380",
                       lambda: self.skip(self.SKIP), "scr", px=14)
        vy = by + bh + 12
        ui.make_button(self.buttons, (8, vy, 42, vy + 30), "−", "#6c7380", lambda: self.volume(-10), "scr", px=18)
        ui.make_button(self.buttons, (W - 42, vy, W - 8, vy + 30), "+", "#6c7380", lambda: self.volume(10), "scr",
                       px=18)
        self.vol_y = vy
        c.create_rectangle(52, vy + 12, W - 52, vy + 18, fill=CARD_ALT, outline="", tags="scr")
        self.vol_r = c.create_rectangle(52, vy + 12, 52, vy + 18, fill=INK, outline="", tags="scr")
        self.vol_t = ui.text(W / 2, vy + 4, "", 10, False, MUTED, "center", "scr")
        self.status_t = ui.text(W / 2, min(bottom - 10, vy + 46), "", 10, False, MUTED, "center", "scr")
        if ui.music.state == "playing":
            ui.music.toggle()                       # one sound at a time
        if self.start_tv():
            self.play(d.get("pos", 0.0))
        else:
            self.status(ui.tvout.error)
        self.refresh()

    def play(self, pos):
        hw = TV_HWDEC[self.hw]
        self.ui.tvout.play_video(self.path, pos, hw)
        self.status("On the TV · " + ("software decoding" if hw == "no" else "hardware decoding (%s)" % hw))

    def tv_changed(self):
        tv = self.ui.tvout
        if tv.stalled:
            if self.hw + 1 < len(TV_HWDEC):         # this decoder gives no picture: the next one
                self.hw += 1
                self.play(tv.pos)
            else:
                self.status("The video gets stuck on the TV")
        elif tv.error:
            self.status(tv.error)
        self.refresh()

    def refresh(self):
        c, tv = self.ui.c, self.ui.tvout
        dur, pos = tv.dur or 0.0, tv.pos
        x1, y1, x2, y2 = self.bar
        if self.seek_x is not None and dur:
            pos = dur * clamp((self.seek_x - x1) / float(x2 - x1), 0.0, 1.0)
        c.itemconfig(self.time_t, text="%s / %s" % (fmt_time(pos), fmt_time(dur) if dur else "–:––"))
        fx = x1 + (x2 - x1) * clamp(pos / dur, 0.0, 1.0) if dur else x1
        c.coords(self.fill_r, x1, y1 + 5, fx, y2 - 5)
        c.coords(self.knob, fx - 7, y1, fx + 7, y2)
        c.itemconfig(self.play_b.label, text="▶" if (tv.paused or tv.eof or not tv.running) else "❚❚")
        v, W = self.ui.tv_volume, self.ui.W
        c.coords(self.vol_r, 52, self.vol_y + 12, 52 + (W - 104) * v / 100.0, self.vol_y + 18)
        c.itemconfig(self.vol_t, text="Volume %d%%" % v)

    def toggle(self):
        tv = self.ui.tvout
        if not tv.running:
            if self.start_tv():
                self.play(tv.pos)
        elif tv.eof:                                 # at the end: from the start again
            tv.send("seek", 0, "absolute")
            tv.set("pause", False)
        else:
            tv.send("cycle", "pause")

    def skip(self, s):
        tv = self.ui.tvout
        tv.send("seek", s, "relative")
        tv.pos = clamp(tv.pos + s, 0.0, tv.dur or tv.pos + s)
        tv.moved_at = time.time()
        self.refresh()

    def volume(self, d):
        self.ui.tv_volume = int(clamp(self.ui.tv_volume + d, 0, 100))
        self.ui.tvout.set("volume", self.ui.tv_volume)
        self.ui.save_settings()
        self.refresh()

    def on_press(self, x, y):
        x1, y1, x2, y2 = self.bar
        if x1 - 8 <= x <= x2 + 8 and y1 - 10 <= y <= y2 + 10 and self.ui.tvout.dur:
            self.seek_x = x
            self.refresh()

    def on_motion(self, x, y):
        if self.seek_x is not None:
            self.seek_x = x
            self.refresh()

    def on_release(self, x, y):
        if self.seek_x is None:
            return
        x1, _, x2, _ = self.bar
        self.seek_x = None
        tv = self.ui.tvout
        if tv.dur:
            t = tv.dur * clamp((x - x1) / float(x2 - x1), 0.0, 1.0)
            tv.send("seek", t, "absolute")
            tv.pos, tv.moved_at = t, time.time()
        self.refresh()

    def show_here(self):
        ui = self.ui
        ui.tv_here.add(self.path)
        ui.video_resume = (self.path, ui.tvout.pos)
        ui.open_screen(VideoScreen)

    def back(self):
        self.ui.open_screen(GalleryScreen)


class TrackpadScreen(Screen):
    """The small screen as the trackpad of the desktop on the TV: drag to
    move the pointer (a quick drag goes further), tap to click, hold to
    right-click, the strip on the right scrolls. S2: the keyboard - it types
    on the TV."""
    title = "TV trackpad"
    STRIP = 34
    HOLD_MS = 600
    WHEEL = 18                                      # pixels of strip per scroll step

    def bar_actions(self):
        wide = self.ui.W >= 300
        return [("Right click" if wide else "Right", lambda: self.ui.tvdesk.click(3)),
                ("Drag lock" if wide else "Lock", self.toggle_lock)]

    def build(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        self.lock, self.mode, self.fired = False, None, False
        self.pad = (8, top + 8, W - 14 - self.STRIP, bottom - 8)
        self.strip = (W - 8 - self.STRIP, top + 8, W - 8, bottom - 8)
        x1, y1, x2, y2 = self.pad
        rrect(c, x1, y1, x2, y2, 12, fill=CARD, outline=CARD_LINE, width=1, tags="scr")
        for gx in range(int(x1) + 16, int(x2) - 8, 24):     # a faint dot grid
            for gy in range(int(y1) + 16, int(y2) - 8, 24):
                c.create_oval(gx - 1, gy - 1, gx + 1, gy + 1, fill=CARD_LINE, outline="", tags="scr")
        sx1, sy1, sx2, sy2 = self.strip
        rrect(c, sx1, sy1, sx2, sy2, 10, fill=CARD_ALT, outline=CARD_LINE, width=1, tags="scr")
        ui.text((sx1 + sx2) / 2.0, sy1 + 14, "▲", 11, True, MUTED, "center", "scr")
        ui.text((sx1 + sx2) / 2.0, sy2 - 14, "▼", 11, True, MUTED, "center", "scr")
        for k in range(int(sy1) + 30, int(sy2) - 28, 10):
            c.create_line(sx1 + 9, k, sx2 - 9, k, fill=CARD_LINE, tags="scr")
        self.msg = ui.text((x1 + x2) / 2.0, (y1 + y2) / 2.0, "", 12, False, MUTED, "center", "scr", justify="center")
        c.itemconfig(self.msg, width=x2 - x1 - 20)
        ui.origin = (ui.root.winfo_rootx(), ui.root.winfo_rooty())
        ui.keyboard.env = ui.tvdesk.env()           # the keyboard (S2) types on the TV
        ui.tvdesk.on_change = self.desk_changed
        self.desk_changed()

    def desk_changed(self):
        d = self.ui.tvdesk
        text = {"starting": "Starting the desktop on the TV…", "on": "Trackpad"}.get(
            d.state, d.error or "The desktop is not on the TV.\nTurn it on in Settings > TV.")
        self.ui.c.itemconfig(self.msg, text=text)

    def toggle_lock(self):
        self.lock = not self.lock
        self.ui.tvdesk.button(1, self.lock)         # held down: drag things around
        lbl = [b for b in self.buttons if b.cb == self.toggle_lock]
        if lbl:
            base = "Drag lock" if self.ui.W >= 300 else "Lock"
            self.ui.c.itemconfig(lbl[0].label, text=base + (" ✓" if self.lock else ""))

    def inside(self, r, x, y):
        return r[0] <= x <= r[2] and r[1] <= y <= r[3]

    def on_press(self, x, y):
        self.mode, self.fired = None, False
        if self.inside(self.strip, x, y):
            self.mode, self.acc, self.last = "scroll", 0.0, (x, y, time.time())
        elif self.inside(self.pad, x, y):
            self.mode, self.moved, self.rest = "pad", 0.0, [0.0, 0.0]
            self.last = (x, y, time.time())
            self.later(self.HOLD_MS, self.hold, "hold")

    def hold(self):
        if self.mode == "pad" and self.moved < DRAG_PX:
            self.fired = True
            self.ui.tvdesk.click(3)                 # held still: right click

    def on_motion(self, x, y):
        lx, ly, lt = getattr(self, "last", (x, y, time.time()))
        now = time.time()
        dx, dy = x - lx, y - ly
        self.last = (x, y, now)
        if self.mode == "scroll":
            self.acc += dy
            while abs(self.acc) >= self.WHEEL:
                step = 1 if self.acc > 0 else -1
                self.ui.tvdesk.click(5 if step > 0 else 4)      # down / up
                self.acc -= step * self.WHEEL
        elif self.mode == "pad":
            dist = math.hypot(dx, dy)
            self.moved += dist
            if self.moved >= DRAG_PX:
                self.cancel("hold")
            speed = dist / max(0.001, (now - lt) * 1000.0)      # px per ms
            gain = clamp(2.0 + 5.0 * speed, 2.0, 9.0)
            self.rest[0] += dx * gain
            self.rest[1] += dy * gain
            mx, my = int(self.rest[0]), int(self.rest[1])
            self.rest[0] -= mx
            self.rest[1] -= my
            self.ui.tvdesk.move(mx, my)

    def on_release(self, x, y):
        self.cancel("hold")
        if self.mode == "pad" and self.moved < DRAG_PX and not self.fired:
            if self.lock:                           # a tap ends a drag lock
                self.toggle_lock()
            else:
                self.ui.tvdesk.click(1)
        self.mode = None

    def close(self):
        if self.lock:
            self.ui.tvdesk.button(1, False)
        self.ui.keyboard.hide(refit=False)
        self.ui.keyboard.env = None
        self.ui.tvdesk.on_change = None


class GalleryScreen(Screen):
    """Pictures, drawings and videos as a grid of thumbnails; tap one to view it."""
    title = "Gallery"

    def build(self, top, bottom):
        ui, W = self.ui, self.ui.W
        self.top, self.bottom = top, bottom
        self.list = None
        self.cols = 3
        self.cw = (W - 8) / float(self.cols)
        self.tw, self.th = int(self.cw - 6), int((self.cw - 6) * 0.75)
        self.rh = self.th + 6
        if not have_pillow():
            ui.text(W / 2, (top + bottom) / 2, "The Gallery needs Pillow:\nsudo apt install python3-pil",
                    13, False, MUTED, "center", "scr", justify="center")
            return
        self.msg = ui.text(W / 2, (top + bottom) / 2, "Looking for pictures and videos…", 13, False, MUTED,
                           "center", "scr")
        self.list = ListView(ui, top, bottom, 0, self.rh, self.draw_row, self.tap_row, ui.gallery_scroll)
        if ui.pictures is not None:
            self.show()
        ui.run_bg(scan_pictures, self.scanned)

    def scanned(self, res):
        if isinstance(res, list):
            self.ui.pictures = res
        if self.ui.screen is self:
            self.show()

    def show(self):
        pics = self.ui.pictures or []
        self.ui.c.itemconfig(self.msg, text="" if pics else
                             "Nothing here yet.\nPhotos, drawings and videos in Pictures,\n"
                             "Videos, Desktop, Downloads or on USB show here.")
        self.ui.c.itemconfig(self.msg, justify="center")
        self.list.set_count((len(pics) + self.cols - 1) // self.cols)

    def draw_row(self, i, y, pressed):
        ui, c = self.ui, self.ui.c
        pics = ui.pictures or []
        for col in range(self.cols):
            k = i * self.cols + col
            if k >= len(pics):
                break
            x = 4 + col * self.cw + 3
            img = ui.thumbs.get(pics[k])
            if img is not None:
                c.create_image(x + self.tw / 2.0, y + 3 + self.th / 2.0, image=img, tags=("scr", "list"))
            else:
                c.create_rectangle(x, y + 3, x + self.tw, y + 3 + self.th, fill=CARD_ALT, outline=CARD_LINE,
                                   tags=("scr", "list"))
                ui.want_thumb(pics[k], self.tw, self.th)
            if is_video(pics[k]):                      # a play badge on videos
                bx, by = x + self.tw - 14, y + 3 + self.th - 12
                c.create_oval(bx - 10, by - 10, bx + 10, by + 10, fill="#000000", outline="#ffffff", width=1,
                              tags=("scr", "list"))
                c.create_polygon(bx - 3, by - 6, bx - 3, by + 6, bx + 6, by, fill="#ffffff", outline="",
                                 tags=("scr", "list"))
            if pressed and col == self.press_col:
                c.create_rectangle(x, y + 3, x + self.tw, y + 3 + self.th, outline=ACCENT, width=3,
                                   tags=("scr", "list"))

    @property
    def press_col(self):
        return int(clamp((self.list.last_x - 4) // self.cw, 0, self.cols - 1))

    def tap_row(self, i):
        k = i * self.cols + self.press_col
        if k < len(self.ui.pictures or []):
            self.ui.gallery_index = k
            self.ui.gallery_scroll = self.list.scroll
            self.list = None
            self.ui.open_screen(VideoScreen if is_video(self.ui.pictures[k]) else PhotoScreen)

    def thumbs_ready(self):
        if self.list is not None:
            self.list.redraw()

    def close(self):
        if self.list is not None:
            self.ui.gallery_scroll = self.list.scroll

    def on_press(self, x, y):
        if self.list is not None:
            self.list.press(x, y)

    def on_motion(self, x, y):
        if self.list is not None:
            self.list.motion(x, y)

    def on_release(self, x, y):
        if self.list is not None:
            self.list.release(x, y)


class PhotoScreen(Screen):
    """One picture, as big as the screen allows. Swipe for the next one; tap to
    show or hide the buttons (Back, ◀ ▶, Wallpaper)."""
    title = "Photo"
    chrome = False

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.create_rectangle(0, 0, W, H, fill="#000000", outline="", tags="scr")
        self.pics = ui.pictures or []
        self.k = int(clamp(ui.gallery_index, 0, max(0, len(self.pics) - 1)))
        self.img = None
        self.p0 = None
        self.loading = ui.text(W / 2, H / 2, "Loading…", 12, False, "#9aa0ac", "center", "scr")
        self.load()
        self.draw_bars()

    def load(self):
        ui = self.ui
        if not self.pics:
            return
        path, W, H = self.pics[self.k], ui.W, ui.H

        def work():
            im = open_picture(path, (W * 2, H * 2))
            im.thumbnail((W, H))                       # fit inside the screen
            return png_b64(im)

        def done(res):
            if ui.screen is not self or self.pics[self.k] != path:
                return
            ui.c.delete("photo")
            if isinstance(res, str):
                self.img = tk.PhotoImage(master=ui.root, data=res)
                ui.c.create_image(ui.W / 2, ui.H / 2, image=self.img, tags=("scr", "photo"))
                ui.c.itemconfig(self.loading, text="")
            else:
                ui.c.itemconfig(self.loading, text="Cannot open this picture")
            ui.c.tag_raise("bar")
        ui.c.itemconfig(self.loading, text="Loading…")
        ui.run_bg(work, done)

    def draw_bars(self):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.delete("bar")
        self.buttons = []
        if not self.ui.photo_bars or not self.pics:
            if not self.pics:
                ui.make_button(self.buttons, (4, 4, 70, 30), "✕ Back", ACCENT, self.back, ("scr", "bar"), px=11)
            return
        tag = ("scr", "bar")
        c.create_rectangle(0, 0, W, 34, fill=BAR, outline="", tags=tag)
        c.create_rectangle(0, H - 38, W, H, fill=BAR, outline="", tags=tag)
        ui.make_button(self.buttons, (4, 4, 70, 30), "✕ Back", ACCENT, self.back, tag, px=11)
        name = os.path.basename(self.pics[self.k])
        ui.text(W - 8, 17, ui.fit("%s  %d/%d" % (name, self.k + 1, len(self.pics)), 11, False, W - 90),
                11, False, MUTED, "e", tag)
        bw = (W - 16) / 4.0
        ui.make_button(self.buttons, (4, H - 34, 4 + bw, H - 4), "◀", "#6c7380", lambda: self.step(-1), tag, px=14)
        ui.make_button(self.buttons, (8 + bw, H - 34, 8 + 2 * bw, H - 4), "▶", "#6c7380", lambda: self.step(1),
                       tag, px=14)
        ui.make_button(self.buttons, (12 + 2 * bw, H - 34, W - 4, H - 4), "Wallpaper", ACCENT, self.wallpaper,
                       tag, px=12)

    def back(self):
        self.ui.open_screen(GalleryScreen)

    def step(self, d):
        if self.pics:
            k = self.k
            for _ in range(len(self.pics)):          # the next picture (videos open from the grid)
                k = (k + d) % len(self.pics)
                if not is_video(self.pics[k]):
                    break
            self.k = k
            self.ui.gallery_index = self.k
            self.ui.c.delete("photo")
            self.load()
            self.draw_bars()

    def wallpaper(self):
        self.ui.gallery_index = self.k
        self.ui.open_screen(CropScreen)

    def on_bar_button(self, x, y):
        return any(b.rect[0] <= x <= b.rect[2] and b.rect[1] <= y <= b.rect[3] for b in self.buttons)

    def on_press(self, x, y):
        self.p0 = None if self.on_bar_button(x, y) else (x, y)

    def on_release(self, x, y):
        if self.p0 is None:
            return
        dx, dy = x - self.p0[0], y - self.p0[1]
        self.p0 = None
        if abs(dx) > 40 and abs(dx) > abs(dy):        # swipe: next / previous picture
            self.step(-1 if dx > 0 else 1)
        elif abs(dx) < DRAG_PX and abs(dy) < DRAG_PX:  # tap: buttons on / off
            self.ui.photo_bars = not self.ui.photo_bars
            self.draw_bars()


def build_wallpaper(im, box, W, H):
    """The home wallpaper (W x H) from a picture and the frame chosen for the
    icon area (box: fractions of the picture). The frame fills the icon area;
    the bars get the picture just above and below it (the home menu shows them
    see-through). Where the picture ends, its edge row is stretched to fill."""
    from PIL import Image
    iw, ih = im.size
    x1, y1, x2, y2 = box[0] * iw, box[1] * ih, box[2] * iw, box[3] * ih
    ch = H - SB - BB
    k = (y2 - y1) / float(ch)                       # picture pixels per screen pixel
    out = Image.new("RGB", (W, H))
    out.paste(im.crop((int(x1), int(y1), int(x2), int(y2))).resize((W, ch), Image.LANCZOS), (0, SB))
    # above the frame -> under the top bar
    top = max(0.0, y1 - SB * k)
    have = min(SB, int(round((y1 - top) / k)))
    if have > 0:
        out.paste(im.crop((int(x1), int(top), int(x2), int(y1))).resize((W, have), Image.LANCZOS), (0, SB - have))
    if have < SB:
        out.paste(out.crop((0, SB - have, W, SB - have + 1)).resize((W, SB - have)), (0, 0))
    # below the frame -> under the bottom bar
    bot = min(float(ih), y2 + BB * k)
    have = min(BB, int(round((bot - y2) / k)))
    if have > 0:
        out.paste(im.crop((int(x1), int(y2), int(x2), int(bot))).resize((W, have), Image.LANCZOS), (0, H - BB))
    if have < BB:
        edge = H - BB + have - 1
        out.paste(out.crop((0, edge, W, edge + 1)).resize((W, BB - have)), (0, edge + 1))
    return out


class CropScreen(Screen):
    """Pick the part of a picture that goes behind the home menu's icons: drag
    to move the frame, − and + to zoom. The frame has the shape of the icon
    area; the dashed bands above and below show the extra picture that is seen
    through the top and bottom bars."""
    title = "Wallpaper"
    chrome = False
    BAR_H = 38

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        c.create_rectangle(0, 0, W, H, fill="#000000", outline="", tags="scr")
        self.path = (ui.pictures or [None])[int(ui.gallery_index)] if ui.pictures else None
        self.ready = False
        self.drag = None
        self.msg = ui.text(W / 2, (H - self.BAR_H) / 2, "Loading…", 12, False, "#9aa0ac", "center", "scr")
        c.create_rectangle(0, H - self.BAR_H, W, H, fill=BAR, outline="", tags="scr")
        bw = (W - 20) / 4.0
        for i, (label, color, cb) in enumerate((("Cancel", "#8a909c", self.cancel), ("−", "#6c7380", lambda: self.zoom(1.2)),
                                                ("+", "#6c7380", lambda: self.zoom(1 / 1.2)), ("Apply", ACCENT, self.apply))):
            x1 = 4 + i * (bw + 4)
            ui.make_button(self.buttons, (x1, H - self.BAR_H + 4, x1 + bw, H - 4), label, color, cb, "scr",
                           px=16 if len(label) == 1 else 12)
        if self.path is None:
            ui.c.itemconfig(self.msg, text="No picture")
            return
        path, aw, ah = self.path, W, H - self.BAR_H

        def work():
            im = open_picture(path, (aw * 2, ah * 2))
            full = im.size
            im.thumbnail((aw, ah))
            return full, im.size, png_b64(im)
        ui.run_bg(work, self.loaded)

    def loaded(self, res):
        ui, W, H = self.ui, self.ui.W, self.ui.H
        if ui.screen is not self:
            return
        if not isinstance(res, tuple):
            ui.c.itemconfig(self.msg, text="Cannot open this picture")
            return
        (fw, fh), (pw, ph), data = res
        self.img = tk.PhotoImage(master=ui.root, data=data)
        self.pw, self.ph = pw, ph
        self.ox, self.oy = (W - pw) / 2.0, (H - self.BAR_H - ph) / 2.0
        ui.c.create_image(self.ox, self.oy, image=self.img, anchor="nw", tags="scr")
        ui.c.itemconfig(self.msg, text="")
        # frame in preview pixels, shaped like the icon area; z = 1 is the biggest that fits
        self.aspect = W / float(H - SB - BB)
        self.maxw = min(pw, ph * self.aspect)
        self.z = 1.0
        self.cx, self.cy = pw / 2.0, ph / 2.0
        self.ready = True
        self.draw_frame()

    def frame(self):
        w = self.maxw * self.z
        h = w / self.aspect
        self.cx = clamp(self.cx, w / 2.0, self.pw - w / 2.0)
        self.cy = clamp(self.cy, h / 2.0, self.ph - h / 2.0)
        return self.cx - w / 2.0, self.cy - h / 2.0, self.cx + w / 2.0, self.cy + h / 2.0

    def draw_frame(self):
        c, W, H = self.ui.c, self.ui.W, self.ui.H
        c.delete("frame")
        x1, y1, x2, y2 = self.frame()
        X1, Y1, X2, Y2 = self.ox + x1, self.oy + y1, self.ox + x2, self.oy + y2
        tag = ("scr", "frame")
        for box in ((0, 0, W, Y1), (0, Y2, W, H - self.BAR_H), (0, Y1, X1, Y2), (X2, Y1, W, Y2)):
            if box[2] > box[0] and box[3] > box[1]:      # dim what is left out
                c.create_rectangle(*box, fill="#000000", stipple="gray50", outline="", tags=tag)
        # the picture above / below the frame shows through the see-through bars
        k = (Y2 - Y1) / float(H - SB - BB)
        c.create_rectangle(X1, Y1 - SB * k, X2, Y1, outline="#ffffff", dash=(4, 3), tags=tag)
        c.create_rectangle(X1, Y2, X2, Y2 + BB * k, outline="#ffffff", dash=(4, 3), tags=tag)
        c.create_rectangle(X1, Y1, X2, Y2, outline="#ffffff", width=2, tags=tag)

    def zoom(self, k):
        if self.ready:
            self.z = clamp(self.z * k, 0.2, 1.0)
            self.draw_frame()

    def on_press(self, x, y):
        if self.ready and y < self.ui.H - self.BAR_H:
            self.drag = (x, y, self.cx, self.cy)

    def on_motion(self, x, y):
        if self.drag is not None:
            x0, y0, cx, cy = self.drag
            self.cx, self.cy = cx + (x - x0), cy + (y - y0)
            self.draw_frame()

    def on_release(self, x, y):
        self.drag = None

    def cancel(self):
        self.ui.open_screen(PhotoScreen)

    def apply(self):
        if not self.ready:
            return
        ui = self.ui
        x1, y1, x2, y2 = self.frame()
        box = (x1 / self.pw, y1 / self.ph, x2 / self.pw, y2 / self.ph)   # as fractions of the picture
        path, W, H = self.path, ui.W, ui.H

        def work():
            return build_wallpaper(open_picture(path, (W * 4, H * 4)), box, W, H)

        def done(im):
            if isinstance(im, Exception):
                ui.toast("Could not make the wallpaper", 3000)
                return
            here = ui.screen is self
            ui.set_wallpaper(im)                       # (rebuilds the home menu)
            if here:
                ui.close_screen()
            ui.toast("Wallpaper set")
        ui.toast("Making the wallpaper…", 10000)
        ui.run_bg(work, done)


# ===================================================================== games
class Game2048:
    """Rules of 2048: slide tiles, equal tiles merge once per move."""
    SIZE = 4

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.reset()

    def reset(self):
        self.grid = [[0] * self.SIZE for _ in range(self.SIZE)]
        self.score = 0
        self.won = False                # reached 2048 (you may keep playing)
        self.new = None
        self.add()
        self.add()

    def add(self):
        empty = [(r, c) for r in range(self.SIZE) for c in range(self.SIZE) if not self.grid[r][c]]
        if not empty:
            return None
        r, c = self.rng.choice(empty)
        self.grid[r][c] = 4 if self.rng.random() < 0.1 else 2
        self.new = (r, c)
        return r, c

    @staticmethod
    def slide(line):
        """Push a row to the start, merging pairs: [2,2,2,0] -> [4,2,0,0], 4 points."""
        vals = [v for v in line if v]
        out, pts, i = [], 0, 0
        while i < len(vals):
            if i + 1 < len(vals) and vals[i] == vals[i + 1]:
                out.append(vals[i] * 2)
                pts += vals[i] * 2
                i += 2
            else:
                out.append(vals[i])
                i += 1
        return out + [0] * (len(line) - len(out)), pts

    def move(self, d):
        """d: "left" / "right" / "up" / "down". Returns True if anything moved."""
        n, g = self.SIZE, self.grid
        changed, gained = False, 0
        for k in range(n):
            line = list(g[k]) if d in ("left", "right") else [g[r][k] for r in range(n)]
            if d in ("right", "down"):
                line.reverse()
            new, pts = self.slide(line)
            if d in ("right", "down"):
                new.reverse()
            old = list(g[k]) if d in ("left", "right") else [g[r][k] for r in range(n)]
            if new != old:
                changed = True
                if d in ("left", "right"):
                    g[k] = new
                else:
                    for r in range(n):
                        g[r][k] = new[r]
            gained += pts
        if changed:
            self.score += gained
            self.add()
            if any(v >= 2048 for row in g for v in row):
                self.won = True
        return changed

    def can_move(self):
        g, n = self.grid, self.SIZE
        for r in range(n):
            for c in range(n):
                if not g[r][c] or (c + 1 < n and g[r][c] == g[r][c + 1]) or (r + 1 < n and g[r][c] == g[r + 1][c]):
                    return True
        return False


class Minefield:
    """Minesweeper rules. The mines are placed on the first tap, never under or
    next to it, so the first tap always opens an area."""

    def __init__(self, cols, rows, mines, rng=None):
        self.cols, self.rows, self.n_mines = cols, rows, mines
        self.rng = rng or random.Random()
        self.reset()

    def reset(self):
        self.mines, self.open, self.flags = set(), set(), set()
        self.started = self.over = self.won = False
        self.boom = None
        self.t0 = self.t1 = None

    def neighbours(self, c, r):
        return [(c + dc, r + dr) for dc in (-1, 0, 1) for dr in (-1, 0, 1)
                if (dc or dr) and 0 <= c + dc < self.cols and 0 <= r + dr < self.rows]

    def count(self, c, r):
        return sum(1 for p in self.neighbours(c, r) if p in self.mines)

    def place(self, c, r):
        keep_free = {(c, r)} | set(self.neighbours(c, r))
        cells = [(x, y) for x in range(self.cols) for y in range(self.rows) if (x, y) not in keep_free]
        if len(cells) < self.n_mines:                      # tiny board: only the tap itself is safe
            cells = [(x, y) for x in range(self.cols) for y in range(self.rows) if (x, y) != (c, r)]
        self.mines = set(self.rng.sample(cells, min(self.n_mines, len(cells))))
        self.started, self.t0 = True, time.time()

    def elapsed(self):
        if not self.t0:
            return 0
        return int((self.t1 or time.time()) - self.t0)

    def reveal(self, c, r):
        if self.over or (c, r) in self.flags or (c, r) in self.open:
            return
        if not self.started:
            self.place(c, r)
        if (c, r) in self.mines:
            self.over, self.boom, self.t1 = True, (c, r), time.time()
            return
        todo = [(c, r)]
        while todo:                                         # open the whole empty area
            p = todo.pop()
            if p in self.open or p in self.flags:
                continue
            self.open.add(p)
            if self.count(*p) == 0:
                todo.extend(q for q in self.neighbours(*p) if q not in self.open)
        if len(self.open) == self.cols * self.rows - len(self.mines):
            self.over, self.won, self.t1 = True, True, time.time()
            self.flags = set(self.mines)

    def chord(self, c, r):
        """Tap an open number whose mines are all flagged: open the rest around it."""
        if (c, r) not in self.open or self.over:
            return
        around = self.neighbours(c, r)
        if sum(1 for p in around if p in self.flags) == self.count(c, r):
            for p in around:
                if p not in self.flags:
                    self.reveal(*p)

    def toggle_flag(self, c, r):
        if not self.over and (c, r) not in self.open:
            self.flags ^= {(c, r)}


class SnakeGame:
    """Snake on a grid: eat to grow, walls and your own body end the game."""

    def __init__(self, cols, rows, rng=None):
        self.cols, self.rows = cols, rows
        self.rng = rng or random.Random()
        self.reset()

    def reset(self):
        cx, cy = self.cols // 2, self.rows // 2
        self.body = collections.deque([(cx - i, cy) for i in range(3)])     # head first
        self.dir, self.turns = (1, 0), []
        self.score, self.over, self.started = 0, False, False
        self.food = None
        self.place_food()

    def place_food(self):
        free = [(x, y) for x in range(self.cols) for y in range(self.rows) if (x, y) not in self.body]
        self.food = self.rng.choice(free) if free else None

    def turn(self, d):
        """Queue a turn (two at most, so quick double turns work); reversing is ignored."""
        last = self.turns[-1] if self.turns else self.dir
        if d != last and d != (-last[0], -last[1]) and len(self.turns) < 2:
            self.turns.append(d)
        self.started = True

    def step(self):
        if self.over or not self.started:
            return
        if self.turns:
            self.dir = self.turns.pop(0)
        hx, hy = self.body[0]
        head = (hx + self.dir[0], hy + self.dir[1])
        eating = head == self.food
        tail_moves = not eating
        hits_body = head in self.body and not (tail_moves and head == self.body[-1])
        if not (0 <= head[0] < self.cols and 0 <= head[1] < self.rows) or hits_body:
            self.over = True
            return
        self.body.appendleft(head)
        if eating:
            self.score += 1
            self.place_food()
            if self.food is None:                           # the board is full: won
                self.over = True
        else:
            self.body.pop()

    def interval(self):
        return max(65, 150 - self.score * 4)


class FlappyGame:
    """A bird that falls; a tap flaps it up; pipes scroll in from the right.
    Sizes follow the play area so it works in both screen orientations."""
    GRAVITY, FLAP, SPEED = 980.0, -300.0, 90.0          # px/s², px/s, px/s

    def __init__(self, w, h, rng=None):
        self.w, self.h = w, h
        self.rng = rng or random.Random()
        self.ground = h - 24
        self.r = 8                                       # bird radius
        self.bx = w * 0.3
        self.pipe_w = 30
        self.gap = max(70, int(h * 0.34))
        self.spacing = max(130, int(w * 0.5))
        self.reset()

    def reset(self):
        self.y, self.vy = self.h * 0.42, 0.0
        self.pipes = []                                  # [x, gap top, scored]
        self.score = 0
        self.started = self.over = False
        self.t = 0.0

    def flap(self):
        if self.over:
            return
        self.started = True
        self.vy = self.FLAP

    def new_pipe(self, x):
        top = self.rng.uniform(24, self.ground - self.gap - 24)
        self.pipes.append([x, top, False])

    def step(self, dt):
        self.t += dt
        if self.over:
            if self.y < self.ground - self.r:             # fall to the ground
                self.vy += self.GRAVITY * dt
                self.y = min(self.ground - self.r, self.y + self.vy * dt)
            return
        if not self.started:                             # hover until the first tap
            self.y = self.h * 0.42 + 4 * math.sin(self.t * 4)
            return
        self.vy += self.GRAVITY * dt
        self.y += self.vy * dt
        if self.y < self.r:                              # the sky is a ceiling
            self.y, self.vy = self.r, 0.0
        if not self.pipes or self.pipes[-1][0] < self.w - self.spacing:
            self.new_pipe(self.w + 10)
        for p in self.pipes:
            p[0] -= self.SPEED * dt
            if not p[2] and p[0] + self.pipe_w < self.bx - self.r:
                p[2] = True
                self.score += 1
        self.pipes = [p for p in self.pipes if p[0] + self.pipe_w > -5]
        if self.y + self.r >= self.ground or self.hits_pipe():
            self.over = True

    def hits_pipe(self):
        r = self.r - 1                                   # a little forgiving
        for x, top, _ in self.pipes:
            if x - r < self.bx < x + self.pipe_w + r:
                # circle against the two pipe rectangles (above and below the gap)
                for y1, y2 in ((-1000, top), (top + self.gap, self.ground)):
                    nx = clamp(self.bx, x, x + self.pipe_w)
                    ny = clamp(self.y, y1, y2)
                    if (self.bx - nx) ** 2 + (self.y - ny) ** 2 < r * r:
                        return True
        return False


class G2048Screen(Screen):
    """2048: swipe to slide the tiles; equal tiles merge."""
    title = "2048"
    COLORS = {0: None, 2: "#eee4da", 4: "#ede0c8", 8: "#f2b179", 16: "#f59563", 32: "#f67c5f", 64: "#f65e3b",
              128: "#edcf72", 256: "#edcc61", 512: "#edc850", 1024: "#edc53f", 2048: "#edc22e"}

    def bar_actions(self):
        return [("New game", self.new_game)]

    def build(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        self.g = ui.games.get("2048")
        if self.g is None:
            self.g = ui.games["2048"] = Game2048()
        portrait = ui.W < ui.H
        bs = int(min(bottom - top - (56 if portrait else 8), W - (16 if portrait else 120)))
        self.bx = (W - bs) // 2 if portrait else 8
        self.by = top + 4
        gap = 4
        self.cell = (bs - 5 * gap) / 4.0
        rrect(c, self.bx, self.by, self.bx + bs, self.by + bs, 8, fill="#bbada0", outline="", tags="scr")
        self.tiles = []
        for r in range(4):
            row = []
            for col in range(4):
                x1 = self.bx + gap + col * (self.cell + gap)
                y1 = self.by + gap + r * (self.cell + gap)
                body = rrect(c, x1, y1, x1 + self.cell, y1 + self.cell, 5, fill="#cdc1b4", outline="", tags="scr")
                txt = c.create_text(x1 + self.cell / 2, y1 + self.cell / 2, text="", tags="scr")
                row.append((body, txt))
            self.tiles.append(row)
        if portrait:
            px, py = W / 2.0, self.by + bs + 14
            self.score_t = ui.text(px - 50, py, "", 12, True, INK, "center", "scr")
            self.best_t = ui.text(px + 50, py, "", 12, True, MUTED, "center", "scr")
            self.msg = ui.text(px, py + 22, "", 11, False, MUTED, "center", "scr")
        else:
            px = self.bx + bs + (W - self.bx - bs) / 2.0
            ui.text(px, top + 18, "SCORE", 10, True, MUTED, "center", "scr")
            self.score_t = ui.text(px, top + 36, "", 16, True, INK, "center", "scr")
            ui.text(px, top + 64, "BEST", 10, True, MUTED, "center", "scr")
            self.best_t = ui.text(px, top + 82, "", 14, True, INK, "center", "scr")
            self.msg = ui.text(px, top + 128, "", 11, False, MUTED, "center", "scr",
                               width=W - self.bx - bs - 12, justify="center")
        self.p0 = None
        self.render()

    def render(self):
        ui, c, g = self.ui, self.ui.c, self.g
        for r in range(4):
            for col in range(4):
                v = g.grid[r][col]
                body, txt = self.tiles[r][col]
                fill = self.COLORS.get(v, "#3c3a32") if v else "#cdc1b4"
                if g.new == (r, col) and v:
                    fill = shade(fill, 0.25)               # the tile that just appeared
                c.itemconfig(body, fill=fill)
                digits = len(str(v)) if v else 1
                px = int(self.cell * (0.5 if digits <= 2 else 0.4 if digits == 3 else 0.3))
                c.itemconfig(txt, text=str(v) if v else "", font=ui.font(px, True),
                             fill="#776e65" if v in (2, 4) else "#f9f6f2")
        best = max(ui.best("2048"), g.score)
        c.itemconfig(self.score_t, text=("Score %d" % g.score) if ui.W < ui.H else str(g.score))
        c.itemconfig(self.best_t, text=("Best %d" % best) if ui.W < ui.H else str(best))
        if not g.can_move():
            msg = "No moves left!\nTap New game"
        elif g.won:
            msg = "2048! Keep going"
        else:
            msg = "Swipe to move"
        c.itemconfig(self.msg, text=msg)

    def new_game(self):
        self.g.reset()
        self.render()

    def on_press(self, x, y):
        self.p0 = (x, y)

    def on_release(self, x, y):
        if self.p0 is None:
            return
        dx, dy = x - self.p0[0], y - self.p0[1]
        self.p0 = None
        if max(abs(dx), abs(dy)) < 20:
            return
        d = ("right" if dx > 0 else "left") if abs(dx) > abs(dy) else ("down" if dy > 0 else "up")
        if self.g.move(d):
            self.ui.set_best("2048", self.g.score)
            self.render()


class MinesScreen(Screen):
    """Minesweeper. Tap opens, hold (or Flag mode) flags, tapping an open number
    whose mines are flagged opens the rest around it."""
    title = "Minesweeper"
    NUM = {1: "#2f7fd8", 2: "#3a9e4f", 3: "#d9534f", 4: "#5b3fae", 5: "#a0522d", 6: "#1f9fae", 7: "#333333",
           8: "#777777"}

    def bar_actions(self):
        return [("Flag: on" if self.ui.games.get("mines_flag") else "Flag: off", self.toggle_flag_mode),
                ("New", self.new_game)]

    def build(self, top, bottom):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        cs = 20
        cols, rows = int((W - 4) // cs), int((bottom - top - 4) // cs)
        mines = int(round(cols * rows * 0.15))
        f = ui.games.get("mines")
        if f is None or (f.cols, f.rows) != (cols, rows):
            f = ui.games["mines"] = Minefield(cols, rows, mines)
        self.f, self.cs = f, cs
        self.ox = (W - cols * cs) / 2.0
        self.oy = top + (bottom - top - rows * cs) / 2.0
        self.cells = {}
        for x in range(cols):
            for y in range(rows):
                x1, y1 = self.ox + x * cs, self.oy + y * cs
                self.cells[(x, y)] = (c.create_rectangle(x1, y1, x1 + cs - 1, y1 + cs - 1, outline=CARD_LINE, tags="scr"),
                                      c.create_text(x1 + cs / 2.0, y1 + cs / 2.0, text="", font=ui.font(12, True),
                                                    tags="scr"))
        chrome = ("scr", "chrome")
        self.info = ui.text(8, SB / 2, "", 11, True, MUTED, "w", chrome)
        self.held = None
        self.render()

    def render(self):
        c, f = self.ui.c, self.f
        for (x, y), (rect, txt) in self.cells.items():
            p = (x, y)
            if p in f.open:
                n = f.count(x, y)
                c.itemconfig(rect, fill=BG)
                c.itemconfig(txt, text=str(n) if n else "", fill=self.NUM.get(n, INK))
            elif f.over and p in f.mines and not f.won:
                c.itemconfig(rect, fill="#d9534f" if p == f.boom else CARD_ALT)
                c.itemconfig(txt, text="✹", fill="#ffffff" if p == f.boom else INK)
            elif p in f.flags:
                c.itemconfig(rect, fill=CARD)
                c.itemconfig(txt, text="⚑", fill="#d9534f")
            else:
                c.itemconfig(rect, fill=CARD)
                c.itemconfig(txt, text="")
        self.show_info()

    def show_info(self):
        f = self.f
        left = len(f.mines or range(f.n_mines)) - len(f.flags)
        t = f.elapsed()
        self.ui.c.itemconfig(self.info, text="⚑%d  %d:%02d" % (left, t // 60, t % 60))
        if self.ui.screen_title is not None:            # the outcome goes in the title
            self.ui.c.itemconfig(self.ui.screen_title, text="✓ Cleared!" if f.won else "✹ Boom!" if f.over
                                 else self.title)

    def tick(self):
        if self.f.started and not self.f.over:
            self.show_info()

    def cell_at(self, x, y):
        cx, cy = int((x - self.ox) // self.cs), int((y - self.oy) // self.cs)
        return (cx, cy) if 0 <= cx < self.f.cols and 0 <= cy < self.f.rows else None

    def toggle_flag_mode(self):
        self.ui.games["mines_flag"] = not self.ui.games.get("mines_flag")
        self.ui.open_screen(MinesScreen)

    def new_game(self):
        self.f.reset()
        self.render()

    def finish(self):
        f = self.f
        if f.won and (not self.ui.best("mines") or f.elapsed() < self.ui.best("mines")):
            self.ui.set_best("mines", f.elapsed(), lower=True)
            self.ui.toast("New best time: %d:%02d" % (f.elapsed() // 60, f.elapsed() % 60))

    def on_press(self, x, y):
        self.held = self.cell_at(x, y)
        if self.held is not None and self.held not in self.f.open:
            p = self.held
            self.later(450, lambda: self.long_press(p), "hold")

    def long_press(self, p):
        if self.held == p:
            self.held = None                                 # the release must not open it
            self.f.toggle_flag(*p)
            self.render()

    def on_motion(self, x, y):
        if self.held is not None and self.cell_at(x, y) != self.held:
            self.held = None
            self.cancel("hold")

    def on_release(self, x, y):
        self.cancel("hold")
        p, self.held = self.held, None
        if p is None:
            return
        f = self.f
        if p in f.open:
            f.chord(*p)
        elif self.ui.games.get("mines_flag"):
            f.toggle_flag(*p)
        else:
            f.reveal(*p)
        self.render()
        if f.over:
            self.finish()


class SnakeScreen(Screen):
    """Snake: swipe (or tap beside the head) to turn."""
    title = "Snake"
    chrome = False
    CS = 12

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        self.top = 26
        cols, rows = W // self.CS, (H - self.top) // self.CS
        g = ui.games.get("snake")
        if g is None or (g.cols, g.rows) != (cols, rows):
            g = ui.games["snake"] = SnakeGame(cols, rows)
        self.g = g
        self.ox = (W - cols * self.CS) / 2.0
        c.create_rectangle(0, 0, W, H, fill="#1b2a1f" if ui.dark else "#cfe8c4", outline="", tags="scr")
        c.create_rectangle(self.ox, self.top, self.ox + cols * self.CS, self.top + rows * self.CS,
                           fill="#22362a" if ui.dark else "#b9dcae", outline="", tags="scr")
        c.create_rectangle(0, 0, W, self.top - 2, fill=BAR, outline="", tags="scr")
        ui.make_button(self.buttons, (3, 3, 63, self.top - 5), "✕ Back", ACCENT, ui.close_screen, "scr", px=11, r=6)
        self.score_t = ui.text(W - 8, self.top / 2 - 1, "", 12, True, INK, "e", "scr")
        self.msg = ui.text(W / 2, H / 2, "", 14, True, "#1b2a1f" if not ui.dark else "#e4f2dd", "center", "scr",
                           width=W - 40, justify="center")
        self.food = c.create_oval(0, 0, 1, 1, fill="#e05252", outline="", tags="scr")
        self.parts = collections.deque()
        self.p0 = None
        self.render(full=True)
        self.loop()

    def xy(self, p):
        return self.ox + p[0] * self.CS, self.top + p[1] * self.CS

    def render(self, full=False):
        c, g, s = self.ui.c, self.g, self.CS
        if full or len(self.parts) != len(g.body):
            for item in self.parts:
                c.delete(item)
            self.parts = collections.deque(
                c.create_rectangle(0, 0, 1, 1, outline="", tags="scr") for _ in g.body)
        for i, (item, p) in enumerate(zip(self.parts, g.body)):
            x, y = self.xy(p)
            c.coords(item, x + 1, y + 1, x + s - 1, y + s - 1)
            c.itemconfig(item, fill="#2e7d32" if i == 0 else "#43a047")
        if g.food is not None:
            x, y = self.xy(g.food)
            c.coords(self.food, x + 2, y + 2, x + s - 2, y + s - 2)
        best = max(self.ui.best("snake"), g.score)
        c.itemconfig(self.score_t, text="Score %d   Best %d" % (g.score, best))
        c.itemconfig(self.msg, text="Game over - tap to play again" if g.over else
                     "" if g.started else "Swipe to start")
        c.tag_raise(self.msg)

    def loop(self):
        g = self.g
        if g.started and not g.over:
            g.step()
            if g.over:
                self.ui.set_best("snake", g.score)
            self.render()
        self.later(g.interval(), self.loop, "loop")

    def on_press(self, x, y):
        if y < self.top:
            self.p0 = None                                   # the Back button
            return
        self.p0 = (x, y)

    def on_release(self, x, y):
        if self.p0 is None:
            return
        g = self.g
        x0, y0 = self.p0
        self.p0 = None
        if g.over:
            g.reset()
            self.render(full=True)
            return
        dx, dy = x - x0, y - y0
        if max(abs(dx), abs(dy)) >= 16:                      # a swipe
            d = ((1 if dx > 0 else -1), 0) if abs(dx) > abs(dy) else (0, (1 if dy > 0 else -1))
        else:                                                # a tap: turn towards it
            hx, hy = self.xy(g.body[0])
            hx, hy = hx + self.CS / 2.0, hy + self.CS / 2.0
            if g.dir[0]:                                     # moving sideways: go up / down
                d = (0, 1 if y > hy else -1)
            else:
                d = (1 if x > hx else -1, 0)
            if not g.started:
                d = (1, 0) if x > hx else (-1, 0) if abs(x - hx) > abs(y - hy) else d
        g.turn(d)
        self.render()


class FlappyScreen(Screen):
    """Tap to flap through the gaps."""
    title = "Flappy"
    chrome = False
    DT = 1 / 60.0

    def build(self, top, bottom):
        ui, c, W, H = self.ui, self.ui.c, self.ui.W, self.ui.H
        g = ui.games.get("flappy")
        if g is None or (g.w, g.h) != (W, H):
            g = ui.games["flappy"] = FlappyGame(W, H)
        if g.over:
            g.reset()
        self.g = g
        sky = "#1d2a44" if ui.dark else "#7ecbff"
        c.create_rectangle(0, 0, W, H, fill=sky, outline="", tags="scr")
        for i in range(4):                                   # a few clouds
            cx, cy = (i * 97 + 40) % W, 30 + (i * 53) % max(1, int(H * 0.4))
            c.create_oval(cx - 26, cy - 9, cx + 26, cy + 9, fill=shade(sky, 0.25), outline="", tags="scr")
        self.pipe_items = []
        c.create_rectangle(0, g.ground, W, H, fill="#d8b46a", outline="", tags="scr")
        c.create_line(0, g.ground, W, g.ground, fill="#7a5b26", width=2, tags="scr")
        self.bird = [c.create_oval(0, 0, 1, 1, fill="#ffd23f", outline="#c48a00", width=2, tags="scr"),
                     c.create_polygon(0, 0, 0, 0, 0, 0, fill="#fff3c4", outline="#c48a00", tags="scr"),   # wing
                     c.create_oval(0, 0, 1, 1, fill="#ffffff", outline="", tags="scr"),                   # eye
                     c.create_oval(0, 0, 1, 1, fill="#222222", outline="", tags="scr"),
                     c.create_polygon(0, 0, 0, 0, 0, 0, fill="#f0913a", outline="", tags="scr")]          # beak
        self.score_t = ui.text(W / 2, 28, "", 26, True, "#ffffff", "center", "scr")
        self.msg = ui.text(W / 2, H * 0.62, "", 13, True, "#ffffff", "center", "scr", justify="center")
        ui.make_button(self.buttons, (4, 4, 30, 26), "✕", "#5f6672", ui.close_screen,
                       "scr", px=12, r=6)
        self.last = time.time()
        self.acc = 0.0
        self.render()
        self.loop()

    def render(self):
        c, g = self.ui.c, self.g
        while len(self.pipe_items) < len(g.pipes):          # two rectangles + caps per pipe
            self.pipe_items.append([c.create_rectangle(0, 0, 1, 1, fill="#5cbf4a", outline="#2f7a25", width=2,
                                                       tags="scr") for _ in range(4)])
        for items in self.pipe_items[len(g.pipes):]:
            for it in items:
                c.coords(it, -10, -10, -9, -9)
        for (x, top, _), (up, down, cap1, cap2) in zip(g.pipes, self.pipe_items):
            w, bot = g.pipe_w, top + g.gap
            c.coords(up, x, -4, x + w, top)
            c.coords(down, x, bot, x + w, g.ground)
            c.coords(cap1, x - 3, top - 10, x + w + 3, top)
            c.coords(cap2, x - 3, bot, x + w + 3, bot + 10)
        x, y, r = g.bx, g.y, g.r
        tilt = clamp(g.vy / 400.0, -0.6, 0.9)
        body, wing, eye, pupil, beak = self.bird
        c.coords(body, x - r - 2, y - r, x + r + 2, y + r)
        flap = 3 if (g.vy < 0 and g.started) else -2
        c.coords(wing, x - 8, y + 1, x - 1, y - flap, x + 2, y + 3)
        c.coords(eye, x + 2, y - 6 + tilt * 2, x + 8, y + tilt * 2)
        c.coords(pupil, x + 5, y - 4 + tilt * 2, x + 8, y - 1 + tilt * 2)
        c.coords(beak, x + 8, y + tilt * 3, x + 15, y + 2 + tilt * 4, x + 8, y + 5 + tilt * 3)
        c.itemconfig(self.score_t, text=str(g.score) if g.started else "")
        best = max(self.ui.best("flappy"), g.score)
        c.itemconfig(self.msg, text=("Game over\nScore %d · Best %d\nTap to try again" % (g.score, best)) if g.over
                     else "" if g.started else "Tap to flap\nBest %d" % best)
        c.tag_raise(self.score_t)
        c.tag_raise(self.msg)
        for b in self.buttons:                             # pipes are made later: keep ✕ on top
            c.tag_raise(b.body)
            c.tag_raise(b.label)

    def loop(self):
        now = time.time()
        self.acc = min(0.25, self.acc + now - self.last)
        self.last = now
        g, was_over = self.g, self.g.over
        while self.acc >= self.DT:                           # fixed 60 Hz physics
            g.step(self.DT)
            self.acc -= self.DT
        if g.over and not was_over:
            self.ui.set_best("flappy", g.score)
        self.render()
        self.later(30, self.loop, "loop")

    def on_press(self, x, y):
        if x < 34 and y < 30:
            return                                            # the ✕ button
        g = self.g
        if g.over:
            if g.y >= g.ground - g.r - 0.5:                   # only once it has landed
                g.reset()
                for items in self.pipe_items:
                    for it in items:
                        self.ui.c.coords(it, -10, -10, -9, -9)
            return
        g.flap()


# ===================================================================== TIC-80
# TIC-80 (https://tic80.com) is a free "fantasy console" with thousands of small
# community games. HomeMenu installs the official build from GitHub into your
# home folder (no sudo) and downloads games from tic80.com, the same way TIC-80's
# own "surf" browser does.
TIC_HOME = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
                        "homemenu", "tic80")
TIC_BIN = os.path.join(TIC_HOME, "bin", "tic80")
TIC_CARTS = os.path.join(TIC_HOME, "carts")
TIC_INDEX = os.path.join(TIC_HOME, "carts.json")
TIC_SITE = "https://tic80.com"
_GH = "https://github.com/nesbox/TIC-80/releases/download/"
# The newest release (1.2) has no 32-bit Raspberry Pi build; 1.1.2837 is the
# last official one for 32-bit Raspberry Pi OS.
TIC_BUILDS = {"armhf": ("1.1.2837", _GH + "v1.1.2837/tic80-v1.1-rpi.deb", "deb"),
              "arm64": ("1.2.0", _GH + "v1.2.0/tic80-v1.2-linux-arm64.zip", "zip"),
              "x86_64": ("1.2.0", _GH + "v1.2.0/tic80-v1.2-linux.zip", "zip")}
_tic_lock = threading.Lock()


def tic_arch():
    """Which build fits: by the CPU *and* whether this Python (the system) is 32-bit."""
    m = os.uname().machine
    if m.startswith(("armv6", "armv7")) or (m in ("aarch64", "arm64") and struct.calcsize("P") == 4):
        return "armhf"
    if m in ("aarch64", "arm64"):
        return "arm64"
    return "x86_64" if m in ("x86_64", "amd64") else None


def tic80_binary():
    if os.path.isfile(TIC_BIN) and os.access(TIC_BIN, os.X_OK):
        return TIC_BIN
    return shutil.which("tic80")


def tic80_version():
    if os.path.isfile(TIC_BIN):
        return read_file(os.path.join(TIC_HOME, "version.txt"), "") or "installed"
    return "system" if shutil.which("tic80") else None


def tic80_missing():
    """Libraries the build needs that this system lacks (with how to get them)."""
    arch = tic_arch()
    if arch == "armhf":
        libs = ("/usr/lib/arm-linux-gnueabihf/libbcm_host.so", "/opt/vc/lib/libbcm_host.so")
        if not any(os.path.exists(p) for p in libs) and not ctypes.util.find_library("bcm_host"):
            return "libbcm_host is missing: sudo apt install libraspberrypi0"
    elif arch == "arm64":
        for lib, pkg in (("curl", "libcurl4"), ("GL", "libgl1")):
            if not ctypes.util.find_library(lib):
                return "lib%s is missing: sudo apt install %s" % (lib, pkg)
    return None


def _deb_file(data, member):
    """One file out of a .deb package (an ar archive holding data.tar.*)."""
    if data[:8] != b"!<arch>\n":
        raise ValueError("not a .deb package")
    pos = 8
    while pos + 60 <= len(data):
        name = data[pos:pos + 16].decode("ascii", "replace").strip().rstrip("/")
        size = int(data[pos + 48:pos + 58])
        body = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size & 1)
        if name.startswith("data.tar"):
            with tarfile.open(fileobj=io.BytesIO(body), mode="r:*") as t:
                f = t.extractfile(member)
                return f.read() if f else None
    return None


def tic80_install():
    """Download the official TIC-80 build for this Pi into ~/.local/share/homemenu.
    Blocks (a few MB): run it in the background. Returns an error text, or None."""
    arch = tic_arch()
    if arch not in TIC_BUILDS:
        return "There is no TIC-80 build for this system (%s)" % os.uname().machine
    version, url, kind = TIC_BUILDS[arch]
    try:
        data = _http(url, headers={"Accept": "*/*"}, limit=64 << 20)
    except NetError as e:
        return "Download failed: %s" % e
    if not data:
        return "Download failed (not found)"
    try:
        if kind == "deb":
            binary = _deb_file(data, "./usr/bin/tic80")
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if os.path.basename(n) == "tic80"]
                binary = z.read(names[0]) if names else None
    except (ValueError, KeyError, tarfile.TarError, zipfile.BadZipFile, EOFError) as e:
        return "The download is damaged: %s" % e
    if not binary or binary[:4] != b"\x7fELF":
        return "The download did not contain TIC-80"
    try:
        os.makedirs(os.path.dirname(TIC_BIN), exist_ok=True)
        tmp = TIC_BIN + ".part"
        with open(tmp, "wb") as f:
            f.write(binary)
        os.chmod(tmp, 0o755)
        os.replace(tmp, TIC_BIN)
        with open(os.path.join(TIC_HOME, "version.txt"), "w") as f:
            f.write(version)
    except OSError as e:
        return "Could not install: %s" % e
    return tic80_missing()                       # installed; maybe a library to add


def tic80_remove():
    for p in (TIC_BIN, os.path.join(TIC_HOME, "version.txt")):
        try:
            os.remove(p)
        except OSError:
            pass


def _lua_str(s):
    return html.unescape(re.sub(r"\\(.)", r"\1", s))


def tic_parse(text):
    """tic80.com's directory answer (Lua-style text) -> (folders, carts)."""
    i = text.find("files")
    if "folders" not in text or i < 0:
        raise NetError("unexpected answer from tic80.com")
    s = r'"((?:[^"\\]|\\.)*)"'
    folders = [_lua_str(m) for m in re.findall(r"\{\s*name\s*=\s*%s\s*\}" % s, text[:i])]
    carts = []
    for m in re.finditer(r"\{\s*name\s*=\s*%s\s*,\s*hash\s*=\s*\"([0-9a-fA-F]+)\"\s*,\s*id\s*=\s*(\d+)\s*,"
                         r"\s*filename\s*=\s*%s\s*\}" % (s, s), text[i:]):
        name = _lua_str(m.group(1))
        while name.lower().endswith(".tic") and len(name) > 4:     # some are called "x.tic.tic"
            name = name[:-4]
        carts.append(dict(name=name, hash=m.group(2).lower(),
                          id=int(m.group(3)), filename=_lua_str(m.group(4))))
    return folders, carts


def tic_dir(path):
    """(folders, carts) at a tic80.com path such as "Play/Games". Blocks."""
    body = _http(TIC_SITE + "/api?" + urllib.parse.urlencode({"fn": "dir", "path": path}))
    if body is None:
        raise NetError("not found on tic80.com")
    return tic_parse(body.decode("utf-8", "replace"))


def tic_installed():
    data, _ = load_json(TIC_INDEX, {})
    carts = data.get("carts") if isinstance(data, dict) else None
    out = []
    for c in carts if isinstance(carts, list) else []:
        if isinstance(c, dict) and isinstance(c.get("file"), str) and \
                os.path.isfile(os.path.join(TIC_CARTS, c["file"])):
            out.append(c)
    return out


def tic_download(cart):
    """Download a game (and its cover picture). Blocks. Returns an error text, or None."""
    safe = re.sub(r"\.{2,}", ".", re.sub(r"[^A-Za-z0-9._-]", "_", cart["filename"])).lstrip(".") or "game.tic"
    if not safe.lower().endswith(".tic"):
        safe += ".tic"
    fname = "%d_%s" % (cart["id"], safe)
    try:
        data = _http("%s/cart/%s/%s" % (TIC_SITE, cart["hash"], urllib.parse.quote(cart["filename"])),
                     headers={"Accept": "*/*"}, limit=8 << 20)
    except NetError as e:
        return "Download failed: %s" % e
    if not data or data[:1] == b"<":                 # nothing, or a web page instead of a game
        return "tic80.com did not send the game"
    cover = None
    try:
        gif = _http("%s/cart/%s/cover.gif" % (TIC_SITE, cart["hash"]), headers={"Accept": "*/*"}, limit=1 << 20)
        if gif and gif[:6] in (b"GIF87a", b"GIF89a"):
            cover = gif
    except NetError:
        pass                                         # a game without a picture is fine
    try:
        os.makedirs(TIC_CARTS, exist_ok=True)
        with open(os.path.join(TIC_CARTS, fname), "wb") as f:
            f.write(data)
        if cover:
            with open(os.path.join(TIC_CARTS, cart["hash"] + ".gif"), "wb") as f:
                f.write(cover)
    except OSError as e:
        return "Could not save: %s" % e
    with _tic_lock:
        carts = [c for c in tic_installed() if c.get("id") != cart["id"]]
        carts.append(dict(id=cart["id"], name=cart["name"], hash=cart["hash"], file=fname,
                          cover=cart["hash"] + ".gif" if cover else None))
        save_json(TIC_INDEX, {"carts": carts})
    return None


def tic_delete(cart_id):
    with _tic_lock:
        keep = []
        for c in tic_installed():
            if c.get("id") == cart_id:
                for f in (c.get("file"), c.get("cover")):
                    if f:
                        try:
                            os.remove(os.path.join(TIC_CARTS, f))
                        except OSError:
                            pass
            else:
                keep.append(c)
        save_json(TIC_INDEX, {"carts": keep})


class XKeys:
    """Key presses through the X server's XTEST extension (instant, nothing to
    start). If libXtst cannot be used, .ok is False and xdotool is used instead."""

    def __init__(self):
        self.dpy = None
        try:
            x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            xtst = ctypes.CDLL(ctypes.util.find_library("Xtst") or "libXtst.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XStringToKeysym.restype = ctypes.c_ulong
            x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
            x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            xtst.XTestFakeKeyEvent.restype = ctypes.c_int
            xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
            if os.environ.get("DISPLAY"):
                dpy = x11.XOpenDisplay(None)
                if dpy:
                    self.x11, self.xtst, self.dpy = x11, xtst, dpy
        except (OSError, AttributeError, TypeError):
            pass
        self.ok = self.dpy is not None

    def key(self, name, down):
        if not self.ok:
            return False
        code = self.x11.XKeysymToKeycode(self.dpy, self.x11.XStringToKeysym(name.encode("ascii")))
        if not code:
            return False
        self.xtst.XTestFakeKeyEvent(self.dpy, code, 1 if down else 0, 0)
        self.x11.XFlush(self.dpy)
        return True


class GamePad:
    """Touch gamepad under the game window for TIC-80 games: a D-pad, A B X Y,
    Menu (Esc) and Home. The D-pad goes by the direction from its centre, so a
    thumb can roll round it (diagonals included) without lifting, and may
    stray outside the drawn cross. TIC-80's keys: arrows, Z X A S."""
    DIRS = {"U": ("Up",), "D": ("Down",), "L": ("Left",), "R": ("Right",), "UL": ("Up", "Left"),
            "UR": ("Up", "Right"), "DL": ("Down", "Left"), "DR": ("Down", "Right")}
    ANGLES = (("R", 0), ("UR", 45), ("U", 90), ("UL", 135), ("L", 180), ("DL", 225), ("D", 270), ("DR", 315))
    KEYS = {"A": ("z",), "B": ("x",), "X": ("a",), "Y": ("s",), "MENU": ("Escape",)}
    BG, KEY, ON = "#15171c", "#3a3e48", "#6c7380"
    MIN_HOLD = 0.06             # s: a key stays down this long, so a 60 fps game sees quick taps
    STICK = 8                   # degrees: a direction holds on a little past its edge (no flicker)

    def __init__(self, ui):
        self.ui = ui
        self.xk = XKeys()
        self.xdotool = shutil.which("xdotool")
        self.visible = False
        self.ph = 96
        self.pressed, self.down, self.zones, self.items = set(), {}, [], {}
        self.dpad = (0, 0, 1)                       # centre x, centre y, arm size
        self.touch = self._resync = None
        self.queue, self.proc, self._pump = [], None, None
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        if not ui.dev:
            self.win.config(cursor="none")
        self.cv = tk.Canvas(self.win, width=ui.W, height=self.ph, bg=self.BG, highlightthickness=0, bd=0)
        self.cv.pack()
        self.cv.bind("<ButtonPress-1>", self.press)
        self.cv.bind("<B1-Motion>", self.motion)
        self.cv.bind("<ButtonRelease-1>", self.release)
        # The game's own window is moved into this one (X "reparenting"): then the
        # window manager no longer places it, so the desktop's panel, title bars
        # and screen-edge rules cannot push it down behind the gamepad.
        self.host = tk.Toplevel(ui.root, bg="#000000")
        self.host.withdraw()
        self.host.overrideredirect(True)
        self.hostf = tk.Frame(self.host, bg="#000000", width=ui.W, height=144, highlightthickness=0, bd=0)
        self.hostf.pack()
        self.embedded, self.game_h, self.checks = None, 144, 0

    # -- the game window ------------------------------------------------------
    def _xdo(self, *args):
        try:
            r = subprocess.run([self.xdotool] + [str(a) for a in args], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout.decode("ascii", "replace") if r.returncode == 0 else None

    def embed(self, wid, height):
        """Put the game window `wid` into our own borderless window across the
        top `height` pixels. False if that is not possible (no xdotool)."""
        if not self.xdotool:
            return False
        ui = self.ui
        ox, oy = ui.origin
        self.game_h = height
        self.hostf.config(width=ui.W, height=height)
        self.host.geometry("%dx%d+%d+%d" % (ui.W, height, ox, oy))
        self.host.deiconify()
        self.host.lift()
        self.host.update_idletasks()
        self.host.update()                          # the frame must exist on the X server
        if self._xdo("windowreparent", wid, self.hostf.winfo_id()) is None:
            self.host.withdraw()
            return False
        self.embedded, self.checks = wid, 0
        self._xdo("windowsize", wid, ui.W, height)
        self._xdo("windowmove", wid, 0, 0)
        self._xdo("windowmap", wid)
        self._xdo("windowfocus", wid)               # the gamepad's keys go to the focused window
        return True

    def keep_embedded(self):
        """Every half second while the game runs: keep it focused and filling its area."""
        wid = self.embedded
        if wid is None:
            return
        self.checks += 1
        if self.checks > 10 and self.checks % 4:    # after the first 5 s: every 2 s (spare the CPU)
            return
        out = self._xdo("getwindowfocus", "-f")
        try:
            focused = int((out or "").split()[0])
        except (ValueError, IndexError):
            focused = None
        if focused != wid:
            self._xdo("windowfocus", wid)
        g = self.ui.wm.geometry("0x%08x" % wid)
        ox, oy = self.ui.origin
        if g is not None and g != (ox, oy, self.ui.W, self.game_h):
            self._xdo("windowsize", wid, self.ui.W, self.game_h)
            self._xdo("windowmove", wid, 0, 0)

    # -- keys -----------------------------------------------------------------
    def key(self, name, down):
        if self.xk.key(name, down):
            return
        if self.xdotool:                           # fallback: one xdotool at a time, in order
            self.queue.append([self.xdotool, "keydown" if down else "keyup", name])
            if self._pump is None:
                self.pump()

    def pump(self):
        self._pump = None
        if self.proc is not None and self.proc.poll() is None:
            self._pump = self.ui.root.after(5, self.pump)
            return
        self.proc = None
        if self.queue:
            try:
                self.proc = subprocess.Popen(self.queue.pop(0), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                self.queue = []
                return
            self._pump = self.ui.root.after(5, self.pump)

    def keys_of(self, zone):
        return self.DIRS.get(zone) or self.KEYS.get(zone) or ()

    def wanted(self):
        return {k for z in self.pressed for k in self.keys_of(z)}

    def sync(self):
        """Press / release only the keys that changed (rolling from Right to
        Up-Right keeps Right held). A key is let go no sooner than MIN_HOLD
        after it went down."""
        if self._resync is not None:
            self.ui.root.after_cancel(self._resync)
            self._resync = None
        want, now, wait = self.wanted(), time.time(), 0.0
        for k in sorted(set(self.down) - want):
            held = now - self.down[k]
            if held < self.MIN_HOLD:
                wait = max(wait, self.MIN_HOLD - held)
            else:
                self.key(k, False)
                del self.down[k]
        for k in sorted(want - set(self.down)):
            self.key(k, True)
            self.down[k] = now
        if wait:
            self._resync = self.ui.root.after(int(wait * 1000) + 5, self.sync)
        self.paint()

    def release_all(self):
        """Let go of everything at once (the game is closing)."""
        if self._resync is not None:
            self.ui.root.after_cancel(self._resync)
            self._resync = None
        self.pressed.clear()
        self.touch = None
        for k in sorted(self.down):
            self.key(k, False)
        self.down = {}
        self.paint()

    # -- drawing --------------------------------------------------------------
    def layout(self):
        W, ph, cv = self.ui.W, self.ph, self.cv
        cv.delete("all")
        self.zones, self.items = [], {}
        s = min((ph - 6) / 3.0, 40.0, (W - 24) / 6.2)
        side = W - 2 * (3 * s + 12) >= 70           # Menu / Home between the pads, else under them
        if not side:
            s = min(s, (ph - 40) / 3.0)
        area = ph if side else ph - 34
        oy = (area - 3 * s) / 2.0
        cx, cy = 6 + 1.5 * s, oy + 1.5 * s
        self.dpad = (cx, cy, s)
        cv.create_oval(cx - 1.5 * s - 3, cy - 1.5 * s - 3, cx + 1.5 * s + 3, cy + 1.5 * s + 3, fill="#1d2027",
                       outline="")                  # the D-pad's well: roll your thumb around it
        h = s / 2.0
        arms = {"U": (cx - h, cy - 3 * h, cx + h, cy - h + 4), "D": (cx - h, cy + h - 4, cx + h, cy + 3 * h),
                "L": (cx - 3 * h, cy - h, cx - h + 4, cy + h), "R": (cx + h - 4, cy - h, cx + 3 * h, cy + h)}
        for z, (x1, y1, x2, y2) in arms.items():
            self.items[z] = rrect(cv, x1, y1, x2, y2, 6, fill=self.KEY, outline="")
        cv.create_rectangle(cx - h, cy - h, cx + h, cy + h, fill=self.KEY, outline="")
        cv.create_oval(cx - h * 0.45, cy - h * 0.45, cx + h * 0.45, cy + h * 0.45, fill="#2c2f37", outline="")
        for z, (dx, dy), arrow in (("U", (0, -1), "▲"), ("D", (0, 1), "▼"), ("L", (-1, 0), "◀"),
                                   ("R", (1, 0), "▶")):
            cv.create_text(cx + dx * s, cy + dy * s, text=arrow, fill="#ffffff", font=self.ui.font(12, True))
        self.colors = {"A": "#d9534f", "B": "#e8b53a", "X": "#3aa0e0", "Y": "#3fae6a"}
        bx0, by0, r = W - 6 - 1.5 * s, cy, s * 0.47
        for z, (dx, dy) in (("A", (1, 0)), ("B", (0, 1)), ("X", (0, -1)), ("Y", (-1, 0))):
            bx, by = bx0 + dx * s, by0 + dy * s
            self.items[z] = cv.create_oval(bx - r, by - r, bx + r, by + r, fill=self.colors[z], outline="")
            cv.create_text(bx, by, text=z, fill="#ffffff", font=self.ui.font(13, True))
            self.zones.append((z, (bx - r - 3, by - r - 3, bx + r + 3, by + r + 3)))
        if side:
            mx = W / 2.0
            boxes = (("MENU", (mx - 32, ph / 2.0 - 27, mx + 32, ph / 2.0 - 3)),
                     ("HOME", (mx - 32, ph / 2.0 + 3, mx + 32, ph / 2.0 + 27)))
        else:
            boxes = (("MENU", (W / 2.0 - 70, ph - 30, W / 2.0 - 4, ph - 6)),
                     ("HOME", (W / 2.0 + 4, ph - 30, W / 2.0 + 70, ph - 6)))
        for z, (x1, y1, x2, y2) in boxes:
            col = "#d9534f" if z == "HOME" else self.ON
            self.items[z] = rrect(cv, x1, y1, x2, y2, 8, fill=col, outline="")
            cv.create_text((x1 + x2) / 2, (y1 + y2) / 2, text="Home" if z == "HOME" else "Menu", fill="#ffffff",
                           font=self.ui.font(11, True))
            self.zones.append((z, (x1, y1, x2, y2)))
            self.colors[z] = col
        if not (self.xk.ok or self.xdotool):
            cv.create_text(W / 2.0, 8, text="install xdotool for these buttons", fill="#d9534f",
                           font=self.ui.font(9, False))
        self.paint()

    def paint(self):
        want = self.wanted()
        for z, item in self.items.items():
            if z in self.DIRS:
                on = self.DIRS[z][0] in want
                base = self.KEY
            else:
                on = z in self.pressed
                base = self.colors.get(z, self.KEY)
            self.cv.itemconfig(item, fill=ACCENT if on and z in self.DIRS else shade(base, 0.35) if on else base)

    # -- touch ----------------------------------------------------------------
    def zone_at(self, x, y):
        for z, (x1, y1, x2, y2) in self.zones:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return z
        return None

    def on_dpad(self, x, y):
        cx, cy, s = self.dpad
        return math.hypot(x - cx, y - cy) <= 1.5 * s + 10

    def dpad_dir(self, x, y, cur=None):
        """Direction of a touch from the D-pad's centre: the straight ones get
        60° each, the diagonals 30°; the middle is nothing."""
        cx, cy, s = self.dpad
        dx, dy = x - cx, cy - y
        if math.hypot(dx, dy) < s * (0.25 if cur else 0.35):
            return None
        a = math.degrees(math.atan2(dy, dx)) % 360

        def off(z):
            mid = dict(self.ANGLES)[z]
            return abs((a - mid + 180) % 360 - 180)
        if cur in self.DIRS and off(cur) <= (15 if len(cur) == 2 else 30) + self.STICK:
            return cur
        for z, _ in self.ANGLES:
            if off(z) <= (15 if len(z) == 2 else 30):
                return z
        return None

    def press(self, e):
        if self.on_dpad(e.x, e.y):
            self.touch = "dpad"
            z = self.dpad_dir(e.x, e.y)
        else:
            z = self.zone_at(e.x, e.y)
            if z == "HOME":
                self.touch = None
                self.ui.end_app()
                return
            self.touch = "btn" if z else None
        self.pressed = {z} if z else set()
        self.sync()

    def motion(self, e):
        if self.touch == "dpad":                    # steer anywhere once started on the D-pad
            cur = next(iter(self.pressed), None)
            z = self.dpad_dir(e.x, e.y, cur)
            if z != cur:
                self.pressed = {z} if z else set()
                self.sync()
        elif self.touch == "btn":                   # slide onto another button; jitter off one is ignored
            z = self.zone_at(e.x, e.y)
            if z in self.KEYS and z not in self.pressed:
                self.pressed = {z}
                self.sync()

    def release(self, e):
        self.touch = None
        if self.pressed:
            self.pressed = set()
            self.sync()

    # -- showing --------------------------------------------------------------
    def show(self, top):
        """Under a game window that ends at y = top."""
        ui = self.ui
        self.ph = ui.H - top
        self.cv.config(width=ui.W, height=self.ph)
        self.layout()
        ox, oy = ui.origin
        self.win.geometry("%dx%d+%d+%d" % (ui.W, self.ph, ox, oy + top))
        self.win.deiconify()
        self.win.lift()
        self.visible = True

    def hide(self):
        self.release_all()                          # never leave a key held down
        if self.visible:
            self.win.withdraw()
        self.visible = False
        if self.embedded is not None:
            self.embedded = None
            self.host.withdraw()

    def lift(self):
        if self.embedded is not None:
            self.host.lift()
        if self.visible:
            self.win.lift()


class Tic80Screen(Screen):
    """Your downloaded TIC-80 games; tap one to play. Get more in Settings > Games."""
    title = "TIC-80"
    ROW = 44

    def bar_actions(self):
        return [("Get games", self.get_games)]

    def get_games(self):
        self.ui.settings_page = "tic_browse"
        self.ui.open_screen(SettingsScreen)

    def build(self, top, bottom):
        ui, W = self.ui, self.ui.W
        self.top, self.bottom = top, bottom
        self.list = None
        if not tic80_binary():
            ui.text(W / 2, top + 44, "TIC-80 is not installed yet.", 13, True, INK, "center", "scr")
            ui.text(W / 2, top + 66, "It is free: about 4 MB from its official site.", 11, False, MUTED,
                    "center", "scr")
            ui.make_button(self.buttons, (W / 2 - 80, top + 90, W / 2 + 80, top + 126), "Install TIC-80", ACCENT,
                           lambda: ui.tic_install(self), "scr", px=13)
            return
        self.carts = tic_installed()
        if not self.carts:
            ui.text(W / 2, (top + bottom) / 2, "No games yet.\nTap Get games to download some\nfrom tic80.com.",
                    13, False, MUTED, "center", "scr", justify="center")
            return
        self.list = ListView(ui, top, bottom, len(self.carts), self.ROW, self.draw_row, self.tap_row)

    def draw_row(self, i, y, pressed):
        ui, c, W = self.ui, self.ui.c, self.ui.W
        cart, tags = self.carts[i], ("scr", "list")
        c.create_rectangle(0, y, W, y + self.ROW, fill=ui.highlight() if pressed else (CARD if i % 2 == 0 else CARD_ALT),
                           outline="", tags=tags)
        ui.tic_cover_item(cart, 8, y + 5, tags)
        ui.text(78, y + self.ROW / 2, ui.fit(cart["name"], 13, True, W - 90), 13, True, INK, "w", tags)

    def tap_row(self, i):
        self.ui.launch_tic80(self.carts[i])

    def covers_ready(self):
        if self.list is not None:
            self.list.redraw()

    def on_press(self, x, y):
        if self.list is not None:
            self.list.press(x, y)

    def on_motion(self, x, y):
        if self.list is not None:
            self.list.motion(x, y)

    def on_release(self, x, y):
        if self.list is not None:
            self.list.release(x, y)


# ==================================================================== launcher
# ============================================================ side buttons
# The 4DPi HATs have five push buttons, S1-S5. What each one does is set here:
# to give S3-S5 a job later, add e.g. 3: "screenshot" and a Launcher method
# hw_screenshot() (see Launcher.hw_button). Buttons not listed do nothing.
HW_BUTTONS = {
    1: "home",          # S1: close the app / back to the home menu
    2: "keyboard",      # S2: on-screen keyboard in desktop apps
    3: "zoom_in",       # S3: zoom in (Documents)
    4: "zoom_out",      # S4: zoom out (Documents)
}
HW_NAMES = dict(home="home", keyboard="keyboard", zoom_in="zoom in", zoom_out="zoom out")    # for Settings


class SideButtons:
    """Reads S1-S5 through the 4DPi display driver (4d-hats.c): the ioctl
    QUERY_GET_KEYS on its framebuffer ("lcdpi") returns one byte, a bit per
    button (bit 0 = S1), 0 = pressed. There is no event for a press, so the
    buttons are read 25 times a second - in a thread, because each read waits
    for the SPI bus, which the screen keeps busy - and presses are handed to
    the menu through a queue. A reading must be the same twice in a row
    (contact bounce)."""
    POLL_S = 0.04
    FAIL_MAX = 25                  # failed reads in a row before giving up (1 s)
    SYS = "/sys/class/graphics"

    def __init__(self):
        self.events = queue.Queue()
        self.ok, self.error, self.path = False, None, None
        self.fd, self.req = None, None
        self.stopping = False
        self.thread = None

    @staticmethod
    def request(size):
        """_IOR('K', 1, unsigned char *): the size of a pointer is part of the
        number - 4 on the 32-bit kernels 4D's driver is built for, 8 on 64-bit."""
        return (2 << 30) | (size << 16) | (ord("K") << 8) | 1

    def find(self):
        """/dev/fbN of the 4DPi display, or None."""
        try:
            names = sorted(n for n in os.listdir(self.SYS) if n.startswith("fb"))
        except OSError:
            return None
        for n in names:
            try:
                with open(os.path.join(self.SYS, n, "name")) as f:
                    if f.read().strip().startswith("lcdpi"):
                        return os.path.join("/dev", n)
            except OSError:
                continue
        return None

    def read(self):
        """Pressed buttons as bits (bit 0 = S1). Raises OSError."""
        import fcntl
        buf = array.array("B", [0xff] * 8)
        fcntl.ioctl(self.fd, self.req, buf, True)
        return ~buf[0] & 0x1f

    def start(self):
        """Open the display and check that the buttons can be read. False (and
        .error says why) if not: then the touch buttons are used instead."""
        self.path = self.find()
        if self.path is None:
            self.error = "no 4DPi display found"
            return False
        try:
            self.fd = os.open(self.path, os.O_RDONLY)
        except OSError as e:
            self.error = "cannot open %s: %s" % (self.path, e.strerror)
            return False
        sizes = (8, 4) if os.uname().machine in ("aarch64", "arm64") else (4, 8)
        first = None
        for size in sizes:
            self.req = self.request(size)
            try:
                first = self.read()
                break
            except OSError as e:
                self.error = "the display driver does not give the buttons (%s)" % e.strerror
        if first is None:
            os.close(self.fd)
            self.fd = None
            return False
        self.ok, self.error = True, None
        self.thread = threading.Thread(target=self._run, args=(first,), daemon=True)
        self.thread.start()
        return True

    def _run(self, held):
        """held: buttons down at the start (not a press)."""
        stable, last, same, fails = held, held, 0, 0
        while not self.stopping:
            time.sleep(self.POLL_S)
            try:
                now = self.read()
            except OSError as e:
                fails += 1
                if fails >= self.FAIL_MAX:
                    self.events.put(("lost", e.strerror or str(e)))
                    return
                continue
            fails = 0
            same = same + 1 if now == last else 1
            last = now
            if same >= 2 and now != stable:         # settled on a new state
                for n in range(1, 6):
                    bit = 1 << (n - 1)
                    if now & bit and not stable & bit:
                        self.events.put(("down", n))
                    elif stable & bit and not now & bit:
                        self.events.put(("up", n))
                stable = now

    def stop(self):
        self.stopping = True


class HomeButton:
    """Small always-on-top bar shown while an external app runs: HOME closes
    the app, ⌨ shows the on-screen keyboard (needs xdotool). Only used when the
    side buttons (S1 home, S2 keyboard) cannot be read - so nobody is ever
    stuck in an app."""
    KW, HW, H = 46, 56, 34

    def __init__(self, ui):
        self.ui = ui
        self.has_kb = bool(shutil.which("xdotool"))
        self.W = self.HW + (self.KW + 4 if self.has_kb else 0)
        self.ox = self.oy = 0
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        if not ui.dev:
            self.win.config(cursor="none")
        cv = tk.Canvas(self.win, width=self.W, height=self.H, bg="#ffffff", highlightthickness=0, bd=0)
        cv.pack()
        if self.has_kb:                                # keyboard key
            rrect(cv, 0, 0, self.KW, self.H, 8, fill="#6c7380", outline="#ffffff", width=2)
            k = self.KW / 2
            rrect(cv, k - 14, 9, k + 14, 25, 3, fill="", outline="#ffffff", width=2)
            for row, y in enumerate((13, 17)):
                for i in range(5):
                    cv.create_rectangle(k - 10 + i * 4.5, y, k - 8 + i * 4.5, y + 2, fill="#ffffff", outline="")
            cv.create_rectangle(k - 7, 21, k + 7, 22, fill="#ffffff", outline="")
        x0 = self.W - self.HW                          # HOME
        cx = x0 + self.HW / 2
        rrect(cv, x0, 0, self.W, self.H, 8, fill="#d9534f", outline="#ffffff", width=2)
        cv.create_polygon(cx, 6, cx - 15, 18, cx + 15, 18, fill="#ffffff", outline="")
        cv.create_rectangle(cx - 11, 18, cx + 11, 29, fill="#ffffff", outline="")
        cv.create_rectangle(cx - 3, 22, cx + 3, 29, fill="#d9534f", outline="")
        cv.bind("<ButtonPress-1>", self.press)

    def press(self, e):
        if self.has_kb and e.x < self.KW + 2:
            self.ui.keyboard.toggle()
        else:
            self.ui.end_app()

    def show(self):
        self.place()
        self.win.deiconify()
        self.win.lift()

    def place(self):
        ox, oy = self.ui.origin
        kb = self.ui.keyboard
        y = oy + self.ui.H - self.H - (kb.H if kb.visible else 0)    # sits on top of the keyboard
        self.win.geometry("%dx%d+%d+%d" % (self.W, self.H, ox + self.ui.W - self.W, y))

    def hide(self):
        self.win.withdraw()

    def lift(self):
        self.win.lift()


class Keyboard:
    """On-screen keyboard for external apps. It types with xdotool into the
    window that has the keyboard focus and never takes the focus itself."""
    BG, KEY, MOD = "#1c1e23", "#3a3e48", "#555b66"
    REPEAT = ("key:BackSpace", "key:Left", "key:Right", "key:Up", "key:Down")
    FN = [("Esc", "key:Escape", 1.25), ("Tab", "key:Tab", 1.25), ("Ctrl", "ctrl", 1.5),
          ("←", "key:Left", 1.5), ("↑", "key:Up", 1.5), ("↓", "key:Down", 1.5), ("→", "key:Right", 1.5)]

    @staticmethod
    def _chars(s, w=1.0):
        return [(ch, "char:" + ch, w) for ch in s]

    def __init__(self, ui):
        self.ui = ui
        self.xdotool = shutil.which("xdotool")
        self.env = None                     # another display to type on (the TV desktop), or None
        self.H = 112 if ui.H <= 240 else 134
        self.visible = False
        self.layer, self.shift, self.ctrl = "abc", 0, False    # shift: 0 off, 1 once, 2 caps lock
        bottom = [("123", "layer:123", 1.5), (",", "char:,", 1), ("space", "char: ", 4), ("/", "char:/", 1),
                  ("↵", "key:Return", 1.5), ("▾", "hide", 1)]
        self.layers = {
            "abc": [self.FN, self._chars("qwertyuiop"),
                    self._chars("asdfghjkl") + [("⌫", "key:BackSpace", 1)],
                    [("⇧", "shift", 1.5)] + self._chars("zxcvbnm") + [(".", "char:.", 1.5)],
                    bottom],
            "123": [self.FN, self._chars("1234567890"),
                    self._chars("@#$%&*-+(") + [("⌫", "key:BackSpace", 1)],
                    [("#+=", "layer:sym", 1.5)] + self._chars("!\"':;?)") + [("=", "char:=", 1.5)],
                    [("abc", "layer:abc", 1.5)] + bottom[1:]],
            "sym": [self.FN, self._chars("[]{}<>\\|~`"),
                    self._chars("^_€£°§«»¿") + [("⌫", "key:BackSpace", 1)],
                    [("123", "layer:123", 1.5)] + self._chars(",.!?'\"¡") + [("…", "char:…", 1.5)],
                    [("abc", "layer:abc", 1.5)] + bottom[1:]],
        }
        self.win = tk.Toplevel(ui.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        if not ui.dev:
            self.win.config(cursor="none")
        self.cv = tk.Canvas(self.win, width=ui.W, height=self.H, bg=self.BG, highlightthickness=0, bd=0)
        self.cv.pack()
        self.cv.bind("<ButtonPress-1>", self.press)
        self.cv.bind("<ButtonRelease-1>", self.release)
        self.queue, self.proc, self._pump, self._rep = [], None, None, None
        self.down = None
        self.draw()

    # -- drawing --------------------------------------------------------------
    def draw(self):
        cv, W = self.cv, self.ui.W
        cv.delete("all")
        self.keys = []
        rows = self.layers[self.layer]
        rh = (self.H - 4) / float(len(rows))
        for r, row in enumerate(rows):
            unit = (W - 4) / sum(w for _, _, w in row)
            x = 2
            for label, action, w in row:
                box = (x + 1, 2 + r * rh + 1, x + unit * w - 1, 2 + (r + 1) * rh - 1)
                if action.startswith("char:") and self.layer == "abc" and self.shift:
                    label = label.upper()
                self.keys.append((box, label, action))
                x += unit * w
        for i in range(len(self.keys)):
            self.draw_key(i, False)

    def draw_key(self, i, pressed):
        cv = self.cv
        (x1, y1, x2, y2), label, action = self.keys[i]
        cv.delete("k%d" % i)
        on = (action == "shift" and self.shift) or (action == "ctrl" and self.ctrl)
        color = ACCENT if on else (self.KEY if action.startswith("char:") and action != "char: " else self.MOD)
        if pressed:
            color = shade(color, 0.3)
        rrect(cv, x1, y1, x2, y2, 4, fill=color, outline="", tags="k%d" % i)
        if action == "shift" and self.shift == 2:
            label = "⇪"
        px = 13 if len(label) == 1 else 10
        cv.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label, fill="#ffffff",
                       font=self.ui.font(px, True), tags="k%d" % i)

    # -- touch ----------------------------------------------------------------
    def key_at(self, x, y):
        for i, ((x1, y1, x2, y2), _, _) in enumerate(self.keys):
            if x1 - 1 <= x <= x2 + 1 and y1 - 1 <= y <= y2 + 1:
                return i
        return None

    def press(self, e):
        i = self.key_at(e.x, e.y)
        if i is None:
            return
        self.down = i
        self.draw_key(i, True)
        action = self.keys[i][2]
        self.fire(action)
        if action in self.REPEAT:                  # hold ⌫ or an arrow to repeat
            self._rep = self.ui.root.after(400, lambda: self.repeat(action))

    def repeat(self, action):
        if self.down is not None and self.keys[self.down][2] == action:
            self.fire(action)
            self._rep = self.ui.root.after(70, lambda: self.repeat(action))

    def release(self, e):
        if self._rep is not None:
            self.ui.root.after_cancel(self._rep)
            self._rep = None
        if self.down is not None and self.down < len(self.keys):
            self.draw_key(self.down, False)
        self.down = None

    def fire(self, action):
        if action == "shift":
            self.shift = (self.shift + 1) % 3
            self.draw()
        elif action == "ctrl":
            self.ctrl = not self.ctrl
            self.draw()
        elif action.startswith("layer:"):
            self.layer, self.shift = action[6:], 0
            self.draw()
        elif action == "hide":
            self.hide()
        elif action.startswith("key:"):
            self.send(["key", "--clearmodifiers", ("ctrl+" if self.ctrl else "") + action[4:]])
            self.one_shot_done()
        elif action.startswith("char:"):
            ch = action[5:]
            if self.layer == "abc" and self.shift:
                ch = ch.upper()
            if self.ctrl and ch.isalpha():
                self.send(["key", "--clearmodifiers", "ctrl+" + ch.lower()])
            else:
                self.send(["type", "--delay", "0", "--", ch])
            self.one_shot_done()

    def one_shot_done(self):
        if self.ctrl or self.shift == 1:
            self.ctrl = False
            if self.shift == 1:
                self.shift = 0
            self.draw()

    # -- typing: one xdotool at a time, so keys arrive in order ---------------
    def send(self, args):
        self.queue.append([self.xdotool] + args)
        if self._pump is None:
            self.pump()

    def pump(self):
        self._pump = None
        if self.proc is not None and self.proc.poll() is None:
            self._pump = self.ui.root.after(8, self.pump)
            return
        self.proc = None
        if self.queue:
            try:
                self.proc = subprocess.Popen(self.queue.pop(0), stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env)
            except OSError:
                self.queue = []
                return
            self._pump = self.ui.root.after(8, self.pump)

    # -- showing --------------------------------------------------------------
    def show(self):
        if not self.xdotool or self.visible:
            return
        ox, oy = self.ui.origin
        self.win.geometry("%dx%d+%d+%d" % (self.ui.W, self.H, ox, oy + self.ui.H - self.H))
        self.win.deiconify()
        self.win.lift()
        self.visible = True
        self.ui.homebtn.place()
        self.ui.fit_app_window()

    def hide(self, refit=True):
        if not self.visible:
            return
        self.win.withdraw()
        self.visible = False
        self.ui.homebtn.place()
        if refit:
            self.ui.fit_app_window()

    def toggle(self):
        if self.visible:
            self.hide()
        else:
            self.show()

    def lift(self):
        if self.visible:
            self.win.lift()


class Launcher:
    def __init__(self, root, W, H, dev=False):
        self.root, self.W, self.H, self.dev = root, W, H, dev

        data, _ = load_json(SETTINGS_FILE, {})
        self.settings = data if isinstance(data, dict) else {}
        self.dark = self.settings.get("dark") is True
        if self.settings.get("style") in STYLES:
            globals()["STYLE"] = self.settings["style"]
        a = self.settings.get("accent")
        if a in [col for _, col in ACCENTS]:
            globals()["ACCENT"] = a
        self.h24 = self.settings["h24"] if isinstance(self.settings.get("h24"), bool) else CLOCK_24H
        apply_theme("dark" if self.dark else "light")
        root.configure(bg=BG)

        data, ok = load_json(USER_APPS_FILE, [])
        self.user_apps = data if isinstance(data, list) else []
        # never overwrite an apps.json we could not understand
        self.apps_locked = not ok or not isinstance(data, list)

        self.c = tk.Canvas(root, width=W, height=H, bg=BG, highlightthickness=0, bd=0)
        self.c.place(x=0, y=0, width=W, height=H)

        avail = set(tkfont.families(root))
        self.family = next((f for f in ("DejaVu Sans", "Liberation Sans", "Noto Sans", "FreeSans",
                                        "Helvetica", "Arial") if f in avail),
                           tkfont.nametofont("TkDefaultFont").actual("family"))
        self._fonts = {}

        self.backlight = Backlight()
        self.wm = WindowList()
        self.run = None            # the external app being shown (see launch_external)
        self.hidden = False        # launcher window withdrawn while an app runs
        self.closing = False
        self.screen = None
        self.screen_clock = self.screen_title = None
        self.modal = None
        self.busy = False
        self.down = False
        self.pressed = None
        self.dragging = False
        self.moved = False
        self.samples = []
        self.p0 = (0, 0)
        self.offset_x = 0.0
        self.page = 0
        self.addapp_scroll = 0
        self._anim = None
        self._lp_job = None
        self._app_job = None
        self._bl_job = None
        self._bl_warned = False
        self._toast_n = 0
        self._last = {}
        self._fit_cache = {}
        self.home_buttons = []
        # state of the built-in apps (kept while their screens are closed)
        self.clock_mode = "clock"
        self.sw = dict(run=False, t0=0.0, acc=0.0, laps=[])
        self.calc = dict(tokens=[], result="", ans=0.0, deg=True, second=False, fresh=False)
        self.music = None
        self.music_view = "playing"
        self.music_scroll = 0
        self.music_tab, self.music_group, self.music_saved_scroll = "songs", None, 0
        self.settings_page = "menu"
        self.music_layout = "classic" if self.settings.get("music_layout") == "classic" else "visualiser"
        self.art_px = self.art_size()
        self.wlan = self.wifi_state = self.bt = self.bt_state = None   # wlan: the Wi-Fi backend
        self.prompt = None                          # text entry (ask_text) in progress
        self.cover_fetch = self.settings.get("cover_fetch") is not False
        srcs = self.settings.get("cover_sources")
        known = [k for k, _ in COVER_SOURCES]
        self.cover_sources = [x for x in srcs if x in known] if isinstance(srcs, list) else ["apple", "deezer", "musicbrainz", "youtube"]
        self.bg_done = queue.Queue()                # answers from run_bg() jobs
        self._bg_n, self._bg_jobs, self._bg_results = 0, {}, {}     # (run_bg: held by the main thread)
        self.tetris = None
        self.drawing = None                         # the Draw app's picture (kept while running)
        self.games = {}                             # running games, kept while the menu runs
        self.folder = None                          # the open folder (an app with "folder")
        self.folder_from = 0                        # home page to go back to
        self.tic_path, self.tic_cache = ["Play", "Games"], {}
        self.tic_covers, self._cover_q, self._cover_wanted, self._cover_busy = {}, [], set(), False
        self.pictures, self.thumbs = None, {}       # Gallery: picture paths, thumbnails
        self.gallery_index = self.gallery_scroll = 0
        self.photo_bars = True
        self._thumb_q, self._thumb_wanted, self._thumb_busy, self._thumb_redraw = [], set(), False, None
        self._wall = None                           # (key, PhotoImage) of the home wallpaper
        self.tetris_flip = self.settings.get("tetris_flip") is True
        z = self.settings.get("browser_zoom")
        self.browser_zoom = int(clamp(z, 30, 100)) if isinstance(z, int) and not isinstance(z, bool) else 70
        self.origin = (0, 0)

        self.load_apps()
        self.build_home()
        self.homebtn = HomeButton(self)
        self.keyboard = Keyboard(self)
        self.modal_sticky = False                  # a dialog that needs a real answer (S1 leaves it)
        self.side = SideButtons()
        if self.side.start():
            self.root.after(50, self.poll_side)
        else:
            print("homemenu: side buttons: %s - using touch buttons" % self.side.error, file=sys.stderr)
        self.gamepad = GamePad(self)
        self.shrinking = None                  # the small copy of a video being made (ffmpeg)
        self.docs, self.docs_scroll, self.doc_path = None, 0, None     # Documents app
        self.tvout, self.tvdesk = TVOut(self), TVDesktop(self)          # the TV on the HDMI port
        self.tv_info, self.tv_here, self.tv_doc, self.tv_video, self.video_resume = None, set(), None, None, None
        self.tv_auto = self.settings.get("tv_auto") is not False
        v = self.settings.get("tv_volume")
        self.tv_volume = int(clamp(v, 0, 100)) if isinstance(v, int) and not isinstance(v, bool) else 100
        self.doc_pos, self.doc_bars = {}, True     # page + zoom per document; bars shown
        self.music = MusicPlayer(self)
        self.c.bind("<ButtonPress-1>", self._press)
        self.c.bind("<B1-Motion>", self._motion)
        self.c.bind("<ButtonRelease-1>", self._release)
        root.bind("<Control-q>", lambda e: None if self.tvdesk.running else self.exit_to_desktop())
        root.protocol("WM_DELETE_WINDOW", self.exit_to_desktop)
        saved = self.settings.get("brightness_pct")
        if self.backlight.dimmable and isinstance(saved, (int, float)) and not isinstance(saved, bool):
            self.set_brightness(int(round(clamp(saved, 0, 100) * self.backlight.max / 100.0)))
        self.update_status()
        self.tick()
        if self.apps_locked:
            self.toast("apps.json has errors - see terminal")
        self.root.after(800, self.check_rotation)
        self.root.after(100, self._bg_poll)

    # ------------------------------------------------------------- helpers
    def font(self, px, bold=False):
        key = (int(px), bool(bold))
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(family=self.family, size=-int(px),
                                           weight="bold" if bold else "normal")
        return self._fonts[key]

    def text(self, x, y, text, px=12, bold=False, fill=None, anchor="center", tag=None, **kw):
        return self.c.create_text(x, y, text=text, font=self.font(px, bold),
                                  fill=INK if fill is None else fill,
                                  anchor=anchor, tags=tag or (), **kw)

    def fit(self, text, px, bold, maxw):
        """Shorten text with an ellipsis so it is at most maxw pixels wide."""
        key = (text, px, bold, maxw)
        r = self._fit_cache.get(key)
        if r is None:
            f = self.font(px, bold)
            if f.measure(text) <= maxw:
                r = text
            else:                       # longest start that fits (binary search: long lists)
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if f.measure(text[:mid].rstrip() + "…") <= maxw:
                        lo = mid
                    else:
                        hi = mid - 1
                r = text[:lo].rstrip() + "…"
            if len(self._fit_cache) > 4000:
                self._fit_cache.clear()
            self._fit_cache[key] = r
        return r

    def highlight(self):
        """Background of a pressed list row."""
        return shade(ACCENT, -0.45) if self.dark else shade(ACCENT, 0.75)

    def make_button(self, store, rect, label, color, cb, tag, px=13, r=10, fg="#ffffff"):
        x1, y1, x2, y2 = rect
        body = rrect(self.c, x1, y1, x2, y2, r, fill=color, outline=shade(color, -0.25), width=1, tags=tag)
        b = Button(rect, cb, body, color)
        b.label = self.text((x1 + x2) / 2, (y1 + y2) / 2, label, px, True, fg, "center", tag)
        store.append(b)
        return b

    # ------------------------------------------------------- settings/apps
    def save_settings(self):
        self.settings.update(dark=self.dark, h24=self.h24, browser_zoom=self.browser_zoom, accent=ACCENT, style=STYLE,
                             music_layout=self.music_layout, cover_fetch=self.cover_fetch,
                             cover_sources=self.cover_sources)
        self.settings.pop("brightness", None)     # old 0..31 value from "4d-hats"
        if self.backlight.dimmable:
            self.settings["brightness_pct"] = int(round(100.0 * self.backlight.level / self.backlight.max))
        if self.music is not None:
            self.settings.update(music_shuffle=self.music.shuffle, music_loop=self.music.loop,
                                 music_volume=self.music.volume, music_device=self.music.device,
                                 music_device_desc=self.music.device_desc,
                                 tv_auto=self.tv_auto, tv_volume=self.tv_volume,
                                 music_eq=self.music.eq, music_eq_on=self.music.eq_on,
                                 music_eq_preset=self.music.eq_preset)
        save_json(SETTINGS_FILE, self.settings)

    def music_changed(self, **what):
        if isinstance(self.screen, MusicScreen):
            self.screen.music_update(**what)

    def set_brightness(self, level):
        self.backlight.set(level)
        if self._bl_job is None:
            self._bl_job = self.root.after(50, self._bl_watch)

    def _bl_watch(self):
        self._bl_job = None
        if self.backlight.poll():
            self._bl_job = self.root.after(50, self._bl_watch)
        elif self.backlight.failed and not self._bl_warned:
            self._bl_warned = True
            self.toast("Brightness: no permission (see setup notes)", 3500)

    def art_size(self):
        """Cover size on Now Playing: bigger in the classic layout."""
        if self.music_layout == "classic":
            return 88 if self.W >= self.H else 72
        return 72 if self.W >= self.H else 64

    def set_music_layout(self, layout):
        self.music_layout = layout
        self.art_px = self.art_size()
        m = self.music
        m.art_cache.clear()                         # covers are made at the old size
        if m.track is not None:
            m._load_art()
        self.save_settings()

    def spotify_creds(self):
        cid, secret = self.settings.get("spotify_id"), self.settings.get("spotify_secret")
        return (cid, secret) if isinstance(cid, str) and isinstance(secret, str) and cid and secret else None

    # ------------------------------------------------- thumbnails
    def want_thumb(self, path, w, h):
        """Ask for a thumbnail; they are made one at a time, newest request first
        (= what is on screen now), and the Gallery redraws as they arrive."""
        if path in self._thumb_wanted:
            return
        self._thumb_wanted.add(path)
        self._thumb_q.append((path, w, h))
        self._next_thumb()

    def _next_thumb(self):
        if self._thumb_busy or not self._thumb_q:
            return
        path, w, h = self._thumb_q.pop()
        self._thumb_busy = True

        def done(res):
            self._thumb_busy = False
            if isinstance(res, str):
                if len(self.thumbs) >= 400:
                    self.thumbs.pop(next(iter(self.thumbs)))
                self.thumbs[path] = tk.PhotoImage(master=self.root, data=res)
            else:
                if res is not None:                    # an error: may be asked for again later
                    self._thumb_wanted.discard(path)   # (None = cannot be made: don't keep trying)
                self.thumbs.setdefault(path, None)
            if self._thumb_redraw is None and isinstance(self.screen, GalleryScreen):
                self._thumb_redraw = self.root.after(150, self._thumbs_ready)
            self._next_thumb()
        self.run_bg(lambda: make_thumb(path, w, h), done)

    def _thumbs_ready(self):
        self._thumb_redraw = None
        if isinstance(self.screen, GalleryScreen):
            self.screen.thumbs_ready()

    # ------------------------------------------------- wallpaper
    def wallpaper_on(self):
        return self.settings.get("wallpaper") is True and os.path.isfile(WALLPAPER_FILE)

    def set_wallpaper(self, im):
        """im: a Pillow image the size of the screen, or None to remove it."""
        if im is None:
            self.settings["wallpaper"] = False
            try:
                os.remove(WALLPAPER_FILE)
            except OSError:
                pass
        else:
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                im.save(WALLPAPER_FILE)
                self.settings["wallpaper"] = True
            except OSError as e:
                self.toast("Could not save the wallpaper: %s" % e, 3500)
                return
        self._wall = None
        self.save_settings()
        self.rebuild()

    def wallpaper_image(self):
        """The wallpaper as a PhotoImage, with the top and bottom bars laid over
        it at 45 % opacity in the theme's bar colour; None without one."""
        if not self.wallpaper_on():
            return None
        key = (os.path.getmtime(WALLPAPER_FILE), BAR, self.W, self.H)
        if self._wall is not None and self._wall[0] == key:
            return self._wall[1]
        try:
            from PIL import Image, ImageOps
            im = ImageOps.fit(Image.open(WALLPAPER_FILE).convert("RGB"), (self.W, self.H))
            for box in ((0, 0, self.W, SB), (0, self.H - BB, self.W, self.H)):
                part = im.crop(box)
                im.paste(Image.blend(part, Image.new("RGB", part.size, BAR), 0.45), box[:2])
            img = tk.PhotoImage(master=self.root, data=png_b64(im))
        except Exception as e:          # broken file or no Pillow: plain background
            print("homemenu: wallpaper: %s" % e, file=sys.stderr)
            return None
        self._wall = (key, img)
        return img

    # ------------------------------------------------- game records
    def best(self, game):
        b = self.settings.get("best")
        v = b.get(game) if isinstance(b, dict) else None
        return v if isinstance(v, int) and not isinstance(v, bool) else 0

    def set_best(self, game, value, lower=False):
        """Keep a record (highest score, or with lower=True the shortest time)."""
        old = self.best(game)
        if value and (not old or (value < old if lower else value > old)):
            b = self.settings.get("best")
            if not isinstance(b, dict):
                b = self.settings["best"] = {}
            b[game] = int(value)
            self.save_settings()
            return True
        return False

    # ------------------------------------------------- TIC-80
    def tic_install(self, screen):
        """Ask, then install TIC-80 in the background; reopen the screen after."""
        arch = tic_arch()
        if arch not in TIC_BUILDS:
            self.toast("No TIC-80 build for this system")
            return
        version = TIC_BUILDS[arch][0]

        def go():
            self.toast("Downloading TIC-80 %s…" % version, 60000)

            def done(err):
                self.toast(err or "TIC-80 %s installed" % version, 4000)
                if self.screen is screen:
                    self.open_screen(type(screen))
            self.run_bg(tic80_install, done)
        self.confirm("Download TIC-80 %s (about 4 MB) from its official GitHub page?" % version, "Install", go,
                     color=ACCENT)

    def tic_cover_item(self, cart, x, y, tags):
        """A game's cover (240x136 -> 60x34) at x, y; fetched in the background if needed."""
        img = self.tic_covers.get(cart["hash"])
        if img:
            self.c.create_image(x, y, image=img, anchor="nw", tags=tags)
            return
        self.c.create_rectangle(x, y, x + 60, y + 34, fill="#1a1c2c", outline="", tags=tags)
        self.c.create_text(x + 30, y + 17, text="TIC", fill="#5d6c8c", font=self.font(10, True), tags=tags)
        if cart["hash"] not in self._cover_wanted:
            self._cover_wanted.add(cart["hash"])
            self._cover_q.append(cart["hash"])
            self._next_cover()

    def _next_cover(self):
        if self._cover_busy or not self._cover_q:
            return
        h = self._cover_q.pop()                     # newest first: what is on screen
        self._cover_busy = True
        path = os.path.join(TIC_CARTS, h + ".gif")

        def fetch():
            if not os.path.isfile(path):
                gif = _http("%s/cart/%s/cover.gif" % (TIC_SITE, h), headers={"Accept": "*/*"}, limit=1 << 20)
                if not gif or gif[:6] not in (b"GIF87a", b"GIF89a"):
                    return None
                os.makedirs(TIC_CARTS, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(gif)
            return path

        def done(res):
            self._cover_busy = False
            if isinstance(res, str):
                try:
                    self.tic_covers[h] = tk.PhotoImage(master=self.root, file=res).subsample(4)
                except tk.TclError:
                    self.tic_covers[h] = None
            else:
                self.tic_covers[h] = None
            if hasattr(self.screen, "covers_ready"):
                self.screen.covers_ready()
            self._next_cover()
        self.run_bg(fetch, done)

    def launch_tic80(self, cart):
        b = tic80_binary()
        if not b:
            self.toast("Install TIC-80 first (Settings > Games)")
            return
        missing = tic80_missing()
        if missing:
            self.toast(missing, 5000)
        env = {"SDL_VIDEODRIVER": "x11"}            # the Pi build could also try the HDMI-only driver
        if os.path.isdir("/opt/vc/lib"):            # libbcm_host on older Raspberry Pi OS
            env["LD_LIBRARY_PATH"] = ":".join(x for x in ("/opt/vc/lib", os.environ.get("LD_LIBRARY_PATH")) if x)
        out = self.music.output()
        if out.startswith("pulse/"):                # the same speakers as the music
            env["PULSE_SINK"] = out[len("pulse/"):]
        if self.music.state == "playing":
            self.music.toggle()                     # pause the music for the game
        path = os.path.join(TIC_CARTS, cart["file"])
        self.launch_external(dict(name=cart["name"], icon="tic80", color="#1a1c2c", env=env, gamepad=True,
                                  cmd=[[b, path, "--skip", "--soft", "--scale=1", "--fs=" + TIC_CARTS]]))

    def shrink_video(self, path, info=None):
        """Start making a small copy of a video in the background. Returns an
        error text, or None when it has started. info: from probe_video."""
        ff = shutil.which("ffmpeg")
        if not ff:
            return "Small copies need ffmpeg: sudo apt install ffmpeg"
        if self.shrinking is not None:
            return "Busy making another small copy"
        if is_small_copy(path):
            return "This is a small copy already"
        out = small_copy_path(path)
        if out is None:
            return "The video has gone"
        try:
            os.makedirs(SMALL_DIR, exist_ok=True)
            if shutil.disk_usage(SMALL_DIR).free < SMALL_MIN_FREE:
                return "Not enough room on the SD card"
        except OSError as e:
            return "Can't save small copies: %s" % e
        part = out + ".part"
        fps = info["fps"] / 2.0 if info and info["fps"] > 31 else None
        cmd = small_copy_cmd(ff, path, part, max(self.W, self.H), fps)
        if shutil.which("nice"):
            cmd = ["nice", "-n", "10"] + cmd           # the menu and the video stay smooth
        try:
            os.makedirs(SMALL_DIR, exist_ok=True)
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    start_new_session=True)
        except OSError as e:
            return "Could not start ffmpeg: %s" % e
        job = dict(path=path, out=out, part=part, proc=proc, dur=None, us=0, pct=0, t0=time.time(), left=None)

        def read_err():                              # the length of the video ("Duration: 00:03:12.40")
            for line in proc.stderr:
                m = re.search(rb"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", line)
                if m and job["dur"] is None:
                    job["dur"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

        def read_out():                              # how far it has got ("out_time_us=12345678")
            for line in proc.stdout:
                m = re.match(rb"out_time_(?:us|ms)=(\d+)", line)
                if m:
                    job["us"] = int(m.group(1))
        for fn in (read_err, read_out):
            threading.Thread(target=fn, daemon=True).start()
        self.shrinking = job
        self.root.after(500, self._shrink_poll)
        return None

    def stop_shrink(self):
        job, self.shrinking = self.shrinking, None
        if job is not None:
            if job["proc"].poll() is None:
                signal_group(job["proc"], signal.SIGTERM)
            self.root.after(1500, lambda: self._remove(job["part"]))

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _shrink_poll(self):
        job = self.shrinking
        if job is None:
            return
        if job["dur"]:
            frac = clamp(job["us"] / (job["dur"] * 1e6), 0.0, 0.999)
            job["pct"] = int(frac * 100)
            spent = time.time() - job["t0"]
            if frac > 0.01 and spent > 10:              # time left, once there is a speed to go by
                job["left"] = spent * (1 - frac) / frac
        code = job["proc"].poll()
        if code is None:
            if isinstance(self.screen, VideoScreen):
                self.screen.shrink_progress()
            self.root.after(500, self._shrink_poll)
            return
        self.shrinking = None
        ok = code == 0 and os.path.isfile(job["part"]) and os.path.getsize(job["part"]) > 0
        if ok:
            try:
                os.replace(job["part"], job["out"])
                small_index_add(job["path"], job["out"])   # (so it is listed with its USB drive unplugged)
            except OSError:
                ok = False
        if not ok:
            self._remove(job["part"])
        if isinstance(self.screen, VideoScreen) and self.screen.path == job["path"]:
            self.screen.shrink_done(job["path"], ok)
        else:
            self.toast("Small copy of %s ready" % self.fit(os.path.basename(job["path"]), 12, True, 130) if ok
                       else "Could not make a small copy", 3000)

    # ---------------------------------------------------------- side buttons
    def poll_side(self):
        """Presses of S1-S5 (read in SideButtons' thread) -> their actions."""
        if self.closing:
            return
        while True:
            try:
                kind, data = self.side.events.get_nowait()
            except queue.Empty:
                break
            if kind == "down":
                self.hw_button(data)
            elif kind == "lost":                   # the driver stopped answering: touch buttons again
                self.side.ok = False
                print("homemenu: side buttons stopped working (%s)" % data, file=sys.stderr)
                if self.run is not None and not self.run["app"].get("gamepad"):
                    self.homebtn.show()
                return
        self.root.after(50, self.poll_side)

    def hw_button(self, n):
        action = HW_BUTTONS.get(n)
        fn = getattr(self, "hw_" + action, None) if action else None
        if fn is None:
            return
        try:
            fn()
        except Exception as e:                     # a button must never stop the menu
            print("homemenu: S%d (%s) failed: %s" % (n, action, e), file=sys.stderr)

    def hw_home(self):
        """S1, like the 3DS HOME button: close the app; in the menu, close the
        open dialog, screen or folder, else go to the first page."""
        if self.closing:
            return
        if self.run is not None:
            self.end_app()
            return
        if self.busy:
            return
        if self.modal is not None:
            if not self.modal_sticky:              # (e.g. "Keep this screen rotation?" needs an answer)
                self.close_dialog()
            return
        if self.screen is not None:
            self.close_screen()
        elif self.folder is not None:
            self.close_folder()
        elif self.page != 0:
            self.go_page(0)

    def hw_zoom_in(self):
        """S3: zoom in, on screens that zoom (they have zoom_by)."""
        self._hw_zoom(1)

    def hw_zoom_out(self):
        """S4: zoom out."""
        self._hw_zoom(-1)

    def _hw_zoom(self, d):
        if self.run is None and self.modal is None and not self.closing and hasattr(self.screen, "zoom_by"):
            self.screen.zoom_by(d)

    def hw_keyboard(self):
        """S2: the on-screen keyboard in desktop apps (not in games: the gamepad is there)."""
        r = self.run
        if r is None:
            if isinstance(self.screen, TrackpadScreen):
                self.keyboard.toggle()              # it types on the TV desktop
            elif not self.closing:
                self.toast("S2 opens the keyboard in apps", 1800)
            return
        if not r["app"].get("gamepad"):
            self.keyboard.toggle()

    def tv_check(self, cb):
        """Is a TV on the HDMI port? cb(info) - see tv_probe - once known."""
        if self.tvdesk.running:
            cb(dict(present=False, why="the desktop is on the TV"))
            return
        if self.tvout.running and self.tv_info and self.tv_info.get("present"):
            cb(self.tv_info)
            return

        def done(res):
            self.tv_info = res if isinstance(res, dict) else dict(present=None, why=str(res))
            cb(self.tv_info)
        self.run_bg(tv_probe, done)

    def pad_top(self):
        """Height for a game window above the touch gamepad (TIC-80 is 256x144)."""
        return int(min(144, self.W * 144 / 256.0))

    def set_style(self, key):
        globals()["STYLE"] = key
        if STYLES[key].get("accent"):
            globals()["ACCENT"] = STYLES[key]["accent"]
        apply_theme("dark" if self.dark else "light")
        self.save_settings()
        self.rebuild()

    def set_accent(self, color):
        globals()["ACCENT"] = color
        self.save_settings()
        self.rebuild()

    # ------------------------------------------------- background jobs
    def run_bg(self, fn, done=None):
        """Run fn() in a thread (for slow commands); done(result) runs here
        afterwards. An exception is passed to done as the result. The job, its
        result and done are held here and let go of here: the last reference
        to a screen (and its Tk images) must never go in the thread."""
        self._bg_n += 1
        n = self._bg_n
        self._bg_jobs[n] = (fn, done)

        def work():
            f = self._bg_jobs[n][0]
            try:
                res = f()
            except Exception as e:      # report it instead of losing the thread silently
                res = e
            f = None
            self._bg_results[n] = res
            res = None                  # (nothing of the job is left in this thread)
            self.bg_done.put(n)
        threading.Thread(target=work, daemon=True).start()

    def _bg_poll(self):
        try:
            while True:
                n = self.bg_done.get_nowait()
                res = self._bg_results.pop(n, None)
                fn, done = self._bg_jobs.pop(n, (None, None))
                if done is not None:
                    done(res)
        except queue.Empty:
            pass
        finally:
            if not self.closing:
                self.root.after(100, self._bg_poll)

    def toggle_dark(self):
        self.dark = not self.dark
        apply_theme("dark" if self.dark else "light")
        self.save_settings()
        self.rebuild()

    def toggle_clock(self):
        self.h24 = not self.h24
        self.save_settings()
        self.update_status()

    def load_apps(self):
        self.apps = [dict(a) for a in APPS]
        for d in self.user_apps:
            a = clean_user_app(d)
            if a is None:
                print("homemenu: ignoring bad entry in %s: %r" % (USER_APPS_FILE, d), file=sys.stderr)
                continue
            a["_src"] = d
            self.apps.append(a)

    def in_menu(self, e):
        """The menu app matching an installed-app entry, or None."""
        for a in [x for top in self.apps for x in ([top] + list(top.get("folder") or []))]:
            if e.get("id") and a.get("id") == e["id"]:
                return a
            if a["name"].lower() == e["name"].lower():
                return a
            if not a.get("user") and "cmd" in a and \
                    e.get("exe") in {os.path.basename(cand[0]) for cand in a["cmd"]}:
                return a
        return None

    def add_user_app(self, e):
        if self.apps_locked:
            self.toast("Fix apps.json first")
            return
        self.user_apps.append(dict(name=e["name"], cmd=e["cmd"], icon=e["icon"],
                                   color=e["color"], id=e["id"]))
        if not save_json(USER_APPS_FILE, self.user_apps):
            self.user_apps.pop()
            self.toast("Could not save the app list")
            return
        self.page = len(self.apps) // (self.cols * self.rows)     # page of the new tile
        self.rebuild()
        self.toast("Added %s to page %d" % (self.fit(e["name"], 12, True, 150), self.page + 1))

    def ask_remove(self, app):
        if not app.get("user"):
            self.toast("Built-in apps can't be removed")
            return
        self.confirm("Remove %s from the menu?" % self.fit(app["name"], 14, True, 150),
                     "Remove", lambda: self.remove_user_app(app))

    def remove_user_app(self, app):
        src = app.get("_src")
        if self.apps_locked or src is None:
            self.toast("Fix apps.json first")
            return
        old = self.user_apps
        self.user_apps = [d for d in old if d is not src]
        if not save_json(USER_APPS_FILE, self.user_apps):
            self.user_apps = old
            self.toast("Could not save the app list")
            return
        self.rebuild()
        self.toast("Removed %s" % self.fit(app["name"], 12, True, 180))

    def rebuild(self):
        """Redraw everything (after a theme change or when the app list changed)."""
        reopen = type(self.screen) if self.screen is not None else None
        self.close_screen()
        self.cancel_long_press()
        if self._anim is not None:
            self.root.after_cancel(self._anim)
            self._anim = None
        self.c.delete("all")
        self.root.configure(bg=BG)
        self.c.configure(bg=BG)
        self.home_buttons = []
        self.pressed = None
        self.down = self.dragging = False
        self.offset_x = 0.0
        self._last = {}
        self.load_apps()
        self.build_home()
        self.page = int(clamp(self.page, 0, self.P - 1))
        self.set_offset(-self.page * self.W)
        self.update_nav()
        self.update_status()
        if reopen is not None:
            self.open_screen(reopen)

    # ----------------------------------------------------------- home view
    def build_home(self):
        c, W, H = self.c, self.W, self.H
        wall = self.wallpaper_image()
        self.walled = wall is not None
        if wall is not None:                   # behind everything; the bars are blended in
            c.create_image(0, 0, image=wall, anchor="nw")
        self.cols, self.rows = (3, 2) if W >= H else (2, 3)
        per = self.cols * self.rows
        if self.folder is not None:            # inside a folder: "Close" first, like the 3DS
            slots = [("close", self.folder)] + [("app", a) for a in self.folder["folder"]]
        else:
            slots = [("app", a) for a in self.apps] + [("add", None)]
        self.P = max(1, int(math.ceil(len(slots) / float(per))))
        area_h = H - SB - BB
        cell_w, cell_h = W / float(self.cols), area_h / float(self.rows)
        label_h = 16
        tile = int(min(cell_w - 14, cell_h - label_h - 10))
        block = tile + label_h
        for p in range(self.P):
            for slot in range(per):
                idx = p * per + slot
                col, row = slot % self.cols, slot // self.cols
                x1 = int(p * W + cell_w * (col + 0.5) - tile / 2)
                y1 = int(SB + cell_h * row + (cell_h - block) / 2)
                kind, app = slots[idx] if idx < len(slots) else (None, None)
                if kind == "app":
                    self.draw_tile(x1, y1, tile, app, cell_w - 6)
                elif kind == "close":
                    self.draw_close_tile(x1, y1, tile, app, cell_w - 6)
                elif kind == "add":
                    self.draw_add_tile(x1, y1, tile, cell_w - 6)
                else:      # empty slot, like the blank squares on a real 3DS
                    rrect(c, x1, y1, x1 + tile, y1 + tile, 12, fill=EMPTY, outline=EMPTY_LINE,
                          width=2, dash=(4, 3), tags="pages")

        # status bar
        if not self.walled:
            c.create_rectangle(0, 0, W, SB, fill=BAR, outline="")
        c.create_line(0, SB, W, SB, fill=BAR_LINE)
        self.clock_id = self.text(8, SB / 2, "", 12, True, INK, "w")
        self.date_id = self.text(W / 2, SB / 2, "", 11, False, MUTED, "center")
        self.temp_id = self.text(W - 32, SB / 2, "", 11, False, MUTED, "e")
        self.note_id = self.text(W - 72, SB / 2, "", 12, True, ACCENT, "e")    # music playing
        self.wifi = []
        for i, h in enumerate((4, 7, 10)):
            x = W - 22 + i * 5
            self.wifi.append(c.create_rectangle(x, SB - 5 - h, x + 3, SB - 5, fill=DISABLED, outline=""))

        # bottom bar: previous page / page dots / next page
        if not self.walled:
            c.create_rectangle(0, H - BB, W, H, fill=BAR, outline="")
        c.create_line(0, H - BB, W, H - BB, fill=BAR_LINE)
        by1, by2 = H - BB + 5, H - 5
        self.prev_btn = self.nav_button((8, by1, 68, by2), -1)
        self.next_btn = self.nav_button((W - 68, by1, W - 8, by2), +1)
        self.dots = []
        gap = 16
        x0 = W / 2 - gap * (self.P - 1) / 2.0
        for i in range(self.P):
            x, y = x0 + i * gap, H - BB / 2
            self.dots.append(c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=DISABLED, outline=""))
        self.update_nav()

    def nav_button(self, rect, direction):
        c = self.c
        x1, y1, x2, y2 = rect
        body = rrect(c, x1, y1, x2, y2, 10, fill=ACCENT, outline=shade(ACCENT, -0.25), width=1)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        # triangle pointing left (direction -1) or right (+1)
        pts = [cx + 7 * direction, cy, cx - 5 * direction, cy - 9, cx - 5 * direction, cy + 9]
        c.create_polygon(pts, fill="#ffffff", outline="")
        b = Button(rect, (lambda d=direction: self.go_page(self.page + d)), body, ACCENT)
        self.home_buttons.append(b)
        return b

    def draw_tile(self, x1, y1, s, app, maxw):
        c = self.c
        col = app["color"]
        r = max(8, s // 6)
        rrect(c, x1 + 2, y1 + 3, x1 + s + 2, y1 + s + 3, r, fill=SHADOW, outline="", tags="pages")
        body = rrect(c, x1, y1, x1 + s, y1 + s, r, fill=col, outline=RIM, width=2, tags="pages")
        c.create_line(x1 + r, y1 + 4, x1 + s - r, y1 + 4, fill=shade(col, 0.35), width=2, tags="pages")
        if app.get("folder") is not None:
            self.draw_folder_face(x1, y1, s, app)
        else:
            self.draw_glyph(app["icon"], x1 + s / 2.0, y1 + s / 2.0, s, col, app["name"])
        self.tile_label(c.create_text(x1 + s / 2.0, y1 + s + 9, text=self.fit(app["name"], 12, True, maxw),
                                      font=self.font(12, True), fill=INK, tags="pages"))
        btn = Button((x1, y1, x1 + s, y1 + s + 16), None, body, col, paged=True,
                     tile=(x1, y1, x1 + s, y1 + s), app=app)
        btn.cb = lambda b=btn, a=app: self.open_app(a, b)
        self.home_buttons.append(btn)

    def draw_folder_face(self, x1, y1, s, app):
        """A 3DS-style folder: a folder with small previews of what is inside and
        a badge with how many apps it holds."""
        c, kw = self.c, dict(tags="pages")
        u = s / 100.0
        fx1, fy1, fx2, fy2 = x1 + 14 * u, y1 + 24 * u, x1 + 86 * u, y1 + 80 * u
        c.create_polygon(fx1, fy1 + 6 * u, fx1, fy1 - 4 * u, fx1 + 26 * u, fy1 - 4 * u, fx1 + 32 * u, fy1 + 2 * u,
                         fx2, fy1 + 2 * u, fx2, fy1 + 6 * u, fill=shade(app["color"], -0.35), outline="", **kw)
        rrect(c, fx1, fy1 + 4 * u, fx2, fy2, max(3, s // 20), fill="#fff3d0", outline=shade(app["color"], -0.35),
              width=1, **kw)
        inner = app["folder"][:4]
        m = 15 * u
        for i, a in enumerate(inner):             # 2 x 2 previews on the folder's face
            px = fx1 + 8 * u + (i % 2) * (m + 8 * u)
            py = fy1 + 12 * u + (i // 2) * (m + 6 * u)
            rrect(c, px, py, px + m, py + m, max(2, s // 30), fill=a["color"], outline="", **kw)
        n = len(app["folder"])
        bx, by, br = x1 + s - 14 * u, y1 + 14 * u, max(7, 10 * u)
        c.create_oval(bx - br, by - br, bx + br, by + br, fill="#d9534f", outline="#ffffff", width=2, **kw)
        c.create_text(bx, by, text=str(n), fill="#ffffff", font=self.font(max(9, int(11 * u)), True), **kw)

    def draw_close_tile(self, x1, y1, s, folder, maxw):
        """First slot of an open folder: an open folder that closes it."""
        c = self.c
        r = max(8, s // 6)
        col = folder["color"]
        rrect(c, x1 + 2, y1 + 3, x1 + s + 2, y1 + s + 3, r, fill=SHADOW, outline="", tags="pages")
        body = rrect(c, x1, y1, x1 + s, y1 + s, r, fill=shade(col, -0.15), outline=RIM, width=2, tags="pages")
        u = s / 100.0
        c.create_polygon(x1 + 18 * u, y1 + 30 * u, x1 + 40 * u, y1 + 30 * u, x1 + 46 * u, y1 + 36 * u,
                         x1 + 80 * u, y1 + 36 * u, x1 + 80 * u, y1 + 74 * u, x1 + 18 * u, y1 + 74 * u,
                         fill="#fff3d0", outline="", tags="pages")
        c.create_polygon(x1 + 18 * u, y1 + 74 * u, x1 + 28 * u, y1 + 46 * u, x1 + 90 * u, y1 + 46 * u,
                         x1 + 80 * u, y1 + 74 * u, fill="#ffe08a", outline="", tags="pages")      # flap open
        c.create_polygon(x1 + 50 * u, y1 + 52 * u, x1 + 40 * u, y1 + 60 * u, x1 + 50 * u, y1 + 68 * u,
                         fill=shade(col, -0.4), outline="", tags="pages")                       # back arrow
        c.create_line(x1 + 44 * u, y1 + 60 * u, x1 + 66 * u, y1 + 60 * u, fill=shade(col, -0.4),
                      width=max(2, s // 16), tags="pages")
        self.tile_label(c.create_text(x1 + s / 2.0, y1 + s + 9, text=self.fit("Close", 12, True, maxw),
                                      font=self.font(12, True), fill=INK, tags="pages"))
        btn = Button((x1, y1, x1 + s, y1 + s + 16), None, body, shade(col, -0.15), paged=True,
                     tile=(x1, y1, x1 + s, y1 + s))
        btn.cb = self.close_folder
        self.home_buttons.append(btn)

    def open_folder(self, app):
        self.folder_from = self.page
        self.folder = app
        self.page = 0
        self.rebuild()

    def close_folder(self):
        self.folder = None
        self.page = self.folder_from
        self.rebuild()

    def draw_add_tile(self, x1, y1, s, maxw):
        c = self.c
        r = max(8, s // 6)
        body = rrect(c, x1, y1, x1 + s, y1 + s, r, fill=EMPTY, outline=EMPTY_LINE,
                     width=2, dash=(4, 3), tags="pages")
        cx, cy, a = x1 + s / 2.0, y1 + s / 2.0, 0.17 * s
        c.create_line(cx - a, cy, cx + a, cy, fill=MUTED, width=4, capstyle="round", tags="pages")
        c.create_line(cx, cy - a, cx, cy + a, fill=MUTED, width=4, capstyle="round", tags="pages")
        self.tile_label(c.create_text(cx, y1 + s + 9, text=self.fit("Add app", 12, True, maxw),
                                      font=self.font(12, True), fill=MUTED, tags="pages"))
        btn = Button((x1, y1, x1 + s, y1 + s + 16), None, body, EMPTY, paged=True,
                     tile=(x1, y1, x1 + s, y1 + s))
        btn.cb = lambda b=btn: self.zoom_tile(b, ACCENT, self.open_add_screen)
        self.home_buttons.append(btn)

    def tile_label(self, t):
        """On a wallpaper, tile names get a small backing so they stay readable."""
        if self.walled:
            bb = self.c.bbox(t)
            if bb:
                self.c.tag_lower(rrect(self.c, bb[0] - 4, bb[1], bb[2] + 4, bb[3], 6, fill=BAR, outline="",
                                       tags="pages"), t)

    def draw_glyph(self, kind, cx, cy, s, body, name="", tag="pages"):
        c, W = self.c, "#ffffff"
        kw = dict(tags=tag)
        if kind == "gear":
            R, r, n = 0.31 * s, 0.23 * s, 8
            step = 2 * math.pi / n
            pts = []
            for i in range(n):
                a = i * step
                for ang, rad in ((a - 0.30 * step, r), (a - 0.17 * step, R), (a + 0.17 * step, R),
                                 (a + 0.30 * step, r), (a + 0.50 * step, r)):
                    pts += [cx + rad * math.cos(ang), cy + rad * math.sin(ang)]
            c.create_polygon(pts, fill=W, outline="", **kw)
            h = 0.10 * s
            c.create_oval(cx - h, cy - h, cx + h, cy + h, fill=body, outline="", **kw)
        elif kind == "clock":
            r = 0.28 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=W, width=3, **kw)
            c.create_line(cx, cy, cx, cy - 0.17 * s, fill=W, width=3, capstyle="round", **kw)
            c.create_line(cx, cy, cx + 0.13 * s, cy + 0.06 * s, fill=W, width=3, capstyle="round", **kw)
        elif kind == "info":
            r = 0.29 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=W, outline="", **kw)
            c.create_oval(cx - 0.045 * s, cy - 0.18 * s, cx + 0.045 * s, cy - 0.09 * s, fill=body, outline="", **kw)
            c.create_rectangle(cx - 0.04 * s, cy - 0.04 * s, cx + 0.04 * s, cy + 0.18 * s, fill=body, outline="", **kw)
        elif kind == "bulb":
            by, br = cy - 0.09 * s, 0.17 * s
            c.create_oval(cx - br, by - br, cx + br, by + br, fill=W, outline="", **kw)
            c.create_polygon(cx - 0.10 * s, by + 0.10 * s, cx + 0.10 * s, by + 0.10 * s,
                             cx + 0.07 * s, cy + 0.15 * s, cx - 0.07 * s, cy + 0.15 * s, fill=W, outline="", **kw)
            c.create_rectangle(cx - 0.07 * s, cy + 0.18 * s, cx + 0.07 * s, cy + 0.24 * s, fill=W, outline="", **kw)
            for deg in (-90, -45, -135):
                a = math.radians(deg)
                c.create_line(cx + 0.24 * s * math.cos(a), by + 0.24 * s * math.sin(a),
                              cx + 0.31 * s * math.cos(a), by + 0.31 * s * math.sin(a),
                              fill=W, width=3, capstyle="round", **kw)
        elif kind == "term":
            rrect(c, cx - 0.30 * s, cy - 0.24 * s, cx + 0.30 * s, cy + 0.24 * s, 6, fill="", outline=W, width=2, **kw)
            c.create_line(cx - 0.18 * s, cy - 0.11 * s, cx - 0.04 * s, cy, cx - 0.18 * s, cy + 0.11 * s,
                          fill=W, width=3, capstyle="round", joinstyle="round", **kw)
            c.create_line(cx + 0.02 * s, cy + 0.12 * s, cx + 0.17 * s, cy + 0.12 * s,
                          fill=W, width=3, capstyle="round", **kw)
        elif kind == "folder":
            c.create_polygon(cx - 0.28 * s, cy - 0.10 * s, cx - 0.28 * s, cy - 0.22 * s, cx - 0.06 * s, cy - 0.22 * s,
                             cx + 0.01 * s, cy - 0.10 * s, fill=shade(W, -0.08), outline="", **kw)
            c.create_rectangle(cx - 0.28 * s, cy - 0.10 * s, cx + 0.28 * s, cy + 0.22 * s, fill=W, outline="", **kw)
        elif kind == "globe":
            r = 0.28 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=W, width=3, **kw)
            c.create_oval(cx - 0.11 * s, cy - r, cx + 0.11 * s, cy + r, outline=W, width=2, **kw)
            c.create_line(cx - r, cy, cx + r, cy, fill=W, width=2, **kw)
            for dy in (-0.14 * s, 0.14 * s):
                hw = math.sqrt(max(0, r * r - dy * dy))
                c.create_line(cx - hw, cy + dy, cx + hw, cy + dy, fill=W, width=2, **kw)
        elif kind == "power":
            r = 0.24 * s
            c.create_arc(cx - r, cy - r + 0.03 * s, cx + r, cy + r + 0.03 * s, start=120, extent=300,
                         style="arc", outline=W, width=4, **kw)
            c.create_line(cx, cy - 0.30 * s, cx, cy - 0.04 * s, fill=W, width=4, capstyle="round", **kw)
        elif kind == "calc":
            rrect(c, cx - 0.22 * s, cy - 0.29 * s, cx + 0.22 * s, cy + 0.29 * s, max(3, s // 20),
                  fill="", outline=W, width=3, **kw)
            c.create_rectangle(cx - 0.14 * s, cy - 0.21 * s, cx + 0.14 * s, cy - 0.09 * s,
                               fill=W, outline="", **kw)
            for row in range(3):
                for col in range(3):
                    x, y = cx - 0.14 * s + col * 0.105 * s, cy - 0.02 * s + row * 0.09 * s
                    c.create_rectangle(x, y, x + 0.07 * s, y + 0.06 * s, fill=W, outline="", **kw)
        elif kind == "music":
            rx, ry = 0.09 * s, 0.07 * s
            heads = ((cx - 0.13 * s, cy + 0.17 * s), (cx + 0.15 * s, cy + 0.11 * s))
            for hx, hy in heads:
                c.create_oval(hx - rx, hy - ry, hx + rx, hy + ry, fill=W, outline="", **kw)
            (lx, ly), (qx, qy) = heads
            sl, sr = lx + rx - 0.02 * s, qx + rx - 0.02 * s          # stems on the right side
            c.create_line(sl, ly, sl, cy - 0.20 * s, fill=W, width=max(2, s // 28), **kw)
            c.create_line(sr, qy, sr, cy - 0.26 * s, fill=W, width=max(2, s // 28), **kw)
            c.create_polygon(sl, cy - 0.20 * s, sr, cy - 0.26 * s, sr, cy - 0.17 * s, sl, cy - 0.11 * s,
                             fill=W, outline="", **kw)
        elif kind == "tetris":
            u = 0.15 * s                               # a T piece and an L piece
            for col, row in ((0, 0), (1, 0), (2, 0), (1, 1), (0, 2.2), (0, 3.2), (1, 3.2)):
                x, y = cx - 1.5 * u + col * u, cy - 0.33 * s + row * u * 0.95
                c.create_rectangle(x + 1, y + 1, x + u - 1, y + u - 1, fill=W, outline="", **kw)
        elif kind == "g2048":
            c.create_text(cx, cy, text="2048", fill=W, font=self.font(max(8, int(s * 0.25)), True), **kw)
        elif kind == "mines":
            r = 0.17 * s
            for k in range(4):
                a = k * math.pi / 4
                c.create_line(cx - 0.29 * s * math.cos(a), cy - 0.29 * s * math.sin(a), cx + 0.29 * s * math.cos(a),
                              cy + 0.29 * s * math.sin(a), fill=W, width=max(2, s // 16), **kw)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=W, outline="", **kw)
            c.create_oval(cx - 0.09 * s, cy - 0.09 * s, cx - 0.02 * s, cy - 0.02 * s, fill=body, outline="", **kw)
        elif kind == "snake":
            c.create_line(cx - 0.3 * s, cy + 0.2 * s, cx - 0.05 * s, cy + 0.2 * s, cx - 0.05 * s, cy - 0.05 * s,
                          cx + 0.2 * s, cy - 0.05 * s, cx + 0.2 * s, cy - 0.22 * s, fill=W, width=max(4, int(s * 0.11)),
                          joinstyle="round", capstyle="round", **kw)
            c.create_oval(cx + 0.27 * s, cy + 0.12 * s, cx + 0.35 * s, cy + 0.2 * s, fill="#ffd23f", outline="", **kw)
        elif kind == "flappy":
            c.create_oval(cx - 0.24 * s, cy - 0.18 * s, cx + 0.2 * s, cy + 0.18 * s, fill=W, outline="", **kw)
            c.create_polygon(cx - 0.2 * s, cy, cx - 0.04 * s, cy - 0.12 * s, cx - 0.02 * s, cy + 0.06 * s,
                             fill=shade(body, 0.6), outline="", **kw)
            c.create_oval(cx + 0.04 * s, cy - 0.12 * s, cx + 0.14 * s, cy - 0.02 * s, fill=body, outline="", **kw)
            c.create_polygon(cx + 0.18 * s, cy - 0.02 * s, cx + 0.34 * s, cy + 0.03 * s, cx + 0.18 * s, cy + 0.09 * s,
                             fill="#f0913a", outline="", **kw)
        elif kind == "tic80":
            c.create_text(cx, cy - 0.08 * s, text="TIC", fill=W, font=self.font(max(8, int(s * 0.26)), True), **kw)
            c.create_text(cx, cy + 0.2 * s, text="80", fill="#f4f4f4", font=self.font(max(7, int(s * 0.16)), True), **kw)
        elif kind == "gamepad":
            rrect(c, cx - 0.32 * s, cy - 0.16 * s, cx + 0.32 * s, cy + 0.18 * s, max(3, s // 8), fill=W, outline="", **kw)
            t = max(2, s // 14)
            c.create_line(cx - 0.2 * s, cy, cx - 0.06 * s, cy, fill=body, width=t, **kw)
            c.create_line(cx - 0.13 * s, cy - 0.07 * s, cx - 0.13 * s, cy + 0.07 * s, fill=body, width=t, **kw)
            for dx, dy in ((0.13, -0.04), (0.21, 0.04)):
                c.create_oval(cx + (dx - 0.035) * s, cy + (dy - 0.035) * s, cx + (dx + 0.035) * s,
                              cy + (dy + 0.035) * s, fill=body, outline="", **kw)
        elif kind == "tv":
            # a screen on a little stand
            x1, y1, x2, y2 = cx - 0.3 * s, cy - 0.22 * s, cx + 0.3 * s, cy + 0.16 * s
            rrect(c, x1, y1, x2, y2, max(2, s // 14), fill="", outline=W, width=max(2, s // 14), **kw)
            c.create_line(cx, y2, cx, y2 + 0.08 * s, fill=W, width=max(2, s // 14), **kw)
            c.create_line(cx - 0.14 * s, y2 + 0.1 * s, cx + 0.14 * s, y2 + 0.1 * s, fill=W, width=max(2, s // 14),
                          capstyle="round", **kw)
        elif kind == "doc":
            # a page with a folded corner and lines of text
            x1, y1, x2, y2, f = cx - 0.22 * s, cy - 0.3 * s, cx + 0.22 * s, cy + 0.3 * s, 0.14 * s
            c.create_polygon(x1, y1, x2 - f, y1, x2, y1 + f, x2, y2, x1, y2, fill=W, outline="", **kw)
            c.create_polygon(x2 - f, y1, x2 - f, y1 + f, x2, y1 + f, fill=shade(body, 0.45), outline="", **kw)
            for i in range(4):
                ly = y1 + 0.24 * s + i * 0.1 * s
                c.create_line(x1 + 0.07 * s, ly, x2 - (0.07 if i < 3 else 0.18) * s, ly, fill=body,
                              width=max(2, s // 22), **kw)
        elif kind == "photo":
            x1, y1, x2, y2 = cx - 0.3 * s, cy - 0.23 * s, cx + 0.3 * s, cy + 0.23 * s
            rrect(c, x1, y1, x2, y2, max(3, s // 16), fill="", outline=W, width=max(2, s // 16), **kw)
            c.create_polygon(x1 + 0.05 * s, y2 - 0.05 * s, cx - 0.08 * s, cy - 0.05 * s, cx + 0.04 * s,
                             cy + 0.07 * s, cx + 0.12 * s, cy, x2 - 0.05 * s, y2 - 0.05 * s, fill=W, outline="", **kw)
            r = 0.055 * s
            c.create_oval(cx + 0.12 * s - r, cy - 0.12 * s - r, cx + 0.12 * s + r, cy - 0.12 * s + r,
                          fill=W, outline="", **kw)
        elif kind == "draw":
            # a pencil, drawn diagonally from bottom-left (tip) to top-right
            ux, uy, w2 = 0.707, -0.707, 0.075 * s
            nx, ny = -uy, ux                           # across the pencil
            tip = (cx - 0.27 * s, cy + 0.27 * s)
            b0 = (tip[0] + ux * 0.13 * s, tip[1] + uy * 0.13 * s)          # end of the point
            b1 = (tip[0] + ux * 0.62 * s, tip[1] + uy * 0.62 * s)          # end of the body
            c.create_polygon(tip[0], tip[1], b0[0] + nx * w2, b0[1] + ny * w2, b0[0] - nx * w2, b0[1] - ny * w2,
                             fill=W, outline="", **kw)
            c.create_polygon(b0[0] + nx * w2 + ux * 2, b0[1] + ny * w2 + uy * 2, b1[0] + nx * w2, b1[1] + ny * w2,
                             b1[0] - nx * w2, b1[1] - ny * w2, b0[0] - nx * w2 + ux * 2, b0[1] - ny * w2 + uy * 2,
                             fill=W, outline="", **kw)
            c.create_line(cx - 0.3 * s, cy + 0.33 * s, cx + 0.05 * s, cy + 0.33 * s, fill=W,
                          width=max(2, s // 18), capstyle="round", **kw)
        elif kind == "sun":
            r = 0.13 * s
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=W, outline="", **kw)
            for k in range(8):
                a = k * math.pi / 4
                c.create_line(cx + 0.2 * s * math.cos(a), cy + 0.2 * s * math.sin(a), cx + 0.3 * s * math.cos(a),
                              cy + 0.3 * s * math.sin(a), fill=W, width=max(2, s // 14), capstyle="round", **kw)
        elif kind == "wifi":
            by = cy + 0.2 * s
            for r in (0.34 * s, 0.23 * s, 0.12 * s):
                c.create_arc(cx - r, by - r, cx + r, by + r, start=45, extent=90, style="arc",
                             outline=W, width=max(2, s // 12), **kw)
            c.create_oval(cx - 0.05 * s, by - 0.05 * s, cx + 0.05 * s, by + 0.05 * s, fill=W, outline="", **kw)
        elif kind == "bluetooth":
            u = 0.14 * s
            c.create_line(cx - u, cy - u, cx + u, cy + u, cx, cy + 2.1 * u, cx, cy - 2.1 * u, cx + u, cy - u,
                          cx - u, cy + u, fill=W, width=max(2, s // 14), joinstyle="miter", **kw)
        elif kind == "usb":
            w2 = max(2, s // 14)
            c.create_line(cx, cy + 0.26 * s, cx, cy - 0.22 * s, fill=W, width=w2, **kw)
            c.create_polygon(cx, cy - 0.33 * s, cx - 0.07 * s, cy - 0.21 * s, cx + 0.07 * s, cy - 0.21 * s,
                             fill=W, outline="", **kw)
            c.create_line(cx, cy + 0.1 * s, cx - 0.14 * s, cy - 0.02 * s, cx - 0.14 * s, cy - 0.1 * s,
                          fill=W, width=w2, **kw)
            c.create_line(cx, cy + 0.04 * s, cx + 0.14 * s, cy - 0.06 * s, cx + 0.14 * s, cy - 0.14 * s,
                          fill=W, width=w2, **kw)
            c.create_oval(cx - 0.19 * s, cy - 0.16 * s, cx - 0.09 * s, cy - 0.06 * s, fill=W, outline="", **kw)
            c.create_rectangle(cx + 0.1 * s, cy - 0.2 * s, cx + 0.18 * s, cy - 0.12 * s, fill=W, outline="", **kw)
            c.create_oval(cx - 0.06 * s, cy + 0.22 * s, cx + 0.06 * s, cy + 0.34 * s, fill=W, outline="", **kw)
        else:      # "letter" or an unknown icon name: first letter of the app name
            ch = next((ch for ch in name if ch.isalnum()), "?").upper()
            c.create_text(cx, cy, text=ch, font=self.font(max(10, int(0.48 * s)), True), fill=W, **kw)

    # ---------------------------------------------------- carousel handling
    def set_offset(self, x):
        dx = x - self.offset_x
        if dx:
            self.c.move("pages", dx, 0)
            self.offset_x = x

    def animate_offset(self, target, steps=6, delay=28):
        if self._anim is not None:
            self.root.after_cancel(self._anim)
            self._anim = None
        start = self.offset_x
        if abs(target - start) < 0.5:
            self.set_offset(target)
            return

        def step(i):
            if i >= steps:
                self.set_offset(target)
                self._anim = None
                return
            t = i / float(steps)
            self.set_offset(start + (target - start) * (1 - (1 - t) ** 3))
            self._anim = self.root.after(delay, lambda: step(i + 1))
        step(1)

    def go_page(self, p):
        self.page = int(clamp(p, 0, self.P - 1))
        self.update_nav()
        self.animate_offset(-self.page * self.W)

    def update_nav(self):
        for b, ok in ((self.prev_btn, self.page > 0), (self.next_btn, self.page < self.P - 1)):
            b.enabled = ok
            b.recolor(self.c, ACCENT if ok else DISABLED)
            b.down = False
        for i, d in enumerate(self.dots):
            self.c.itemconfig(d, fill=ACCENT if i == self.page else DISABLED)

    # ------------------------------------------------------------- opening
    def zoom(self, rect, color, done):
        """Icon grows to fill the screen (like opening a title on a 3DS)."""
        x1, y1, x2, y2 = rect
        W, H = self.W, self.H
        self.busy = True
        item = rrect(self.c, x1, y1, x2, y2, 10, fill=color, outline="", tags="zoom")
        steps = 5

        def step(i):
            e = 1 - (1 - i / float(steps)) ** 2
            self.c.coords(item, *rrect_pts(x1 * (1 - e), y1 * (1 - e), x2 + (W - x2) * e,
                                           y2 + (H - y2) * e, 10 * (1 - e)))
            if i < steps:
                self.root.after(30, lambda: step(i + 1))
            else:
                try:
                    done()
                finally:
                    self.c.delete("zoom")
                    self.busy = False
        step(1)

    def zoom_tile(self, btn, color, go):
        x1, y1, x2, y2 = btn.tile
        ox = self.offset_x
        self.zoom((x1 + ox, y1, x2 + ox, y2), color, go)

    def open_app(self, app, btn):
        if app.get("folder") is not None:
            self.zoom_tile(btn, app["color"], lambda: self.open_folder(app))
            return
        if app.get("screen") == "settings":
            self.settings_page = "menu"             # from the home menu, Settings starts at the top
        if "screen" in app:
            go = lambda: self.open_screen(SCREENS[app["screen"]])
        else:
            go = lambda: self.launch_external(app)
        self.zoom_tile(btn, app["color"], go)

    def open_add_screen(self):
        self.addapp_scroll = 0
        self.open_screen(AddAppScreen)

    def open_screen(self, cls):
        self.close_screen()
        c, W, H = self.c, self.W, self.H
        s = cls(self)
        self.screen = s
        if s.chrome:
            chrome = ("scr", "chrome")         # bars stay above scrolling content
            c.create_rectangle(0, 0, W, H, fill=BG, outline="", tags="scr")
            c.create_rectangle(0, 0, W, SB, fill=BAR, outline="", tags=chrome)
            c.create_line(0, SB, W, SB, fill=BAR_LINE, tags=chrome)
            self.screen_title = self.text(W / 2, SB / 2, s.title, 13, True, INK, "center", chrome)
            self.screen_clock = self.text(W - 8, SB / 2, "", 11, False, MUTED, "e", chrome)
            c.create_rectangle(0, H - BB, W, H, fill=BAR, outline="", tags=chrome)
            c.create_line(0, H - BB, W, H - BB, fill=BAR_LINE, tags=chrome)
            acts = s.bar_actions()             # e.g. Clock's "Stopwatch" button
            gap = 6
            bw = (W - 16 - gap * len(acts)) / float(len(acts) + 1)
            self.make_button(s.buttons, (8, H - BB + 5, 8 + bw, H - 5), "Back", ACCENT,
                             s.back, chrome, px=14)
            if bw >= 90:                       # the arrow only fits on a wide Back button
                cx, cy = 8 + bw / 2 - 32, H - BB / 2
                c.create_polygon(cx - 6, cy, cx + 4, cy - 8, cx + 4, cy + 8, fill="#ffffff", outline="",
                                 tags=chrome)
            for i, (label, cb) in enumerate(acts):
                x1 = 8 + (i + 1) * (bw + gap)
                self.make_button(s.buttons, (x1, H - BB + 5, x1 + bw, H - 5), label, "#6c7380",
                                 cb, chrome, px=14)
            s.build(SB, H - BB)
            c.tag_raise("chrome")
        else:
            self.screen_clock = self.screen_title = None
            s.build(0, H)
        self._last.pop("sc", None)
        self.update_status()

    def close_screen(self):
        if self.modal is not None:
            self.close_dialog()
        s = self.screen
        if s is not None:
            self.screen = None
            self.screen_clock = self.screen_title = None
            s.cancel_timers()
            try:
                s.close()
            except Exception as e:      # never let a screen trap the user
                print("screen close error:", e, file=sys.stderr)
            self.c.delete("scr")
            drop_images(s)

    # ----------------------------------------------------- dialogs & toasts
    def confirm(self, msg, yes_label, yes_cb, color="#d9534f", no_label="Cancel", no_cb=None):
        c, W, H = self.c, self.W, self.H
        self.modal_sticky = no_cb is not None      # "No" does something: S1 must not skip it
        c.create_rectangle(0, 0, W, H, fill="#000000", stipple="gray25", outline="", tags="dlg")
        dw = min(W - 24, 284)
        x1 = (W - dw) // 2
        t = self.text(W / 2, 0, msg, 13, True, INK, "n", "dlg", width=dw - 28, justify="center")
        bb = c.bbox(t)
        dh = (bb[3] - bb[1] if bb else 18) + 82           # the box grows with the message
        y1 = max(2, (H - dh) // 2)
        c.move(t, 0, y1 + 14)
        c.tag_lower(rrect(c, x1, y1, x1 + dw, y1 + dh, 12, fill=CARD, outline=DISABLED, width=2, tags="dlg"), t)
        self.dialog_msg = t
        bw, by = (dw - 36) // 2, y1 + dh - 12 - 40
        self.modal = []
        self.make_button(self.modal, (x1 + 12, by, x1 + 12 + bw, by + 40), no_label, "#8a909c",
                         (lambda: (self.close_dialog(), no_cb())) if no_cb else self.close_dialog, "dlg")
        self.make_button(self.modal, (x1 + dw - 12 - bw, by, x1 + dw - 12, by + 40), yes_label, color,
                         lambda: (self.close_dialog(), yes_cb()), "dlg")

    def choose(self, title, options, current, cb, cols=2, cancel="Cancel"):
        """A dialog with one button per (label, value[, colour]); calls cb(value)."""
        c, W, H = self.c, self.W, self.H
        c.create_rectangle(0, 0, W, H, fill="#000000", stipple="gray25", outline="", tags="dlg")
        cols = min(cols, max(1, int((min(W - 24, 284) - 24) // 56)))
        rows, bh = (len(options) + cols - 1) // cols, 38
        dw, dh = min(W - 24, 284), 40 + rows * (bh + 8) + 48
        x1, y1 = (W - dw) // 2, max(2, (H - dh) // 2)
        rrect(c, x1, y1, x1 + dw, y1 + dh, 12, fill=CARD, outline=DISABLED, width=2, tags="dlg")
        self.text(W / 2, y1 + 20, self.fit(title, 13, True, dw - 24), 13, True, INK, "center", "dlg")
        self.modal = []
        bw = (dw - 24 - 8 * (cols - 1)) / float(cols)
        for i, opt in enumerate(options):
            label, value = opt[0], opt[1]
            color = opt[2] if len(opt) > 2 else (ACCENT if value == current else "#6c7380")
            if len(opt) > 2 and value == current:
                label = "✓ " + label
            bx, by = x1 + 12 + (i % cols) * (bw + 8), y1 + 40 + (i // cols) * (bh + 8)
            self.make_button(self.modal, (bx, by, bx + bw, by + bh), label, color,
                             (lambda v=value: (self.close_dialog(), cb(v))), "dlg",
                             px=12 if cols > 2 else 13)
        cy = y1 + dh - 12 - 36
        self.make_button(self.modal, (x1 + 12, cy, x1 + dw - 12, cy + 36), cancel, "#8a909c",
                         self.close_dialog, "dlg")

    # -------------------------------------------------- screen rotation
    def rotate_screen(self, deg):
        """Set the rotation for the next boot and restart; check_rotation() then
        asks to keep it and switches back by itself if nobody answers."""
        cur = current_rotation()
        err = set_boot_rotation(deg)
        if err:
            self.toast(err, 3500)
            return
        self.settings["rotation_pending"] = {"from": cur if cur is not None else 0, "to": deg}
        self.save_settings()
        self.power("reboot")

    def check_rotation(self):
        p = self.settings.get("rotation_pending")
        if not isinstance(p, dict):
            return
        if current_rotation() != p.get("to"):
            self.settings.pop("rotation_pending", None)
            self.save_settings()
            self.toast("The screen rotation did not change")
            return

        def keep():
            self.settings.pop("rotation_pending", None)
            self.save_settings()
            self.toast("Rotation kept")
        self.confirm("Keep this screen rotation?", "Keep", keep, color="#3fae6a",
                     no_label="Revert", no_cb=self.revert_rotation)
        msg = self.dialog_msg

        def countdown(n):
            if self.modal is None or self.dialog_msg != msg:
                return                              # answered
            if n <= 0:
                self.close_dialog()
                self.revert_rotation()
                return
            self.c.itemconfig(msg, text="Keep this screen rotation?\nSwitching back in %d s" % n)
            self.root.after(1000, lambda: countdown(n - 1))
        countdown(15)

    def revert_rotation(self):
        p = self.settings.pop("rotation_pending", None)
        self.save_settings()
        if not isinstance(p, dict):
            return
        err = set_boot_rotation(p.get("from") if isinstance(p.get("from"), int) else 0)
        if err:
            self.toast(err, 3500)
            return
        self.toast("Switching back…")
        self.power("reboot")

    def close_dialog(self):
        self.c.delete("dlg")
        self.modal = None
        self.prompt = None
        self.modal_sticky = False

    # ------------------------------------------------- text entry
    def fit_tail(self, text, px, bold, maxw):
        """Keep the end of a long text visible: '…ail of it'."""
        f = self.font(px, bold)
        if f.measure(text) <= maxw:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if f.measure("…" + text[mid:]) <= maxw:
                hi = mid
            else:
                lo = mid + 1
        return "…" + text[lo:]

    def ask_text(self, title, cb, secret=False, min_len=0, initial=""):
        """Full-screen text entry with an on-screen keyboard; cb(text) after OK.
        For passwords (secret) the text shows as dots; tap it to reveal."""
        self.prompt = dict(title=title, cb=cb, secret=secret, show=not secret, value=initial,
                           layer="abc", shift=0, min_len=min_len)
        self.draw_prompt()

    def draw_prompt(self):
        p, c, W, H = self.prompt, self.c, self.W, self.H
        c.delete("dlg")
        self.modal = []
        c.create_rectangle(0, 0, W, H, fill=BG, outline="", tags="dlg")
        c.create_rectangle(0, 0, W, 46, fill=BAR, outline="", tags="dlg")
        self.make_button(self.modal, (4, 6, 62, 40), "Cancel", "#8a909c", self.close_dialog, "dlg", px=12)
        ok = len(p["value"]) >= p["min_len"]
        b = self.make_button(self.modal, (W - 62, 6, W - 4, 40), "OK", ACCENT if ok else DISABLED,
                             self.submit_prompt, "dlg", px=13)
        b.enabled = ok
        self.text(W / 2, 12, self.fit(p["title"], 11, True, W - 140), 11, True, MUTED, "center", "dlg")
        field = rrect(c, 68, 21, W - 68, 42, 6, fill=CARD, outline=CARD_LINE, tags="dlg")
        shown = p["value"] if p["show"] else "•" * len(p["value"])
        self.text(W - 73, 31, self.fit_tail(shown + "|", 13, False, W - 150), 13, False, INK, "e", "dlg")
        if p["secret"]:                             # tap the field: show / hide the password
            self.modal.append(Button((68, 21, W - 68, 42), self.toggle_prompt_show, field, CARD))
        rows = [[k for k in row if k[1] != "hide"] for row in self.keyboard.layers[p["layer"]][1:]]
        y0, rh = 49, (H - 52) / float(len(rows))
        for r, row in enumerate(rows):
            unit = (W - 8) / sum(w for _, _, w in row)
            x = 4
            for label, action, w in row:
                char = action.startswith("char:") and action != "char: "
                if char and p["layer"] == "abc" and p["shift"]:
                    label = label.upper()
                if action == "shift" and p["shift"] == 2:
                    label = "⇪"
                color = (ACCENT if action == "shift" and p["shift"] else CARD if char else "#6c7380")
                self.make_button(self.modal, (x + 1, y0 + r * rh + 2, x + unit * w - 1, y0 + (r + 1) * rh - 2),
                                 label, color, (lambda a=action: self.prompt_key(a)), "dlg",
                                 px=14 if len(label) == 1 else 11, r=6, fg=INK if char else "#ffffff")
                x += unit * w

    def toggle_prompt_show(self):
        if self.prompt is not None:
            self.prompt["show"] = not self.prompt["show"]
            self.draw_prompt()

    def prompt_key(self, action):
        p = self.prompt
        if p is None:
            return
        if action == "shift":
            p["shift"] = (p["shift"] + 1) % 3
        elif action.startswith("layer:"):
            p["layer"], p["shift"] = action[6:], 0
        elif action == "key:BackSpace":
            p["value"] = p["value"][:-1]
        elif action == "key:Return":
            self.submit_prompt()
            return
        elif action.startswith("char:"):
            ch = action[5:]
            if p["layer"] == "abc" and p["shift"]:
                ch = ch.upper()
            if len(p["value"]) < 128:
                p["value"] += ch
            if p["shift"] == 1:
                p["shift"] = 0
        else:
            return
        self.draw_prompt()

    def submit_prompt(self):
        p = self.prompt
        if p is None:
            return
        if len(p["value"]) < p["min_len"]:
            self.toast("At least %d characters" % p["min_len"])
            return
        cb, value = p["cb"], p["value"]
        self.close_dialog()
        cb(value)

    def toast(self, text, ms=2200):
        c = self.c
        c.delete("toast")
        self._toast_n += 1
        n = self._toast_n
        f = self.font(12, True)
        tw = min(self.W - 16, f.measure(text) + 24)
        y2 = self.H - BB - 8
        x1 = (self.W - tw) / 2
        rrect(c, x1, y2 - 26, x1 + tw, y2, 10, fill=INK, outline="", tags="toast")
        c.create_text(self.W / 2, y2 - 13, text=text, font=f, fill=BG, width=tw - 8, tags="toast")
        c.tag_raise("toast")
        self.root.after(ms, lambda: n == self._toast_n and c.delete("toast"))

    # ------------------------------------------------- external applications
    def launch_external(self, app):
        if self.run is not None:
            return
        cmd = None
        for cand in app["cmd"]:
            if shutil.which(cand[0]):
                cmd = [a.replace("{W}", str(self.W)).replace("{H}", str(self.H))
                       .replace("{Z}", "%.2f" % (self.browser_zoom / 100.0)) for a in cand]
                break
        if cmd is None:
            self.toast("%s is not installed" % self.fit(app["name"], 12, True, 150))
            return
        before = self.wm.ids()
        try:
            env = dict(os.environ)
            env.update(app.get("env") or {})
            proc = subprocess.Popen(cmd, start_new_session=True, cwd=os.path.expanduser("~"), env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError:
            self.toast("Could not start %s" % self.fit(app["name"], 12, True, 150))
            return
        self.run = dict(app=app, proc=proc, t0=time.time(), before=before,
                        wins=set(), handoff=False, shown=False)
        # splash until the app's window shows up
        W, H, col = self.W, self.H, app["color"]
        self.c.create_rectangle(0, 0, W, H, fill=col, outline="", tags="splash")
        self.text(W / 2, H / 2 - 10, self.fit(app["name"], 18, True, W - 24), 18, True,
                  "#ffffff", "center", "splash")
        self.text(W / 2, H / 2 + 16, "Starting…", 12, False, shade(col, 0.6), "center", "splash")
        self.origin = (self.root.winfo_rootx(), self.root.winfo_rooty())     # (where the bars go)
        if not self.side.ok:
            self.homebtn.show()                # HOME also cancels a slow start (S1 does without it)
        self._app_job = self.root.after(400, self.poll_app)

    def poll_app(self):
        """Follow the running app: its process and, when possible, its windows."""
        self._app_job = None
        r = self.run
        if r is None:
            return
        code = r["proc"].poll()
        age = time.time() - r["t0"]
        cur = self.wm.ids() if r["before"] is not None else None
        if cur is not None:
            fresh = cur - r["before"] - r["wins"]
            if fresh:
                if not r["wins"] and r["app"].get("gamepad"):
                    if self.gamepad.embed(max(fresh), self.pad_top()):     # gamepad underneath
                        r["embedded"] = max(fresh)
                    else:
                        self.wm.place_top(fresh, self.W, self.pad_top())
                        r["fixes"] = 0
                elif not r["wins"]:
                    self.wm.fit(fresh)             # only the first window, not later dialogs
                r["wins"] |= fresh
                if self.keyboard.visible:
                    self.fit_app_window()
            elif r["wins"] and not (r["wins"] & cur) and not r.get("embedded"):
                self.end_app()                     # the app's last window was closed
                return
        if code is not None and r.get("embedded"):
            self.end_app()                         # the game quit (its window is ours, not listed)
            return
        if code is not None and not r["handoff"]:
            if (cur is not None and r["wins"] & cur) or (age < HANDOFF_S and code == 0):
                # A single-instance app (pcmanfm, chromium...) passed the job to a
                # copy that was already running; follow its windows instead.
                r["handoff"] = True
            else:
                self.end_app(None if age >= HANDOFF_S else
                             "%s could not start" % self.fit(r["app"]["name"], 12, True, 150))
                return
        wait = 1.5 if cur is None else APP_SHOW_S if r["handoff"] else APP_WAIT_S
        if not r["shown"] and (r["wins"] or age >= wait):
            r["shown"] = True
            self.hide_launcher()
            self.c.delete("splash")
            if r["app"].get("keyboard"):
                self.keyboard.show()
            if r["app"].get("gamepad"):
                self.homebtn.hide()                # the gamepad has its own Home button
                self.gamepad.show(self.pad_top())
        if r.get("embedded"):
            self.gamepad.keep_embedded()
        elif r["app"].get("gamepad") and r["wins"] and cur is not None and r.get("fixes", 0) < 12:
            # Games (SDL) may move or resize their window after it first shows,
            # and some window managers keep a title bar: check and put it back.
            alive = r["wins"] & cur
            bad = self.wm.off_top(alive, self.W, self.pad_top()) if alive else False
            if bad or (bad is None and r.get("fixes", 0) < 4):  # can't check: just place it a few times
                r["fixes"] = r.get("fixes", 0) + 1
                self.wm.place_top(alive, self.W, self.pad_top())
            elif bad is False:
                r["fixes"] = 0                      # fits; fix it again if the game moves later
        if not self.gamepad.visible and not self.side.ok:
            self.homebtn.lift()
        self.keyboard.lift()
        self.gamepad.lift()
        self._app_job = self.root.after(500, self.poll_app)

    def fit_app_window(self):
        """Fit the app's windows above the on-screen keyboard, or full screen again."""
        r = self.run
        if r is None or not r["wins"]:
            return
        alive = r["wins"] & (self.wm.ids() or set())
        for w in alive:
            if self.keyboard.visible:
                self.wm.shrink(w, self.W, self.H - self.keyboard.H)
            else:
                self.wm.fit({w})

    def end_app(self, msg=None):
        """Close the running app (if still open) and bring the menu back."""
        r, self.run = self.run, None
        if self._app_job is not None:
            self.root.after_cancel(self._app_job)
            self._app_job = None
        if r is None:
            return
        p = r["proc"]
        if p.poll() is None:
            signal_group(p, signal.SIGTERM)
            self.root.after(1500, lambda: signal_group(p, signal.SIGKILL))
        if r["handoff"] and r["wins"]:
            alive = r["wins"] & (self.wm.ids() or set())
            if alive:
                self.wm.close(alive)
        self.keyboard.hide(refit=False)
        self.gamepad.hide()
        self.homebtn.hide()
        self.c.delete("splash")
        self.show_launcher()
        if msg:
            self.toast(msg)

    def hide_launcher(self):
        if not self.hidden:
            self.hidden = True
            self.root.withdraw()

    def show_launcher(self):
        if self.hidden:
            self.hidden = False
            self.root.deiconify()
            if not self.dev:
                self.root.geometry("%dx%d+0+0" % (self.W, self.H))
        self.root.lift()

    def exit_to_desktop(self):
        if self.closing:
            return
        self.closing = True
        self.end_app()
        self.close_screen()
        self.save_settings()
        self.music.shutdown()
        self.stop_shrink()
        self.tvout.stop()
        self.tvdesk.stop()
        self.side.stop()
        if self.bt is not None:
            self.bt.stop_scan()
        self.backlight.finish()
        self.keyboard.hide(refit=False)
        self.gamepad.hide()
        self.homebtn.hide()
        self.root.withdraw()
        self.root.after_idle(self.root.destroy)    # after the current touch event is done

    def power(self, action):
        if self.dev:
            self.toast("Dev mode: would %s" % ("restart" if action == "reboot" else "shut down"))
            return
        self.toast("Restarting..." if action == "reboot" else "Shutting down...")
        self.save_settings()
        self.root.update_idletasks()
        try:
            r = subprocess.run(["sudo", "-n", "systemctl", action], timeout=15,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode != 0:
                self.toast("Permission denied (sudo)")
        except (OSError, subprocess.SubprocessError):
            self.toast("Could not run systemctl")

    # ---------------------------------------------------------- status bar
    def _set(self, key, item, value):
        if self._last.get(key) != value:
            self._last[key] = value
            self.c.itemconfig(item, text=value)

    def update_status(self):
        lt = time.localtime()
        clock = time.strftime("%H:%M" if self.h24 else "%I:%M %p", lt)
        if not self.h24:
            clock = clock.lstrip("0")
        t = cpu_temp()
        self._set("clock", self.clock_id, clock)
        self._set("date", self.date_id, ("▸ " + self.folder["name"]) if self.folder is not None else
                  time.strftime("%a ", lt) + str(lt.tm_mday) + time.strftime(" %b", lt))
        self._set("temp", self.temp_id, "%d°C" % round(t) if t is not None else "")
        self._set("note", self.note_id, "♪" if self.music is not None and self.music.state == "playing" else "")
        if self.screen_clock is not None:
            self._set("sc", self.screen_clock, clock)
        up = network_up()
        if self._last.get("net") != up:
            self._last["net"] = up
            for w in self.wifi:
                self.c.itemconfig(w, fill=ACCENT if up else DISABLED)

    def tick(self):
        try:
            if not self.hidden:
                self.update_status()
                if self.screen is not None:
                    self.screen.tick()
                if not self.dev and self.run is None:
                    self.root.lift()        # stay above the desktop panel
        finally:
            self.root.after(1000 - int((time.time() % 1) * 1000) + 20, self.tick)

    # ------------------------------------------------------- touch handling
    def active_buttons(self):
        if self.modal is not None:
            return self.modal
        if self.screen is not None:
            return self.screen.buttons
        return self.home_buttons

    def inside(self, b, x, y, slop=0):
        x1, y1, x2, y2 = b.rect
        if b.paged:
            x1, x2 = x1 + self.offset_x, x2 + self.offset_x
        return x1 - slop <= x <= x2 + slop and y1 - slop <= y <= y2 + slop

    def hit(self, x, y):
        for b in reversed(self.active_buttons()):
            if b.enabled and self.inside(b, x, y):
                return b
        return None

    def cancel_long_press(self):
        if self._lp_job is not None:
            self.root.after_cancel(self._lp_job)
            self._lp_job = None

    def _long_press(self, b):
        self._lp_job = None
        if self.down and self.pressed is b and b.down and not self.dragging:
            b.press(self.c, False)
            self.pressed = None
            self.ask_remove(b.app)

    def _press(self, e):
        if self.busy or self.closing or self.run is not None:
            return
        self.down, self.moved, self.dragging = True, False, False
        self.p0 = (e.x, e.y)
        self.samples = [(time.time(), e.x)]
        self.cancel_long_press()
        if self._anim is not None:
            self.root.after_cancel(self._anim)
            self._anim = None
        self.pressed = self.hit(e.x, e.y)
        if self.pressed:
            self.pressed.press(self.c, True)
            if self.pressed.app is not None and self.screen is None and self.modal is None:
                b = self.pressed
                self._lp_job = self.root.after(LONG_PRESS_MS, lambda: self._long_press(b))
        if self.screen is not None and self.modal is None:
            self.screen.on_press(e.x, e.y)

    def _motion(self, e):
        if not self.down:
            return
        dx, dy = e.x - self.p0[0], e.y - self.p0[1]
        if not self.moved and (abs(dx) > DRAG_PX or abs(dy) > DRAG_PX):
            self.moved = True
            self.cancel_long_press()
        home = self.screen is None and self.modal is None
        if home:
            self.samples = (self.samples + [(time.time(), e.x)])[-6:]
            if not self.dragging and self.moved and abs(dx) > abs(dy) and SB <= self.p0[1] <= self.H - BB:
                self.dragging = True
                if self.pressed:
                    self.pressed.press(self.c, False)
                    self.pressed = None
                self.drag_anchor = (e.x, self.offset_x)
            if self.dragging:
                new = self.drag_anchor[1] + (e.x - self.drag_anchor[0])
                lo = -(self.P - 1) * self.W
                if new > 0:
                    new *= 0.35                      # rubber band at the ends
                elif new < lo:
                    new = lo + (new - lo) * 0.35
                self.set_offset(new)
                return
        if self.pressed:
            self.pressed.press(self.c, self.inside(self.pressed, e.x, e.y, TAP_SLOP))
        if self.screen is not None and self.modal is None:
            self.screen.on_motion(e.x, e.y)

    def _release(self, e):
        if not self.down:
            return
        self.down = False
        self.cancel_long_press()
        scr = self.screen
        if self.dragging:
            self.dragging = False
            self.finish_drag()
            return
        b, self.pressed = self.pressed, None
        fire = False
        if b:
            # Decide by where the finger was last tracked: resistive panels often
            # report a stray position at the moment the finger lifts.
            fire = b.down and b.cb is not None
            b.press(self.c, False)
        if scr is not None and self.modal is None:
            scr.on_release(e.x, e.y)
        if fire:
            b.cb()
        if self.screen is None and self.modal is None and not self.busy and not self.closing:
            self.animate_offset(-self.page * self.W)      # re-align if a slide was interrupted

    def finish_drag(self):
        t1, x1 = self.samples[-1]
        t0, x0 = next((s for s in self.samples if t1 - s[0] <= 0.15), self.samples[0])
        v = (x1 - x0) / (t1 - t0) if t1 > t0 else 0.0     # px per second
        moved = self.offset_x - (-self.page * self.W)
        target = self.page
        if moved < -self.W * 0.2 or v < -350:
            target += 1
        elif moved > self.W * 0.2 or v > 350:
            target -= 1
        self.go_page(target)


SCREENS = dict(settings=SettingsScreen, clock=ClockScreen, calc=CalcScreen, music=MusicScreen,
               tetris=TetrisScreen, draw=DrawScreen, gallery=GalleryScreen, g2048=G2048Screen,
               mines=MinesScreen, snake=SnakeScreen, flappy=FlappyScreen, tic80=Tic80Screen, docs=DocsScreen,
               sysinfo=InfoScreen, torch=TorchScreen, power=PowerScreen, addapp=AddAppScreen)


# ======================================================================= main
def install():
    """Add HomeMenu to the Raspberry Pi menu and start it at login."""
    home = os.path.expanduser("~")
    exec_line = " ".join(desktop_quote(a) for a in (sys.executable, os.path.abspath(__file__)))
    entry = ("[Desktop Entry]\nType=Application\nName=HomeMenu\n"
             "Comment=Touch home menu for the 4DPi display\nExec=%s\n"
             "Icon=user-home\nCategories=Utility;\nTerminal=false\n" % exec_line)
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    for d in (os.path.join(data_home, "applications"), os.path.join(CONFIG_DIR, os.pardir, "autostart")):
        d = os.path.normpath(d)
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, DESKTOP_ID)
            with open(path, "w") as f:
                f.write(entry)
            print("wrote", path)
        except OSError as e:
            print("could not write to %s: %s" % (d, e), file=sys.stderr)
            return 1
    return 0


def backlight_test():
    """Print every backlight device and step the one HomeMenu uses."""
    try:
        names = sorted(os.listdir(BACKLIGHT_ROOT))
    except OSError:
        names = []
    if not names:
        print("No devices in %s - is the 4D kernel pack installed?" % BACKLIGHT_ROOT)
    for n in names:
        d = os.path.join(BACKLIGHT_ROOT, n)
        print("%-14s brightness=%s max_brightness=%s%s" % (
            n, read_file(os.path.join(d, "brightness"), "?"),
            read_file(os.path.join(d, "max_brightness"), "?"),
            "  (on/off only)" if n in ONOFF_BACKLIGHTS else ""))
    if not any(n.endswith("-pwm") for n in names):
        print("\nNo *-pwm device: the pwmbl module is not loaded. Try:  sudo modprobe pwmbl")
        print("and make sure 'pwmbl' is listed in /etc/modules.")
    bl = Backlight()
    if not bl.dimmable:
        return 1
    print("\nUsing %s (0..%d), write access: %s" % (bl.name, bl.max, bl.mode or "NONE"))
    if bl.mode is None:
        print("No permission: run with sudo, or install the udev rule from the notes.")
        return 1
    start = bl.level
    for pct in (100, 60, 30, 10, 100):
        level = int(round(pct * bl.max / 100.0))
        bl.set(level)
        bl.finish()
        print("  set %3d%% -> brightness now %s" % (pct, read_file(bl.path, "?")))
        time.sleep(1.5)
    bl.set(start)
    bl.finish()
    print("\nIf the screen did not change, move jumper J1 to PWM.")
    return 0


def music_test():
    """Check sound without the menu: cards, mpv's outputs, then 4 s of a song."""
    mpv = shutil.which("mpv")
    if not mpv:
        print("mpv is not installed:  sudo apt install mpv")
        return 1
    print(subprocess.run([mpv, "--version"], stdout=subprocess.PIPE, universal_newlines=True)
          .stdout.splitlines()[0])
    print("\nSound cards (/proc/asound/cards):")
    print(read_file("/proc/asound/cards", "  none - is dtparam=audio=on in /boot/config.txt?"))
    out = subprocess.run([mpv, "--audio-device=help"], stdout=subprocess.PIPE, universal_newlines=True).stdout
    print("\n" + out.strip())
    devices = re.findall(r"^\s*'([^']+)' \((.*)\)\s*$", out, re.M)
    jack = headphone_device(devices)
    data, _ = load_json(SETTINGS_FILE, {})
    saved = data.get("music_device") if isinstance(data, dict) else None
    device = saved or jack or "auto"
    print("\nHeadphone jack: %s\nHomeMenu uses: %s%s" % (jack or "not found", device,
                                                         " (chosen in Music > Output)" if saved else ""))
    sources = [(d, d, "local") for d in music_dirs()] + [(p, p, "usb") for p in removable_mounts()]
    tracks = scan_music(sources)[:1]
    if not tracks:
        print("\nNo songs found in %s or on USB drives." % ", ".join(MUSIC_DIRS))
        return 1
    print("\nPlaying 4 seconds of %s on %s - mpv's messages follow:\n" % (tracks[0]["path"], device))
    sys.stdout.flush()                      # keep our lines before mpv's own output
    r = subprocess.run([mpv, "--no-video", "--audio-display=no", "--length=4",
                        "--audio-device=" + device, tracks[0]["path"]])
    print("\nmpv exit code %d." % r.returncode)

    print("\nNow the way HomeMenu plays it (mpv controlled through its socket):")
    sock_path = os.path.join(tempfile.gettempdir(), "homemenu-mpv-test-%d.sock" % os.getpid())
    args = [a for a in mpv_args(mpv, sock_path, 70, device) if a != "--no-terminal"]
    args.insert(1, "--msg-level=all=warn")          # let mpv print its problems here
    print("  " + " ".join(shlex.quote(a) for a in args))
    sys.stdout.flush()
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, start_new_session=True)
    sock, t0 = None, time.time()
    while sock is None and time.time() - t0 < 10 and p.poll() is None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(sock_path)
            sock = s
        except OSError:
            s.close()
            time.sleep(0.1)
    if sock is None:
        print("  could not connect to mpv (exit code %s)" % p.poll())
        signal_group(p, signal.SIGKILL)
        return 1
    print("  connected after %.1f s" % (time.time() - t0))
    for cmd in (["observe_property", 1, "pause"], ["observe_property", 2, "duration"],
                ["observe_property", 3, "current-ao"], ["observe_property", 4, "audio-device"],
                ["loadfile", tracks[0]["path"], "replace"], ["set_property", "pause", False]):
        sock.sendall(json.dumps({"command": cmd}, ensure_ascii=False).encode("utf-8") + b"\n")
    sock.settimeout(0.2)
    buf, end, last_ask, best = b"", time.time() + 6, 0.0, 0.0
    while time.time() < end:
        if time.time() - last_ask > 1:
            last_ask = time.time()
            sock.sendall(b'{"command": ["get_property", "time-pos"], "request_id": 7}\n')
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        if not chunk:
            break
        buf += chunk
        lines = buf.split(b"\n")
        buf = lines.pop()
        for line in lines:
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if msg.get("request_id") == 7:
                pos = msg.get("data")
                if isinstance(pos, (int, float)):
                    best = max(best, pos)
                print("  time-pos: %s" % pos)
            elif msg.get("event") or msg.get("error") != "success":
                print("  mpv: %s" % json.dumps(msg, ensure_ascii=False))
    try:
        sock.sendall(b'{"command": ["quit"]}\n')
    except OSError:
        pass
    sock.close()
    try:
        p.wait(timeout=2)
    except subprocess.TimeoutExpired:
        signal_group(p, signal.SIGKILL)
    if best > 0.9:
        print("\nOK: the song's time moved (to %.1f s)." % best)
    else:
        print("\nThe song's time did not move: mpv cannot output sound on '%s'." % device)
        print("Try another device from the list above, e.g.:")
        print("  mpv --no-video --length=4 --audio-device='<name>' %s" % shlex.quote(tracks[0]["path"]))
    print("Please copy everything above if you need help.")
    return 0


def main():
    if os.environ.get("HOMEMENU_TV") == "1":       # started by the desktop on the TV: HomeMenu is on :0
        return
    ap = argparse.ArgumentParser(description="3DS-style touch launcher for the 4DPi-24-HAT")
    ap.add_argument("--windowed", action="store_true",
                    help="development mode: normal window, mouse cursor, power actions disabled")
    ap.add_argument("--size", metavar="WxH", help="force a size, e.g. 320x240 or 240x320")
    ap.add_argument("--install", action="store_true",
                    help="add HomeMenu to the Pi menu and start it at login, then exit")
    ap.add_argument("--music-test", action="store_true",
                    help="list sound outputs and play 4 s of a song with mpv's messages, then exit")
    ap.add_argument("--backlight-test", action="store_true",
                    help="list backlight devices, step the brightness, then exit")
    args = ap.parse_args()
    if args.backlight_test:
        sys.exit(backlight_test())
    if args.music_test:
        sys.exit(music_test())
    if args.install:
        sys.exit(install())

    if args.size:
        try:
            W, H = (int(v) for v in args.size.lower().split("x"))
        except ValueError:
            ap.error("--size must look like 320x240")
    root = tk.Tk()
    if not args.size:
        if args.windowed:
            W, H = 320, 240
        else:
            W, H = root.winfo_screenwidth(), root.winfo_screenheight()

    if args.windowed:
        root.title("HomeMenu")
        root.resizable(False, False)
        root.geometry("%dx%d" % (W, H))
    else:
        root.overrideredirect(True)
        root.geometry("%dx%d+0+0" % (W, H))
        root.config(cursor="none")

    ui = Launcher(root, W, H, dev=args.windowed)
    if args.windowed:
        root.bind("<Escape>", lambda e: ui.exit_to_desktop())
    root.mainloop()


if __name__ == "__main__":
    main()
