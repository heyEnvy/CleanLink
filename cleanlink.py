"""CleanLink: strips tracking junk from links you copy. Lives in the Windows system tray.

Right-click the tray icon to pause/start, edit your lists, or quit.
Run from source with:  pythonw cleanlink.py
"""

import ctypes
import math
import os
import re
import struct
import sys
import time
from ctypes import wintypes as w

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

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "CleanLink")

LIST_HEADERS = {
    "inclusive.txt": (
        "# CleanLink INCLUSIVE list: extra link parameters to REMOVE.\n"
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
        "# CleanLink EXCLUSIVE list: link parameters to NEVER remove.\n"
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
    """A rules file in %APPDATA%\\CleanLink, reloaded whenever it changes on disk."""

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


# ---------------- icon (drawn in code, no image libraries) ----------------

def _rounded_rect_sdf(x, y, x0, y0, x1, y1, r):
    """Signed distance from (x, y) to a rounded rectangle: negative inside."""
    qx = abs(x - (x0 + x1) / 2) - (x1 - x0) / 2 + r
    qy = abs(y - (y0 + y1) / 2) - (y1 - y0) / 2 + r
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def icon_image(size, active=True):
    """One icon image in Windows .ico/resource format: two chain loops on a rounded square."""
    s = size / 64  # drawn on a 64x64 grid
    bg = (37, 99, 235) if active else (115, 115, 115)
    rings = ((9, 22, 37, 42), (27, 22, 55, 42))
    stroke = 6

    def cover(d):  # distance in grid units -> antialiased pixel coverage
        return min(max(0.5 - d * s, 0.0), 1.0)

    rows = []
    for py in range(size - 1, -1, -1):  # .ico pixel rows are stored bottom-up
        row = bytearray()
        for px in range(size):
            x, y = (px + 0.5) / s, (py + 0.5) / s
            alpha = cover(_rounded_rect_sdf(x, y, 0, 0, 64, 64, 14))
            white = max(cover(abs(_rounded_rect_sdf(x, y, *r, 10) + stroke / 2) - stroke / 2) for r in rings)
            r, g, b = (round(c + (255 - c) * white) for c in bg)
            row += bytes((b, g, r, round(alpha * 255)))
        rows.append(bytes(row))
    pixels = b"".join(rows)
    mask = bytes(((size + 31) // 32 * 4) * size)  # all-zero AND mask: alpha channel decides
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0)
    return header + pixels + mask


def write_ico(path, sizes=(16, 20, 24, 32, 48, 64, 256)):
    images = [icon_image(n) for n in sizes]
    offset = 6 + 16 * len(images)
    out = struct.pack("<HHH", 0, 1, len(images))
    for n, img in zip(sizes, images):
        out += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    with open(path, "wb") as f:
        f.write(out + b"".join(images))


# ---------------- Windows API (ctypes) ----------------


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]


def _load_winapi():
    """Bind the Windows functions we use, with exact types (required for 64-bit handles)."""
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    sh = ctypes.WinDLL("shell32", use_last_error=True)

    def sig(dll, name, args, res=w.BOOL):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, res

    sig(u, "OpenClipboard", [w.HWND])
    sig(u, "CloseClipboard", [])
    sig(u, "EmptyClipboard", [])
    sig(u, "GetClipboardData", [w.UINT], w.HANDLE)
    sig(u, "SetClipboardData", [w.UINT, w.HANDLE], w.HANDLE)
    sig(u, "IsClipboardFormatAvailable", [w.UINT])
    sig(u, "AddClipboardFormatListener", [w.HWND])
    sig(u, "RegisterClassW", [ctypes.POINTER(WNDCLASSW)], w.ATOM)
    sig(u, "CreateWindowExW", [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID], w.HWND)
    sig(u, "DefWindowProcW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM], LRESULT)
    sig(u, "DestroyWindow", [w.HWND])
    sig(u, "PostQuitMessage", [ctypes.c_int], None)
    sig(u, "GetMessageW", [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT])
    sig(u, "TranslateMessage", [ctypes.POINTER(w.MSG)])
    sig(u, "DispatchMessageW", [ctypes.POINTER(w.MSG)], LRESULT)
    sig(u, "PostMessageW", [w.HWND, w.UINT, w.WPARAM, w.LPARAM])
    sig(u, "RegisterWindowMessageW", [w.LPCWSTR], w.UINT)
    sig(u, "CreatePopupMenu", [], w.HMENU)
    sig(u, "AppendMenuW", [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR])
    sig(u, "SetMenuDefaultItem", [w.HMENU, w.UINT, w.UINT])
    sig(u, "TrackPopupMenu", [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID],
        ctypes.c_int)
    sig(u, "DestroyMenu", [w.HMENU])
    sig(u, "GetCursorPos", [ctypes.POINTER(w.POINT)])
    sig(u, "SetForegroundWindow", [w.HWND])
    sig(u, "SetProcessDPIAware", [])
    sig(u, "GetSystemMetrics", [ctypes.c_int], ctypes.c_int)
    sig(u, "CreateIconFromResourceEx", [ctypes.c_char_p, w.DWORD, w.BOOL, w.DWORD, ctypes.c_int,
                                        ctypes.c_int, w.UINT], w.HICON)
    sig(u, "DestroyIcon", [w.HICON])
    sig(k, "GlobalAlloc", [w.UINT, ctypes.c_size_t], w.HGLOBAL)
    sig(k, "GlobalLock", [w.HGLOBAL], ctypes.c_void_p)
    sig(k, "GlobalUnlock", [w.HGLOBAL])
    sig(k, "GlobalFree", [w.HGLOBAL], w.HGLOBAL)
    sig(k, "CreateMutexW", [ctypes.c_void_p, w.BOOL, w.LPCWSTR], w.HANDLE)
    sig(k, "GetModuleHandleW", [w.LPCWSTR], w.HMODULE)
    sig(k, "GetCurrentProcess", [], w.HANDLE)
    sig(k, "SetProcessWorkingSetSize", [w.HANDLE, ctypes.c_size_t, ctypes.c_size_t])
    sig(sh, "Shell_NotifyIconW", [w.DWORD, ctypes.POINTER(NOTIFYICONDATAW)])
    return u, k, sh


user32 = kernel32 = shell32 = None  # bound in main(), so tests can import this file anywhere

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
ERROR_ALREADY_EXISTS = 183
WM_DESTROY, WM_NULL = 0x0002, 0x0000
WM_CLIPBOARDUPDATE = 0x031D
WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
WM_TRAY = 0x8000 + 1  # WM_APP + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR, MF_CHECKED = 0x0, 0x800, 0x8
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
SM_CXSMICON = 49


# ---------------- clipboard ----------------

def _open_clipboard(hwnd):
    for _ in range(10):  # another app may be holding the clipboard for a moment
        if user32.OpenClipboard(hwnd):
            return True
        time.sleep(0.05)
    return False


def read_clipboard(hwnd):
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT) or not _open_clipboard(hwnd):
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def write_clipboard(hwnd, text):
    data = (text + "\0").encode("utf-16-le")
    if not _open_clipboard(hwnd):
        return False
    try:
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            if h:
                kernel32.GlobalFree(h)
            return False
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)  # Windows only takes ownership on success
            return False
        return True
    finally:
        user32.CloseClipboard()


# ---------------- start with Windows ----------------

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _startup_command():
    if getattr(sys, "frozen", False):  # running as the built .exe
        return f'"{sys.executable}"'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def startup_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, "CleanLink")[0] == _startup_command()
    except OSError:
        return False


def set_startup(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "CleanLink", 0, winreg.REG_SZ, _startup_command())
        else:
            try:
                winreg.DeleteValue(key, "CleanLink")
            except FileNotFoundError:
                pass


# ---------------- tray app ----------------

ID_TOGGLE, ID_INCLUSIVE, ID_EXCLUSIVE, ID_STARTUP, ID_QUIT = range(1, 6)


def _trim_memory():
    """Hand unused memory back to Windows; the app is idle until the next copy or click."""
    kernel32.SetProcessWorkingSetSize(kernel32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))


class TrayApp:
    def __init__(self):
        self.paused = False
        self.inclusive = UserList("inclusive.txt")
        self.exclusive = UserList("exclusive.txt")

        user32.SetProcessDPIAware()  # crisp icon on scaled displays
        size = user32.GetSystemMetrics(SM_CXSMICON)
        self.icons = {}
        for active in (True, False):
            img = icon_image(size, active)
            self.icons[active] = user32.CreateIconFromResourceEx(img, len(img), True, 0x00030000, size, size, 0)

        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(self._on_message)  # keep a reference so it is not garbage collected
        wc = WNDCLASSW(lpfnWndProc=self._wndproc, hInstance=hinst, lpszClassName="CleanLink")
        user32.RegisterClassW(ctypes.byref(wc))
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), uID=1,
                                   uFlags=NIF_MESSAGE | NIF_ICON | NIF_TIP, uCallbackMessage=WM_TRAY)
        self.hwnd = user32.CreateWindowExW(0, "CleanLink", "CleanLink", 0, 0, 0, 0, 0, None, None, hinst, None)
        self.nid.hWnd = self.hwnd
        self._update_icon(NIM_ADD)
        user32.AddClipboardFormatListener(self.hwnd)

    def _update_icon(self, action=NIM_MODIFY):
        self.nid.hIcon = self.icons[not self.paused]
        self.nid.szTip = "CleanLink (paused)" if self.paused else "CleanLink"
        shell32.Shell_NotifyIconW(action, ctypes.byref(self.nid))

    def _on_clipboard(self):
        if self.paused:
            return
        text = read_clipboard(self.hwnd)
        if text:
            cleaned = clean_text(text, self.inclusive.current(), self.exclusive.current())
            if cleaned != text:
                write_clipboard(self.hwnd, cleaned)  # triggers one more update, which finds nothing to clean

    def _show_menu(self):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, ID_TOGGLE, "Start" if self.paused else "Pause")
        user32.SetMenuDefaultItem(menu, ID_TOGGLE, False)
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_INCLUSIVE, "Open inclusive list (remove)")
        user32.AppendMenuW(menu, MF_STRING, ID_EXCLUSIVE, "Open exclusive list (keep)")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if startup_enabled() else 0), ID_STARTUP,
                           "Start with Windows")
        user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit")

        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # lets the menu close when you click elsewhere
        choice = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                                       pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)

        if choice == ID_TOGGLE:
            self.paused = not self.paused
            self._update_icon()
        elif choice == ID_INCLUSIVE:
            os.startfile(self.inclusive.path)
        elif choice == ID_EXCLUSIVE:
            os.startfile(self.exclusive.path)
        elif choice == ID_STARTUP:
            set_startup(not startup_enabled())
        elif choice == ID_QUIT:
            user32.DestroyWindow(self.hwnd)

    def _on_message(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_CLIPBOARDUPDATE:
                self._on_clipboard()
                _trim_memory()
                return 0
            if msg == WM_TRAY and (lparam & 0xFFFF) in (WM_LBUTTONUP, WM_RBUTTONUP):
                self._show_menu()
                _trim_memory()
                return 0
            if msg == self.taskbar_created:  # Explorer restarted: put the icon back
                self._update_icon(NIM_ADD)
                return 0
            if msg == WM_DESTROY:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass  # never let one bad event take the app down
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self):
        _trim_memory()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for icon in self.icons.values():
            user32.DestroyIcon(icon)


OLD_NAME = "clipclean"  # the app's name before 1.2.0


def migrate_old_name():
    """Moves the lists and the startup entry over from when the app was called clipclean."""
    old_dir = os.path.join(os.path.dirname(APP_DIR), OLD_NAME)
    if os.path.isdir(old_dir) and not os.path.isdir(APP_DIR):
        try:
            os.rename(old_dir, APP_DIR)
        except OSError:
            pass  # old version still running; it gets fresh lists instead
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            winreg.QueryValueEx(key, OLD_NAME)
            winreg.DeleteValue(key, OLD_NAME)
    except OSError:
        return
    set_startup(True)


def dark_menus():
    """Dark menus like Desktop+, using the uxtheme entries at ordinals 135 and 136. Light menus if they are missing."""
    try:
        ux = ctypes.WinDLL("uxtheme")
        ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int)(("#135", ux))(2)  # ForceDark
        ctypes.WINFUNCTYPE(None)(("#136", ux))()
    except (OSError, AttributeError):
        pass


def main():
    dark_menus()
    global user32, kernel32, shell32
    user32, kernel32, shell32 = _load_winapi()
    kernel32.CreateMutexW(None, False, "Local\\CleanLink")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return  # already running
    migrate_old_name()
    TrayApp().run()


if __name__ == "__main__":
    main()
