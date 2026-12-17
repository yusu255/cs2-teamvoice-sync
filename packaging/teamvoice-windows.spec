import os
from pathlib import Path
from tempfile import gettempdir

from PyInstaller.utils.hooks import copy_metadata


root = Path(SPECPATH).resolve().parent
default_vlc = Path(gettempdir()) / "teamvoice-libvlc-v3" / "vlc-3.0.23"
vlc = Path(os.environ.get("TEAMVOICE_VLC_DIR", str(default_vlc))).resolve()
vlc_files = [vlc / name for name in ("libvlc.dll", "libvlccore.dll")]
if not all(path.is_file() for path in vlc_files) or not (vlc / "plugins").is_dir():
    raise SystemExit("Set TEAMVOICE_VLC_DIR to a VLC 3 x64 directory with libvlc.dll and plugins.")

data = [(str(vlc / "plugins"), "vlc/plugins"),
        (str(root / "assets" / "icon-headset-crosshair.svg"), "assets")]
for name in ("COPYING.txt", "AUTHORS.txt", "THANKS.txt"):
    path = vlc / name
    if path.is_file():
        data.append((str(path), "vlc"))
for name in ("demoparser2", "imageio-ffmpeg", "python-vlc", "PySide6-Essentials", "shiboken6"):
    data.extend(copy_metadata(name))

analysis = Analysis(
    [str(root / "teamvoice_gui.py")],
    pathex=[str(root)],
    binaries=[(str(path), "vlc") for path in vlc_files],
    datas=data,
    hiddenimports=["vlc", "pandas", "polars", "pyarrow"],
)
archive = PYZ(analysis.pure)
exe = EXE(archive, analysis.scripts, [], exclude_binaries=True, name="TeamVoice Sync", console=False, upx=False)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name="TeamVoice Sync", upx=False)
