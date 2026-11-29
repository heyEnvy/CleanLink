# clipclean

Copy a link, get a clean link. clipclean runs silently in the background on Windows and strips tracking junk from any URL you copy.

```
before: https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42&si=hT8kQ2xYz
after:  https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42
```

No window, no tray icon, no dependencies, no internet access. One Python file.

## What it does (and doesn't)

- Only acts when the clipboard is exactly one link. Normal text, passwords, images and files are never touched.
- Only removes parameters on a known tracking list (`utm_*`, `fbclid`, `gclid`, YouTube/Spotify `si`, X `s`/`t`, TikTok share params, Amazon `ref`/`pd_rd_*`, and more). Anything unknown is kept, so links don't break.
- Site-specific rules stay on their site: `t` is removed on X, but a YouTube `t=42` timestamp is kept.
- Creator and affiliate tags (like Amazon `tag=`) are kept on purpose, so creators still get paid.
- Short links (`bit.ly`, `amzn.to`) are left alone, since cleaning them would require contacting the site.

## Install

Requires Windows and [Python 3](https://www.python.org/downloads/).

```
git clone https://github.com/heyEnvy/clipclean.git
cd clipclean
```

## Usage

| Command | What it does |
| --- | --- |
| `pythonw clipclean.py` | Start in the background (no window) |
| `python clipclean.py --stop` | Stop it |
| `python clipclean.py --startup` | Start automatically with Windows |
| `python clipclean.py --no-startup` | Remove from startup |
| `python clipclean.py "<url>"` | Clean a single link and print it |

Running it twice is safe; a second copy exits immediately.

## Adding a tracker

Edit `GLOBAL_PARAMS` (removed everywhere) or `SITE_PARAMS` (removed only on one site) at the top of `clipclean.py`, add a test to `test_clipclean.py`, and run:

```
python -m unittest
```

## License

MIT
