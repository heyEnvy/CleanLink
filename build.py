"""Build dist/CleanLink.exe:  .venv\\Scripts\\python build.py"""

import PyInstaller.__main__

from cleanlink import write_ico

write_ico("icon.ico")
PyInstaller.__main__.run([
    "cleanlink.py", "--onefile", "--noconsole", "--name", "CleanLink",
    "--icon", "icon.ico", "--clean", "--noconfirm",
    # not used by the app; keep them out of the exe
    "--exclude-module", "tkinter", "--exclude-module", "unittest", "--exclude-module", "pydoc",
    "--exclude-module", "PIL", "--exclude-module", "pystray",
])
