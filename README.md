# clipclean

Copy a link, get a clean link. clipclean sits in the Windows system tray and strips tracking junk from any URL you copy.

```
before: https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42&si=hT8kQ2xYz
after:  https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42
```

No window, no internet access, no installer. One small exe that uses about 2 MB of memory and no CPU while idle.

## Download

Grab `clipclean.exe` from [Releases](https://github.com/heyEnvy/clipclean/releases) and run it. A blue chain icon appears in the tray (it may be under the `^` arrow).

Right-click the icon:

| Menu item | What it does |
| --- | --- |
| Pause / Start | Stop or resume cleaning (the icon turns grey while paused) |
| Open inclusive list (remove) | Extra parameters you want removed |
| Open exclusive list (keep) | Parameters that are never removed, no matter what |
| Start with Windows | Launch automatically when you log in |
| Quit | Exit |

## What it does (and doesn't)

- Only acts when the clipboard is exactly one link. Normal text, passwords, images and files are never touched.
- Only removes parameters on a known tracking list (`utm_*`, `fbclid`, `gclid`, YouTube/Spotify `si`, X `s`/`t`, TikTok share params, Amazon `ref`/`pd_rd_*`, and more). Anything unknown is kept, so links don't break.
- Site-specific rules stay on their site: `t` is removed on X, but a YouTube `t=42` timestamp is kept.
- Creator and affiliate tags (like Amazon `tag=`) are kept on purpose, so creators still get paid.
- Short links (`bit.ly`, `amzn.to`) are left alone, since cleaning them would require contacting the site.

## Your lists

Both lists live in `%APPDATA%\clipclean\` and open in Notepad from the tray menu. Changes apply on your next copy, no restart needed.

```
# one rule per line
fbclid              # applies on every site
example.com source  # applies only on example.com and its subdomains
```

The exclusive (keep) list always wins over the built-in rules and the inclusive list.

## Run or build from source

```
git clone https://github.com/heyEnvy/clipclean.git
cd clipclean
python -m venv .venv
.venv\Scripts\pip install pystray pillow pyinstaller
.venv\Scripts\pythonw clipclean.py     # run
.venv\Scripts\python build.py          # build dist\clipclean.exe
python -m unittest                     # tests (no dependencies needed)
```

## License

MIT
