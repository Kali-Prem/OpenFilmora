"""Dark Studio QSS Theme inspired by Wondershare Filmora."""

DARK_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #16181E;
    color: #E4E7EC;
    font-family: "Inter", "Segoe UI", "Ubuntu", sans-serif;
    font-size: 12px;
}

QMenuBar {
    background-color: #111318;
    border-bottom: 1px solid #262933;
    padding: 2px 6px;
}
QMenuBar::item {
    padding: 5px 10px;
    border-radius: 4px;
}
QMenuBar::item:selected {
    background-color: #262A34;
    color: #00D2B8;
}
QMenu {
    background-color: #1E2129;
    border: 1px solid #303542;
    padding: 4px;
}
QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #00D2B8;
    color: #111318;
}

QPushButton {
    background-color: #252932;
    border: 1px solid #323744;
    border-radius: 5px;
    padding: 5px 12px;
    color: #E4E7EC;
}
QPushButton:hover {
    background-color: #2F3440;
    border-color: #00D2B8;
}
QPushButton:pressed {
    background-color: #1C1F26;
}
QPushButton:checked {
    background-color: #00D2B8;
    color: #111318;
    font-weight: 600;
}
QPushButton#ExportBtn {
    background-color: #00D2B8;
    color: #0F1216;
    font-weight: 700;
    border: none;
    padding: 6px 18px;
}
QPushButton#ExportBtn:hover {
    background-color: #1AE5CC;
}

QTabWidget::pane {
    border: 1px solid #262933;
    background-color: #1A1C23;
    border-radius: 4px;
}
QTabBar::tab {
    background-color: #14161B;
    color: #9AA0AE;
    padding: 7px 12px;
    border: none;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected {
    color: #00D2B8;
    border-bottom: 2px solid #00D2B8;
    background-color: #1A1C23;
    font-weight: 600;
}
QTabBar::tab:hover {
    color: #E4E7EC;
}

QListWidget, QTreeWidget {
    background-color: #14161B;
    border: 1px solid #262933;
    border-radius: 4px;
    outline: none;
}
QListWidget::item {
    padding: 6px;
    border-radius: 4px;
    margin: 2px;
}
QListWidget::item:selected {
    background-color: #22383A;
    border: 1px solid #00D2B8;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit {
    background-color: #111318;
    border: 1px solid #2D323E;
    border-radius: 4px;
    padding: 4px 8px;
    color: #E4E7EC;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QTextEdit:focus {
    border-color: #00D2B8;
}

QSlider::groove:horizontal {
    height: 4px;
    background: #2D323E;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #00D2B8;
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}

QCheckBox {
    spacing: 6px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #4A5162;
    border-radius: 3px;
    background: #111318;
}
QCheckBox::indicator:checked {
    background: #00D2B8;
    border-color: #00D2B8;
}

QScrollBar:vertical, QScrollBar:horizontal {
    background: #14161B;
    width: 10px;
    height: 10px;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #303542;
    border-radius: 5px;
    min-height: 24px;
    min-width: 24px;
}
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}

QSplitter::handle {
    background-color: #232630;
}
QGroupBox {
    border: 1px solid #2A2E39;
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 8px;
    font-weight: 600;
    color: #B4BAC7;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
"""
