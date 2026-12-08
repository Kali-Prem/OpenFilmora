#!/usr/bin/env python3
"""OpenFilmora — Open-Source Linux Non-Linear Video Editor."""
import os
import sys
from pathlib import Path

# Silence harmless FFmpeg/OpenCV H.264 seek warnings (e.g. mmco: unref short failure)
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
os.environ.setdefault("AV_LOG_FORCE_NOCOLOR", "1")

# Ensure package root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.theme import DARK_QSS


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("OpenFilmora")
    app.setStyleSheet(DARK_QSS)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
