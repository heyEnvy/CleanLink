"""clipclean: strips tracking junk from links you copy. Lives in the Windows system tray.

Right-click the tray icon to pause/start, edit your lists, or quit.
Run from source with:  pythonw clipclean.py
"""

import os
import re
import sys
import threading
import time

# ---------------- cleaning rules ----------------

# Removed from any site.
GLOBAL_PARAMS = {
    "fbclid", "gclid", "gclsrc", "dclid", "gbraid", "wbraid", "msclkid", "yclid",
    "twclid", "ttclid", "li_fat_id", "mc_cid", "mc_eid", "igshid", "igsh",
    "_hsenc", "_hsmi", "mkt_tok", "oly_anon_id", "oly_enc_id", "rb_clickid",
    "s_cid", "vero_id", "vero_conv", "wickedid", "__s", "_gl", "srsltid",
}
GLOBAL_PREFIXES = ("utm_", "pk_", "mtm_", "hsa_")

# Removed only on these sites, because the same name means something real elsewhere
# (for example "t" is a timestamp on YouTube but a tracker on X).
# Affiliate/creator tags like Amazon's "tag" are deliberately never removed.
SITE_PARAMS = {
    "youtube.com": {"si", "feature", "pp"},
    "youtu.be": {"si", "feature"},
    "spotify.com": {"si", "context", "nd", "dlsi"},
    "twitter.com": {"s", "t", "ref_src", "ref_url"},
    "x.com": {"s", "t", "ref_src", "ref_url"},
    "instagram.com": {"img_index"},
    "tiktok.com": {"is_from_webapp", "sender_device", "sender_web_id", "_r", "_t",
                   "share_app_id", "share_link_id", "social_sharing", "web_id"},
    "reddit.com": {"share_id", "rdt", "ref", "ref_source"},
    "facebook.com": {"mibextid", "rdid", "share_url"},
    "linkedin.com": {"trk", "trackingId", "lipi", "rcm"},
    "amazon": {"ref", "ref_", "pd_rd_w", "pd_rd_wg", "pd_rd_r", "pd_rd_i", "pf_rd_p",
               "pf_rd_r", "pf_rd_s", "pf_rd_t", "pf_rd_i", "pf_rd_m", "content-id",
               "crid", "sprefix", "qid", "sr", "dib", "dib_tag"},
}

URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
AMAZON_RE = re.compile(r"(^|\.)amazon\.(com|ca|de|fr|it|es|nl|se|pl|in|sg|ae|sa|eg|co\.uk|co\.jp|com\.au|com\.br|com\.mx|com\.tr|com\.be)$")


class Rules:
    """A user list: params that apply everywhere plus params that apply to one site."""

    def __init__(self, everywhere=(), sites=None):
        self.everywhere = set(everywhere)
        self.sites = sites or {}

    @classmethod
    def parse(cls, text):
        """One rule per line: "param" for every site, or "site.com param" for one site. # = comment."""
        rules = cls()
        for line in text.splitlines():
            parts = line.split("#", 1)[0].split()
            if len(parts) == 1:
                rules.everywhere.add(parts[0])
            elif len(parts) == 2:
                rules.sites.setdefault(parts[0].lower(), set()).add(parts[1])
        return rules

    def for_host(self, host):
        found = set(self.everywhere)
        for site, params in self.sites.items():
            if host == site or host.endswith("." + site):
                found |= params
        return found


def _builtin_for_host(host):
    found = set()
    for site, params in SITE_PARAMS.items():
        if site == "amazon":
            if AMAZON_RE.search(host):
                found |= params
        elif host == site or host.endswith("." + site):
            found |= params
    return found


def clean_url(url, remove=None, keep=None):
    """Return url with tracking parameters removed. Anything unknown is kept.

    remove: extra Rules to strip (the inclusive list).
    keep:   Rules that are never stripped, overriding everything (the exclusive list).
    """
    if not URL_RE.match(url):
        return url
    rest, sep, frag = url.partition("#")
    base, _, query = rest.partition("?")
    host = base.split("://", 1)[1].split("/", 1)[0].lower().rsplit("@", 1)[-1].split(":")[0]
    site_remove = _builtin_for_host(host) | (remove.for_host(host) if remove else set())
    site_keep = keep.for_host(host) if keep else set()

    def is_tracking(key):
        if key in site_keep:
            return False
        return key in GLOBAL_PARAMS or key.lower().startswith(GLOBAL_PREFIXES) or key in site_remove

    # Amazon also puts tracking in the path: /dp/B0XXXX/ref=sr_1_1
    if AMAZON_RE.search(host) and "ref" not in site_keep:
        base = re.sub(r"/ref=[^/]*$", "", base)

    if query:
        query = "&".join(p for p in query.split("&") if p and not is_tracking(p.split("=", 1)[0]))

    return base + ("?" + query if query else "") + sep + frag


def clean_text(text, remove=None, keep=None):
    """Clean clipboard text only if it is exactly one link (surrounding spaces allowed)."""
    stripped = text.strip()
    if not URL_RE.match(stripped):
        return text
    cleaned = clean_url(stripped, remove, keep)
    return text if cleaned == stripped else cleaned


# ---------------- user lists ----------------

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "clipclean")

LIST_HEADERS = {
    "inclusive.txt": (
        "# clipclean INCLUSIVE list: extra link parameters to REMOVE.\n"
        "# Saved changes apply on your next copy.\n"
        "#\n"
        "# One per line:\n"
        "#   param              remove it on every site\n"
        "#   site.com param     remove it only on that site (and its subdomains)\n"
        "#\n"
        "# Examples:\n"
        "#   ref_campaign\n"
        "#   example.com source\n"
    ),
    "exclusive.txt": (
        "# clipclean EXCLUSIVE list: link parameters to NEVER remove.\n"
        "# This wins over the built-in list and the inclusive list.\n"
        "# Saved changes apply on your next copy.\n"
        "#\n"
        "# One per line:\n"
        "#   param              keep it on every site\n"
        "#   site.com param     keep it only on that site (and its subdomains)\n"
        "#\n"
        "# Examples:\n"
        "#   utm_source\n"
        "#   youtube.com si\n"
    ),
}


class UserList:
    """A rules file in %APPDATA%\\clipclean, reloaded whenever it changes on disk."""

    def __init__(self, name):
        self.path = os.path.join(APP_DIR, name)
        self._mtime = None
        self.rules = Rules()
        if not os.path.exists(self.path):
            os.makedirs(APP_DIR, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(LIST_HEADERS[name])

    def current(self):
        try:
            mtime = os.path.getmtime(self.path)
            if mtime != self._mtime:
                with open(self.path, encoding="utf-8-sig") as f:
                    self.rules = Rules.parse(f.read())
                self._mtime = mtime
        except OSError:
            pass  # file deleted or locked mid-save: keep the last good rules
        return self.rules


# ---------------- Windows clipboard (ctypes) ----------------

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
ERROR_ALREADY_EXISTS = 183


def _win():
    import ctypes
    from ctypes import wintypes as w

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32.OpenClipboard.argtypes = [w.HWND]
    u32.OpenClipboard.restype = w.BOOL
    u32.GetClipboardData.argtypes = [w.UINT]
    u32.GetClipboardData.restype = w.HANDLE
    u32.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
    u32.SetClipboardData.restype = w.HANDLE
    u32.IsClipboardFormatAvailable.argtypes = [w.UINT]
    u32.GetClipboardSequenceNumber.restype = w.DWORD
    k32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = w.HGLOBAL
    k32.GlobalLock.argtypes = [w.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [w.HGLOBAL]
    k32.GlobalFree.argtypes = [w.HGLOBAL]
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
    k32.CreateMutexW.restype = w.HANDLE
    return ctypes, u32, k32


def _open(u32):
    for _ in range(10):  # another app may be holding the clipboard for a moment
        if u32.OpenClipboard(None):
            return True
        time.sleep(0.05)
    return False


def read_clipboard(ctypes, u32, k32):
    if not u32.IsClipboardFormatAvailable(CF_UNICODETEXT) or not _open(u32):
        return None
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def write_clipboard(ctypes, u32, k32, text):
    data = (text + "\0").encode("utf-16-le")
    if not _open(u32):
        return False
    try:
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = k32.GlobalLock(h)
        if not p:
            k32.GlobalFree(h)
            return False
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.EmptyClipboard()
        if not u32.SetClipboardData(CF_UNICODETEXT, h):
            k32.GlobalFree(h)  # Windows only takes ownership on success
            return False
        return True
    finally:
        u32.CloseClipboard()


# ---------------- tray app ----------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def make_icon(active=True, size=64):
    """Two linked chain loops on a rounded square; grey when paused."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=14 * s,
                        fill=(37, 99, 235) if active else (115, 115, 115))
    w = max(1, round(6 * s))
    d.rounded_rectangle([9 * s, 22 * s, 37 * s, 42 * s], radius=10 * s, outline="white", width=w)
    d.rounded_rectangle([27 * s, 22 * s, 55 * s, 42 * s], radius=10 * s, outline="white", width=w)
    return img


def _startup_command():
    if getattr(sys, "frozen", False):  # running as the built .exe
        return f'"{sys.executable}"'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def startup_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, "clipclean")[0] == _startup_command()
    except OSError:
        return False


def set_startup(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "clipclean", 0, winreg.REG_SZ, _startup_command())
        else:
            try:
                winreg.DeleteValue(key, "clipclean")
            except FileNotFoundError:
                pass


def watch_clipboard(state, inclusive, exclusive):
    ctypes, u32, k32 = _win()
    last = u32.GetClipboardSequenceNumber()  # don't touch whatever was copied before launch
    while True:
        seq = u32.GetClipboardSequenceNumber()
        if seq != last:
            last = seq
            if not state["paused"]:
                try:
                    text = read_clipboard(ctypes, u32, k32)
                    if text:
                        cleaned = clean_text(text, inclusive.current(), exclusive.current())
                        if cleaned != text and write_clipboard(ctypes, u32, k32, cleaned):
                            last = u32.GetClipboardSequenceNumber()
                except OSError:
                    pass  # clipboard hiccup; try again on the next copy
        time.sleep(0.25)


def run_tray():
    import pystray

    ctypes, _, k32 = _win()
    k32.CreateMutexW(None, False, "Local\\clipclean")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return  # already running

    inclusive = UserList("inclusive.txt")
    exclusive = UserList("exclusive.txt")
    state = {"paused": False}
    icons = {True: make_icon(True), False: make_icon(False)}

    def toggle(icon, _item):
        state["paused"] = not state["paused"]
        icon.icon = icons[not state["paused"]]
        icon.title = "clipclean (paused)" if state["paused"] else "clipclean"

    def toggle_startup(_icon, _item):
        set_startup(not startup_enabled())

    menu = pystray.Menu(
        pystray.MenuItem(lambda _: "Start" if state["paused"] else "Pause", toggle, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open inclusive list (remove)", lambda: os.startfile(inclusive.path)),
        pystray.MenuItem("Open exclusive list (keep)", lambda: os.startfile(exclusive.path)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Start with Windows", toggle_startup, checked=lambda _: startup_enabled()),
        pystray.MenuItem("Quit", lambda icon: icon.stop()),
    )

    threading.Thread(target=watch_clipboard, args=(state, inclusive, exclusive), daemon=True).start()
    pystray.Icon("clipclean", icons[True], "clipclean", menu).run()


if __name__ == "__main__":
    run_tray()
