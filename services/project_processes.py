"""Qt event-loop process runner for the Developer Dashboard.

Commands are launched directly by QProcess (no system shell). The dashboard
owns project trust and the per-run approval dialog before calling ``start``.
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal


class ProjectProcess(QObject):
    output = pyqtSignal(str, str)  # stream name, decoded text
    status = pyqtSignal(str)
    completed = pyqtSignal(int, str)  # exit code, normal/crash
    error = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._process.started.connect(lambda: self.status.emit("RUNNING"))
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._kill_if_running)
        self._command = ""
        self._root = ""

    @property
    def is_running(self) -> bool:
        return self._process.state() != QProcess.ProcessState.NotRunning

    @property
    def command(self) -> str:
        return self._command

    def start(self, command: str, project_root: str) -> bool:
        """Start a direct process in project_root; no shell operators are run."""
        if self.is_running:
            self.error.emit("A project process is already running.")
            return False
        text = str(command or "").strip()
        if not text or "\0" in text:
            self.error.emit("Enter a valid project command first.")
            return False
        try:
            root = Path(project_root).expanduser().resolve(strict=True)
            if not root.is_dir():
                raise ValueError("the selected project is not a folder")
        except Exception as exc:
            self.error.emit(f"Project folder is unavailable: {exc}")
            return False

        self._command = text
        self._root = str(root)
        self._process.setWorkingDirectory(self._root)
        self.status.emit("STARTING")
        # startCommand uses Qt's argument splitter and starts the executable
        # directly. It does not evaluate pipes, redirects, or shell operators.
        self._process.startCommand(text)
        return True

    def stop(self) -> bool:
        if not self.is_running:
            return False
        self.status.emit("STOPPING")
        self._process.terminate()
        self._kill_timer.start(2500)
        return True

    def write_input(self, text: str) -> bool:
        """Send text to the active process stdin; this does not invoke a shell."""
        if not self.is_running:
            return False
        payload = str(text).encode("utf-8", errors="replace")
        return self._process.write(payload) == len(payload)

    def _kill_if_running(self):
        if self.is_running:
            self._process.kill()

    def _read_stdout(self):
        data = bytes(self._process.readAllStandardOutput())
        if data:
            self.output.emit("stdout", data.decode("utf-8", errors="replace"))

    def _read_stderr(self):
        data = bytes(self._process.readAllStandardError())
        if data:
            self.output.emit("stderr", data.decode("utf-8", errors="replace"))

    def _on_finished(self, code: int, exit_status: QProcess.ExitStatus):
        self._kill_timer.stop()
        state = "normal" if exit_status == QProcess.ExitStatus.NormalExit else "crashed"
        self.status.emit("STOPPED")
        self.completed.emit(int(code), state)

    def _on_error(self, error: QProcess.ProcessError):
        if error == QProcess.ProcessError.FailedToStart:
            detail = self._process.errorString()
            self.status.emit("FAILED TO START")
            self.error.emit(f"Could not start '{self._command}': {detail}")

