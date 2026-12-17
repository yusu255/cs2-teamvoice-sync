"""Narrow desktop window for reviewing an offline CS2 demo and team recording."""

from bisect import bisect_right
from dataclasses import replace
from hashlib import sha256
from os.path import normcase
from pathlib import Path, PureWindowsPath
from queue import Full
import re

from PySide6.QtCore import QEvent, QSettings, QSignalBlocker, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow,
    QMessageBox, QScrollArea, QSizeGrip, QSizePolicy, QTabWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.connection.netcon import DEMO_DISPLAY_ON_VALUES, FLASH_OPACITY_MIN, FLASH_OPACITY_SETTING, validate_command
from src.demo.rounds import is_source2_demo
from src.sync.project import MAX_TICK, Project, demo_name, local_audio, valid_tick
from src.sync.timeline import Anchor, validate_anchors
from src.ui.audio_preview import AudioPreviewThread, PreviewSnapshot
from src.ui.foreground import ReviewFocus, review_focus, set_review_topmost
from src.ui.hotkey import WindowHotkey
from src.ui.panels import (
    AnchorDialog, CalibrationPage, GapDialog, ProjectPage, ReplayPage, TickRateDialog, WindowControl,
    button, label, row, set_tone,
)
from src.ui.round_index import RoundIndex
from src.ui.worker import SessionThread, Snapshot

DEFAULT_PROJECT = Path.cwd() / "review.teamvoice.json"
RESTORE_SHORTCUT_SETTING = "window/restoreShortcut"
DEFAULT_RESTORE_SHORTCUT = "Ctrl+Alt+T"
FLASH_OPACITY_MIN_PERCENT = round(FLASH_OPACITY_MIN * 100)
APP_ICON = Path(__file__).resolve().parents[2] / "assets" / "icon-headset-crosshair.svg"
SYNC_LABELS = {
    "waiting": "等待 Demo", "waiting_for_demo": "等待 Demo", "loading": "正在加载 Demo",
    "loading_candidate": "正在加载 Demo", "waiting_for_motion": "等待播放",
    "waiting_for_anchor": "待设置锚点", "waiting_for_tick_rate": "缺少时间基准",
    "tick_unavailable": "没有可用 Tick", "stale_tick": "Tick 已过期",
    "unverified_demo": "待确认 Demo", "different_demo": "当前 Demo 与项目不同",
    "playback_transition": "等待播放状态", "paused": "已暂停", "playing": "已同步",
    "seeking": "正在跳转", "measuring_speed": "正在确认倍速", "audio_buffering": "正在准备音频",
    "audio_ended": "录音已播完", "outside_audio": "超出录音范围", "timeline_gap": "缺失区间 · 静音",
    "calibration_changed": "正在重新对齐", "audio_rate_out_of_range": "音频倍速超出范围",
    "disconnected": "CS2 已断开", "end_candidate": "Demo 已播完",
}


def clock(seconds, decimals=0):
    if seconds is None:
        return "—"
    units = int(max(0, seconds) * 10 ** decimals)
    whole, fraction = divmod(units, 10 ** decimals)
    text = f"{whole // 60:02d}:{whole % 60:02d}"
    return text + (f".{fraction:0{decimals}d}" if decimals else "")


def demo_command(name):
    """Preserve existing game-relative names and quote selected local Windows paths."""
    path = PureWindowsPath(name)
    if path.is_absolute():
        return validate_command(f'playdemo "{path.as_posix()}"')
    return validate_command(f"playdemo {path.as_posix()}")


def anchors_with(remaining, updated):
    if any(mark.tick == updated.tick for mark in remaining):
        raise ValueError("该 Tick 已有锚点，请在表中编辑。")
    result = tuple(sorted((*remaining, updated), key=lambda mark: mark.tick))
    try:
        validate_anchors(result)
    except ValueError as error:
        raise ValueError("同一分段内，Tick 越大，录音位置也应越晚。请检查录音秒数。") from error
    return result


class ReviewHeader(QFrame):
    maximize_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setProperty("role", "head")
        self.drag_origin = None
        self.window_origin = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = event.globalPosition().toPoint()
            self.window_origin = self.window().pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_origin is None or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        offset = event.globalPosition().toPoint() - self.drag_origin
        if offset.manhattanLength() >= QApplication.startDragDistance():
            window = self.window()
            if window.windowHandle().startSystemMove():
                self.drag_origin = None
            elif not window.isMaximized():
                window.move(self.window_origin + offset)
        event.accept()

    def mouseReleaseEvent(self, event):
        self.drag_origin = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = None
            self.maximize_requested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class ReviewResizeGrip(QSizeGrip):
    def __init__(self, parent):
        super().__init__(parent)
        self.resize_origin = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.resize_origin = event.globalPosition().toPoint(), self.window().size()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.resize_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            origin, size = self.resize_origin
            offset = event.globalPosition().toPoint() - origin
            self.window().resize(size.width() + offset.x(), size.height() + offset.y())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.resize_origin = None
        super().mouseReleaseEvent(event)


class ReviewWindow(QMainWindow):
    worker_class = SessionThread
    preview_class = AudioPreviewThread

    def __init__(self, *, initial_path=None, vlc_dir=None, logs=Path("logs/gui"), offline=False, settings=None):
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("TeamVoice Sync")
        self.resize(421, 656)
        self.setMinimumSize(354, 480)
        self.logs = Path(logs).resolve()
        self.vlc_dir = vlc_dir
        self.log_folder = None
        self.project = None
        self.saved_path = None
        self.demo = ""
        self.audio = None
        self.dirty = False
        self.worker = None
        self.stopping = False
        self.closing = False
        self.snapshot = Snapshot()
        self.resume_tick = None
        self.observed_tick = None
        self.last_saved_review_tick = None
        self.pending_resume_tick = None
        self.flash_pending = False
        self.preview_worker = None
        self.preview_snapshot = PreviewSnapshot()
        self.preview_revision = 0
        self.round_index = RoundIndex(self)
        self.round_index_source = None

        self.replay = ReplayPage()
        self.files = ProjectPage()
        self.calibration = CalibrationPage()
        self.files.offline.setChecked(offline)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        for widget, title in ((self.replay, "复盘"), (self.files, "项目"), (self.calibration, "校准")):
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(widget)
            self.tabs.addTab(scroll, title)

        self.title = label("本地离线复盘", "muted", wrap=True)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.top_link = button("● 连接 CS2", "connection")
        self.notice = label("请在「项目」页选择 Demo 和录音。", "muted", wrap=True)
        self.show_logs = button("≡  日志")
        self.notice.setMinimumHeight(21)

        minimize = WindowControl("minimize")
        self.maximize_button = WindowControl("maximize")
        close = WindowControl("close")
        for control, name, action in (
            (minimize, "最小化", self.showMinimized),
            (self.maximize_button, "最大化", self._toggle_maximized),
            (close, "关闭窗口", self.close),
        ):
            control.setAccessibleName(name)
            control.setToolTip(name)
            control.clicked.connect(action)

        root = QWidget()
        root.setObjectName("windowSurface")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = ReviewHeader()
        head.maximize_requested.connect(self._toggle_maximized)
        head_layout = QVBoxLayout(head)
        head_layout.setContentsMargins(0, 0, 0, 9)
        head_layout.setSpacing(3)
        controls = row(None, minimize, self.maximize_button, close, spacing=1)
        controls.setContentsMargins(13, 0, 0, 0)
        for control in (minimize, self.maximize_button, close):
            controls.setAlignment(control, Qt.AlignmentFlag.AlignTop)
        head_layout.addLayout(controls)
        icon = QIcon(str(APP_ICON))
        self.setWindowIcon(icon)
        brand_icon = label()
        brand_icon.setPixmap(icon.pixmap(34, 34))
        brand_icon.setFixedSize(34, 34)
        heading = row(brand_icon)
        brand = QVBoxLayout()
        brand.setSpacing(1)
        brand.addWidget(label("TeamVoice", "title"))
        brand.addWidget(self.title)
        heading.addLayout(brand, 1)
        heading.addWidget(self.top_link)
        heading.setContentsMargins(13, 0, 13, 0)
        head_layout.addLayout(heading)
        layout.addWidget(head)
        layout.addWidget(self.tabs, 1)
        foot = QFrame()
        foot.setProperty("role", "footer")
        foot_layout = QHBoxLayout(foot)
        foot_layout.setContentsMargins(0, 0, 0, 0)
        foot_layout.setSpacing(6)
        self.resize_grip = ReviewResizeGrip(foot)
        self.resize_grip.setToolTip("拖动调整窗口大小")
        footer = row(self.notice, self.show_logs)
        footer.setContentsMargins(13, 5, 0, 5)
        footer.setStretch(0, 1)
        foot_layout.addLayout(footer, 1)
        foot_layout.addWidget(self.resize_grip, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(foot)
        self.setCentralWidget(root)

        self.volume_timer = QTimer(self)
        self.volume_timer.setSingleShot(True)
        self.volume_timer.setInterval(100)
        self.volume_timer.timeout.connect(lambda: self._send("volume", self.replay.volume.value()))
        self.seek_timer = QTimer(self)
        self.seek_timer.setSingleShot(True)
        self.seek_timer.setInterval(100)
        self.seek_timer.timeout.connect(lambda: self._jump(self.replay.timeline.value()))
        self.resume_timer = QTimer(self)
        self.resume_timer.setSingleShot(True)
        self.resume_timer.setInterval(20000)
        self.resume_timer.timeout.connect(self._resume_timed_out)
        self.resume_save_timer = QTimer(self)
        self.resume_save_timer.setSingleShot(True)
        self.resume_save_timer.setInterval(5000)
        self.resume_save_timer.timeout.connect(self._checkpoint_review_position)
        self._wire()
        self.settings = settings if settings is not None else QSettings("TeamVoice Sync", "TeamVoice Sync")
        self.hotkey = WindowHotkey(self._toggle_window_visibility)
        self._load_restore_shortcut()
        self._cancel_media_refresh()
        if initial_path:
            self._load_project(initial_path)

    def _wire(self):
        files, replay, cal = self.files, self.replay, self.calibration
        files.new.clicked.connect(self._new_project)
        files.open.clicked.connect(self._choose_project)
        files.save.clicked.connect(self._save_project)
        files.apply_shortcut.clicked.connect(lambda: self._apply_restore_shortcut())
        files.choose_demo.clicked.connect(lambda: self._choose_media("demo"))
        files.choose_audio.clicked.connect(lambda: self._choose_media("audio"))
        files.choose_vlc.clicked.connect(self._choose_vlc)
        files.edit_rounds.clicked.connect(self._edit_rounds)
        files.read_rounds.clicked.connect(lambda: self._read_rounds(interactive=True))
        files.edit_rate.clicked.connect(self._edit_tick_rate)
        files.connect.clicked.connect(self._toggle_connection)
        self.top_link.clicked.connect(self._toggle_connection)
        files.offline.toggled.connect(self._offline_changed)
        files.open_demo.clicked.connect(self._open_demo)
        self.show_logs.clicked.connect(self._open_logs)
        replay.play.clicked.connect(self._play)
        replay.resume_review.clicked.connect(self._resume_review)
        replay.jump.clicked.connect(lambda: self._jump(replay.target.value()))
        replay.timeline.sliderPressed.connect(self.seek_timer.stop)
        replay.timeline.sliderReleased.connect(self._slider_released)
        replay.timeline.valueChanged.connect(self._slider_changed)
        replay.rewind.clicked.connect(lambda: self._skip(-10))
        replay.forward.clicked.connect(lambda: self._skip(10))
        replay.prev_round.clicked.connect(lambda: self._relative_round(-1))
        replay.next_round.clicked.connect(lambda: self._relative_round(1))
        replay.rounds.activated.connect(self._specific_round)
        replay.speed.activated.connect(lambda index: self._command(
            f"demo_timescale {replay.speed.itemData(index):g}"))
        for rate, control in replay.quick_speeds.items():
            control.clicked.connect(lambda checked=False, rate=rate: self._set_quick_speed(rate))
        replay.speed.currentIndexChanged.connect(self._refresh_quick_speeds)
        for name, toggle in replay.display_toggles.items():
            toggle.clicked.connect(lambda checked, name=name: self._set_demo_display(name, checked))
        replay.flash_opacity.sliderMoved.connect(self._clamp_flash_position)
        replay.flash_opacity.actionTriggered.connect(self._clamp_flash_position)
        replay.flash_opacity.valueChanged.connect(self._set_flash_opacity)
        replay.volume.valueChanged.connect(self._volume_changed)
        replay.offset_down.clicked.connect(lambda: self._set_offset(self._offset - 25))
        replay.offset_up.clicked.connect(lambda: self._set_offset(self._offset + 25))
        cal.apply_offset.clicked.connect(lambda: self._set_offset(cal.offset.value()))
        cal.add_anchor.clicked.connect(lambda: self._anchor_dialog(None))
        cal.preview_audio.clicked.connect(self._toggle_preview)
        cal.preview_play.clicked.connect(self._toggle_preview_play)
        cal.preview_timeline.valueChanged.connect(self._preview_slider_changed)
        cal.preview_timeline.sliderReleased.connect(lambda: self._seek_preview(cal.preview_timeline.value()))
        cal.preview_back.clicked.connect(lambda: self._seek_preview(cal.preview_timeline.value() - 1000))
        cal.preview_forward.clicked.connect(lambda: self._seek_preview(cal.preview_timeline.value() + 1000))
        cal.preview_anchor.clicked.connect(self._anchor_from_preview)
        self.tabs.currentChanged.connect(self._leave_calibration)
        cal.edit_anchor.clicked.connect(lambda: self._anchor_dialog(cal.anchors.currentRow()))
        cal.jump_anchor.clicked.connect(self._jump_anchor)
        cal.delete_anchor.clicked.connect(self._delete_anchor)
        cal.add_gap.clicked.connect(self._add_gap)
        cal.delete_gap.clicked.connect(self._delete_gap)
        cal.anchors.itemSelectionChanged.connect(self._refresh_controls)
        cal.gaps.itemSelectionChanged.connect(self._refresh_controls)
        self.round_index.result.connect(self._apply_read_rounds)
        self.round_index.failure.connect(self._message)
        self.round_index.busy.connect(self._round_index_busy)

    @property
    def _offset(self):
        return self.project.offset_ms if self.project else 0.0

    @property
    def _round_ticks(self):
        return self.project.round_ticks if self.project else ()

    def _message(self, message):
        self.notice.setText(message)
        self.notice.setToolTip(message)

    @Slot()
    def _toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "resize_grip"):
            maximized = self.isMaximized()
            name = "还原窗口" if maximized else "最大化"
            self.maximize_button.set_symbol("restore" if maximized else "maximize")
            self.maximize_button.setAccessibleName(name)
            self.maximize_button.setToolTip(name)
            self.resize_grip.setVisible(not (self.isMaximized() or self.isFullScreen()))
            if self.isMinimized():
                self._stop_preview()

    def _apply_review_layer(self, fullscreen):
        if QApplication.platformName() == "windows" and self.windowHandle() is not None:
            set_review_topmost(self.winId(), fullscreen)

    def _toggle_window_visibility(self):
        if self.isVisible() and not self.isMinimized():
            self.showMinimized()
            return
        focus = review_focus() if self.snapshot.connection is not None else ReviewFocus.OTHER
        keep_game_focus = focus is ReviewFocus.CS2_FULLSCREEN and (
            self.snapshot.tick is not None or self.snapshot.fullscreen_review
        )
        no_activate = Qt.WidgetAttribute.WA_ShowWithoutActivating
        previous_no_activate = self.testAttribute(no_activate)
        if keep_game_focus:
            self.setAttribute(no_activate)
        if self.isMinimized():
            state = self.windowState() & ~Qt.WindowState.WindowMinimized
            if keep_game_focus:
                # Restoring a visible minimized window can activate it on Windows.
                self.hide()
                state &= ~Qt.WindowState.WindowActive
            self.setWindowState(state)
        self.show()
        self._apply_review_layer(keep_game_focus or (focus is ReviewFocus.COMPANION and self.snapshot.fullscreen_review))
        self.raise_()
        if keep_game_focus:
            self.setAttribute(no_activate, previous_no_activate)
        else:
            self.activateWindow()

    def _load_restore_shortcut(self):
        saved = self.settings.value(RESTORE_SHORTCUT_SETTING, DEFAULT_RESTORE_SHORTCUT, type=str)
        self.files.restore_shortcut.setKeySequence(QKeySequence.fromString(saved, QKeySequence.SequenceFormat.PortableText))
        self.files.restore_shortcut.setEnabled(self.hotkey.supported)
        self.files.apply_shortcut.setEnabled(self.hotkey.supported)
        if self.hotkey.supported:
            self._apply_restore_shortcut(save=False)

    @Slot()
    def _apply_restore_shortcut(self, save=True):
        sequence = self.files.restore_shortcut.keySequence()
        status = self.files.shortcut_status
        try:
            self.hotkey.set_sequence(sequence)
        except ValueError as error:
            active = self.hotkey.sequence.toString(QKeySequence.SequenceFormat.NativeText)
            suffix = f" 当前仍使用 {active}。" if active else ""
            status.setText(f"{error}{suffix}")
            status.show()
            return
        if save:
            self.settings.setValue(RESTORE_SHORTCUT_SETTING, sequence.toString(QKeySequence.SequenceFormat.PortableText))
            status.setText("已关闭全局快捷键。" if sequence.isEmpty() else "快捷键已应用。")
        status.setVisible(save)

    def _open_logs(self):
        path = self.log_folder or self.logs
        try:
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except OSError as error:
            self._message(str(error))

    def _choose_project(self):
        name, _ = QFileDialog.getOpenFileName(self, "打开复盘项目", "", "TeamVoice 项目 (*.json)")
        if name:
            self._load_project(Path(name))

    def _resume_setting(self, project=None):
        path, demo = (self.saved_path, self.demo) if project is None else (project.path, project.demo)
        if path is None:
            return None
        identity = f"{normcase(str(path))}\0{str(PureWindowsPath(demo)).casefold()}"
        return f"review/position/{sha256(identity.encode('utf-8')).hexdigest()}"

    def _saved_review_tick(self, project=None):
        key = self._resume_setting(project)
        try:
            tick = int(self.settings.value(key, -1)) if key is not None else None
        except (TypeError, ValueError):
            return None
        return tick if valid_tick(tick) else None

    def _checkpoint_review_position(self):
        key = self._resume_setting()
        tick = self.observed_tick
        if key is not None and tick is not None and tick != self.last_saved_review_tick:
            self.settings.setValue(key, tick)
            self.settings.sync()
            self.last_saved_review_tick = tick

    def _remember_review_position(self):
        self.resume_save_timer.stop()
        self._checkpoint_review_position()
        if self.saved_path is not None and self.observed_tick is not None:
            self.resume_tick = self.observed_tick
            self.observed_tick = None

    def _load_project(self, path):
        try:
            original = Project.load(path, allow_missing_audio=True)
            project = self._locate_missing_media(original)
            if project is None or not self._confirm_discard():
                return
            relocated = project != original
            if relocated:
                latest = Project.load(original.path, allow_missing_audio=True)
                if (latest.demo, latest.audio) != (original.demo, original.audio):
                    raise ValueError("项目的素材路径已更改，请重新打开项目。")
                project = replace(latest, demo=project.demo, audio=project.audio)
                self._checkpoint_review_position()
                tick = self._saved_review_tick(original)
                if project.demo != original.demo and tick is not None:
                    self.settings.setValue(self._resume_setting(project), tick)
                    self.settings.sync()
                    if self.settings.status() != QSettings.Status.NoError:
                        raise OSError("无法保存续播位置，请重试。")
                project.save()
        except (OSError, ValueError) as error:
            self._message(f"无法打开项目：{error}")
            return
        self._disconnect()
        self.project = project
        self.saved_path = project.path
        self.demo, self.audio = project.demo, project.audio
        self.dirty = False
        self._cancel_media_refresh()
        self._message("已更新素材路径并打开项目。" if relocated else "已载入本地项目。可在「项目」页连接 CS2。")
        self._read_rounds()

    def _locate_missing_media(self, project):
        demo, audio = project.demo, project.audio
        # Game-relative Demo names are resolved by CS2 rather than by the desktop app.
        if PureWindowsPath(demo).is_absolute() and not Path(demo).is_file():
            demo = self._pick_media("demo", missing=Path(demo), directory=project.path.parent)
            if demo is None:
                return None
        if not audio.is_file():
            audio = self._pick_media("audio", missing=audio, directory=project.path.parent)
            if audio is None:
                return None
        if PureWindowsPath(demo).is_absolute() and not Path(demo).is_file():
            raise FileNotFoundError(f"找不到 Demo：{demo}")
        audio = local_audio(audio)
        return replace(project, demo=demo, audio=audio)

    def _new_project(self):
        if not self._confirm_discard():
            return
        self._disconnect()
        self.project = self.saved_path = self.audio = None
        self.demo = ""
        self.dirty = False
        self._cancel_media_refresh()
        self._message("请选择 Demo 和同场录音。")

    def _confirm_discard(self):
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, "项目有未保存的改动", "要保存当前项目的改动吗？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._save_project()
        return answer == QMessageBox.StandardButton.Discard

    def _pick_media(self, field, *, missing=None, directory=None):
        title, filter_text = ("选择 CS2 Demo", "CS2 Demo (*.dem)") if field == "demo" else (
            "选择本地队伍录音", "录音 (*.wav *.mp3 *.flac)")
        if missing is not None:
            filename = "Demo" if field == "demo" else "录音"
            title = f"找不到{filename}，请重新选择同一份文件"
            self._message(f"{title}。原路径：{missing}")
            if missing.parent.is_dir():
                directory = missing.parent
        name, _ = QFileDialog.getOpenFileName(self, title, str(directory or ""), filter_text)
        if not name:
            if missing is not None:
                self._message("已取消重新定位。")
            return None
        try:
            if field == "demo":
                path = Path(name).resolve(strict=True)
                if not path.is_file() or path.suffix.casefold() != ".dem":
                    raise ValueError("请选择本地 .dem 文件。")
                demo_command(str(path))
                return str(path)
            return local_audio(Path(name))
        except (ValueError, OSError) as error:
            self._message(f"无法使用此文件：{error}")
            return None

    def _choose_media(self, field):
        value = self._pick_media(field)
        if value is None or value == getattr(self, field):
            return
        if self.project is not None and (self.project.anchors or self.project.gaps or self._offset):
            answer = QMessageBox.question(self, "更换素材", "更换后将为新素材重新校准。是否继续？")
            if answer != QMessageBox.StandardButton.Yes:
                return
        if not self._confirm_discard():
            return
        self._disconnect()
        old = self.project
        setattr(self, field, value)
        self.saved_path = None
        self.project = None
        if self.demo and self.audio:
            self.project = Project(
                DEFAULT_PROJECT, self.demo, self.audio,
                tick_rate=old.tick_rate if old and field == "audio" else None,
                round_ticks=old.round_ticks if old and field == "audio" else (),
            )
        self.dirty = self.project is not None
        self._cancel_media_refresh()
        self._message("已选择本地文件。")
        self._read_rounds()

    def _choose_vlc(self):
        name = QFileDialog.getExistingDirectory(self, "选择包含 libvlc.dll 的 VLC 3 目录",
                                               str(self.vlc_dir or ""))
        if name:
            directory = Path(name)
            if not (directory / "libvlc.dll").is_file() or not (directory / "plugins").is_dir():
                self._message("该目录需要同时包含 libvlc.dll 和 plugins 文件夹。")
                return
            self.vlc_dir = directory
            self._message(f"已选择本地 VLC：{directory}")

    def _save_project(self):
        if self.project is None:
            self._message("请先选择 Demo 和录音。")
            return False
        path = self.saved_path
        first_save = path is None
        if path is None:
            name, _ = QFileDialog.getSaveFileName(self, "保存本地复盘项目", str(DEFAULT_PROJECT),
                                                 "TeamVoice 项目 (*.json)")
            if not name:
                return False
            path = Path(name)
            if path.suffix.casefold() != ".json":
                path = path.with_suffix(".teamvoice.json")
            path = path.resolve()
        try:
            saved = replace(self.project, path=path)
            saved.save()
        except (ValueError, OSError) as error:
            self._message(f"保存失败：{error}")
            return False
        self.project = saved
        self.saved_path = path
        self.dirty = False
        if first_save:
            self._remember_review_position()
        self._refresh_controls()
        self._refresh_title()
        self._message(f"已保存 {path.name}")
        return True

    def _toggle_connection(self):
        if self.worker is not None:
            self._disconnect()
            return
        if not self.files.offline.isChecked():
            self.tabs.setCurrentIndex(1)
            self.files.offline.setFocus()
            self._connection_hint("勾选上方的离线确认后，再点「连接 CS2」。")
            return
        if self.project is None:
            self.tabs.setCurrentIndex(1)
            self._connection_hint("请先选择 Demo 和录音，或打开已有项目。")
            return
        self.files.connect_hint.hide()
        worker = self.worker_class(
            self.project, port=self.files.port.value(), volume=self.replay.volume.value(),
            vlc_dir=self.vlc_dir, log_dir=self.logs, parent=self,
        )
        self.worker = worker
        if self.preview_worker is not None:
            worker.preview_active.set()
        self.snapshot = Snapshot(trying=True)
        self.stopping = False
        worker.snapshot.connect(self._receive_snapshot)
        worker.flash_finished.connect(self._flash_finished)
        worker.notice.connect(self._message)
        worker.failure.connect(self._worker_error)
        worker.log_path.connect(self._receive_log_path)
        worker.finished.connect(self._worker_finished)
        self._refresh()
        worker.start()

    @Slot(bool)
    def _offline_changed(self, confirmed):
        if confirmed:
            self.files.connect_hint.hide()

    def _connection_hint(self, text):
        self.files.connect_hint.setText(text)
        self.files.connect_hint.show()
        self._message(text)

    def _disconnect(self):
        self._remember_review_position()
        self._clear_pending_resume()
        if self.worker is not None and not self.stopping:
            self.stopping = True
            self.seek_timer.stop()
            self.volume_timer.stop()
            self.worker.request_stop()
            self.snapshot = Snapshot()
            self._refresh()
            self._message("正在停止同步并关闭连接。")

    @Slot(object)
    def _receive_snapshot(self, snapshot):
        if not self.stopping and self.worker is not None:
            if snapshot.tick is not None and self.notice.text().startswith("已请求打开 Demo"):
                self._message("Demo 已打开，正在读取 Tick。")
            if snapshot.connection != self.snapshot.connection:
                self._remember_review_position()
                self._clear_pending_resume()
                self.flash_pending = False
            self.snapshot = snapshot
            if snapshot.connection is not None and valid_tick(snapshot.tick):
                if self.pending_resume_tick is not None:
                    tick = self.pending_resume_tick
                    self._clear_pending_resume()
                    self._jump(tick)
                else:
                    self.observed_tick = snapshot.tick
                    if self.saved_path is not None:
                        if self.last_saved_review_tick is None:
                            self._checkpoint_review_position()
                        elif not self.resume_save_timer.isActive():
                            self.resume_save_timer.start()
            self._refresh()

    @Slot(str)
    def _receive_log_path(self, path):
        self.log_folder = Path(path)
        self.show_logs.setToolTip(path)

    @Slot(str)
    def _worker_error(self, error):
        self._message(f"同步无法继续：{error}")

    @Slot()
    def _worker_finished(self):
        worker = self.worker
        if worker is None:
            return
        self._remember_review_position()
        self._clear_pending_resume()
        self.worker = None
        self.snapshot = Snapshot()
        was_stopping = self.stopping
        self.stopping = False
        worker.deleteLater()
        self._refresh()
        if self.closing and self.preview_worker is None:
            self.close()
        elif was_stopping and self.notice.text() == "正在停止同步并关闭连接。":
            self._message("已断开 CS2，音频已停止。")

    def _send(self, kind, value):
        if self.worker is None or self.stopping:
            return True
        try:
            self.worker.submit(kind, value, self.snapshot.connection)
        except Full:
            self._message("控制请求过多，请稍等当前操作完成。")
            return False
        return True

    def _command(self, command):
        if not self.snapshot.connection or self.stopping:
            self._message("请先连接离线 CS2。")
            return False
        return self._send("command", command)

    def _set_demo_display(self, name, checked):
        value = DEMO_DISPLAY_ON_VALUES[name] if checked else 0
        self._command(f"{name} {value}")
        self._refresh_controls()

    def _show_flash_percent(self, percent):
        self.replay.flash_value.setText(f"{percent}%")

    @Slot()
    def _clamp_flash_position(self):
        slider = self.replay.flash_opacity
        if slider.sliderPosition() < FLASH_OPACITY_MIN_PERCENT:
            slider.setSliderPosition(FLASH_OPACITY_MIN_PERCENT)
        self._show_flash_percent(slider.sliderPosition())

    def _set_flash_opacity(self, percent):
        slider = self.replay.flash_opacity
        if not slider.isEnabled():
            return
        if percent < FLASH_OPACITY_MIN_PERCENT:
            percent = FLASH_OPACITY_MIN_PERCENT
            with QSignalBlocker(slider):
                slider.setValue(percent)
        self._show_flash_percent(percent)
        current = self.snapshot.display_options[FLASH_OPACITY_SETTING]
        if percent == round(current * 100):
            return
        self.flash_pending = self._command(f"{FLASH_OPACITY_SETTING} {percent / 100:g}")
        self._refresh_controls()

    @Slot()
    def _flash_finished(self):
        if self.sender() is self.worker:
            self.flash_pending = False
            self._refresh_controls()

    def _open_demo(self):
        self._clear_pending_resume()
        try:
            command = demo_command(self.demo)
        except ValueError:
            self._message("此 Demo 路径无法用于控制台，请先在 CS2 中打开同一份 Demo。")
            return False
        if not self._command(command):
            return False
        self.tabs.setCurrentIndex(0)
        return True

    def _resume_review(self):
        if not self.replay.resume_review.isEnabled() or self.resume_tick is None:
            return
        if self.snapshot.tick is not None:
            self._jump(self.resume_tick)
        elif self.snapshot.state in {"loading", "seeking", "playback_transition"} or self._open_demo():
            self.pending_resume_tick = self.resume_tick
            self.resume_timer.start()
            self._refresh_controls()

    def _clear_pending_resume(self):
        self.resume_timer.stop()
        self.pending_resume_tick = None

    def _resume_timed_out(self):
        self._clear_pending_resume()
        self._message("等待 Demo 超时。请确认 CS2 已打开这个项目的 Demo，再试一次。")
        self._refresh_controls()

    def _play(self):
        mode = self.snapshot.mode
        if mode in {"paused", "playing"}:
            self._command("demo_resume" if mode == "paused" else "demo_pause")

    def _jump(self, tick):
        self.seek_timer.stop()
        if self.snapshot.tick is None:
            self._message("请等待 CS2 返回当前 Demo Tick。")
            return
        bound = self.snapshot.total_ticks
        if bound and tick > bound:
            self._message(f"跳转位置超出 Demo 范围。总长度 {bound:,} Tick。")
            return
        self._command(f"demo_gototick {max(0, min(MAX_TICK, tick))}")

    def _slider_changed(self, tick):
        if self.replay.timeline.isSliderDown():
            self._show_position(tick)
        else:
            self.seek_timer.start()

    def _slider_released(self):
        self._jump(self.replay.timeline.value())

    def _skip(self, seconds):
        tick, rate = self.snapshot.tick, self.snapshot.tick_rate
        if tick is not None and rate:
            wanted = max(0, tick + round(seconds * rate))
            if self.snapshot.total_ticks:
                wanted = min(self.snapshot.total_ticks, wanted)
            self._jump(wanted)

    def _set_quick_speed(self, rate):
        self.replay.speed.setCurrentIndex(self.replay.speed.findData(rate))
        self._refresh_quick_speeds()
        self._command(f"demo_timescale {rate:g}")

    def _refresh_quick_speeds(self):
        for rate, control in self.replay.quick_speeds.items():
            control.setChecked(rate == self.replay.speed.currentData())

    def _specific_round(self, index):
        if 0 <= index < len(self._round_ticks):
            self._jump(self._round_ticks[index])

    def _relative_round(self, delta):
        tick = self.snapshot.tick
        if tick is not None:
            self._specific_round(bisect_right(self._round_ticks, tick) - 1 + delta)

    def _volume_changed(self, volume):
        self.replay.volume_value.setText(f"{volume}%")
        self.volume_timer.start()

    def _set_offset(self, offset):
        if self._change_project(offset_ms=offset):
            self._message(f"语音偏移 {offset:+g} ms。")

    def _change_project(self, **fields):
        if self.project is None:
            self._message("请先完成素材选择。")
            return False
        try:
            updated = replace(self.project, **fields)
            duration = self.snapshot.audio_duration
            if duration and any(anchor.audio_seconds >= duration for anchor in updated.anchors):
                raise ValueError("锚点超出录音时长。")
        except ValueError as error:
            self._message(f"设置无效：{error}")
            return False
        if updated != self.project:
            if not self._send("project", updated):
                return False
            self.project = updated
            self.dirty = True
            if "round_ticks" in fields:
                self._refresh_rounds()
            if "anchors" in fields or "gaps" in fields:
                self._refresh_tables()
        self._refresh_title()
        self._refresh()
        return True

    def _edit_rounds(self):
        initial = ", ".join(str(tick) for tick in self._round_ticks)
        value, accepted = QInputDialog.getMultiLineText(
            self, "设置回合起点", "输入 Demo 相对 Tick，使用逗号或空格分隔。留空可清除。", initial,
        )
        if accepted:
            try:
                parts = re.split(r"[\s,，]+", value.strip()) if value.strip() else []
                ticks = tuple(int(part) for part in parts)
            except ValueError:
                self._message("回合起点需要为整数 Tick。")
                return
            if self._change_project(round_ticks=ticks):
                self._message(f"已配置 {len(ticks)} 个回合起点。")

    def _read_rounds(self, *, interactive=False):
        if self.project is None or (self._round_ticks and not interactive):
            return
        path = Path(self.demo).expanduser()
        if not is_source2_demo(path):
            if not interactive:
                return
            name, _ = QFileDialog.getOpenFileName(self, "选择项目对应的 Demo", "", "CS2 Demo (*.dem)")
            if not name:
                return
            path = Path(name)
            if not is_source2_demo(path) or demo_name(str(path)) != demo_name(self.demo):
                self._message("请选择当前项目对应的本地 CS2 Demo。")
                return
        self.round_index_source = (self.demo, self._round_ticks)
        try:
            self.round_index.start(path)
        except OSError as error:
            self._message(f"无法开始读取回合：{error}")
            return
        self._message("正在从本地 Demo 读取回合。")

    @Slot(object)
    def _apply_read_rounds(self, ticks):
        if self.round_index_source != (self.demo, self._round_ticks):
            return
        if self._change_project(round_ticks=tuple(ticks)):
            self._message(f"已读取 {len(ticks)} 个回合，可使用上回合和下回合。")

    @Slot(bool)
    def _round_index_busy(self, busy):
        self._refresh_controls()
        if busy:
            self.files.round_count.setText("正在读取")
        else:
            self._refresh_rounds()

    def _edit_tick_rate(self):
        if self.project is None:
            return
        dialog = TickRateDialog(self, self.project.tick_rate or 0)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        value = dialog.rate.value()
        if self._change_project(tick_rate=value or None):
            self._message(f"使用 {value:g} Tick/s。" if value else "已恢复自动识别时间基准。")

    def _anchor_dialog(self, index):
        if self.project is None or (index is not None and index < 0):
            return
        current = self.project.anchors
        if index is None:
            tick = self.snapshot.tick or 0
            audio = max(0, self.snapshot.target_audio or self.snapshot.player_audio or 0)
            if self._preview_ready():
                audio = self.preview_snapshot.position
            anchor = Anchor(tick, audio)
        else:
            anchor = current[index]
        remaining = tuple(mark for row, mark in enumerate(current) if row != index)

        duration = self.snapshot.audio_duration or self.preview_snapshot.duration
        dialog = AnchorDialog(self, anchor, duration, lambda updated: anchors_with(remaining, updated))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if self._change_project(anchors=dialog.anchors):
            self._message("已更新锚点，可保存到项目。")

    def _toggle_preview(self):
        if self.preview_worker is not None:
            self._stop_preview()
            return
        if self.audio is None:
            return
        if self.worker is not None:
            self.worker.preview_active.set()
        if self.snapshot.mode == "playing":
            self._command("demo_pause")
        position = self.snapshot.target_audio
        if position is None:
            position = self.snapshot.player_audio or 0.0
        self.preview_revision = 0
        self.preview_snapshot = PreviewSnapshot()
        preview = self.preview_class(self.audio, vlc_dir=self.vlc_dir, volume=self.replay.volume.value(),
                                     position=position, parent=self)
        self.preview_worker = preview
        preview.snapshot.connect(self._receive_preview)
        preview.failure.connect(self._preview_error)
        preview.finished.connect(self._preview_finished)
        self.calibration.preview_panel.show()
        self._refresh_preview()
        preview.start()

    @Slot(int)
    def _leave_calibration(self, index):
        if self.tabs.widget(index) is None or self.tabs.widget(index).widget() is not self.calibration:
            self._stop_preview()

    def _stop_preview(self):
        if self.preview_worker is not None:
            self.calibration.preview_panel.hide()
            self.preview_worker.request_stop()
            self._refresh_preview()

    @Slot(object)
    def _receive_preview(self, snapshot):
        if self.sender() is self.preview_worker and not self.calibration.preview_panel.isHidden():
            self.preview_snapshot = snapshot
            self._refresh_preview()

    @Slot(str)
    def _preview_error(self, error):
        if self.sender() is self.preview_worker:
            self._message(f"无法试听录音：{error}")

    @Slot()
    def _preview_finished(self):
        if self.sender() is not self.preview_worker:
            return
        self.preview_worker.deleteLater()
        self.preview_worker = None
        self.preview_snapshot = PreviewSnapshot()
        self.calibration.preview_panel.hide()
        if self.worker is not None:
            self.worker.preview_active.clear()
        self._refresh_preview()
        if self.closing and self.worker is None:
            self.close()

    def _preview_ready(self):
        return self.preview_snapshot.duration is not None and not self.calibration.preview_panel.isHidden()

    def _submit_preview(self, action, value=None):
        if self.preview_worker is not None and self._preview_ready():
            self.preview_revision += 1
            self.preview_worker.submit(action, value, self.preview_revision)
            self._refresh_preview()

    def _toggle_preview_play(self):
        if self.calibration.preview_play.isEnabled():
            self._submit_preview("pause" if self.preview_snapshot.playing else "play")

    def _preview_slider_changed(self, milliseconds):
        if self.calibration.preview_timeline.isSliderDown():
            self._show_preview_time(milliseconds / 1000)
        else:
            self._seek_preview(milliseconds)

    def _seek_preview(self, milliseconds):
        if not self._preview_ready():
            return
        slider = self.calibration.preview_timeline
        milliseconds = max(0, min(slider.maximum(), milliseconds))
        with QSignalBlocker(slider):
            slider.setValue(milliseconds)
        self._show_preview_time(milliseconds / 1000)
        self._submit_preview("seek", milliseconds / 1000)

    def _show_preview_time(self, position):
        duration = self.preview_snapshot.duration
        self.calibration.preview_time.setText(f"{clock(position, 3)} / {clock(duration, 3)}")

    def _can_anchor_preview(self):
        preview = self.preview_snapshot
        return (self.project is not None and self._preview_ready() and not self.stopping
                and self.snapshot.connection is not None and self.snapshot.tick is not None
                and self.snapshot.mode == "paused"
                and preview.revision == self.preview_revision
                and not self.calibration.preview_timeline.isSliderDown()
                and 0 <= preview.position < preview.duration)

    def _anchor_from_preview(self):
        if not self._can_anchor_preview():
            return
        preview = self.preview_snapshot
        seconds = min(round(preview.position, 3), max(0, preview.duration - 0.001))
        mark = Anchor(self.snapshot.tick, seconds)
        try:
            anchors = anchors_with(self.project.anchors, mark)
        except ValueError as error:
            self._message(str(error))
            return
        if self._change_project(anchors=anchors):
            if preview.playing:
                self._submit_preview("pause", seconds)
            self._message(f"已添加 Tick {mark.tick:,} ↔ {clock(seconds, 3)}，可保存项目。")

    def _refresh_preview(self):
        cal, state = self.calibration, self.preview_snapshot
        opened = not cal.preview_panel.isHidden()
        cal.preview_audio.setText("关闭试听" if opened else "试听原始录音")
        cal.preview_audio.setEnabled(self.audio is not None and (opened or self.preview_worker is None))
        if not opened:
            return
        ready = self._preview_ready()
        pending = state.revision != self.preview_revision
        can_play = self.worker is None or self.snapshot.preview_muted
        cal.preview_play.setText("暂停" if state.playing else "播放")
        cal.preview_play.setEnabled(ready and not pending and can_play)
        for control in (cal.preview_timeline, cal.preview_back, cal.preview_forward):
            control.setEnabled(ready)
        anchor_ready = self._can_anchor_preview()
        cal.preview_anchor.setEnabled(anchor_ready)
        if self.snapshot.connection is None or self.snapshot.tick is None:
            hint = "连接 CS2 并暂停在要对齐的画面。"
        elif state.duration is not None and state.position >= state.duration:
            hint = "把录音进度移到结尾之前即可建锚点。"
        else:
            hint = "先把 Demo 暂停在要对齐的画面。"
        cal.preview_hint.setText(hint)
        cal.preview_hint.setVisible(ready and not anchor_ready)
        if not ready:
            cal.preview_time.setText("正在准备录音…")
        elif not pending and not cal.preview_timeline.isSliderDown():
            with QSignalBlocker(cal.preview_timeline):
                cal.preview_timeline.setRange(0, min(MAX_TICK, round(state.duration * 1000)))
                cal.preview_timeline.setValue(round(state.position * 1000))
            self._show_preview_time(state.position)

    def _jump_anchor(self):
        index = self.calibration.anchors.currentRow()
        if self.project and index >= 0:
            self._jump(self.project.anchors[index].tick)

    def _delete_anchor(self):
        index = self.calibration.anchors.currentRow()
        if self.project and index >= 0:
            self._change_project(anchors=tuple(a for i, a in enumerate(self.project.anchors) if i != index))

    def _add_gap(self):
        if self.project:
            dialog = GapDialog(self, self.snapshot.tick or 0)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._change_project(gaps=tuple(sorted((*self.project.gaps, dialog.interval()))))

    def _delete_gap(self):
        index = self.calibration.gaps.currentRow()
        if self.project and index >= 0:
            self._change_project(gaps=tuple(gap for i, gap in enumerate(self.project.gaps) if i != index))

    def _cancel_media_refresh(self):
        self._stop_preview()
        self._clear_pending_resume()
        self.resume_save_timer.stop()
        self.observed_tick = None
        self.resume_tick = self._saved_review_tick()
        self.last_saved_review_tick = self.resume_tick
        self.round_index_source = None
        self.round_index.cancel()
        self.snapshot = Snapshot()
        self.files.connect_hint.hide()
        self._refresh_title()
        self._refresh_rounds()
        self._refresh_tables()
        self._refresh()

    def _refresh_title(self):
        self.title.setText(self.saved_path.stem.removesuffix(".teamvoice") if self.saved_path else "本地离线复盘")
        self.files.file.setText("● 有未保存更改" if self.dirty and self.saved_path else (
            "● 已保存" if self.saved_path else "● 尚未保存"))
        self.files.file.setToolTip(str(self.saved_path or ""))
        set_tone(self.files.file, "ok" if self.saved_path and not self.dirty else "warn")
        self.files.demo.setText(PureWindowsPath(self.demo).name if self.demo else "尚未选择 Demo")
        self.files.demo.setToolTip(self.demo)
        self.files.audio.setText(self.audio.name if self.audio else "尚未选择录音")
        self.files.audio.setToolTip(str(self.audio) if self.audio else "")
        for chosen, status in ((self.demo, self.files.demo_status), (self.audio, self.files.audio_status)):
            status.setText("● 已加载" if chosen else "● 未选择")
            set_tone(status, "ok" if chosen else "neutral")
        self.setWindowTitle("TeamVoice Sync[*]")
        self.setWindowModified(self.dirty)

    def _refresh_rounds(self):
        rounds = self.replay.rounds
        with QSignalBlocker(rounds):
            rounds.clear()
            for index in range(len(self._round_ticks)):
                rounds.addItem(f"第 {index + 1:02d} 回合")
            if not self._round_ticks:
                rounds.addItem("未配置")
        rounds.setToolTip("在项目页的高级设置读取 Demo 回合。" if not self._round_ticks else "")
        self.files.round_count.setText(f"{len(self._round_ticks)} 个回合" if self._round_ticks else "未配置回合")

    def _refresh_tables(self):
        cal = self.calibration
        for table, rows in (
            (cal.anchors, [(f"{a.tick:,}", clock(a.audio_seconds, 3), "新分段" if a.new_segment else "连续")
                           for a in self.project.anchors] if self.project else []),
            (cal.gaps, [(f"{start:,}", f"{end:,}") for start, end in self.project.gaps] if self.project else []),
        ):
            with QSignalBlocker(table):
                table.clearSelection()
                table.setCurrentCell(-1, -1)
                table.setRowCount(len(rows))
                for index, values in enumerate(rows):
                    for column, value in enumerate(values):
                        table.setItem(index, column, QTableWidgetItem(value))
        cal.gap_toggle.setText(f"录音缺失区间 · {cal.gaps.rowCount()} 段")
        anchors = self.project.anchors if self.project else ()
        segments = 1 + sum(anchor.new_segment for anchor in anchors[1:]) if anchors else 0
        cal.anchor_summary.setText(f"{len(anchors)} 个锚点 · {segments} 段" if anchors else "0 个锚点")
        self._refresh_controls()

    def _show_position(self, tick):
        rate = self.snapshot.tick_rate
        elapsed = clock(tick / rate) if tick is not None and rate else "—"
        self.replay.clock.setText(elapsed)
        self.calibration.demo.setText(f"{self.snapshot.tick:,}" if self.snapshot.tick is not None else "—")
        self.replay.tick.setText(f"{tick:,}" if tick is not None else "—")

    def _refresh(self):
        snapshot, replay, cal = self.snapshot, self.replay, self.calibration
        self._apply_review_layer(snapshot.fullscreen_review)
        link = "正在停止" if self.stopping else (
            "CS2 已连接" if snapshot.connection else "正在连接" if self.worker else "连接 CS2")
        self.top_link.setText(f"● {link}")
        self.files.link_state.setText(f"● {link if self.worker else '未连接'}")
        for widget in (self.top_link, self.files.link_state):
            set_tone(widget, "ok" if snapshot.connection else "neutral")
        self.files.connect.setText("断开连接" if self.worker else "连接 CS2")
        source_rate = self.project.tick_rate if self.project else None
        effective_rate = source_rate or snapshot.tick_rate
        self.files.rate_value.setText(
            f"{effective_rate:g} Tick/s · {'手动' if source_rate else '自动'}" if effective_rate else "自动识别"
        )
        status = SYNC_LABELS.get(snapshot.state, "等待同步")
        if snapshot.state == "playing":
            if snapshot.background_muted:
                status = "后台静音"
            elif snapshot.error_ms is None:
                status = "正在对齐"
        replay.sync_status.setText(status if not self.stopping and self.worker else self.files.link_state.text())
        cal.sync_status.setText(f"● {status if self.worker else '未连接'}")
        set_tone(cal.sync_status, "ok" if status == "已同步" else "neutral")
        set_tone(replay.sync_status, "ok" if status == "已同步" else "neutral")
        error = f"{snapshot.error_ms:+.0f} ms" if snapshot.error_ms is not None else "—"
        replay.error.setText(f"● 同步误差 {error}")
        level = "neutral" if snapshot.error_ms is None else ("warn" if abs(snapshot.error_ms) >= 80 else "ok")
        set_tone(replay.error, level)
        set_tone(cal.error, level)
        cal.error.setText(error)
        cal.audio.setText(clock(snapshot.player_audio, 3))
        replay.recording_time.setText(cal.audio.text())
        replay.play.setText("暂停" if snapshot.mode == "playing" else "播放")
        duration = clock(snapshot.total_ticks / snapshot.tick_rate) if snapshot.total_ticks and snapshot.tick_rate else "—"
        replay.duration.setText(f"/ {duration}")
        replay.offset.setText(f"{self._offset:+g} ms")
        if not cal.offset.hasFocus():
            cal.offset.setValue(round(self._offset))
        self._show_position(replay.timeline.value() if replay.timeline.isSliderDown() else snapshot.tick)
        if not replay.timeline.isSliderDown() and not self.seek_timer.isActive():
            with QSignalBlocker(replay.timeline):
                replay.timeline.setRange(0, min(MAX_TICK, snapshot.total_ticks or 0))
                if snapshot.tick_rate:
                    replay.timeline.setSingleStep(max(1, round(snapshot.tick_rate)))
                    replay.timeline.setPageStep(max(1, round(10 * snapshot.tick_rate)))
                replay.timeline.setValue(snapshot.tick or 0)
        with QSignalBlocker(replay.rounds):
            if self._round_ticks:
                replay.rounds.setCurrentIndex(bisect_right(self._round_ticks, snapshot.tick or 0) - 1)
        if snapshot.speed is not None and not replay.speed.hasFocus():
            nearest = min(range(replay.speed.count()), key=lambda index: abs(replay.speed.itemData(index) - snapshot.speed))
            if abs(replay.speed.itemData(nearest) - snapshot.speed) <= 0.08:
                replay.speed.setCurrentIndex(nearest)
        self._refresh_quick_speeds()
        self._refresh_controls()

    def _refresh_controls(self):
        snapshot, replay, files, cal = self.snapshot, self.replay, self.files, self.calibration
        linked = snapshot.connection is not None and not self.stopping
        live = linked and snapshot.tick is not None
        has_project = self.project is not None
        self.top_link.setEnabled(not self.stopping)
        files.connect.setEnabled(not self.stopping)
        files.port.setEnabled(self.worker is None)
        files.offline.setEnabled(self.worker is None)
        files.choose_vlc.setEnabled(self.worker is None)
        files.open_demo.setEnabled(linked and bool(self.demo))
        files.save.setEnabled(has_project)
        files.edit_rounds.setEnabled(has_project)
        files.read_rounds.setEnabled(has_project and self.round_index.process is None)
        files.edit_rate.setEnabled(has_project)
        replay.play.setEnabled(live and snapshot.mode in {"playing", "paused"})
        has_resume = self.resume_tick is not None
        if has_resume:
            resume_position = f"上次 Tick {self.resume_tick:,}"
        elif self.last_saved_review_tick is not None:
            resume_position = f"已记录 Tick {self.last_saved_review_tick:,}"
        elif self.saved_path is None and has_project:
            resume_position = "保存项目后记录"
        else:
            resume_position = "暂无续播记录"
        replay.resume_position.setText(resume_position)
        replay.resume_review.setText("正在等待 Demo…" if self.pending_resume_tick is not None else "继续上次复盘")
        replay.resume_review.setEnabled(has_resume and linked and self.pending_resume_tick is None)
        replay.jump.setEnabled(live)
        replay.target.setEnabled(live)
        replay.timeline.setEnabled(live and bool(snapshot.total_ticks))
        replay.speed.setEnabled(live)
        for control in replay.quick_speeds.values():
            control.setEnabled(live)
        for name, toggle in replay.display_toggles.items():
            enabled = snapshot.display_options.get(name)
            if enabled is None:
                state = Qt.CheckState.PartiallyChecked
            else:
                state = Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked
            toggle.setCheckState(state)
            toggle.setToolTip("等待 CS2 回报当前状态" if enabled is None else "")
            toggle.setEnabled(live)
        if not linked:
            self.flash_pending = False
        opacity = snapshot.display_options.get(FLASH_OPACITY_SETTING)
        can_set_flash = live and opacity is not None
        replay.flash_opacity.setEnabled(can_set_flash and not self.flash_pending)
        replay.flash_opacity.setToolTip("可调范围为 20%–100%。" if can_set_flash else "等待离线 Demo 回报闪白透明度。")
        if not self.flash_pending and not replay.flash_opacity.isSliderDown():
            if can_set_flash:
                with QSignalBlocker(replay.flash_opacity):
                    replay.flash_opacity.setValue(round(opacity * 100))
                self._show_flash_percent(replay.flash_opacity.value())
            else:
                with QSignalBlocker(replay.flash_opacity):
                    replay.flash_opacity.setValue(0)
                replay.flash_value.setText("—")
        replay.rewind.setEnabled(live and bool(snapshot.tick_rate))
        replay.forward.setEnabled(live and bool(snapshot.tick_rate))
        current = bisect_right(self._round_ticks, snapshot.tick or 0) - 1
        replay.prev_round.setEnabled(live and current > 0)
        replay.next_round.setEnabled(live and current + 1 < len(self._round_ticks))
        replay.rounds.setEnabled(live and bool(self._round_ticks))
        replay.offset_down.setEnabled(has_project)
        replay.offset_up.setEnabled(has_project)
        cal.offset.setEnabled(has_project)
        cal.apply_offset.setEnabled(has_project)
        cal.add_anchor.setEnabled(has_project)
        self._refresh_preview()
        cal.add_gap.setEnabled(has_project)
        has_anchor = has_project and cal.anchors.currentRow() >= 0
        cal.jump_anchor.setEnabled(live and has_anchor)
        cal.edit_anchor.setEnabled(has_anchor)
        cal.delete_anchor.setEnabled(has_anchor)
        cal.delete_gap.setEnabled(has_project and cal.gaps.currentRow() >= 0)

    def closeEvent(self, event):
        if not self.closing and not self._confirm_discard():
            event.ignore()
            return
        self.round_index.cancel()
        self._remember_review_position()
        if self.worker is not None or self.preview_worker is not None:
            self.closing = True
            self._stop_preview()
            self._disconnect()
            event.ignore()
            return
        self.hotkey.release()
        event.accept()
