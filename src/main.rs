//! CleanLink: strips tracking junk from links you copy. Lives in the Windows system tray.
//! Right-click the tray icon to pause/start, edit your lists, or quit.

#![windows_subsystem = "windows"]
#![allow(unsafe_op_in_unsafe_fn)]

mod clean;

use std::cell::{Cell, RefCell};
use std::fs;
use std::path::PathBuf;
use std::time::{Duration, SystemTime};

use clean::{Rules, clean_text};
use windows::Win32::Foundation::*;
use windows::Win32::System::DataExchange::*;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Memory::*;
use windows::Win32::System::Ole::CF_UNICODETEXT;
use windows::Win32::System::ProcessStatus::EmptyWorkingSet;
use windows::Win32::System::Registry::*;
use windows::Win32::System::Threading::{CreateMutexW, GetCurrentProcess};
use windows::Win32::UI::Shell::*;
use windows::Win32::UI::WindowsAndMessaging::*;
use windows::core::{HSTRING, PCWSTR, w};

const WM_TRAY: u32 = WM_APP + 1;
const CMD_TOGGLE: usize = 1;
const CMD_INCLUSIVE: usize = 2;
const CMD_EXCLUSIVE: usize = 3;
const CMD_STARTUP: usize = 4;
const CMD_QUIT: usize = 5;
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";

const INCLUSIVE_HEADER: &str = "# CleanLink INCLUSIVE list: extra link parameters to REMOVE.
# Saved changes apply on your next copy.
#
# One per line:
#   param              remove it on every site
#   site.com param     remove it only on that site (and its subdomains)
#
# Examples:
#   ref_campaign
#   example.com source
";

const EXCLUSIVE_HEADER: &str = "# CleanLink EXCLUSIVE list: link parameters to NEVER remove.
# This wins over the built-in list and the inclusive list.
# Saved changes apply on your next copy.
#
# One per line:
#   param              keep it on every site
#   site.com param     keep it only on that site (and its subdomains)
#
# Examples:
#   utm_source
#   youtube.com si
";

thread_local! {
    static PAUSED: Cell<bool> = Cell::default();
    static TASKBAR_CREATED: Cell<u32> = Cell::default();
    static LISTS: RefCell<[UserList; 2]> =
        RefCell::new([UserList::new("inclusive.txt", INCLUSIVE_HEADER), UserList::new("exclusive.txt", EXCLUSIVE_HEADER)]);
}

fn app_dir() -> PathBuf {
    std::env::var_os("APPDATA").map(PathBuf::from).unwrap_or_default().join("CleanLink")
}

/// A rules file in %APPDATA%\CleanLink, reloaded whenever it changes on disk.
struct UserList {
    path: PathBuf,
    modified: Option<SystemTime>,
    rules: Rules,
}

impl UserList {
    fn new(name: &str, header: &str) -> UserList {
        let path = app_dir().join(name);
        if !path.exists() {
            let _ = fs::create_dir_all(app_dir());
            let _ = fs::write(&path, header.replace('\n', "\r\n"));
        }
        UserList { path, modified: None, rules: Rules::default() }
    }

    fn current(&mut self) -> &Rules {
        // a file deleted or locked mid-save keeps the last good rules
        if let Ok(modified) = fs::metadata(&self.path).and_then(|m| m.modified())
            && self.modified != Some(modified)
            && let Ok(bytes) = fs::read(&self.path)
        {
            self.rules = Rules::parse(String::from_utf8_lossy(&bytes).trim_start_matches('\u{feff}'));
            self.modified = Some(modified);
        }
        &self.rules
    }
}

fn main() {
    dark_menus();
    unsafe {
        // Named mutex: a second copy (e.g. Start with Windows plus a manual launch) exits silently.
        let _single = CreateMutexW(None, false, w!("Local\\CleanLink"));
        if GetLastError() == ERROR_ALREADY_EXISTS {
            return;
        }
        migrate_old_name();
        LISTS.with(|_| {}); // writes the two list files on first start
        let hinst: HINSTANCE = GetModuleHandleW(None).unwrap_or_default().into();
        let class = w!("CleanLink");
        RegisterClassW(&WNDCLASSW {
            lpfnWndProc: Some(wndproc),
            hInstance: hinst,
            lpszClassName: class,
            ..Default::default()
        });
        TASKBAR_CREATED.set(RegisterWindowMessageW(w!("TaskbarCreated")));
        let Ok(hwnd) =
            CreateWindowExW(WINDOW_EX_STYLE(0), class, class, WINDOW_STYLE(0), 0, 0, 0, 0, None, None, hinst, None)
        else {
            return;
        };
        set_icon(hwnd, NIM_ADD);
        let _ = AddClipboardFormatListener(hwnd);
        trim();
        let mut m = MSG::default();
        while GetMessageW(&mut m, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&m);
            DispatchMessageW(&m);
        }
    }
}

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match msg {
        WM_CLIPBOARDUPDATE => {
            on_clipboard(hwnd);
            trim();
        }
        WM_TRAY if matches!(lp.0 as u32 & 0xFFFF, WM_LBUTTONUP | WM_RBUTTONUP) => {
            menu(hwnd);
            trim();
        }
        WM_DESTROY => {
            let _ = Shell_NotifyIconW(NIM_DELETE, &icon_data(hwnd));
            PostQuitMessage(0);
        }
        // Explorer restarted: put the icon back
        m if m == TASKBAR_CREATED.get() => set_icon(hwnd, NIM_ADD),
        _ => return DefWindowProcW(hwnd, msg, wp, lp),
    }
    LRESULT(0)
}

unsafe fn on_clipboard(hwnd: HWND) {
    if PAUSED.get() {
        return;
    }
    let Some(text) = read_clipboard(hwnd) else { return };
    let cleaned =
        LISTS.with_borrow_mut(|[inclusive, exclusive]| clean_text(&text, inclusive.current(), exclusive.current()));
    if let Some(cleaned) = cleaned {
        write_clipboard(hwnd, &cleaned); // triggers one more update, which finds nothing to clean
    }
}

unsafe fn open_clipboard(hwnd: HWND) -> bool {
    // another app may be holding the clipboard for a moment
    for _ in 0..10 {
        if OpenClipboard(hwnd).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

unsafe fn read_clipboard(hwnd: HWND) -> Option<String> {
    if IsClipboardFormatAvailable(CF_UNICODETEXT.0 as u32).is_err() || !open_clipboard(hwnd) {
        return None;
    }
    let read = || {
        let mem = HGLOBAL(GetClipboardData(CF_UNICODETEXT.0 as u32).ok()?.0);
        let p = GlobalLock(mem) as *const u16;
        if p.is_null() {
            return None;
        }
        let all = std::slice::from_raw_parts(p, GlobalSize(mem) / 2);
        let text = String::from_utf16(&all[..all.iter().position(|&c| c == 0).unwrap_or(all.len())]).ok();
        let _ = GlobalUnlock(mem);
        text
    };
    let text = read();
    let _ = CloseClipboard();
    text
}

unsafe fn write_clipboard(owner: HWND, text: &str) -> bool {
    let data: Vec<u16> = text.encode_utf16().chain(Some(0)).collect();
    if !open_clipboard(owner) {
        return false;
    }
    let set = || -> windows::core::Result<()> {
        let mem = GlobalAlloc(GMEM_MOVEABLE, data.len() * 2)?;
        let dst = GlobalLock(mem) as *mut u16;
        if dst.is_null() {
            let _ = GlobalFree(mem);
            return Err(windows::core::Error::from_win32());
        }
        std::ptr::copy_nonoverlapping(data.as_ptr(), dst, data.len());
        let _ = GlobalUnlock(mem);
        EmptyClipboard()?;
        // the clipboard owns the memory only once this succeeds
        if let Err(e) = SetClipboardData(CF_UNICODETEXT.0 as u32, HANDLE(mem.0)) {
            let _ = GlobalFree(mem);
            return Err(e);
        }
        Ok(())
    };
    let ok = set().is_ok();
    let _ = CloseClipboard();
    ok
}

unsafe fn menu(hwnd: HWND) {
    let Ok(m) = CreatePopupMenu() else { return };
    let paused = PAUSED.get();
    let on = startup_on();
    let _ = AppendMenuW(m, MF_STRING, CMD_TOGGLE, if paused { w!("Start") } else { w!("Pause") });
    let _ = SetMenuDefaultItem(m, CMD_TOGGLE as u32, 0);
    let _ = AppendMenuW(m, MF_SEPARATOR, 0, PCWSTR::null());
    let _ = AppendMenuW(m, MF_STRING, CMD_INCLUSIVE, w!("Open inclusive list (remove)"));
    let _ = AppendMenuW(m, MF_STRING, CMD_EXCLUSIVE, w!("Open exclusive list (keep)"));
    let _ = AppendMenuW(m, MF_SEPARATOR, 0, PCWSTR::null());
    let _ = AppendMenuW(m, if on { MF_STRING | MF_CHECKED } else { MF_STRING }, CMD_STARTUP, w!("Start with Windows"));
    let _ = AppendMenuW(m, MF_STRING, CMD_QUIT, w!("Quit"));
    let mut p = POINT::default();
    let _ = GetCursorPos(&mut p);
    // without this the menu stays open when you click elsewhere
    let _ = SetForegroundWindow(hwnd);
    let cmd = TrackPopupMenu(m, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY, p.x, p.y, 0, hwnd, None).0 as usize;
    let _ = PostMessageW(hwnd, WM_NULL, WPARAM(0), LPARAM(0));
    let _ = DestroyMenu(m);
    match cmd {
        CMD_TOGGLE => {
            PAUSED.set(!paused);
            set_icon(hwnd, NIM_MODIFY);
        }
        CMD_INCLUSIVE | CMD_EXCLUSIVE => {
            let path = LISTS.with_borrow(|lists| lists[cmd - CMD_INCLUSIVE].path.clone());
            ShellExecuteW(None, w!("open"), &HSTRING::from(path.as_os_str()), None, None, SW_SHOWNORMAL);
        }
        CMD_STARTUP => set_startup(!on),
        CMD_QUIT => {
            let _ = DestroyWindow(hwnd);
        }
        _ => {}
    }
}

fn startup_command() -> String {
    format!("\"{}\"", std::env::current_exe().unwrap_or_default().display())
}

fn run_value(name: PCWSTR) -> Option<String> {
    let mut buf = [0u16; 1024];
    let mut size = (buf.len() * 2) as u32;
    unsafe {
        RegGetValueW(
            HKEY_CURRENT_USER,
            &HSTRING::from(RUN_KEY),
            name,
            RRF_RT_REG_SZ,
            None,
            Some(buf.as_mut_ptr() as *mut _),
            Some(&mut size),
        )
    }
    .ok()
    .ok()?;
    Some(String::from_utf16_lossy(&buf[..(size as usize / 2).saturating_sub(1)]))
}

/// On only when the startup entry runs this exe, not a copy somewhere else.
fn startup_on() -> bool {
    run_value(w!("CleanLink")).is_some_and(|v| v == startup_command())
}

fn set_startup(on: bool) {
    let key = HSTRING::from(RUN_KEY);
    unsafe {
        if on {
            let data: Vec<u16> = startup_command().encode_utf16().chain(Some(0)).collect();
            let _ = RegSetKeyValueW(
                HKEY_CURRENT_USER,
                &key,
                w!("CleanLink"),
                REG_SZ.0,
                Some(data.as_ptr() as *const _),
                (data.len() * 2) as u32,
            );
        } else {
            let _ = RegDeleteKeyValueW(HKEY_CURRENT_USER, &key, w!("CleanLink"));
        }
    }
}

/// Moves the lists and the startup entry over from when the app was called clipclean (before 1.2.0).
fn migrate_old_name() {
    let dir = app_dir();
    let old = dir.with_file_name("clipclean");
    if old.is_dir() && !dir.is_dir() {
        let _ = fs::rename(&old, &dir); // fails while the old version runs; it then gets fresh lists
    }
    if run_value(w!("clipclean")).is_some() {
        unsafe {
            let _ = RegDeleteKeyValueW(HKEY_CURRENT_USER, &HSTRING::from(RUN_KEY), w!("clipclean"));
        }
        set_startup(true);
    }
}

/// Hands unused memory back to Windows; the app is idle until the next copy or click.
fn trim() {
    unsafe {
        let _ = EmptyWorkingSet(GetCurrentProcess());
    }
}

fn icon_data(hwnd: HWND) -> NOTIFYICONDATAW {
    NOTIFYICONDATAW { cbSize: size_of::<NOTIFYICONDATAW>() as u32, hWnd: hwnd, uID: 1, ..Default::default() }
}

fn put(dst: &mut [u16], s: &str) {
    let max = dst.len() - 1;
    for (d, c) in dst.iter_mut().zip(s.encode_utf16().take(max)) {
        *d = c;
    }
}

unsafe fn set_icon(hwnd: HWND, action: NOTIFY_ICON_MESSAGE) {
    let active = !PAUSED.get();
    let size = GetSystemMetrics(SM_CXSMICON);
    let image = icon_image(size, active);
    let mut nid = icon_data(hwnd);
    nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    nid.uCallbackMessage = WM_TRAY;
    nid.hIcon = CreateIconFromResourceEx(&image, true, 0x0003_0000, size, size, LR_DEFAULTCOLOR).unwrap_or_default();
    put(&mut nid.szTip, if active { "CleanLink" } else { "CleanLink (paused)" });
    let _ = Shell_NotifyIconW(action, &nid);
    let _ = DestroyIcon(nid.hIcon);
}

/// Signed distance from (x, y) to a rounded rectangle: negative inside.
fn rounded_rect(x: f32, y: f32, (x0, y0, x1, y1): (f32, f32, f32, f32), r: f32) -> f32 {
    let qx = (x - (x0 + x1) / 2.0).abs() - (x1 - x0) / 2.0 + r;
    let qy = (y - (y0 + y1) / 2.0).abs() - (y1 - y0) / 2.0 + r;
    qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - r
}

/// Two chain loops on a rounded square, blue or grey while paused, as one image of an .ico file.
fn icon_image(size: i32, active: bool) -> Vec<u8> {
    let s = size as f32 / 64.0; // drawn on a 64x64 grid
    let bg = if active { [37.0, 99.0, 235.0] } else { [115.0; 3] };
    let rings = [(9.0, 22.0, 37.0, 42.0), (27.0, 22.0, 55.0, 42.0)];
    let stroke = 6.0;
    let cover = |d: f32| (0.5 - d * s).clamp(0.0, 1.0); // distance in grid units -> antialiased coverage
    let n = size as usize;
    let mask = n.div_ceil(32) * 4 * n; // all-zero AND mask: the alpha channel decides
    let mut out = Vec::with_capacity(40 + n * n * 4 + mask);
    for v in [40, size, size * 2] {
        out.extend(v.to_le_bytes());
    }
    out.extend(1u16.to_le_bytes());
    out.extend(32u16.to_le_bytes());
    for v in [0, (n * n * 4 + mask) as u32, 0, 0, 0, 0] {
        out.extend(v.to_le_bytes());
    }
    // .ico pixel rows are stored bottom-up
    for py in (0..n).rev() {
        for px in 0..n {
            let (x, y) = ((px as f32 + 0.5) / s, (py as f32 + 0.5) / s);
            let alpha = cover(rounded_rect(x, y, (0.0, 0.0, 64.0, 64.0), 14.0));
            let white = rings
                .iter()
                .map(|&r| cover((rounded_rect(x, y, r, 10.0) + stroke / 2.0).abs() - stroke / 2.0))
                .fold(0.0, f32::max);
            let [r, g, b] = bg.map(|c: f32| (c + (255.0 - c) * white).round() as u8);
            out.extend([b, g, r, (alpha * 255.0).round() as u8]);
        }
    }
    out.resize(out.len() + mask, 0);
    out
}

/// Turns this process's menus dark, like Desktop+. Uses the uxtheme entries Windows 10 and 11 keep at ordinals 135 and 136; if they are missing, the menus stay light.
fn dark_menus() {
    use windows::Win32::System::LibraryLoader::{GetProcAddress, LoadLibraryW};
    use windows::core::PCSTR;
    unsafe {
        let Ok(ux) = LoadLibraryW(w!("uxtheme.dll")) else { return };
        if let Some(set) = GetProcAddress(ux, PCSTR(135 as *const u8)) {
            let set: extern "system" fn(i32) -> i32 = std::mem::transmute(set);
            set(2); // ForceDark
        }
        if let Some(flush) = GetProcAddress(ux, PCSTR(136 as *const u8)) {
            let flush: extern "system" fn() = std::mem::transmute(flush);
            flush();
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn icon_image_is_a_whole_ico_image() {
        let image = super::icon_image(16, true);
        assert_eq!(image.len(), 40 + 16 * 16 * 4 + 4 * 16);
        assert_eq!(&image[..4], &40u32.to_le_bytes());
        // the middle of the top row is opaque blue: rows are stored bottom-up, so it is the last one
        let top = 40 + 15 * 16 * 4 + 8 * 4;
        assert_eq!(&image[top..top + 4], &[235, 99, 37, 255]);
    }
}
