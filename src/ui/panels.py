"""Three narrow desktop pages and their input dialogs."""

import re

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QKeySequenceEdit, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QSlider, QSpinBox, QStyle, QStyleOptionButton, QStyleOptionComboBox, QStyleOptionSlider, QTableWidget,
    QVBoxLayout, QWidget,
)

from src.connection.netcon import FLASH_OPACITY_MAX
from src.sync.project import MAX_TICK
from src.sync.timeline import Anchor

HORIZONTAL = Qt.Orientation.Horizontal


def parse_recording_time(text):
    """Convert a player's seconds or timecode into seconds from recording start."""
    parts = text.strip().replace("：", ":").replace("，", ".").replace(",", ".").split(":")
    if len(parts) > 3 or any(not re.fullmatch(r"[0-9]{1,6}", p) for p in parts[:-1]):
        raise ValueError("请用秒数、分:秒或时:分:秒输入录音位置。")
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,3})?", parts[-1]):
        raise ValueError("请用秒数、分:秒或时:分:秒输入录音位置。")
    seconds = float(parts[-1])
    leading = [int(part) for part in parts[:-1]]
    if (leading and seconds >= 60) or (len(leading) == 2 and leading[-1] >= 60):
        raise ValueError("时间码中的分、秒需小于 60。")
    return seconds + sum(value * 60 ** n for n, value in enumerate(reversed(leading), 1))


def label(text="", role=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    return widget


def button(text, role=None):
    widget = QPushButton(text)
    if role:
        widget.setProperty("role", role)
    return widget


def set_tone(widget, tone):
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def divider():
    line = QFrame()
    line.setProperty("role", "divider")
    line.setFixedHeight(1)
    return line


class WindowControl(QPushButton):
    """Paint the caption controls on a common grid at the window's pixel density."""

    def __init__(self, symbol):
        super().__init__()
        self.symbol = symbol
        self.setProperty("role", "windowClose" if symbol == "close" else "windowControl")
        self.setFixedSize(28, 26)

    def set_symbol(self, symbol):
        self.symbol = symbol
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor("#e1e9f0" if self.isEnabled() else "#778591")
            painter.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.translate(self.width() / 2, self.height() / 2)
            if self.symbol == "minimize":
                painter.drawLine(QLineF(-4.5, 0, 4.5, 0))
            elif self.symbol == "maximize":
                painter.drawRect(QRectF(-4.5, -4.5, 9, 9))
            elif self.symbol == "restore":
                painter.drawPolyline([QPointF(-2, -3), QPointF(-2, -5), QPointF(5, -5),
                                      QPointF(5, 2), QPointF(3, 2)])
                painter.drawRect(QRectF(-5, -2, 8, 7))
            elif self.symbol == "close":
                painter.drawLines([QLineF(-3.8, -3.8, 3.8, 3.8), QLineF(-3.8, 3.8, 3.8, -3.8)])


def step_button(text, name):
    widget = button(text, "step")
    widget.setAccessibleName(name)
    widget.setFixedWidth(30)
    return widget


def row(*widgets, spacing=6):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch()
        else:
            layout.addWidget(widget)
    return layout


def page_layout(widget):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(8)
    return layout


def group():
    widget = QFrame()
    widget.setProperty("role", "group")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(11, 10, 11, 10)
    layout.setSpacing(8)
    return widget, layout


def tick_input():
    control = QSpinBox()
    control.setRange(0, MAX_TICK)
    control.setGroupSeparatorShown(True)
    return control


def offset_input():
    control = QSpinBox()
    control.setRange(-604_800_000, 604_800_000)
    control.setSuffix(" ms")
    control.setSingleStep(25)
    return control


class NumericStepper(QWidget):
    """Keep the spin box's native editing and give its steps visible buttons."""

    def __init__(self, spin, label_text):
        super().__init__()
        self.spin = spin
        spin.setAccessibleName(label_text)
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setFocusProxy(spin)

        self.down = step_button("−", f"减少{label_text}")
        self.up = step_button("+", f"增加{label_text}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(spin, 1)
        layout.addWidget(self.down)
        layout.addWidget(self.up)
        self.down.clicked.connect(spin.stepDown)
        self.up.clicked.connect(spin.stepUp)
        spin.valueChanged.connect(self._refresh_steps)
        spin.installEventFilter(self)
        self._refresh_steps()

    def _refresh_steps(self):
        spin = self.spin
        enabled = spin.isEnabled() and not spin.isReadOnly()
        self.down.setEnabled(enabled and spin.value() > spin.minimum())
        self.up.setEnabled(enabled and spin.value() < spin.maximum())

    def eventFilter(self, watched, event):
        if watched is self.spin and event.type() in (QEvent.Type.EnabledChange, QEvent.Type.ReadOnlyChange):
            self._refresh_steps()
        return super().eventFilter(watched, event)


class TimelineSlider(QSlider):
    """Place the cursor at the clicked point and commit when the mouse is released."""

    def __init__(self):
        super().__init__(HORIZONTAL)
        self._grab_offset = 0

    def _geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        control = QStyle.ComplexControl.CC_Slider
        groove = style.subControlRect(control, option, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(control, option, QStyle.SubControl.SC_SliderHandle, self)
        return option, groove, handle

    def _move_cursor(self, point):
        option, groove, handle = self._geometry()
        span = max(1, groove.width() - handle.width())
        location = max(0, min(span, point.x() - groove.x() - self._grab_offset))
        self.setValue(QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), location, span, option.upsideDown,
        ))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = event.position().toPoint()
        _, _, handle = self._geometry()
        self._grab_offset = point.x() - handle.x() if handle.contains(point) else handle.width() // 2
        self.setSliderDown(True)
        self._move_cursor(point)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._move_cursor(event.position().toPoint())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._move_cursor(event.position().toPoint())
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class CheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        state = self.checkState()
        if state == Qt.Unchecked:
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        bounds = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        center = QPointF(bounds.center()) + QPointF(0.5, 0.5)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if state == Qt.Checked:
                painter.setPen(QPen(QColor("#0C1B14"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawPolyline([center + QPointF(-3, 0), center + QPointF(-0.8, 2.2), center + QPointF(3.5, -2.4)])
            else:
                painter.setPen(QPen(QColor("#9AA7B8"), 1.4, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QLineF(center - QPointF(2.5, 0), center + QPointF(2.5, 0)))


class DemoDisplayToggle(CheckBox):
    def nextCheckState(self):
        # The partially checked state represents a value CS2 has not reported.
        state = self.checkState()
        self.setCheckState(Qt.CheckState.Unchecked if state == Qt.CheckState.Checked else Qt.CheckState.Checked)


class ReplayComboBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        arrow = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, self,
        )
        center = arrow.center()
        color = QColor("#dce5ec" if self.isEnabled() else "#778591")
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([center + QPoint(-4, -2), center + QPoint(0, 2), center + QPoint(4, -2)])


class ReplayPage(QWidget):
    def __init__(self):
        super().__init__()
        page = page_layout(self)
        position, content = group()
        self.rounds = ReplayComboBox()
        self.rounds.setAccessibleName("当前回合")
        self.sync_status = label("未连接", "badge")
        self.clock = label("—", "mono")
        self.duration = label("/ —", "muted")
        self.tick = label("—", "clock")
        content.addLayout(row(label("TICK", "muted"), self.tick, None, self.rounds))
        self.recording_time = label("—", "mono")
        self.error = label("同步误差 —", "badge")
        content.addLayout(row(label("录音", "muted"), self.recording_time, None, self.error))
        self.timeline = TimelineSlider()
        self.timeline.setAccessibleName("比赛时间轴")
        content.addWidget(self.timeline)
        content.addLayout(row(label("Demo", "muted"), self.clock, self.duration, None, self.sync_status))

        self.prev_round = button("上回合")
        self.rewind = button("−10s")
        self.play = button("播放", "primary")
        self.forward = button("+10s")
        self.next_round = button("下回合")
        transport = row(self.prev_round, self.rewind, self.play, self.forward, self.next_round, spacing=4)
        transport.setStretch(2, 1)
        content.addLayout(transport)

        self.resume_review = button("继续上次复盘", "accent")
        self.resume_position = label("", "mono")
        content.addLayout(row(self.resume_review, None, self.resume_position))
        page.addWidget(position)

        display, content = group()
        content.addLayout(row(label("叠加显示", "heading"), None, label("离线 Demo", "muted")))
        self.display_toggles = {
            "spec_show_xray": DemoDisplayToggle("X 光透视"),
            "sv_showimpacts": DemoDisplayToggle("子弹落点"),
            "sv_grenade_trajectory_time_spectator": DemoDisplayToggle("投掷物轨迹"),
        }
        content.addLayout(row(*self.display_toggles.values(), None))
        content.addWidget(divider())
        self.flash_opacity = QSlider(HORIZONTAL)
        self.flash_opacity.setAccessibleName("闪白透明度")
        self.flash_opacity.setRange(0, round(FLASH_OPACITY_MAX * 100))
        self.flash_opacity.setTracking(False)
        self.flash_value = label("—", "mono")
        self.flash_value.setMinimumWidth(36)
        flash_row = row(label("闪白透明度"), self.flash_opacity, self.flash_value)
        flash_row.setStretch(1, 1)
        content.addLayout(flash_row)
        page.addWidget(display)

        settings, content = group()
        self.speed = ReplayComboBox()
        self.speed.setAccessibleName("播放速度")
        for rate in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 4):
            self.speed.addItem(f"{rate:g}×", rate)
        self.speed.setCurrentIndex(3)
        self.speed.setToolTip("所有播放速度")
        self.quick_speeds = {rate: button(f"{rate:g}×", "segment") for rate in (0.5, 1, 1.5, 2)}
        for control in self.quick_speeds.values():
            control.setCheckable(True)
        segments, segment_layout = group()
        segments.setProperty("role", "segments")
        segment_layout.setContentsMargins(3, 3, 3, 3)
        segment_layout.addLayout(row(*self.quick_speeds.values(), spacing=2))
        content.addLayout(row(label("播放速度"), segments, None, self.speed))

        self.volume = QSlider(HORIZONTAL)
        self.volume.setAccessibleName("语音音量")
        self.volume.setRange(0, 100)
        self.volume.setValue(75)
        self.volume_value = label("75%", "mono")
        self.volume_value.setMinimumWidth(32)
        volume_row = row(label("语音音量"), self.volume, self.volume_value)
        volume_row.setStretch(1, 1)
        content.addLayout(volume_row)

        self.offset_down = step_button("−", "减少 25 毫秒")
        self.offset_up = step_button("+", "增加 25 毫秒")
        self.offset = label("+0 ms", "mono")
        self.offset.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.offset.setMinimumWidth(62)
        stepper, stepper_layout = group()
        stepper.setProperty("role", "segments")
        stepper_layout.setContentsMargins(2, 2, 2, 2)
        stepper_layout.addLayout(row(self.offset_down, self.offset, self.offset_up, spacing=2))
        content.addLayout(row(label("语音偏移"), None, stepper))
        page.addWidget(settings)

        self.target = tick_input()
        self.jump = button("跳转")
        jump_row = row(label("跳到 Tick"), NumericStepper(self.target, "目标 Tick"), self.jump)
        jump_row.setStretch(1, 1)
        jump_card, content = group()
        content.addLayout(jump_row)
        page.addWidget(jump_card)
        page.addStretch()


class ProjectPage(QWidget):
    def __init__(self):
        super().__init__()
        page = page_layout(self)
        project, content = group()
        self.file = label("● 尚未保存", "badge", wrap=True)
        content.addLayout(row(label("复盘项目", "heading"), None, self.file))
        self.new = button("＋ 新建")
        self.open = button("打开项目")
        self.save = button("保存项目")
        content.addLayout(row(self.new, self.open, self.save, None))
        page.addWidget(project)

        sources, content = group()
        content.addWidget(label("本地素材", "heading"))
        self.demo = label("尚未选择 Demo", "mono", wrap=True)
        self.audio = label("尚未选择录音", "mono", wrap=True)
        for filename in (self.demo, self.audio):
            filename.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.demo_status = label("● 未选择", "badge")
        self.audio_status = label("● 未选择", "badge")
        self.choose_demo = button("选择 Demo")
        self.choose_audio = button("选择录音")
        for caption, value, status, action in (
            ("Demo 文件", self.demo, self.demo_status, self.choose_demo),
            ("队伍录音", self.audio, self.audio_status, self.choose_audio),
        ):
            content.addWidget(divider())
            content.addLayout(row(label(caption, "value"), None, status, action))
            content.addWidget(value)
        page.addWidget(sources)

        connection, content = group()
        self.link_state = label("未连接", "badge")
        content.addLayout(row(label("连接 CS2", "heading"), None, self.link_state))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(2121)
        port_field = NumericStepper(self.port, "本机控制台端口")
        port_field.setMaximumWidth(154)
        content.addLayout(row(label("本机控制台端口"), None, port_field))
        self.offline = CheckBox("确认当前 CS2 用于离线 Demo")
        content.addWidget(self.offline)
        self.connect_hint = label("", "attention", wrap=True)
        self.connect_hint.hide()
        content.addWidget(self.connect_hint)
        self.connect = button("连接 CS2", "primary")
        self.open_demo = button("在 CS2 打开 Demo")
        content.addLayout(row(self.connect, self.open_demo, None))
        page.addWidget(connection)

        shortcut, content = group()
        shortcut_label = label("显示／最小化快捷键")
        self.restore_shortcut = QKeySequenceEdit()
        self.restore_shortcut.setAccessibleName(shortcut_label.text())
        self.restore_shortcut.setMaximumSequenceLength(1)
        self.restore_shortcut.setClearButtonEnabled(True)
        self.restore_shortcut.setToolTip("清空后点「应用」可关闭快捷键。")
        self.apply_shortcut = button("应用")
        self.shortcut_status = label("", "muted", wrap=True)
        self.shortcut_status.hide()
        content.addWidget(shortcut_label)
        shortcut_row = row(self.restore_shortcut, self.apply_shortcut)
        shortcut_row.setStretch(0, 1)
        content.addLayout(shortcut_row)
        content.addWidget(self.shortcut_status)
        page.addWidget(shortcut)

        self.advanced_toggle = button("高级设置 · VLC、回合、时间基准")
        self.advanced_toggle.setCheckable(True)
        page.addWidget(self.advanced_toggle)
        advanced, details = group()
        self.choose_vlc = button("选择 VLC 目录")
        details.addLayout(row(label("播放器", "muted"), None, self.choose_vlc))
        self.edit_rounds = button("设置回合起点")
        self.read_rounds = button("读取 Demo 回合")
        self.round_count = label("未配置回合", "muted")
        details.addLayout(row(self.read_rounds, None))
        details.addLayout(row(self.edit_rounds, None, self.round_count))
        self.edit_rate = button("设置时间基准")
        self.rate_value = label("自动识别", "muted")
        details.addLayout(row(self.edit_rate, None, self.rate_value))
        self.advanced_toggle.toggled.connect(advanced.setVisible)
        advanced.hide()
        page.addWidget(advanced)
        page.addStretch()


def grid_table(columns, height, accessible_name):
    table = QTableWidget(0, len(columns))
    table.setAccessibleName(accessible_name)
    table.setHorizontalHeaderLabels(columns)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().hide()
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setFixedHeight(height)
    return table


class CalibrationPage(QWidget):
    def __init__(self):
        super().__init__()
        page = page_layout(self)
        readings, content = group()
        self.sync_status = label("未连接", "badge")
        content.addLayout(row(label("当前位置", "heading"), None, self.sync_status))
        self.demo = label("—", "monoValue")
        self.audio = label("—", "monoValue")
        self.error = label("—", "errorValue")
        columns = QHBoxLayout()
        for caption, value in (("Demo Tick", self.demo), ("录音时间码", self.audio), ("同步误差", self.error)):
            column = QVBoxLayout()
            column.setSpacing(2)
            column.addWidget(label(caption, "muted"))
            column.addWidget(value)
            columns.addLayout(column, 1)
        content.addLayout(columns)
        self.offset = offset_input()
        self.apply_offset = button("应用")
        footer = row(label("全局偏移"), NumericStepper(self.offset, "全局音频偏移"), self.apply_offset)
        footer.setStretch(1, 1)
        content.addLayout(footer)
        page.addWidget(readings)

        anchors_card, content = group()
        self.add_anchor = button("添加锚点", "accent")
        self.preview_audio = button("试听原始录音")
        self.anchor_summary = label("0 个锚点", "muted")
        content.addLayout(row(label("同步锚点", "heading"), None, self.anchor_summary))
        content.addLayout(row(self.preview_audio, self.add_anchor, None))

        self.preview_panel, preview = group()
        self.preview_time = label("正在准备录音…", "mono")
        self.preview_timeline = TimelineSlider()
        self.preview_timeline.setAccessibleName("原始录音进度")
        self.preview_timeline.setSingleStep(1000)
        self.preview_timeline.setPageStep(5000)
        self.preview_play = button("播放")
        self.preview_back = button("−1 秒")
        self.preview_forward = button("+1 秒")
        self.preview_anchor = button("用当前位置建锚点", "accent")
        self.preview_hint = label("", "muted", wrap=True)
        preview.addWidget(self.preview_time)
        preview.addWidget(self.preview_timeline)
        preview.addLayout(row(self.preview_play, self.preview_back, self.preview_forward, None, self.preview_anchor))
        preview.addWidget(self.preview_hint)
        self.preview_panel.hide()
        content.addWidget(self.preview_panel)

        self.anchors = grid_table(("Demo Tick", "录音时间", "分段"), 118, "同步锚点")
        content.addWidget(self.anchors)
        self.jump_anchor = button("跳转")
        self.edit_anchor = button("编辑")
        self.delete_anchor = button("删除", "danger")
        content.addLayout(row(self.jump_anchor, self.edit_anchor, self.delete_anchor, None))

        self.gap_toggle = button("录音缺失区间 · 0 段")
        self.gap_toggle.setCheckable(True)
        content.addWidget(self.gap_toggle)
        gaps, details = group()
        self.add_gap = button("添加静音区间")
        details.addLayout(row(None, self.add_gap))
        self.gaps = grid_table(("起始 Tick", "结束 Tick"), 88, "录音缺失区间")
        details.addWidget(self.gaps)
        self.delete_gap = button("移除区间")
        details.addLayout(row(None, self.delete_gap))
        self.gap_toggle.toggled.connect(gaps.setVisible)
        gaps.hide()
        content.addWidget(gaps)
        page.addWidget(anchors_card)
        page.addStretch()


def confirm_actions(dialog):
    actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    actions.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    actions.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    actions.accepted.connect(dialog.accept)
    actions.rejected.connect(dialog.reject)
    return actions


class AnchorDialog(QDialog):
    def __init__(self, parent, anchor, duration, prepare_anchors):
        super().__init__(parent)
        self.setWindowTitle("同步锚点")
        self.prepare_anchors = prepare_anchors
        self.anchors = None
        layout = QFormLayout(self)
        self.tick = tick_input()
        self.tick.setValue(anchor.tick)
        self.seconds = QDoubleSpinBox()
        self.seconds.setDecimals(3)
        self.seconds.setRange(0, min(604800, max(0, duration - .001)) if duration else 604800)
        self.seconds.setSuffix(" 秒")
        self.seconds.setValue(anchor.audio_seconds)
        self.cut = CheckBox("从此 Tick 开启新分段")
        self.cut.setChecked(anchor.new_segment)
        layout.addRow("Demo Tick", NumericStepper(self.tick, "Demo Tick"))
        layout.addRow("录音位置", NumericStepper(self.seconds, "录音秒数"))
        timecode = button("输入播放器时间码")
        timecode.clicked.connect(self._use_timecode)
        layout.addRow(timecode)
        layout.addRow(self.cut)
        self.validation_message = label("", "attention", wrap=True)
        self.validation_message.hide()
        layout.addRow(self.validation_message)
        layout.addRow(confirm_actions(self))

    def anchor(self):
        return Anchor(self.tick.value(), self.seconds.value(), self.cut.isChecked())

    def _use_timecode(self):
        value, accepted = QInputDialog.getText(
            self, "录音时间码", "输入录音播放器显示的时间，例如 04:12.350，也可直接输入秒数。",
        )
        if not accepted:
            return
        try:
            seconds = parse_recording_time(value)
            if seconds > self.seconds.maximum():
                raise ValueError("录音位置超出文件时长。")
        except ValueError as error:
            self.validation_message.setText(str(error))
            self.validation_message.show()
            return
        self.seconds.setValue(seconds)
        self.validation_message.hide()

    def accept(self):
        self.tick.interpretText()
        self.seconds.interpretText()
        try:
            self.anchors = self.prepare_anchors(self.anchor())
        except ValueError as error:
            self.validation_message.setText(str(error))
            self.validation_message.show()
            return
        super().accept()


class GapDialog(QDialog):
    def __init__(self, parent, tick):
        super().__init__(parent)
        self.setWindowTitle("录音缺失区间")
        layout = QFormLayout(self)
        self.start = tick_input()
        self.end = tick_input()
        self.start.setValue(tick)
        self.end.setValue(min(MAX_TICK, tick + 1))
        layout.addRow("起始 Tick（含）", NumericStepper(self.start, "起始 Tick"))
        layout.addRow("结束 Tick（不含）", NumericStepper(self.end, "结束 Tick"))
        layout.addRow(confirm_actions(self))

    def interval(self):
        return self.start.value(), self.end.value()


class TickRateDialog(QDialog):
    def __init__(self, parent, rate):
        super().__init__(parent)
        self.setWindowTitle("Demo 时间基准")
        layout = QFormLayout(self)
        self.rate = QDoubleSpinBox()
        self.rate.setDecimals(4)
        self.rate.setRange(0, 10000)
        self.rate.setValue(rate)
        layout.addRow(label("输入已验证的 Tick/s，填 0 恢复自动识别。", "muted", wrap=True))
        layout.addRow("Tick/s", NumericStepper(self.rate, "时间基准"))
        layout.addRow(confirm_actions(self))
