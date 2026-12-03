"""Full-window Master Control workspace for the canonical JARVIS HUD."""
from __future__ import annotations

import threading
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from core.master_control import DEFAULT_PERMISSIONS, PERMISSIONS
from gui.reactor import Reactor3D


_SCOPE_LABELS = {
    "screen_observe": "Screen observation",
    "input": "Mouse & keyboard",
    "applications": "Applications",
    "files": "Files in allowed folders",
    "terminal": "Terminal tools",
    "system_info": "System information",
    "browser": "Browser",
    "automation": "Automation",
}


class _Reactor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._renderer = Reactor3D()
        self._state = "INACTIVE"
        self._spin_at = time.monotonic()
        self.setMinimumHeight(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, state: str):
        self._state = str(state or "INACTIVE")
        self.update()

    def _tick(self):
        now = time.monotonic()
        self._renderer.step(
            min(0.1, now - self._spin_at),
            speaking=self._state == "ACTIVE",
            thinking=self._state == "ACTIVATION_PENDING",
            muted=self._state in {"PAUSED", "STOPPED", "EXPIRED"},
        )
        self._spin_at = now
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#030303"))
        radius = min(self.width() * 0.37, self.height() * 0.43)
        paused = self._state == "PAUSED"
        stopped = self._state in {"STOPPED", "EXPIRED"}
        main = QColor("#a9461e") if stopped else QColor("#8b651f") if paused else QColor("#ff8a00")
        accent = QColor("#ff7047") if stopped else QColor("#d49b3c") if paused else QColor("#ffc04a")
        amp = (0.88 if self._state in {"ACTIVE", "ACTIVATION_PENDING"} else
               0.12 if paused or stopped else 0.25)
        self._renderer.paint(
            painter, self.width() / 2, self.height() / 2, radius,
            main, accent, QColor("#fff6df"), amp,
            self._state in {"ACTIVE", "ACTIVATION_PENDING"}, "MASTER CONTROL",
        )
        painter.end()


class MasterControlPanel(QWidget):
    """Embedded full-window PC control dashboard, driven by live session state."""

    _frame = pyqtSignal(object)

    def __init__(self, parent, player, on_return=None):
        super().__init__(parent)
        self._player = player
        self._on_return = on_return
        self._scope_checks: dict[str, QCheckBox] = {}
        self.setObjectName("MasterControlWorkspace")
        self.setStyleSheet("""
            QWidget#MasterControlWorkspace {
                background:#050608; color:#e9e2d5; font-family:'Segoe UI';
            }
            QFrame#MCPanel {
                background:#0c0e11; border:1px solid #3b2c18; border-radius:8px;
            }
            QLabel { color:#ded5c8; }
            QPushButton {
                background:#171a1f; color:#f4eee5; border:1px solid #79501d;
                border-radius:5px; padding:8px 12px; font-weight:600;
            }
            QPushButton:hover { background:#33220c; border-color:#ff9f19; }
            QPushButton#MCPrimary { background:#9b4c00; border-color:#ffad2f; color:#fff8e9; }
            QPushButton#MCEmergency { background:#4a1110; border-color:#b84435; color:#fff0eb; }
            QLineEdit {
                background:#090b0e; color:#f5eee1; border:1px solid #4e3a20;
                border-radius:4px; padding:8px;
            }
            QCheckBox { color:#c8c0b4; spacing:7px; }
            QCheckBox::indicator { width:15px; height:15px; }
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("MASTER CONTROL")
        title.setStyleSheet("color:#ffad31;font-size:19px;font-weight:800;letter-spacing:2px;")
        title_col.addWidget(title)
        subtitle = QLabel("JARVIS PC SESSION  /  VISIBLE · USER-AUTHORIZED · REVOCABLE")
        subtitle.setStyleSheet("color:#8b7a62;font-size:9px;letter-spacing:1px;")
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch(1)
        self._header_state = QLabel("●  INACTIVE")
        self._header_state.setStyleSheet("color:#e5a64d;font-weight:700;letter-spacing:1px;")
        header.addWidget(self._header_state)
        self._return_btn = QPushButton("⟵  PAUSE & RETURN TO JARVIS")
        self._return_btn.clicked.connect(self._return_to_dashboard)
        header.addWidget(self._return_btn)
        root.addLayout(header)

        content = QHBoxLayout()
        content.setSpacing(10)

        reactor_card = self._card()
        reactor_layout = QVBoxLayout(reactor_card)
        reactor_layout.setContentsMargins(12, 10, 12, 10)
        reactor_layout.setSpacing(5)
        reactor_title = QLabel("REACTOR CORE")
        reactor_title.setStyleSheet("color:#ffae35;font-weight:700;letter-spacing:1.5px;")
        reactor_layout.addWidget(reactor_title)
        self.reactor = _Reactor()
        reactor_layout.addWidget(self.reactor, 1)
        self._state_label = QLabel("INACTIVE  ·  PC CONTROL DISARMED")
        self._state_label.setStyleSheet("color:#c59043;font-weight:700;")
        reactor_layout.addWidget(self._state_label)
        scopes_title = QLabel("SESSION PERMISSIONS")
        scopes_title.setStyleSheet("color:#c9a46a;font-size:10px;font-weight:700;letter-spacing:1px;")
        reactor_layout.addWidget(scopes_title)
        scope_grid = QGridLayout()
        scope_grid.setHorizontalSpacing(10)
        scope_grid.setVerticalSpacing(4)
        for index, scope in enumerate(sorted(PERMISSIONS)):
            check = QCheckBox(_SCOPE_LABELS.get(scope, scope.replace("_", " ").title()))
            check.setChecked(scope in DEFAULT_PERMISSIONS)
            self._scope_checks[scope] = check
            scope_grid.addWidget(check, index // 2, index % 2)
        reactor_layout.addLayout(scope_grid)
        content.addWidget(reactor_card, 5)

        vision_card = self._card()
        vision_layout = QVBoxLayout(vision_card)
        vision_layout.setContentsMargins(12, 10, 12, 10)
        vision_layout.setSpacing(7)
        vision_header = QHBoxLayout()
        vision_title = QLabel("LIVE DESKTOP")
        vision_title.setStyleSheet("color:#ffae35;font-weight:700;letter-spacing:1.5px;")
        vision_header.addWidget(vision_title)
        vision_header.addStretch()
        self._vision_badge = QLabel("●  VISION OFF")
        self._vision_badge.setStyleSheet("color:#817563;font-weight:700;font-size:10px;")
        vision_header.addWidget(self._vision_badge)
        vision_layout.addLayout(vision_header)
        self._preview = QLabel("SCREEN PREVIEW IS OFF\nRequest and approve a Master Control session to begin.")
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumSize(350, 280)
        self._preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._preview.setStyleSheet(
            "background:#020304;border:1px solid #342819;border-radius:4px;"
            "color:#8d795d;font-size:12px;")
        vision_layout.addWidget(self._preview, 1)
        self._window_info = QLabel("ACTIVE WINDOW  ·  not observed")
        self._window_info.setStyleSheet("color:#b69a6d;font-size:10px;")
        vision_layout.addWidget(self._window_info)

        exclusion_row = QHBoxLayout()
        self._exclusions = QLineEdit()
        self._exclusions.setPlaceholderText("Private app/window names to exclude (comma separated)")
        exclusion_row.addWidget(self._exclusions, 1)
        exclude_btn = QPushButton("APPLY EXCLUSIONS")
        exclude_btn.clicked.connect(self._save_exclusions)
        exclusion_row.addWidget(exclude_btn)
        vision_layout.addLayout(exclusion_row)
        content.addWidget(vision_card, 6)
        root.addLayout(content, 1)

        controls = QHBoxLayout()
        controls.setSpacing(7)
        self._request_btn = QPushButton("REQUEST PC ACCESS")
        self._request_btn.setObjectName("MCPrimary")
        self._request_btn.clicked.connect(self._request_access)
        controls.addWidget(self._request_btn)
        for label, action in (("PAUSE", "pause"), ("RESUME", "resume"),
                              ("EXIT SESSION", "exit"), ("EMERGENCY STOP", "emergency_stop")):
            btn = QPushButton(label)
            if action == "emergency_stop":
                btn.setObjectName("MCEmergency")
            btn.clicked.connect(lambda _=False, a=action: self._dispatch(a))
            controls.addWidget(btn)
        controls.addSpacing(8)
        for label, action in (("PAUSE VISION", "pause_observation"),
                              ("RESUME VISION", "resume_observation"),
                              ("REFRESH", "refresh_screen")):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, a=action: self._dispatch(a))
            controls.addWidget(btn)
        root.addLayout(controls)

        command_row = QHBoxLayout()
        command_label = QLabel("JARVIS COMMAND")
        command_label.setStyleSheet("color:#ffae35;font-weight:700;letter-spacing:1px;")
        command_row.addWidget(command_label)
        self._command = QLineEdit()
        self._command.setPlaceholderText("Describe the PC task you want JARVIS to perform…")
        self._command.returnPressed.connect(self._send_command)
        command_row.addWidget(self._command, 1)
        send_btn = QPushButton("SEND")
        send_btn.setObjectName("MCPrimary")
        send_btn.clicked.connect(self._send_command)
        command_row.addWidget(send_btn)
        root.addLayout(command_row)

        self._status = QLabel(
            "Activation requires your explicit approval. File tools keep their existing allowed-folder boundaries."
        )
        self._status.setStyleSheet("color:#877b69;font-size:10px;")
        root.addWidget(self._status)
        self._frame.connect(self._show_frame)

        self._refresh = QTimer(self)
        self._refresh.setInterval(500)
        self._refresh.timeout.connect(self._refresh_status)
        self._refresh.start()

    @staticmethod
    def _card():
        card = QFrame()
        card.setObjectName("MCPanel")
        card.setFrameShape(QFrame.Shape.StyledPanel)
        return card

    def set_player(self, player):
        self._player = player

    def publish_frame(self, payload: dict):
        self._frame.emit(dict(payload))

    def _show_frame(self, payload: dict):
        frame = payload.get("frame_bytes")
        if frame == b"":
            self._preview.setPixmap(QPixmap())
            self._preview.setText("SCREEN PREVIEW HIDDEN\nThis window is excluded by your privacy rule.")
        elif frame:
            pixmap = QPixmap()
            if pixmap.loadFromData(frame):
                self._preview.setPixmap(pixmap.scaled(
                    self._preview.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))
                self._preview.setText("")
        details = "  ·  ".join(filter(None, (
            str(payload.get("app") or ""), str(payload.get("title") or ""),
            str(payload.get("captured_at") or ""),
        )))
        if details and not payload.get("excluded"):
            self._window_info.setText("ACTIVE WINDOW  ·  " + details)
        elif payload.get("excluded"):
            self._window_info.setText(
                "ACTIVE WINDOW  ·  excluded by privacy rule  ·  " +
                str(payload.get("captured_at") or ""))
        message = str(payload.get("message") or "")
        if message:
            self._status.setText(message[:500])

    def _dispatch(self, action: str, **params):
        from actions.master_control import master_control

        def work():
            result = master_control({"action": action, **params}, player=self._player)
            self._frame.emit({"message": result, "frame_bytes": None})

        threading.Thread(target=work, name=f"jarvis-master-{action}", daemon=True).start()

    def _request_access(self):
        permissions = [scope for scope, check in self._scope_checks.items() if check.isChecked()]
        self._dispatch("activate", permissions=permissions)

    def _save_exclusions(self):
        values = [part.strip() for part in self._exclusions.text().split(",") if part.strip()]
        self._dispatch("set_exclusions", excluded_windows=values)

    def _send_command(self):
        text = self._command.text().strip()
        submit = getattr(self._player, "submit_text_command", None) if self._player else None
        if text and callable(submit):
            self._command.clear()
            threading.Thread(target=submit, args=(text,),
                             name="jarvis-master-command", daemon=True).start()

    def _return_to_dashboard(self):
        if callable(self._on_return):
            self._on_return()

    def _refresh_status(self):
        from core.master_control import session
        from services.master_control_observer import observer
        snapshot = session.snapshot()
        observer_status = observer.status()
        observing = observer_status.get("state") == "LIVE"
        expires = f"  ·  expires in {int(snapshot.expires_in_s)}s" if snapshot.expires_in_s else ""
        label = snapshot.state.value
        self._reactor_label = label
        self._header_state.setText(f"●  {label}")
        self._state_label.setText(
            f"{label}  ·  {'SCREEN OBSERVING' if observing else 'PC CONTROL DISARMED' if label != 'ACTIVE' else 'VISION PAUSED'}"
            f"{expires}")
        self._vision_badge.setText("●  LIVE VISION" if observing else "●  VISION OFF")
        self._vision_badge.setStyleSheet(
            "color:#ff9f22;font-weight:700;font-size:10px;" if observing else
            "color:#817563;font-weight:700;font-size:10px;")
        self.reactor.set_state(label)
        if label in {"ACTIVE", "PAUSED", "ACTIVATION_PENDING"}:
            approved = set(snapshot.permissions)
            for scope, check in self._scope_checks.items():
                if label in {"ACTIVE", "PAUSED"}:
                    check.setChecked(scope in approved)
                check.setEnabled(False)
        else:
            for check in self._scope_checks.values():
                check.setEnabled(True)

