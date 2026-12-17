"""TeamVoice desktop theme."""

STYLE = """
QWidget#windowSurface, QScrollArea, QScrollArea > QWidget > QWidget {
    color: #E8EDF4; background: #10141A;
}
QFrame[role="head"] { background: #10141A; }
QFrame[role="footer"] { background: #171C24; border-top: 1px solid #28313C; }
QFrame[role="group"] { background: #171C24; border: 1px solid #28313C; border-radius: 12px; }
QFrame[role="segments"] { background: #1E242E; border: 1px solid #36414F; border-radius: 9px; }
QFrame[role="divider"] { background: #28313C; border: 0; }

QLabel { background: transparent; color: #E8EDF4; }
QLabel[role="title"] { font-size: 17px; font-weight: 700; }
QLabel[role="heading"] { color: #B5C1CF; font-weight: 650; }
QLabel[role="value"] { font-weight: 650; }
QLabel[role="muted"] { color: #9AA7B8; font-size: 11px; }
QLabel[role="clock"] { font: 700 26px "Consolas"; }
QLabel[role="mono"] { font: 12px "Consolas"; }
QLabel[role="monoValue"], QLabel[role="errorValue"] { font: 700 14px "Consolas"; }
QLabel[role="errorValue"][tone="ok"] { color: #3DDC97; }
QLabel[role="errorValue"][tone="warn"] { color: #E7B04C; }
QLabel[role="attention"] { color: #E7B04C; font-size: 11px; }
QLabel[role="badge"], QPushButton[role="connection"] {
    color: #9AA7B8; background: #1E242E; border: 1px solid #28313C;
    border-radius: 10px; padding: 2px 7px; font-size: 11px; font-weight: 650;
}
QPushButton[role="connection"] { border-radius: 13px; padding: 4px 9px; }
QLabel[role="badge"][tone="ok"], QPushButton[role="connection"][tone="ok"] {
    color: #3DDC97; background: #18312B; border-color: #2A5949;
}
QLabel[role="badge"][tone="warn"] { color: #E7B04C; background: #332C24; border-color: #62502F; }
QPushButton[role="connection"]:hover { border-color: #3DDC97; }

QTabWidget::pane { border: 0; border-top: 1px solid #28313C; }
QTabBar::tab {
    min-width: 27px; min-height: 27px; margin: 0 9px 0 10px; padding: 0 4px;
    color: #9AA7B8; background: #10141A; border: 0; border-bottom: 2px solid transparent;
    font-size: 13px; font-weight: 600;
}
QTabBar::tab:hover { color: #E8EDF4; }
QTabBar::tab:selected { color: #E8EDF4; border-bottom-color: #3DDC97; }

QPushButton, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit {
    color: #E8EDF4; background: #1E242E; border: 1px solid #36414F;
    border-radius: 8px; padding: 4px 7px; min-height: 18px;
}
QPushButton { font-weight: 600; }
QPushButton:hover { background: #262E3A; }
QPushButton:pressed { background: #313B49; }
QPushButton[role="primary"] {
    color: #0C1B14; background: #3DDC97; border-color: #3DDC97; font-weight: 700;
}
QPushButton[role="primary"]:hover { background: #67E6AB; }
QPushButton[role="accent"] { color: #E8EDF4; border-color: #3E6156; }
QPushButton[role="danger"] { color: #E46A6D; border-color: #654249; }
QPushButton[role="danger"]:hover { background: #422D34; }
QPushButton[role="segment"] { background: transparent; border: 0; padding: 1px 5px; color: #9AA7B8; }
QPushButton[role="segment"]:hover { background: #262E3A; }
QPushButton[role="segment"]:checked { color: #E8EDF4; background: #313B49; }
QPushButton[role="step"] { padding: 1px; min-height: 25px; font-size: 15px; }
QPushButton:disabled, QPushButton[role="primary"]:disabled, QPushButton[role="danger"]:disabled,
QPushButton[role="segment"]:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {
    color: #76818F; background: #1A2029; border-color: #28313C;
}
QPushButton:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {
    border-color: #3DDC97;
}
QPushButton[role="windowControl"], QPushButton[role="windowClose"] {
    background: transparent; border: 1px solid transparent; padding: 0;
}
QPushButton[role="windowControl"]:focus, QPushButton[role="windowClose"]:focus { border-color: #3DDC97; }
QPushButton[role="windowControl"]:hover { background: #262E3A; }
QPushButton[role="windowClose"]:hover { background: #A42638; }
QPushButton[role="windowClose"]:pressed { background: #831C2B; }

QComboBox::drop-down {
    subcontrol-origin: border; subcontrol-position: top right; width: 22px; margin: 1px;
    background: #262E3A; border-left: 1px solid #36414F;
    border-top-right-radius: 7px; border-bottom-right-radius: 7px;
}
QComboBox::drop-down:hover, QComboBox::drop-down:on { background: #313B49; }
QComboBox::drop-down:disabled { background: #1A2029; border-left-color: #28313C; }
QComboBox::down-arrow { image: none; }

QCheckBox { color: #B5C1CF; spacing: 5px; padding: 2px 0; }
QCheckBox:disabled { color: #76818F; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #657587; border-radius: 4px; background: #1E242E; }
QCheckBox::indicator:hover { border-color: #3DDC97; }
QCheckBox::indicator:checked { background: #3DDC97; border-color: #3DDC97; }
QCheckBox::indicator:checked:disabled { background: #58796C; border-color: #58796C; }
QCheckBox::indicator:indeterminate { background: #262E3A; border-color: #637181; }

QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #313B49; }
QSlider::sub-page:horizontal { background: #3DDC97; border-radius: 2px; }
QSlider::handle:horizontal { background: #DBF5EA; border: 2px solid #3DDC97; width: 9px; margin: -5px 0; border-radius: 6px; }
QSlider::handle:horizontal:disabled { background: #637181; border-color: #637181; }
QAbstractItemView { color: #E8EDF4; background: #171C24; selection-color: #E8EDF4; selection-background-color: #203934; }
QHeaderView::section { color: #9AA7B8; background: #1E242E; border: 0; padding: 5px; }
QTableWidget { alternate-background-color: #1A2029; border: 1px solid #28313C; border-radius: 7px; }
QTableWidget::item { padding: 3px 6px; border-bottom: 1px solid #28313C; }
QTableWidget::item:selected { background: #203934; }
QScrollBar:vertical { background: #10141A; width: 6px; }
QScrollBar::handle:vertical { background: #36414F; border-radius: 3px; min-height: 20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QDialog { color: #E8EDF4; background: #10141A; }
"""
