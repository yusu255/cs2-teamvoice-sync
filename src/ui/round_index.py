"""Run the local round reader in a separate process."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QProcess, Signal

APP_ROOT = Path(__file__).resolve().parents[2]


class RoundIndex(QObject):
    result = Signal(object)
    failure = Signal(str)
    busy = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.temp = None
        self.output = None

    def start(self, demo):
        self.cancel()
        self.temp = TemporaryDirectory(prefix="teamvoice-round-index-")
        self.output = Path(self.temp.name) / "rounds.json"
        process = QProcess(self)
        self.process = process
        process.setWorkingDirectory(str(APP_ROOT))
        executable = Path(sys.executable)
        arguments = [] if getattr(sys, "frozen", False) else [str(APP_ROOT / "teamvoice_gui.py")]
        process.setProgram(str(executable))
        process.setArguments([*arguments, "--index-demo", str(demo), "--round-output", str(self.output)])
        process.finished.connect(self._finished)
        process.errorOccurred.connect(self._error)
        self.busy.emit(True)
        process.start()

    def _finished(self, exit_code, exit_status):
        if self.sender() is not self.process:
            return
        try:
            data = json.loads(self.output.read_text(encoding="utf-8"))
            if data.get("error"):
                message = data["error"]
                ticks = None
            elif exit_code == 0:
                ticks = tuple(data["ticks"])
                message = ""
            else:
                message, ticks = "回合读取进程异常退出。", None
        except (OSError, ValueError, KeyError, TypeError):
            message, ticks = "读取 Demo 回合失败，可在高级设置中手动配置。", None
        self.cancel()
        if ticks is None:
            self.failure.emit(message)
        else:
            self.result.emit(ticks)

    def _error(self, error):
        if self.sender() is self.process and error == QProcess.ProcessError.FailedToStart:
            self.cancel()
            self.failure.emit("无法启动本地 Demo 回合读取器。")

    def cancel(self):
        process, self.process = self.process, None
        if process is None:
            return
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(800)
        process.deleteLater()
        self.temp.cleanup()
        self.temp = self.output = None
        self.busy.emit(False)
