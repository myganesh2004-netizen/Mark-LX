"""Visible, user-controlled Master Control panel."""
from __future__ import annotations

import threading
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from gui.reactor import Reactor3D
from gui.theme import C


class _Reactor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._renderer = Reactor3D()
        self._spin_at = time.monotonic()
        self._state = "INACTIVE"
        self.setMinimumHeight(200)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, state: str):
        self._state = str(state or "INACTIVE")
        self.update()

    def _tick(self):
        now = time.monotonic()
        active = self._state == "ACTIVE"
        self._renderer.step(min(0.1, now - self._spin_at),
                            speaking=active, thinking=active or self._state == "ACTIVATION_PENDING",
                            muted=self._state in {"PAUSED", "STOPPED", "EXPIRED"})
        self._spin_at = now
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#030303"))
        r = min(self.width() * 0.31, self.height() * 0.44)
        paused = self._state == "PAUSED"
        stopped = self._state in {"STOPPED", "EXPIRED"}
        main = QColor("#a9461e") if stopped else QColor("#8b651f") if paused else QColor("#ff8a00")
        accent = QColor("#ff7047") if stopped else QColor("#d49b3c") if paused else QColor("#ffc04a")
        amp = (0.82 if self._state == "ACTIVATION_PENDING" else
               0.8 if self._state == "ACTIVE" else 0.12 if paused or stopped else 0.25)
        self._renderer.paint(p, self.width() / 2, self.height() / 2, r,
                             main, accent, QColor("#fff6df"), amp,
                             self._state in {"ACTIVE", "ACTIVATION_PENDING"}, "MASTER CONTROL")
        p.end()


class MasterControlPanel(QDialog):
    _frame = pyqtSignal(object)

    def __init__(self, parent, player):
        super().__init__(parent)
        self._player = player
        self.setWindowTitle("JARVIS — Master Control")
        self.resize(900, 690)
        self.setStyleSheet(
            "QDialog{background:#08090b;color:#eee;font-family:'Segoe UI';}"
            "QLabel{color:#ddd;} QPushButton{background:#202329;color:#fff;"
            "border:1px solid #9c5c0a;border-radius:5px;padding:8px 12px;}"
            "QPushButton:hover{background:#38230b;} QLineEdit{background:#15171b;"
            "color:#eee;border:1px solid #56401f;padding:7px;}"
        )
        root = QVBoxLayout(self)
        heading = QLabel("MASTER CONTROL  /  LOCAL PC SESSION")
        heading.setStyleSheet("color:#ffae26;font-size:17px;font-weight:700;")
        root.addWidget(heading)
        self.reactor = _Reactor()
        root.addWidget(self.reactor)
        self._preview = QLabel("LIVE SCREEN PREVIEW  ·  waiting for approved session")
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumHeight(230)
        self._preview.setStyleSheet("background:#020202;border:1px solid #40321e;color:#a98245;")
        root.addWidget(self._preview, 1)
        self._status = QLabel("INACTIVE")
        root.addWidget(self._status)
        self._window_info = QLabel("No active window data")
        self._window_info.setStyleSheet("color:#b8a078;")
        root.addWidget(self._window_info)
        self._frame.connect(self._show_frame)

        row = QHBoxLayout()
        for label, action in (("Request Access", "activate"), ("Pause Session", "pause"),
                              ("Resume Session", "resume"), ("Exit Session", "exit"),
                              ("EMERGENCY STOP", "emergency_stop")):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, a=action: self._dispatch(a))
            row.addWidget(btn)
        root.addLayout(row)

        obs = QHBoxLayout()
        for label, action in (("Pause Screen", "pause_observation"),
                              ("Resume Screen", "resume_observation"),
                              ("Refresh", "refresh_screen")):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, a=action: self._dispatch(a))
            obs.addWidget(btn)
        self._exclusions = QLineEdit()
        self._exclusions.setPlaceholderText("Private window/app names to exclude (comma separated)")
        obs.addWidget(self._exclusions, 1)
        save = QPushButton("Apply exclusions")
        save.clicked.connect(self._save_exclusions)
        obs.addWidget(save)
        root.addLayout(obs)
        self._refresh = QTimer(self)
        self._refresh.setInterval(700)
        self._refresh.timeout.connect(self._refresh_status)
        self._refresh.start()

    def publish_frame(self, payload: dict):
        self._frame.emit(dict(payload))

    def _show_frame(self, payload: dict):
        frame = payload.get("frame_bytes")
        if frame == b"":
            self._preview.setPixmap(QPixmap())
            self._preview.setText("SCREEN PREVIEW HIDDEN  ·  excluded window")
        elif frame:
            pixmap = QPixmap()
            if pixmap.loadFromData(frame):
                self._preview.setPixmap(pixmap.scaled(
                    self._preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
                self._preview.setText("")
        details = " · ".join(filter(None, (
            str(payload.get("app") or ""), str(payload.get("title") or ""),
            str(payload.get("captured_at") or ""),
        )))
        if details and not payload.get("excluded"):
            self._window_info.setText("ACTIVE WINDOW  ·  " + details)
        elif payload.get("excluded"):
            self._window_info.setText("ACTIVE WINDOW  ·  excluded by privacy rule  ·  " +
                                      str(payload.get("captured_at") or ""))

    def _state(self):
        from core.master_control import session
        return session.snapshot().state.value

    def _dispatch(self, action: str, **params):
        from actions.master_control import master_control
        def work():
            result = master_control({"action": action, **params}, player=self._player)
            self._frame.emit({"message": result, "frame_bytes": None})
        threading.Thread(target=work, name=f"jarvis-master-{action}", daemon=True).start()

    def _save_exclusions(self):
        values = [part.strip() for part in self._exclusions.text().split(",") if part.strip()]
        self._dispatch("set_exclusions", excluded_windows=values)

    def _refresh_status(self):
        from core.master_control import session
        from services.master_control_observer import observer
        snapshot = session.snapshot()
        observation = observer.status()
        observing = observation.get("state") == "LIVE"
        expires = f"  ·  idle timeout in {int(snapshot.expires_in_s)}s" if snapshot.expires_in_s else ""
        scopes = ", ".join(snapshot.permissions) or "no active scopes"
        label = snapshot.state.value
        if observing:
            label += "  ·  LIVE VISION"
        self._status.setText(f"{label}{expires}  ·  {scopes}")
        self.reactor.set_state(snapshot.state.value)

    def closeEvent(self, event):
        self._refresh.stop()
        self.reactor._timer.stop()
        super().closeEvent(event)

