"""Build dist/clipclean.exe:  .venv\Scripts\python build.py"""

import PyInstaller.__main__

from clipclean import make_icon

make_icon(True, 256).save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
PyInstaller.__main__.run([
    "clipclean.py", "--onefile", "--noconsole", "--name", "clipclean",
    "--icon", "icon.ico", "--clean", "--noconfirm",
])
