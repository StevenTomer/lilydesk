# PyInstaller: lilydesk.exe (no console) and lilydesk-ly.exe (console) in one
# folder, sharing their libraries. build.ps1 runs it.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

here = SPECPATH                                   # noqa: F821 (PyInstaller's)
root = os.path.normpath(os.path.join(here, "..", ".."))
datas = collect_data_files("lilydesk") + collect_data_files("ly") + collect_data_files("qpageview")
hidden = collect_submodules("lilydesk") + collect_submodules("ly") + ["winpty"]

app = Analysis([os.path.join(here, "lilydesk_app.py")], pathex=[root], datas=datas, hiddenimports=hidden,
               excludes=["tkinter", "pytest"])
ly = Analysis([os.path.join(here, "lilydesk_ly.py")], pathex=[root], hiddenimports=collect_submodules("ly"),
              excludes=["tkinter", "pytest", "PyQt6"])

app_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True, name="lilydesk",
              console=False, icon=os.path.join(here, "build", "lilydesk.ico"))
ly_exe = EXE(PYZ(ly.pure), ly.scripts, [], exclude_binaries=True, name="lilydesk-ly", console=True)
COLLECT(app_exe, app.binaries, app.datas, ly_exe, ly.binaries, ly.datas, name="lilydesk")
