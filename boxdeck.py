"""BoxDeck - phone remote for multiboxing EQOA (eqoaclassic.com) on Windows.

Runs a small web server on this PC. Open the printed address on a phone (same
network) to bring any game window to the front and to send keys or chat
commands (/follow, /tar, Tab ...) to one, some or all game windows.

Standard library only. Windows input is done with user32 through ctypes.
  python boxdeck.py          normal use (Windows)
  python boxdeck.py --demo   fake windows, sends nothing (any OS, UI preview)
"""
import ctypes
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "2.2"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "boxdeck.json")
INDEX_PATH = os.path.join(HERE, "index.html")

DEFAULT_BUTTONS = [
    {"label": "Follow me", "target": "others", "script": "/tar {leader}\n/follow"},
    {"label": "Attack", "target": "others", "script": "key:SPACE"},
    {"label": "Assist", "target": "others", "script": "/raidassist"},
    {"label": "Set me as assist", "target": "active", "script": "/raidassist {leader}"},
    {"label": "Invite group", "target": "active", "script": "/invite {each}"},
    {"label": "Tab target", "target": "active", "script": "key:TAB"},
]

DEFAULTS = {
    "port": 8777,
    "key": "",
    "match": "eqoa, everquest",
    "names": [],          # old position-based names, migrated on first run
    "window_names": {},   # window handle -> character name
    "order": [],          # window handles in tile order
    "focus_ms": 150,     # wait after bringing a window forward
    "chat_open_ms": 150,  # wait after Enter for the say box to open
    "char_ms": 12,       # hold + gap per typed character
    "key_ms": 60,        # hold time for key: presses (game polls these)
    "chat_key": "ENTER",
    "buttons": DEFAULT_BUTTONS,
}

# ---------------------------------------------------------------- key tables
VK = {
    "BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "SHIFT": 0x10, "CTRL": 0x11,
    "ALT": 0x12, "ESC": 0x1B, "SPACE": 0x20, "PGUP": 0x21, "PGDN": 0x22,
    "END": 0x23, "HOME": 0x24, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
    "DOWN": 0x28, "INSERT": 0x2D, "DELETE": 0x2E, "BACKTICK": 0xC0,
    "MINUS": 0xBD, "EQUALS": 0xBB, "COMMA": 0xBC, "PERIOD": 0xBE, "SLASH": 0xBF,
}
for _i in range(1, 13):
    VK["F%d" % _i] = 0x6F + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    VK[_c] = ord(_c)
VK["`"] = VK["~"] = VK["BACKTICK"]
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
                ("mouseData", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


# ------------------------------------------------------------------ backends
class WinBackend:
    """Real window control and keyboard input via user32."""

    def __init__(self):
        from ctypes import wintypes
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        u, H = self.u, wintypes.HWND
        self.ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self.ENUMPROC, wintypes.LPARAM]
        u.GetWindowTextLengthW.argtypes = [H]
        u.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = [H]
        u.IsWindow.argtypes = [H]
        u.IsIconic.argtypes = [H]
        u.ShowWindow.argtypes = [H, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [H]
        u.BringWindowToTop.argtypes = [H]
        u.GetForegroundWindow.restype = H
        u.GetWindowThreadProcessId.argtypes = [H, ctypes.c_void_p]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        u.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
        u.MapVirtualKeyW.restype = ctypes.c_uint
        u.VkKeyScanW.argtypes = [ctypes.c_wchar]
        u.VkKeyScanW.restype = ctypes.c_short
        u.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = ctypes.c_uint
        self.k.GetCurrentThreadId.restype = wintypes.DWORD

    def list_windows(self):
        out = []

        def cb(hwnd, _):
            if self.u.IsWindowVisible(hwnd):
                n = self.u.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    self.u.GetWindowTextW(hwnd, buf, n + 1)
                    out.append((int(hwnd), buf.value))
            return True

        self.u.EnumWindows(self.ENUMPROC(cb), 0)
        return out

    def exists(self, hwnd):
        return bool(self.u.IsWindow(hwnd))

    def foreground(self):
        return int(self.u.GetForegroundWindow() or 0)

    def focus(self, hwnd):
        u = self.u
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
        if self.foreground() == hwnd:
            return True
        u.SetForegroundWindow(hwnd)
        if self._wait_fg(hwnd, 0.12):
            return True
        # Windows blocks focus changes from background apps; borrow the
        # foreground thread's input queue, then fall back to an Alt tap.
        fg = u.GetForegroundWindow()
        me = self.k.GetCurrentThreadId()
        other = u.GetWindowThreadProcessId(fg, None) if fg else 0
        if other and other != me:
            u.AttachThreadInput(me, other, True)
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.AttachThreadInput(me, other, False)
            if self._wait_fg(hwnd, 0.12):
                return True
        self._send([self._vk(0x12, False), self._vk(0x12, True)])
        u.SetForegroundWindow(hwnd)
        return self._wait_fg(hwnd, 0.4)

    def _wait_fg(self, hwnd, secs):
        end = time.time() + secs
        while time.time() < end:
            if self.foreground() == hwnd:
                return True
            time.sleep(0.01)
        return self.foreground() == hwnd

    def _vk(self, vk, up):
        # Send both the virtual key and its scan code: browsers build
        # KeyboardEvent.code (the physical key the game binds) from the scan code.
        flags = KEYEVENTF_KEYUP if up else 0
        if vk in EXTENDED:
            flags |= KEYEVENTF_EXTENDEDKEY
        i = INPUT()
        i.type = 1
        i.ki = KEYBDINPUT(vk, self.u.MapVirtualKeyW(vk, 0), flags, 0, 0)
        return i

    def _uni(self, ch, up):
        i = INPUT()
        i.type = 1
        i.ki = KEYBDINPUT(0, ord(ch), KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)
        return i

    def _send(self, inputs):
        arr = (INPUT * len(inputs))(*inputs)
        self.u.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def press(self, vks, hold_ms):
        """Press a chord, e.g. [SHIFT, TAB]: all down, hold, all up."""
        for vk in vks:
            self._send([self._vk(vk, False)])
        time.sleep(hold_ms / 1000.0)
        for vk in reversed(vks):
            self._send([self._vk(vk, True)])

    def type_text(self, text, char_ms):
        d = char_ms / 1000.0
        for ch in text:
            r = self.u.VkKeyScanW(ch)
            vk, mods = r & 0xFF, (r >> 8) & 0xFF
            if r == -1 or mods & 0x06:  # not on this layout, or needs Ctrl/Alt
                self._send([self._uni(ch, False)])
                time.sleep(d)
                self._send([self._uni(ch, True)])
            else:
                if mods & 1:
                    self._send([self._vk(0x10, False)])
                self._send([self._vk(vk, False)])
                time.sleep(d)
                self._send([self._vk(vk, True)])
                if mods & 1:
                    self._send([self._vk(0x10, True)])
            time.sleep(d)


class DemoBackend:
    """Four pretend windows; logs what would be sent."""

    def __init__(self):
        self.wins = [(1001, "EQOA Firemage - Google Chrome"), (1002, "EQOA - Google Chrome"),
                     (1003, "EQOA - Google Chrome"), (1004, "EQOA")]
        self.wins.append((2001, "Untitled - Notepad"))
        self.fg = 1001
        self.log = []

    def list_windows(self):
        return list(self.wins)

    def exists(self, hwnd):
        return any(h == hwnd for h, _ in self.wins)

    def foreground(self):
        return self.fg

    def focus(self, hwnd):
        self.fg = hwnd
        self.log.append(("focus", hwnd))
        return True

    def press(self, vks, hold_ms):
        self.log.append(("press", self.fg, list(vks)))

    def type_text(self, text, char_ms):
        self.log.append(("type", self.fg, text))


# ---------------------------------------------------------------------- core
BROWSERS = ("Google Chrome", "Microsoft Edge", "Microsoft\u200b Edge", "Brave", "Mozilla Firefox",
            "Opera", "Vivaldi", "Chromium")


def title_name(title, terms):
    """Character name from a window title like 'EQOA Firemage - Google Chrome'.

    Returns '' when the title is only the game's own title.
    """
    t = title
    for b in BROWSERS:
        if t.endswith(" - " + b):
            t = t[:-len(b) - 3]
    terms = list(terms) + ["everquest online adventures", "online adventures", "frontiers", "classic"]
    for term in sorted(terms, key=len, reverse=True):
        t = re.sub(re.escape(term), " ", t, flags=re.IGNORECASE)
    name = " ".join(t.strip(" -:|[]()\u2013\u2014").split())[:40]
    # leftovers such as a window number or unread count are not a character name
    return name if is_name(name) else ""


def char_name(label):
    """Character name to type in commands, from a tile label.

    '1 - Firemage' -> 'Firemage': a leading window number and separator are a
    label for the person, not part of the character's name.
    """
    stripped = re.sub(r"^[\s\d#.:)\]\-\u2013\u2014]+", "", label).strip()
    return stripped or label


def is_name(name):
    return sum(ch.isalpha() for ch in name) >= 2


class Deck:
    def __init__(self, backend):
        self.b = backend
        self.cfg = dict(DEFAULTS)
        self.load()
        self.slots = []        # hwnds in tile order
        self.hidden = set()    # hwnds the user removed
        self.leader = 0        # hwnd last in front
        self.lock = threading.Lock()       # one input job at a time
        self.state_lock = threading.RLock()
        self.restored = False
        self.titles = {}
        self.last_typed = []
        self.rescan()

    # ---- config
    def load(self):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            for k in DEFAULTS:
                if k in saved:
                    self.cfg[k] = saved[k]
        except (OSError, ValueError):
            pass
        if not self.cfg["key"]:
            self.cfg["key"] = secrets.token_urlsafe(6)
            self.save()

    def save(self):
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)
        os.replace(tmp, CONFIG_PATH)

    def set_config(self, data):
        ints = ("focus_ms", "chat_open_ms", "char_ms", "key_ms")
        for k in ints:
            if k in data:
                self.cfg[k] = max(0, min(2000, int(data[k])))
        if "match" in data and str(data["match"])[:200] != self.cfg["match"]:
            self.cfg["match"] = str(data["match"])[:200]
            with self.state_lock:
                ok = set(self.matching())
                self.slots = [h for h in self.slots if h in ok]
        if "names" in data:
            # the page sends names in tile order; store them against the window itself
            with self.state_lock:
                for i, n in enumerate(data["names"][:len(self.slots)]):
                    n = str(n).strip()[:40]
                    self.cfg["window_names"][str(self.slots[i])] = n if is_name(n) else ""
        if "buttons" in data:
            btns = []
            for b in data["buttons"][:40]:
                btns.append({"label": str(b.get("label", ""))[:30],
                             "target": str(b.get("target", "active"))[:10],
                             "script": str(b.get("script", ""))[:2000]})
            self.cfg["buttons"] = btns
        self.save()
        self.rescan()

    # ---- windows
    def terms(self):
        return [t.strip().lower() for t in self.cfg["match"].split(",") if t.strip()]

    def matching(self):
        terms = self.terms()
        found = []
        wins = self.b.list_windows()
        self.titles = dict(wins)
        for hwnd, title in wins:
            low = title.lower()
            if "boxdeck" not in low and any(t in low for t in terms):
                found.append(hwnd)
        return sorted(found)

    def rescan(self):
        found = self.matching()
        with self.state_lock:
            if not self.restored:
                # pick up the tile order from last run for windows that are still open
                self.restored = True
                self.slots = [h for h in self.cfg["order"] if h in found]
            # A window keeps its tile for as long as it exists, even if its title
            # changes for a moment; new windows are only ever added at the end.
            keep = [h for h in self.slots if self.b.exists(h) and h not in self.hidden]
            new = [h for h in found if h not in keep and h not in self.hidden]
            self.slots = keep + new
            self.hidden = set(h for h in self.hidden if self.b.exists(h))
            names = self.cfg["window_names"]
            if self.cfg["names"] and not names:
                for i, n in enumerate(self.cfg["names"][:len(self.slots)]):
                    names[str(self.slots[i])] = n
            live = set(str(h) for h in self.slots) | set(str(h) for h in self.hidden)
            # also drops number-only "names" an earlier version saved from window titles
            pruned = {k: v for k, v in names.items() if k in live and is_name(v)}
            if self.slots != self.cfg["order"] or pruned != names or self.cfg["names"]:
                self.cfg["order"] = list(self.slots)
                self.cfg["window_names"] = pruned
                self.cfg["names"] = []
                self.save()

    def auto_name(self, i):
        return title_name(self.titles.get(self.slots[i], ""), self.terms()) if i < len(self.slots) else ""

    def name(self, i):
        if i >= len(self.slots):
            return ""
        # a name you typed wins; otherwise use one found in the window's own title
        return self.cfg["window_names"].get(str(self.slots[i]), "") or self.auto_name(i)

    def current_leader(self):
        fg = self.b.foreground()
        if fg in self.slots:
            self.leader = fg
        if self.leader not in self.slots:
            self.leader = self.slots[0] if self.slots else 0
        return self.leader

    def state(self):
        self.rescan()
        titles = self.titles
        leader = self.current_leader()
        fg = self.b.foreground()
        wins = [{"slot": i + 1, "title": titles.get(h, ""), "name": self.name(i),
                 "auto": not self.cfg["window_names"].get(str(h), "") and bool(self.auto_name(i)),
                 "leader": h == leader, "front": h == fg}
                for i, h in enumerate(self.slots)]
        pub = {k: v for k, v in self.cfg.items() if k not in ("key", "port", "names", "window_names", "order")}
        return {"windows": wins, "config": pub, "hidden": len(self.hidden), "version": VERSION}

    def swap(self, a, b):
        with self.state_lock:
            n = len(self.slots)
            if 1 <= a <= n and 1 <= b <= n:
                self.slots[a - 1], self.slots[b - 1] = self.slots[b - 1], self.slots[a - 1]
        self.rescan()

    def hide(self, slot):
        with self.state_lock:
            if 1 <= slot <= len(self.slots):
                self.hidden.add(self.slots.pop(slot - 1))

    def unhide(self):
        self.hidden.clear()
        self.rescan()

    def focus_slot(self, slot):
        if not 1 <= slot <= len(self.slots):
            raise ValueError("No window in slot %d" % slot)
        hwnd = self.slots[slot - 1]
        with self.lock:
            if not self.b.focus(hwnd):
                raise ValueError("Windows would not bring that window forward")
            self.leader = hwnd

    # ---- sending
    def resolve(self, target):
        leader = self.current_leader()
        if not self.slots:
            raise ValueError("No game windows found")
        if target == "active":
            return [leader]
        if target == "others":
            return [h for h in self.slots if h != leader]
        if target == "all":  # leader last, so focus ends up back on it
            return [h for h in self.slots if h != leader] + [leader]
        try:
            return [self.slots[int(target) - 1]]
        except (ValueError, IndexError):
            raise ValueError("Unknown target '%s'" % target)

    def expand(self, script, hwnd, leader):
        """Turn a script into steps for one window, filling in {leader} {me} {each}."""
        me_i = self.slots.index(hwnd)
        lead_name = char_name(self.name(self.slots.index(leader))) if leader in self.slots else ""
        steps = []
        for raw in script.replace("\r", "").split("\n"):
            line = raw.strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith("wait:"):
                steps.append(("wait", int(line[5:].strip())))
                continue
            if low.startswith("key:"):
                spec, count = line[4:], 1
                if "*" in spec:  # key:DOWN*3 presses three times
                    spec, n = spec.rsplit("*", 1)
                    count = max(1, min(50, int(n.strip())))
                vks = []
                for part in spec.split("+"):
                    p = part.strip().upper()
                    if p not in VK:
                        raise ValueError("Unknown key '%s'" % part.strip())
                    vks.append(VK[p])
                steps.extend([("key", vks)] * count)
                continue
            variants = [line]
            if "{each}" in line:
                others = [char_name(self.name(i)) for i in range(len(self.slots)) if i != me_i]
                others = [n for n in others if n]
                if not others:
                    raise ValueError("Set character names in Setup to use {each}")
                variants = [line.replace("{each}", n) for n in others]
            for v in variants:
                if "{leader}" in v:
                    if not lead_name:
                        raise ValueError("Set the front window's character name in Setup to use {leader}")
                    v = v.replace("{leader}", lead_name)
                if "{me}" in v:
                    if not self.name(me_i):
                        raise ValueError("Set character names in Setup to use {me}")
                    v = v.replace("{me}", char_name(self.name(me_i)))
                steps.append(("chat", v))
        return steps

    def run(self, target, script):
        with self.lock:
            leader = self.current_leader()
            targets = self.resolve(target)
            plans = [(h, self.expand(script, h, leader)) for h in targets]  # validate first
            c = self.cfg
            chat_vk = VK.get(str(c["chat_key"]).upper(), VK["ENTER"])
            sent = []
            self.last_typed = []
            for hwnd, steps in plans:
                if not steps:
                    continue
                if not self.b.focus(hwnd):
                    continue
                time.sleep(c["focus_ms"] / 1000.0)
                for kind, val in steps:
                    if self.b.foreground() != hwnd:
                        break  # user clicked elsewhere; never type into another app
                    if kind == "wait":
                        time.sleep(val / 1000.0)
                    elif kind == "key":
                        self.b.press(val, c["key_ms"])
                        time.sleep(0.03)
                    else:
                        self.b.press([chat_vk], c["key_ms"])
                        time.sleep(c["chat_open_ms"] / 1000.0)
                        self.b.type_text(val, c["char_ms"])
                        self.last_typed.append("#%d %s" % (self.slots.index(hwnd) + 1, val))
                        self.b.press([VK["ENTER"]], c["key_ms"])
                        time.sleep(0.06)
                sent.append(self.slots.index(hwnd) + 1)
            if leader and self.b.foreground() != leader and self.b.exists(leader):
                self.b.focus(leader)
            return sent


# ---------------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    deck = None
    server_version = "BoxDeck"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        got = self.headers.get("X-Key", "")
        if secrets.compare_digest(got.encode(), self.deck.cfg["key"].encode()):
            return True
        self._json(401, {"error": "Wrong or missing key. Use the full address BoxDeck printed."})
        return False

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                with open(INDEX_PATH, "rb") as f:
                    body = f.read()
            except OSError:
                body = b"index.html is missing next to boxdeck.py"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/state":
            if self._authed():
                self._json(200, self.deck.state())
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        if not self._authed():
            return
        path = self.path.split("?")[0]
        try:
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(min(n, 100000)) or b"{}")
            d = self.deck
            out = {}
            if path == "/api/focus":
                d.focus_slot(int(data["slot"]))
            elif path == "/api/run":
                out["sent"] = d.run(str(data.get("target", "active")), str(data.get("script", "")))
                out["typed"] = d.last_typed
                print("  sent to window(s) %s: %s" % (out["sent"], str(data.get("script", "")).replace("\n", " | ")[:70]))
                for t in d.last_typed:
                    print("    typed into %s" % t)
            elif path == "/api/config":
                d.set_config(data)
            elif path == "/api/swap":
                d.swap(int(data["a"]), int(data["b"]))
            elif path == "/api/hide":
                d.hide(int(data["slot"]))
            elif path == "/api/unhide":
                d.unhide()
            else:
                return self._json(404, {"error": "Not found"})
            out["state"] = d.state()
            self._json(200, out)
        except (ValueError, KeyError, TypeError) as e:
            self._json(400, {"error": str(e) or "Bad request"})


class Server(ThreadingHTTPServer):
    # Python's default lets a second copy share the port on Windows, where the
    # OLD copy then keeps answering. Insist on being the only listener.
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def stop_old_copy(port):
    """If an earlier BoxDeck is still running on our port, close it."""
    try:
        body = urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1.5).read()
    except Exception:
        return
    if b"BoxDeck" not in body:
        print("Port %d is in use by another program. Change \"port\" in boxdeck.json." % port)
        return
    print("An older BoxDeck is still running - closing it.")
    if os.name != "nt":
        return
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == "TCP" and parts[1].endswith(":%d" % port) and parts[3] == "LISTENING":
            if parts[4].isdigit() and int(parts[4]) != os.getpid():
                subprocess.run(["taskkill", "/PID", parts[4], "/F"], capture_output=True)
    time.sleep(1.0)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    demo = "--demo" in sys.argv
    if not demo and os.name != "nt":
        print("BoxDeck controls Windows windows. Use --demo to preview the page here.")
        return 1
    deck = Deck(DemoBackend() if demo else WinBackend())
    Handler.deck = deck
    port = int(deck.cfg["port"])
    stop_old_copy(port)
    try:
        srv = Server(("0.0.0.0", port), Handler)
    except OSError:
        print("Could not start: another BoxDeck window is still open. Close every")
        print("BoxDeck window (or restart the PC) and run this again.")
        return 1
    print("BoxDeck %s is running%s." % (VERSION, " (demo, nothing is sent)" if demo else ""))
    print("  Game windows found: %d" % len(deck.slots))
    print("  On your phone:  http://%s:%d/?k=%s" % (lan_ip(), port, deck.cfg["key"]))
    print("  On this PC:     http://localhost:%d/?k=%s" % (port, deck.cfg["key"]))
    print("  Leave this window open. Ctrl+C to quit.\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
