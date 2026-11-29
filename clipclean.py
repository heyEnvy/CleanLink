"""clipclean: strips tracking junk from links you copy. Windows, no window, no dependencies.

Run in the background:   pythonw clipclean.py
Stop it:                 python clipclean.py --stop
Start with Windows:      python clipclean.py --startup
Remove from startup:     python clipclean.py --no-startup
Clean one link:          python clipclean.py "https://..."
"""

import os
import re
import sys
import time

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


def _site_rules(host):
    host = host.lower().rsplit("@", 1)[-1].split(":")[0]
    rules = set()
    for site, params in SITE_PARAMS.items():
        if site == "amazon":
            if AMAZON_RE.search(host):
                rules |= params
        elif host == site or host.endswith("." + site):
            rules |= params
    return rules


def _is_tracking(key, site_rules):
    return (
        key in GLOBAL_PARAMS
        or key.lower().startswith(GLOBAL_PREFIXES)
        or key in site_rules
    )


def clean_url(url):
    """Return url with known tracking parameters removed. Anything unknown is kept."""
    if not URL_RE.match(url):
        return url
    rest, sep, frag = url.partition("#")
    base, qsep, query = rest.partition("?")
    host = base.split("://", 1)[1].split("/", 1)[0]
    rules = _site_rules(host)

    # Amazon also puts tracking in the path: /dp/B0XXXX/ref=sr_1_1
    if AMAZON_RE.search(host.lower()):
        base = re.sub(r"/ref=[^/]*$", "", base)

    if query:
        kept = [p for p in query.split("&") if p and not _is_tracking(p.split("=", 1)[0], rules)]
        query = "&".join(kept)

    return base + ("?" + query if query else "") + sep + frag


def clean_text(text):
    """Clean clipboard text only if it is exactly one link (surrounding spaces allowed)."""
    stripped = text.strip()
    if not URL_RE.match(stripped):
        return text
    cleaned = clean_url(stripped)
    return text if cleaned == stripped else cleaned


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


# ---------------- background process ----------------

APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "clipclean")
PID_FILE = os.path.join(APP_DIR, "clipclean.pid")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def run():
    ctypes, u32, k32 = _win()
    k32.CreateMutexW(None, False, "Local\\clipclean")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return  # already running
    os.makedirs(APP_DIR, exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))

    last = None
    while True:
        seq = u32.GetClipboardSequenceNumber()
        if seq != last:
            last = seq
            try:
                text = read_clipboard(ctypes, u32, k32)
                if text:
                    cleaned = clean_text(text)
                    if cleaned != text and write_clipboard(ctypes, u32, k32, cleaned):
                        last = u32.GetClipboardSequenceNumber()
            except OSError:
                pass  # clipboard hiccup; try again on the next copy
        time.sleep(0.25)


def stop():
    import subprocess
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        print("clipclean is not running.")
        return
    r = subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, text=True)
    os.remove(PID_FILE)
    print("Stopped." if r.returncode == 0 else "clipclean was not running.")


def set_startup(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            cmd = f'"{pythonw}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, "clipclean", 0, winreg.REG_SZ, cmd)
            print("clipclean will start with Windows.")
        else:
            try:
                winreg.DeleteValue(key, "clipclean")
            except FileNotFoundError:
                pass
            print("Removed from startup.")


def main(argv):
    if not argv:
        run()
    elif argv[0] == "--stop":
        stop()
    elif argv[0] == "--startup":
        set_startup(True)
    elif argv[0] == "--no-startup":
        set_startup(False)
    elif argv[0] in ("-h", "--help"):
        print(__doc__)
    else:
        print(clean_url(argv[0]))


if __name__ == "__main__":
    main(sys.argv[1:])
