"""Dark desktop skin for TeamVoice Sync."""

STYLE = """
QWidget#windowSurface, QScrollArea, QScrollArea > QWidget > QWidget {
    color: #edf2f7; background: #151b22;
}
QFrame[role="head"] { background: #151b22; }
QFrame[role="footer"] { background: #11171e; border-top: 1px solid #303c49; }
QFrame[role="group"] { background: #101820; border: 1px solid #303c49; border-radius: 7px; }
QLabel { background: transparent; color: #edf2f7; }
QLabel[role="title"] { font-size: 17px; font-weight: 650; }
QLabel[role="heading"], QLabel[role="value"] { font-weight: 650; }
QLabel[role="muted"] { color: #aab6c2; font-size: 12px; }
QLabel[role="clock"] { font-size: 38px; font-weight: 650; }
QLabel[role="badge"] { color: #92e4c4; background: #223c35; padding: 3px 6px; border-radius: 4px; }
QLabel[role="errorValue"] { color: #92e4c4; }
QLabel[role="attention"] { color: #ffd48e; font-size: 12px; }
QLabel[role="mono"] { font-family: "Consolas", monospace; }
QTabWidget::pane { border: 0; border-top: 1px solid #303c49; }
QTabBar::tab {
    min-width: 79px; min-height: 31px; margin: 5px 3px 0; padding: 0 6px;
    color: #aab6c2; background: #1c2530; border: 1px solid #303c49;
    border-top-left-radius: 5px; border-top-right-radius: 5px;
}
QTabBar::tab:selected { color: #edf2f7; background: #223c35; border-bottom: 2px solid #83dcba; }
QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit {
    color: #edf2f7; background: #1c2530; border: 1px solid #364452;
    border-radius: 5px; padding: 5px 7px; min-height: 19px;
}
QPushButton:hover { background: #293a46; }
QPushButton[role="primary"] { color: #102821; background: #83dcba; font-weight: 650; border-color: #83dcba; }
QPushButton[role="primary"]:hover { background: #a2efd1; }
QPushButton[role="accent"] { color: #92e4c4; background: #223c35; }
QPushButton[role="step"] { color: #d7f5e9; background: #253642; font-size: 17px; font-weight: 650; padding: 1px; min-height: 27px; }
QPushButton[role="step"]:hover { background: #305447; border-color: #83dcba; }
QPushButton[role="step"]:disabled { color: #778591; background: #1a222b; border-color: #2a3641; }
QPushButton:disabled, QSpinBox:disabled, QComboBox:disabled {
    color: #737f8d; background: #1a222b; border-color: #2a3641;
}
QPushButton:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {
    border: 1px solid #83dcba;
}
QPushButton[role="windowControl"], QPushButton[role="windowClose"] {
    background: transparent; border: 1px solid transparent; padding: 0;
}
QPushButton[role="windowControl"]:focus, QPushButton[role="windowClose"]:focus { border-color: #83dcba; }
QPushButton[role="windowControl"]:hover { background: #293a46; }
QPushButton[role="windowClose"]:hover { background: #a42638; }
QPushButton[role="windowControl"]:pressed { background: #364c5c; }
QPushButton[role="windowClose"]:pressed { background: #831c2b; }
QComboBox::drop-down {
    subcontrol-origin: border; subcontrol-position: top right; width: 26px; margin: 1px;
    background: #273743; border-left: 1px solid #364452;
    border-top-right-radius: 4px; border-bottom-right-radius: 4px;
}
QComboBox::drop-down:hover, QComboBox::drop-down:on { background: #385261; }
QComboBox::drop-down:disabled { background: #1d2730; border-left-color: #2a3641; }
QComboBox::down-arrow { image: none; }
QAbstractItemView { color: #edf2f7; background: #1b242d; selection-background-color: #284a40; }
QCheckBox { color: #dce5ec; spacing: 6px; padding: 3px 0; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #8b9dad; border-radius: 3px; background: #101820; }
QCheckBox::indicator:hover { border-color: #83dcba; }
QCheckBox::indicator:checked { background: #83dcba; border: 1px solid #83dcba; }
QCheckBox::indicator:checked:disabled { background: #56786b; border-color: #729787; }
QCheckBox::indicator:indeterminate { background: #253642; border-style: dashed; }
QSlider::groove:horizontal { height: 5px; border-radius: 2px; background: #354351; }
QSlider::sub-page:horizontal { background: #83dcba; border-radius: 2px; }
QSlider::handle:horizontal { background: #9fe7cc; width: 13px; margin: -4px 0; border-radius: 6px; }
QSlider::handle:horizontal:disabled { background: #6c7a87; }
QHeaderView::section { color: #aab6c2; background: #19242e; border: 0; padding: 4px; }
QTableWidget { alternate-background-color: #17212a; border: 1px solid #303c49; border-radius: 5px; }
QTableWidget::item { padding: 3px; }
QScrollBar:vertical { background: #151b22; width: 9px; }
QScrollBar::handle:vertical { background: #415263; min-height: 22px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QDialog { color: #edf2f7; background: #151b22; }
"""
