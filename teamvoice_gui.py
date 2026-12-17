#!/usr/bin/env python3
"""Launch the TeamVoice Sync desktop companion."""

import argparse
from pathlib import Path
import sys
from tempfile import gettempdir


def main(argv=None):
    frozen = getattr(sys, "frozen", False)
    default_logs = Path(sys.executable).parent / "logs" / "gui" if frozen else Path("logs/gui")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, help="open an existing local .teamvoice.json")
    parser.add_argument("--vlc-dir", type=Path, help="Windows directory with LibVLC 3 and its plugins")
    parser.add_argument("--log-dir", type=Path, default=default_logs)
    parser.add_argument("--offline-demo", action="store_true",
                        help="confirm offline demo use for this window; connect manually")
    parser.add_argument("--index-demo", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--round-output", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.index_demo is not None:
        if args.round_output is None:
            parser.error("--index-demo requires --round-output")
        from src.demo.rounds import write_round_index

        return write_round_index(args.index_demo, args.round_output)

    try:
        from PySide6.QtCore import QLibraryInfo, Qt, QTranslator
        from PySide6.QtGui import QFont, QPalette, QColor
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print("Install the desktop dependencies with: python -m pip install -r requirements-gui.txt",
              file=sys.stderr)
        return 1

    from src.ui.style import STYLE
    from src.ui.window import ReviewWindow

    portable = (Path(__file__).resolve().with_name("vlc") if frozen else
                Path(gettempdir()) / "teamvoice-libvlc-v3" / "vlc-3.0.23")
    vlc_dir = args.vlc_dir
    if vlc_dir is None and (portable / "libvlc.dll").is_file():
        vlc_dir = portable

    app = QApplication([sys.argv[0]])
    app.setApplicationName("TeamVoice Sync")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    translator = QTranslator(app)
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    palette = app.palette()
    for role, color in (
        (QPalette.ColorRole.Window, "#10141A"),
        (QPalette.ColorRole.WindowText, "#E8EDF4"),
        (QPalette.ColorRole.Base, "#171C24"),
        (QPalette.ColorRole.AlternateBase, "#1E242E"),
        (QPalette.ColorRole.Text, "#E8EDF4"),
        (QPalette.ColorRole.Button, "#1E242E"),
        (QPalette.ColorRole.ButtonText, "#E8EDF4"),
        (QPalette.ColorRole.Highlight, "#3DDC97"),
        (QPalette.ColorRole.HighlightedText, "#0C1B14"),
    ):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    window = ReviewWindow(initial_path=args.project, vlc_dir=vlc_dir,
                          logs=args.log_dir, offline=args.offline_demo)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
