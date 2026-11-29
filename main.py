#!/usr/bin/env python3
"""Artale EXP Tracker - floating EXP tracker for MapleStory Worlds Artale (macOS / Windows)."""

import sys
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def selftest():
    """--selftest [--require-chinese] [--out FILE]: check OCR works, then exit.
    The packaged Windows app has no console, so results can also go to a file."""
    out = None
    if "--out" in sys.argv:
        out = open(sys.argv[sys.argv.index("--out") + 1], "w", encoding="utf-8")
        sys.stdout = out
    from core.selftest import run
    code = run("--require-chinese" in sys.argv)
    if out:
        out.close()
    sys.exit(code)


def main():
    if "--selftest" in sys.argv:
        selftest()

    from PyQt6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Artale EXP Tracker")
    # The control window and overlay are tool windows, so Qt would treat the records
    # window as the "last window" and quit when it closes. Quit explicitly instead.
    app.setQuitOnLastWindowClosed(False)

    window = MainWindow()
    window.show()

    from ui.main_window import _set_accessory_mode
    _set_accessory_mode(False)  # Dock icon while the settings window is up

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
