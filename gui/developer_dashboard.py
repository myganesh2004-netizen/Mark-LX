"""Separate project workspace inspired by the supplied JARVIS dashboard mockup."""
from __future__ import annotations

import os
import ast
import subprocess
import tempfile
import stat
import shlex
import sys
import hashlib
import json
import re
import threading
import time
from pathlib import Path

from PyQt6.QtCore import (QRectF, QSize, QStringListModel, Qt, QTimer,
                          QRegularExpression, QUrl, pyqtSignal)
from PyQt6.QtGui import (
    QColor, QDesktopServices, QFont, QKeySequence, QPainter,
    QShortcut, QSyntaxHighlighter, QTextCharFormat, QTextCursor,
)
from PyQt6.QtWidgets import (
    QComboBox, QCompleter, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QDialog, QInputDialog,
    QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMainWindow, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
    QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QSplitter, QTabWidget, QTextEdit, QVBoxLayout,
    QWidget,
)

from gui.theme import C
from gui.style import hud_font, mono_font
from services.project_processes import ProjectProcess
from core.developer import events as developer_events

try:
    from gui.reactor import Reactor3D
except Exception:  # pragma: no cover - dashboard should survive a missing renderer
    Reactor3D = None


_IDE_BG = "#1e1e1e"
_IDE_SIDEBAR = "#252526"
_IDE_PANEL = "#2d2d30"
_IDE_TAB = "#2d2d2d"
_IDE_BORDER = "#3c3c3c"
_IDE_TEXT = "#cccccc"
_IDE_MUTED = "#858585"
_IDE_BLUE = "#007acc"
_PANEL = f"background:{_IDE_SIDEBAR}; border:1px solid {_IDE_BORDER}; color:{_IDE_TEXT};"
_BUTTON = (f"QPushButton{{background:{_IDE_PANEL};color:{_IDE_TEXT};"
           f"border:1px solid {_IDE_BORDER};padding:6px 9px;text-align:left}}"
           f"QPushButton:hover{{background:#37373d;border-color:{_IDE_BLUE};color:#ffffff}}"
           f"QPushButton:checked{{background:{_IDE_BLUE};color:#ffffff}}")
_SENSITIVE_NAMES = {".env", "api_keys.json", "secrets.enc", "secrets.key",
                    "credentials.json", "id_rsa", "id_ed25519"}
_MAX_BUILD_TASKS = 8


def _is_sensitive_project_file(path: Path, root: Path) -> bool:
    """Keep common local credentials out of the project tree and AI shortcuts."""
    try:
        relative = path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return True
    parts = [part.lower() for part in relative.parts]
    name = parts[-1] if parts else ""
    return (name in _SENSITIVE_NAMES or name.startswith(".env.") or
            Path(name).suffix.lower() in {".pem", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db"} or
            any(part in (_SENSITIVE_NAMES | {".ssh", ".secrets", "secrets", "credentials", ".env"})
                or part.startswith(".env.") for part in parts[:-1]))


def _python_diagnostics(project: str) -> list[dict]:
    """Return syntax/encoding problems without executing project code."""
    root = Path(project).resolve(strict=True)
    ignored = {".git", ".venv", "venv", "env", "node_modules", "__pycache__",
               ".mypy_cache", ".pytest_cache", "build", "dist", ".jarvis"}
    findings = []
    seen = 0
    for folder, directories, files in os.walk(root, followlinks=False):
        current = Path(folder)
        directories[:] = [name for name in directories
                          if name.lower() not in ignored and
                          not (current / name).is_symlink()]
        for name in files:
            if not name.lower().endswith(".py"):
                continue
            path = current / name
            try:
                path.resolve().relative_to(root)
                if _is_sensitive_project_file(path, root) or path.stat().st_size > 2_000_000:
                    continue
                source = path.read_text(encoding="utf-8-sig")
                ast.parse(source, filename=str(path))
            except SyntaxError as exc:
                findings.append({"path": str(path), "line": int(exc.lineno or 1),
                                 "message": exc.msg or "Invalid Python syntax"})
            except UnicodeError as exc:
                findings.append({"path": str(path), "line": 1,
                                 "message": f"Could not decode as UTF-8: {exc}"})
            except (OSError, ValueError):
                continue
            seen += 1
            if seen >= 2000:
                findings.append({"path": str(root), "line": 1,
                                 "message": "Scan limit reached (2,000 Python files)."})
                return findings
    return findings


def _search_project_files(project: str, query: str, limit: int = 200) -> list[dict]:
    """Search bounded UTF-8 project text without entering secrets or build trees."""
    root = Path(project).resolve(strict=True)
    needle = str(query or "").strip().casefold()
    if len(needle) < 2 or not root.is_dir():
        return []
    ignored = {".git", ".venv", "venv", "env", "node_modules", "__pycache__",
               ".mypy_cache", ".pytest_cache", ".jarvis", ".jarvis_backup",
               "build", "dist", ".idea", ".ssh", ".secrets", "secrets", "credentials"}
    results = []
    files_seen = 0
    bytes_seen = 0
    for folder, directories, names in os.walk(root, followlinks=False):
        current = Path(folder)
        directories[:] = [name for name in directories
                          if name.casefold() not in ignored and
                          not (current / name).is_symlink()]
        for name in names:
            path = current / name
            try:
                path.resolve().relative_to(root)
                size = path.stat().st_size
                if (_is_sensitive_project_file(path, root) or size > 1_500_000 or
                        size == 0):
                    continue
                files_seen += 1
                bytes_seen += size
                if files_seen > 2500 or bytes_seen > 64 * 1024 * 1024:
                    return results
                raw = path.read_bytes()
                if b"\0" in raw[:4096]:
                    continue
                lines = raw.decode("utf-8-sig").splitlines()
            except (OSError, UnicodeError, ValueError):
                continue
            relative = path.relative_to(root).as_posix()
            for line_number, line in enumerate(lines, 1):
                if needle in line.casefold():
                    results.append({"path": str(path), "relative": relative,
                                    "line": line_number, "snippet": line.strip()[:240]})
                    if len(results) >= max(1, min(int(limit), 500)):
                        return results
    return results


def _symbols_in_source(source: str, suffix: str) -> list[dict]:
    """List navigable declarations in the active file without executing it."""
    symbols = []
    if str(suffix).casefold() == ".py":
        try:
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append({"name": node.name, "line": int(node.lineno),
                                    "kind": "class" if isinstance(node, ast.ClassDef) else "function"})
        except SyntaxError:
            pass
    else:
        declaration = re.compile(
            r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
            r"(?:function|class|interface|type|enum|const|let|var|def)\s+"
            r"([A-Za-z_$][\w$]*)")
        for line_number, line in enumerate(source.splitlines(), 1):
            match = declaration.search(line)
            if match:
                symbols.append({"name": match.group(1), "line": line_number,
                                "kind": "declaration"})
    return sorted(symbols, key=lambda item: (item["line"], item["name"].casefold()))


def _git_status(project: str) -> dict:
    """Read a repository's branch and file states without invoking a shell."""
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--branch", "-z", "--untracked-files=normal"],
        cwd=project, capture_output=True, timeout=12)
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(error or "not a Git repository")
    parts = result.stdout.decode("utf-8", errors="replace").split("\0")
    branch = parts[0].removeprefix("## ") if parts else "unknown branch"
    changes = []
    sensitive_staged = False
    root = Path(project).resolve()
    index = 1
    while index < len(parts):
        record = parts[index]
        if len(record) < 4:
            index += 1
            continue
        code, relative = record[:2], record[3:]
        sensitive = bool(relative and _is_sensitive_project_file(root / relative, root))
        if sensitive and code[0] not in {" ", "?"}:
            sensitive_staged = True
        if not relative or sensitive:
            index += 2 if "R" in code or "C" in code else 1
            continue
        changes.append({"status": code, "path": relative,
                        "staged": code[0] not in {" ", "?"},
                        "unstaged": code[1] not in {" ", "?"},
                        "untracked": code == "??"})
        index += 2 if "R" in code or "C" in code else 1
    return {"branch": branch, "changes": changes,
            "sensitive_staged": sensitive_staged}


def _project_command_effects(command: str) -> dict[str, str]:
    """Classify common explicit command effects; unknown commands still need approval."""
    value = str(command or "").casefold()
    effects = {}
    patterns = {
        "dependency.install": (
            r"(?:^|\s)(?:pip(?:3(?:\.\d+)?)?\s+install\b|"
            r"python(?:\.exe)?\s+-m\s+pip\s+install\b)|"
            r"(?:^|\s)(?:npm\s+(?:install|i)\b|pnpm\s+add\b|yarn\s+add\b|"
            r"cargo\s+add\b|gem\s+install\b|conda\s+install\b|dotnet\s+add\s+package\b)",
            "installs or adds a dependency",
        ),
        "network.command": (
            r"(?:^|\s)(?:curl|wget|invoke-webrequest|iwr)\b|"
            r"(?:^|\s)git\s+(?:clone|push|fetch)\b|"
            r"(?:^|\s)(?:npm|pnpm|yarn|pip)\s+(?:install|add)\b",
            "may access the network",
        ),
        "file.delete": (
            r"(?:^|\s)(?:rm|del|rmdir|remove-item|erase|git\s+clean)\b|"
            r"git\s+reset\s+--hard\b",
            "may delete or discard files",
        ),
        "project.test": (
            r"(?:^|\s)(?:(?:\"[^\"]*[\\/])?python(?:\.exe)?\"?\s+-m\s+(?:pytest|unittest|mypy|pyright)\b|"
            r"pytest|unittest|tox|nox|mypy|pyright|ruff\s+check)\b|"
            r"(?:^|\s)(?:npm|pnpm|yarn)\s+test\b",
            "runs project tests or code checks",
        ),
        "project.format": (
            r"(?:^|\s)(?:(?:\"[^\"]*[\\/])?python(?:\.exe)?\"?\s+-m\s+ruff\s+format\b|"
            r"ruff\s+format\b|black\b|autopep8\b|yapf\b)",
            "may rewrite project source files",
        ),
    }
    for tool, (pattern, description) in patterns.items():
        if re.search(pattern, value):
            effects[tool] = description
    return effects


class _LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    """Compact project editor with line numbers and a gutter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._font_size = 10
        self.setFont(mono_font(self._font_size))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance("    "))
        self.setStyleSheet(
            f"QPlainTextEdit{{background:{_IDE_BG};color:#d4d4d4;border:0;"
            "selection-background-color:#264f78;padding:8px}}")
        self._line_area = _LineNumberArea(self)
        self._completion_model = QStringListModel(self)
        self._completer = QCompleter(self._completion_model, self)
        self._completer.setWidget(self)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.activated.connect(self._insert_completion)
        self._completion_timer = QTimer(self)
        self._completion_timer.setSingleShot(True)
        self._completion_timer.setInterval(250)
        self._completion_timer.timeout.connect(self._refresh_completion_words)
        self.textChanged.connect(lambda: self._completion_timer.start())
        self.blockCountChanged.connect(self.update_line_area_width)
        self.updateRequest.connect(self.update_line_area)
        self.cursorPositionChanged.connect(self.highlight_current_line)
        self.update_line_area_width(0)
        self.highlight_current_line()

    def line_number_area_width(self):
        digits = max(2, len(str(max(1, self.blockCount()))))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def update_line_area_width(self, _):
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def update_line_area(self, rect, dy):
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_line_area_width(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        contents = self.contentsRect()
        self._line_area.setGeometry(contents.left(), contents.top(),
                                    self.line_number_area_width(), contents.height())

    def paint_line_numbers(self, event):
        painter = QPainter(self._line_area)
        painter.fillRect(event.rect(), QColor(_IDE_SIDEBAR))
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(QColor(_IDE_MUTED))
                painter.drawText(0, top, self._line_area.width() - 5,
                                 self.fontMetrics().height(),
                                 Qt.AlignmentFlag.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            number += 1

    def highlight_current_line(self):
        extra = []
        if not self.isReadOnly():
            selection = QTextEdit.ExtraSelection()
            selection.format.setBackground(QColor("#2a2d2e"))
            selection.format.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
            selection.cursor = self.textCursor()
            selection.cursor.clearSelection()
            extra.append(selection)
        self.setExtraSelections(extra)

    def set_editor_font_size(self, size: int):
        self._font_size = max(7, min(24, int(size)))
        self.setFont(mono_font(self._font_size))
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance("    "))
        self.update_line_area_width(0)
        self._line_area.update()

    def _refresh_completion_words(self):
        words = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]{1,}", self.toPlainText()))
        words.update((
            "and", "as", "assert", "async", "await", "break", "class", "continue",
            "def", "del", "elif", "else", "except", "False", "finally", "for",
            "from", "if", "import", "in", "is", "lambda", "None", "not", "or",
            "pass", "raise", "return", "True", "try", "while", "with", "yield",
            "print", "len", "range", "str", "int", "float", "list", "dict", "set",
        ))
        self._completion_model.setStringList(sorted(words, key=str.casefold))

    def _insert_completion(self, completion: str):
        if not completion:
            return
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.insertText(completion)
        self.setTextCursor(cursor)

    def _show_completion(self):
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        prefix = cursor.selectedText()
        if len(prefix) < 2:
            self._completer.popup().hide()
            return
        self._completer.setCompletionPrefix(prefix)
        self._completer.complete(self.cursorRect())

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_Space and
                event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._refresh_completion_words()
            self._show_completion()
            return
        if self._completer.popup().isVisible() and event.key() in (
                Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape,
                Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            event.ignore()
            return
        super().keyPressEvent(event)
        if event.text() and (event.text()[-1].isalnum() or event.text()[-1] == "_"):
            self._show_completion()


class _CodeHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self._rules = []
        self._add(r"\b(?:def|class|return|if|elif|else|for|while|in|is|and|or|not|"
                  r"try|except|finally|raise|with|as|import|from|pass|break|continue|"
                  r"async|await|yield|True|False|None|const|let|var|function|new|this|"
                  r"public|private|static|void|int|string|bool|export|default)\b",
                  "#569cd6", QFont.Weight.Bold)
        self._add(r"\b\d+(?:\.\d+)?\b", "#b5cea8")
        self._add(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", "#ce9178")
        self._add(r"\b[A-Za-z_]\w*(?=\s*\()", "#dcdCAA")
        self._add(r"#.*$|//.*$", "#6a9955")

    def _add(self, pattern, color, weight=None):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        if weight is not None:
            fmt.setFontWeight(weight)
        self._rules.append((QRegularExpression(pattern), fmt))

    def highlightBlock(self, text):
        for regex, fmt in self._rules:
            match = regex.globalMatch(text)
            while match.hasNext():
                found = match.next()
                self.setFormat(found.capturedStart(), found.capturedLength(), fmt)


class _ReactorCore(QWidget):
    """Dashboard view of the same 3-D reactor renderer used by the main HUD."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = False
        self._listening = False
        self._renderer = Reactor3D() if Reactor3D is not None else None
        self._last_frame = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setMinimumSize(220, 200)

    def start_animation(self):
        if not self._timer.isActive():
            self._timer.start()

    def stop_animation(self):
        self._timer.stop()

    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._last_frame))
        self._last_frame = now
        if self._renderer is not None:
            self._renderer.step(dt, speaking=self._listening,
                                thinking=self._active, muted=False)
        self.update()

    def set_active(self, active: bool):
        self._active = bool(active)
        self.update()

    def set_listening(self, listening: bool):
        self._listening = bool(listening)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(C.BG))
        painter.setPen(QColor(C.GREEN if self._listening else
                              C.ACC2 if self._active else C.TEXT_DIM))
        painter.setFont(mono_font(9))
        state = ("MICROPHONE  /  LISTENING" if self._listening else
                 "DEVELOPMENT CORE  /  PROCESSING" if self._active else
                 "DEVELOPMENT CORE  /  STANDBY")
        painter.drawText(QRectF(0, 4, self.width(), 20),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                         state)
        if self._renderer is not None:
            radius = min((self.width() - 28) / 4.2,
                         (self.height() - 38) / 3.4)
            radius = max(1.0, radius)
            center_x = self.width() / 2
            center_y = 25 + 1.3 * radius
            amp = 0.78 if self._listening else 0.68 if self._active else 0.12
            self._renderer.paint(
                painter, center_x, center_y, radius,
                QColor(C.PRI), QColor(C.ACC2), QColor(C.WHITE),
                amp, self._active or self._listening, "J.A.R.V.I.S",
            )
        else:
            painter.setPen(QColor(C.TEXT_DIM))
            painter.setFont(mono_font(9))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "3-D REACTOR CORE UNAVAILABLE")


class DeveloperDashboard(QMainWindow):
    """Independent top-level window; never substitutes for the main HUD."""

    exit_requested = pyqtSignal()
    terminal_message = pyqtSignal(str)
    git_message = pyqtSignal(str)
    plan_result = pyqtSignal(str, str)
    diagnostics_result = pyqtSignal(str, object)
    project_search_result = pyqtSignal(int, str, str, object)
    source_control_result = pyqtSignal(str, object)
    source_control_diff = pyqtSignal(str, str, str)
    source_control_operation = pyqtSignal(str, str, str, int, str)

    def __init__(self, command_callback=None, parent=None):
        super().__init__(parent)
        self._command_callback = command_callback
        self._project = ""
        self._selected_file = ""
        self._developer_session_id = developer_events.new_session_id()
        self._sequential_build = None
        self._agent_event_started = set()
        self._agent_event_finished = set()
        self._sequential_wait_timer = QTimer(self)
        self._sequential_wait_timer.setSingleShot(True)
        self._sequential_wait_timer.setInterval(180_000)
        self._sequential_wait_timer.timeout.connect(self._sequential_task_start_timed_out)
        self._current_plan_id = ""
        self._current_plan_status = "draft"
        self._approved_plan_hash = ""
        self.setWindowTitle("JARVIS — Developer Dashboard")
        self.setMinimumSize(900, 560)
        self.resize(1240, 820)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setStyleSheet(
            f"QMainWindow,QWidget{{background:{_IDE_BG};color:{_IDE_TEXT}}}"
            f"QLabel{{color:{_IDE_TEXT}}} QLineEdit,QPlainTextEdit,QTextEdit{{"
            f"background:{_IDE_BG};color:{_IDE_TEXT};border:1px solid {_IDE_BORDER};"
            "selection-background-color:#264f78}"
            f"QTreeWidget{{background:{_IDE_SIDEBAR};color:{_IDE_TEXT};"
            f"border:1px solid {_IDE_BORDER};outline:0}}"
            f"QTreeWidget::item{{padding:3px}} QTreeWidget::item:selected{{"
            f"background:#37373d;color:#ffffff}} QSplitter::handle{{background:{_IDE_BORDER}}}")
        self.terminal_message.connect(self.append_terminal)
        self.git_message.connect(self._show_git_status)
        self.plan_result.connect(self._apply_generated_plan)
        self.diagnostics_result.connect(self._show_diagnostics)
        self.project_search_result.connect(self._apply_project_search)
        self.source_control_result.connect(self._apply_source_control)
        self.source_control_diff.connect(self._apply_source_control_diff)
        self.source_control_operation.connect(self._apply_source_control_operation)

        root = QWidget(self)
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        menu_bar = self.menuBar()
        menu_bar.setNativeMenuBar(False)
        menu_bar.setStyleSheet(
            f"QMenuBar{{background:{_IDE_PANEL};color:{_IDE_TEXT};border-bottom:1px solid {_IDE_BORDER}}}"
            f"QMenuBar::item{{padding:5px 8px;background:transparent}}"
            f"QMenuBar::item:selected{{background:#37373d}}"
            f"QMenu{{background:{_IDE_PANEL};color:{_IDE_TEXT};border:1px solid {_IDE_BORDER}}}"
            "QMenu::item{padding:5px 24px} QMenu::item:selected{background:#094771}")
        menus = (
            ("File", (("Open Folder…", self._choose_project),
                      ("New File…", self._create_project_file),
                      ("New Folder…", self._create_project_folder),
                      ("Save", self._save_editor_file),
                      ("Back to JARVIS", self._close_mode))),
            ("Edit", (("Undo", lambda: self._code_editor.undo()),
                      ("Redo", lambda: self._code_editor.redo()),
                      ("Find", self._focus_find),
                      ("Replace", self._focus_replace))),
            ("Selection", (("Explain Selection", self._explain_selection),
                            ("Edit Selection", self._edit_selection),
                            ("Refactor Selection", self._refactor_selection),
                            ("Add Tests", self._add_tests_for_selection))),
            ("View", (("Explorer", lambda: self._navigate_workspace("CODE EDITOR")),
                      ("Search", lambda: self._navigate_workspace("SEARCH")),
                      ("Source Control", lambda: self._navigate_workspace("SOURCE CONTROL")),
                      ("AI Assistant", self._show_ai_sidebar),
                      ("Python Problems", self._toggle_problems_panel),
                      ("Plan and Approvals", lambda: self._navigate_workspace("PLAN / APPROVAL")),
                      ("Changes and Review", lambda: self._navigate_workspace("CHANGES / REVIEW")))),
            ("Go", (("Go to Symbol", self._go_to_symbol),)),
            ("Run", (("Run Project", self._request_project_run),
                     ("Stop Project", self._stop_project_process))),
            ("Terminal", (("New Terminal", self._new_terminal_session),)),
            ("Help", (("Command Palette…", self._show_command_palette),)),
        )
        for title_text, entries in menus:
            menu = menu_bar.addMenu(title_text)
            for label, callback in entries:
                menu.addAction(label, callback)

        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.setHandleWidth(5)
        activity_bar = QFrame()
        activity_bar.setFixedWidth(48)
        activity_bar.setStyleSheet(f"background:{_IDE_BG};border-right:1px solid {_IDE_BORDER}")
        activity_layout = QVBoxLayout(activity_bar)
        activity_layout.setContentsMargins(3, 8, 3, 8)
        activity_layout.setSpacing(5)
        self._activity_buttons = {}
        for mark, label, target in (("▤", "Explorer", "CODE EDITOR"),
                                    ("⌕", "Search", "SEARCH"),
                                    ("⑂", "Source Control", "SOURCE CONTROL"),
                                    ("✦", "AI Assistant", "AI ASSISTANT")):
            button = QPushButton(mark)
            button.setCheckable(True)
            button.setFixedSize(40, 40)
            button.setToolTip(label)
            button.setStyleSheet(
                f"QPushButton{{background:transparent;color:{_IDE_MUTED};border:0;"
                "font-size:18px}"
                f"QPushButton:hover{{color:{_IDE_TEXT};background:{_IDE_PANEL}}}"
                f"QPushButton:checked{{color:#ffffff;border-left:2px solid {_IDE_BLUE};"
                f"background:{_IDE_PANEL}}}")
            button.clicked.connect(lambda _checked=False, name=target: self._navigate_workspace(name))
            activity_layout.addWidget(button)
            self._activity_buttons[target] = button
        activity_layout.addStretch(1)
        body.addWidget(activity_bar)

        left = self._panel("EXPLORER")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_layout.setSpacing(6)
        explorer_header = QHBoxLayout()
        explorer_title = QLabel("EXPLORER")
        explorer_header.addWidget(explorer_title, 1)
        open_folder = QPushButton("Open Folder")
        open_folder.setStyleSheet(_BUTTON)
        open_folder.clicked.connect(self._choose_project)
        explorer_header.addWidget(open_folder)
        left_layout.addLayout(explorer_header)
        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:3px}}")
        self._tree.currentItemChanged.connect(self._on_file_selected)
        self._tree.itemExpanded.connect(self._load_tree_children)
        self._tree.itemDoubleClicked.connect(self._tree_file_double_clicked)
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._show_file_context_menu)
        left_layout.addWidget(self._tree, 1)
        file_actions = QHBoxLayout()
        for label, callback in (("＋ New File", self._create_project_file),
                                ("＋ New Folder", self._create_project_folder)):
            button = QPushButton(label)
            button.setStyleSheet(_BUTTON)
            button.clicked.connect(callback)
            file_actions.addWidget(button)
        more_files = QPushButton("···")
        more_files.setToolTip("More file actions")
        more_files.setStyleSheet(_BUTTON)
        more_menu = QMenu(more_files)
        more_menu.addAction("Rename", self._rename_project_file)
        more_menu.addAction("Delete", self._delete_project_file)
        more_files.setMenu(more_menu)
        file_actions.addWidget(more_files)
        left_layout.addLayout(file_actions)

        center = self._panel("WORKSPACE")
        center_layout = QVBoxLayout(center)
        self._workspace_tabs = QTabWidget()
        self._workspace_tabs.setStyleSheet(
            f"QTabWidget::pane{{border:0;background:{_IDE_BG}}}"
            f"QTabBar::tab{{background:{_IDE_TAB};color:{_IDE_MUTED};padding:7px 12px;"
            f"border:0;border-right:1px solid {_IDE_BORDER}}}"
            f"QTabBar::tab:selected{{background:{_IDE_BG};color:{_IDE_TEXT};"
            f"border-top:1px solid {_IDE_BLUE}}}")
        self._workspace_tabs.setDocumentMode(True)
        self._workspace_tabs.tabBar().hide()

        core_page = QWidget()
        core_layout = QVBoxLayout(core_page)
        core_layout.addWidget(QLabel("◈  PROJECT OVERVIEW"))
        self._project_label = QLabel("Choose a project folder to begin")
        self._project_label.setStyleSheet(f"color:{C.WHITE};padding:8px")
        core_layout.addWidget(self._project_label)
        self._reactor_core = _ReactorCore()
        # Keep the old private handle for the dashboard's existing UI tests and
        # any local integrations that retained it during the renderer swap.
        self._globe = self._reactor_core
        core_layout.addWidget(self._reactor_core, 1)
        status_row = QHBoxLayout()
        self._trust = QLabel("◉  WORKSPACE NOT SELECTED")
        self._trust.setStyleSheet(f"color:{C.ACC2}")
        status_row.addWidget(self._trust)
        self._trust_button = QPushButton("Trust Project")
        self._trust_button.setStyleSheet(_BUTTON)
        self._trust_button.setEnabled(False)
        self._trust_button.clicked.connect(self._trust_project)
        status_row.addWidget(self._trust_button)
        status_row.addStretch(1)
        self._git = QPushButton("Refresh Git")
        self._git.setStyleSheet(_BUTTON)
        self._git.clicked.connect(self._refresh_git)
        status_row.addWidget(self._git)
        self._open_file_button = QPushButton("Edit Selected File")
        self._open_file_button.setStyleSheet(_BUTTON)
        self._open_file_button.clicked.connect(self._open_selected_file)
        status_row.addWidget(self._open_file_button)
        core_layout.addLayout(status_row)
        self._workspace_tabs.addTab(core_page, "CORE")

        editor_page = QWidget()
        editor_layout = QVBoxLayout(editor_page)
        editor_bar = QHBoxLayout()
        self._editor_path_label = QLabel("Select a file from PROJECT FILES")
        self._editor_path_label.setStyleSheet(f"color:{C.TEXT_MED}")
        editor_bar.addWidget(self._editor_path_label, 1)
        self._editor_more_button = QPushButton("···")
        self._editor_more_button.setToolTip("Editor actions")
        self._editor_more_button.setStyleSheet(_BUTTON)
        self._editor_menu = QMenu(self._editor_more_button)
        self._editor_menu.addAction("Open Selected File", self._open_selected_file)
        self._editor_menu.addAction("Go to Symbol", self._go_to_symbol)
        self._editor_menu.addAction("Open to Side", self._open_editor_to_side)
        self._editor_run_action = self._editor_menu.addAction(
            "Run Project", self._request_project_run)
        self._reload_file_action = self._editor_menu.addAction(
            "Reload File", self._reload_editor_file)
        self._reload_file_action.setEnabled(False)
        self._save_file_action = self._editor_menu.addAction(
            "Save File  Ctrl+S", self._save_editor_file)
        self._save_file_action.setEnabled(False)
        self._editor_menu.addSeparator()
        self._editor_menu.addAction("Check Python Problems", self._check_python_project)
        self._editor_menu.addAction("Explain Selection", self._explain_selection)
        self._editor_menu.addAction("Edit Selection", self._edit_selection)
        self._editor_menu.addAction("Refactor Selection", self._refactor_selection)
        self._editor_menu.addAction("Add Tests for Selection", self._add_tests_for_selection)
        self._editor_menu.addSeparator()
        self._editor_menu.addAction("Increase Editor Font", lambda: self._set_editor_zoom(1))
        self._editor_menu.addAction("Decrease Editor Font", lambda: self._set_editor_zoom(-1))
        self._editor_more_button.setMenu(self._editor_menu)
        editor_bar.addWidget(self._editor_more_button)
        editor_layout.addLayout(editor_bar)
        editor_controls = QHBoxLayout()
        self._find_input = QLineEdit()
        self._find_input.setPlaceholderText("Find in current file  (Ctrl+F)")
        self._find_input.returnPressed.connect(self._find_next)
        self._find_input.hide()
        editor_controls.addWidget(self._find_input, 1)
        self._replace_input = QLineEdit()
        self._replace_input.setPlaceholderText("Replace")
        self._replace_input.hide()
        editor_controls.addWidget(self._replace_input, 1)
        self._replace_button = QPushButton("Replace Next")
        self._replace_button.setStyleSheet(_BUTTON)
        self._replace_button.clicked.connect(self._replace_next)
        self._replace_button.hide()
        editor_controls.addWidget(self._replace_button)
        self._find_button = QPushButton("Find Next")
        self._find_button.setStyleSheet(_BUTTON)
        self._find_button.clicked.connect(self._find_next)
        self._find_button.hide()
        editor_controls.addWidget(self._find_button)
        self._close_find_button = QPushButton("×")
        self._close_find_button.setToolTip("Close search")
        self._close_find_button.setStyleSheet(_BUTTON)
        self._close_find_button.clicked.connect(self._close_find_bar)
        self._close_find_button.hide()
        editor_controls.addWidget(self._close_find_button)
        self._zoom_label = QLabel("10 pt")
        self._zoom_label.setStyleSheet(f"color:{_IDE_MUTED};padding:4px")
        editor_layout.addLayout(editor_controls)
        self._code_editor = CodeEditor()
        self._attach_editor_context_menu(self._code_editor)
        self._syntax_highlighter = _CodeHighlighter(self._code_editor.document())
        self._code_editor.setReadOnly(True)
        self._editor_tabs = QTabWidget()
        self._editor_tabs.setTabsClosable(True)
        self._editor_tabs.tabCloseRequested.connect(self._close_editor_tab)
        self._editor_tabs.addTab(self._code_editor, "NO FILE")
        self._editor_tabs.currentChanged.connect(self._editor_tab_changed)
        self._editor_sessions = {}
        self._split_editor_tabs = QTabWidget()
        self._split_editor_tabs.setTabsClosable(True)
        self._split_editor_tabs.tabCloseRequested.connect(self._close_split_editor_tab)
        self._split_editor_tabs.currentChanged.connect(self._split_editor_tab_changed)
        self._split_editor_tabs.hide()
        self._editor_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._editor_splitter.setChildrenCollapsible(False)
        self._editor_splitter.addWidget(self._editor_tabs)
        self._editor_splitter.addWidget(self._split_editor_tabs)
        editor_layout.addWidget(self._editor_splitter, 1)
        self._editor_status = QLabel("READ ONLY UNTIL A PROJECT FILE IS OPEN")
        self._editor_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        self._editor_path = None
        self._editor_newline = "\n"
        self._editor_bom = False
        self._editor_dirty = False
        self._cursor_status = QLabel("Ln 1, Col 1")
        self._cursor_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        editor_status_bar = QHBoxLayout()
        editor_status_bar.addWidget(self._editor_status, 1)
        editor_status_bar.addWidget(self._cursor_status)
        editor_status_bar.addWidget(self._zoom_label)
        editor_layout.addLayout(editor_status_bar)
        diagnostics_row = QHBoxLayout()
        self._diagnostics_title = QLabel("PYTHON PROBLEMS")
        diagnostics_row.addWidget(self._diagnostics_title)
        self._diagnostics_status = QLabel("Not checked")
        self._diagnostics_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        diagnostics_row.addWidget(self._diagnostics_status, 1)
        self._check_python_button = QPushButton("Check Python")
        self._check_python_button.setStyleSheet(_BUTTON)
        self._check_python_button.clicked.connect(self._check_python_project)
        diagnostics_row.addWidget(self._check_python_button)
        self._diagnostics_title.hide()
        self._diagnostics_status.hide()
        self._check_python_button.hide()
        editor_layout.addLayout(diagnostics_row)
        self._problems = QTreeWidget()
        self._problems.setColumnCount(3)
        self._problems.setHeaderLabels(["File", "Line", "Problem"])
        self._problems.setMaximumHeight(145)
        self._problems.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:3px}}")
        self._problems.itemDoubleClicked.connect(self._open_diagnostic)
        self._problems.hide()
        editor_layout.addWidget(self._problems)
        self._save_shortcut = QShortcut(QKeySequence("Ctrl+S"), self)
        self._save_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._save_shortcut.activated.connect(self._save_editor_file)
        self._find_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self._find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._find_shortcut.activated.connect(self._focus_find)
        self._replace_shortcut = QShortcut(QKeySequence("Ctrl+H"), self)
        self._replace_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._replace_shortcut.activated.connect(self._focus_replace)
        self._find_close_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._find_close_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._find_close_shortcut.activated.connect(self._close_find_bar)
        self._command_palette_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
        self._command_palette_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._command_palette_shortcut.activated.connect(self._show_command_palette)
        self._project_search_shortcut = QShortcut(QKeySequence("Ctrl+Shift+F"), self)
        self._project_search_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._project_search_shortcut.activated.connect(self._focus_project_search)
        self._symbol_shortcut = QShortcut(QKeySequence("Ctrl+Shift+O"), self)
        self._symbol_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._symbol_shortcut.activated.connect(self._go_to_symbol)
        self._workspace_tabs.addTab(editor_page, "CODE EDITOR")

        changes_page = QWidget()
        changes_layout = QVBoxLayout(changes_page)
        checkpoint_row = QHBoxLayout()
        checkpoint_row.addWidget(QLabel("CHECKPOINT"))
        self._checkpoint_combo = QComboBox()
        self._checkpoint_combo.addItem("No checkpoints", "")
        self._checkpoint_combo.currentIndexChanged.connect(self._refresh_checkpoint_changes)
        checkpoint_row.addWidget(self._checkpoint_combo, 1)
        self._refresh_checkpoints_button = QPushButton("Refresh")
        self._refresh_checkpoints_button.setStyleSheet(_BUTTON)
        self._refresh_checkpoints_button.clicked.connect(
            lambda: self._refresh_checkpoints(select_latest=False))
        checkpoint_row.addWidget(self._refresh_checkpoints_button)
        changes_layout.addLayout(checkpoint_row)
        self._change_tree = QTreeWidget()
        self._change_tree.setColumnCount(3)
        self._change_tree.setHeaderLabels(["FILE", "CHANGE", "REVIEW"])
        self._change_tree.setColumnWidth(0, 300)
        self._change_tree.currentItemChanged.connect(self._show_change_diff)
        self._change_tree.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:5px}}")
        changes_layout.addWidget(self._change_tree, 1)
        self._diff_view = QPlainTextEdit()
        self._diff_view.setReadOnly(True)
        self._diff_view.setFont(mono_font(9))
        self._diff_view.setPlaceholderText("Select a changed file to inspect its diff.")
        self._diff_view.setStyleSheet(f"QPlainTextEdit{{background:{C.BG};color:{C.TEXT};border:1px solid {C.BORDER};padding:6px}}")
        changes_layout.addWidget(self._diff_view, 1)
        review_row = QHBoxLayout()
        review_row.addStretch(1)
        self._mark_reviewed_button = QPushButton("Mark Reviewed")
        self._mark_reviewed_button.setStyleSheet(_BUTTON)
        self._mark_reviewed_button.clicked.connect(self._mark_selected_reviewed)
        review_row.addWidget(self._mark_reviewed_button)
        self._restore_changes_button = QPushButton("Restore Selected")
        self._restore_changes_button.setStyleSheet(_BUTTON)
        self._restore_changes_button.clicked.connect(self._restore_selected_changes)
        review_row.addWidget(self._restore_changes_button)
        changes_layout.addLayout(review_row)
        self._workspace_tabs.addTab(changes_page, "CHANGES / REVIEW")

        plan_page = QWidget()
        plan_layout = QVBoxLayout(plan_page)
        plan_bar = QHBoxLayout()
        plan_bar.addWidget(QLabel("WORK MODE"))
        self._work_mode_combo = QComboBox()
        self._work_mode_combo.addItems(["Plan", "Build", "Review", "Auto · locked"])
        self._work_mode_combo.model().item(3).setEnabled(False)
        self._work_mode_combo.setCurrentText("Plan")
        self._work_mode_combo.currentTextChanged.connect(self._work_mode_changed)
        plan_bar.addWidget(self._work_mode_combo)
        plan_bar.addWidget(QLabel("SAVED PLANS"))
        self._saved_plan_combo = QComboBox()
        self._saved_plan_combo.currentIndexChanged.connect(self._load_saved_plan)
        plan_bar.addWidget(self._saved_plan_combo, 1)
        self._refresh_plans_button = QPushButton("Refresh")
        self._refresh_plans_button.setStyleSheet(_BUTTON)
        self._refresh_plans_button.clicked.connect(self._refresh_saved_plans)
        plan_bar.addWidget(self._refresh_plans_button)
        plan_layout.addLayout(plan_bar)

        plan_scroll = QScrollArea()
        plan_scroll.setWidgetResizable(True)
        plan_scroll.setFrameShape(QFrame.Shape.NoFrame)
        form_host = QWidget()
        plan_form = QVBoxLayout(form_host)
        self._plan_goal = QLineEdit()
        self._plan_goal.setPlaceholderText("What should the project do?")
        self._plan_users = QLineEdit()
        self._plan_users.setPlaceholderText("Who will use it? (optional)")
        self._plan_platform = QComboBox()
        self._plan_platform.addItems(["Choose a platform…", "Web app", "Desktop app",
                                      "Mobile app", "API / service", "Game", "Other"])
        batch_one = QGroupBox("BATCH 1 · PRODUCT")
        batch_one_form = QFormLayout(batch_one)
        batch_one_form.addRow("Goal *", self._plan_goal)
        batch_one_form.addRow("Users", self._plan_users)
        batch_one_form.addRow("Platform *", self._plan_platform)
        plan_form.addWidget(batch_one)

        self._plan_features = QPlainTextEdit()
        self._plan_features.setMaximumHeight(72)
        self._plan_features.setPlaceholderText("List the key features or workflows. *")
        self._plan_auth = QComboBox()
        self._plan_auth.addItems(["No authentication (assumed)", "Email/password",
                                  "OAuth / SSO", "API key", "Needs discussion"])
        self._plan_database = QComboBox()
        self._plan_database.addItems(["Use existing / none (assumed)", "SQLite",
                                      "PostgreSQL", "MySQL", "MongoDB", "Needs discussion"])
        batch_two = QGroupBox("BATCH 2 · FUNCTIONAL SCOPE")
        batch_two_form = QFormLayout(batch_two)
        batch_two_form.addRow("Features *", self._plan_features)
        batch_two_form.addRow("Authentication", self._plan_auth)
        batch_two_form.addRow("Database", self._plan_database)
        plan_form.addWidget(batch_two)

        self._plan_stack = QLineEdit("Keep the selected project's stack (assumed)")
        self._plan_design = QComboBox()
        self._plan_design.addItems(["JARVIS dark dashboard (assumed)", "Minimal",
                                    "Dashboard", "Material", "Other"])
        self._plan_deploy = QComboBox()
        self._plan_deploy.addItems(["Local development (assumed)", "Vercel", "Netlify",
                                    "Render", "Docker", "Other / undecided"])
        self._plan_deadline = QLineEdit("No fixed deadline (assumed)")
        self._plan_budget = QLineEdit("No paid services assumed")
        batch_three = QGroupBox("BATCH 3 · TECHNICAL / DESIGN / DELIVERY")
        batch_three_form = QFormLayout(batch_three)
        batch_three_form.addRow("Stack", self._plan_stack)
        batch_three_form.addRow("Design", self._plan_design)
        batch_three_form.addRow("Deployment", self._plan_deploy)
        batch_three_form.addRow("Deadline", self._plan_deadline)
        batch_three_form.addRow("Budget", self._plan_budget)
        plan_form.addWidget(batch_three)
        plan_scroll.setWidget(form_host)
        plan_layout.addWidget(plan_scroll, 2)

        plan_layout.addWidget(QLabel("REQUIREMENTS & IMPLEMENTATION PLAN · EDIT BEFORE APPROVAL"))
        self._plan_content = QPlainTextEdit()
        self._plan_content.setPlaceholderText(
            "Generate a draft or write the Requirements and Implementation Plan here. "
            "Building remains locked until you approve this document.")
        self._plan_content.textChanged.connect(self._plan_content_changed)
        plan_layout.addWidget(self._plan_content, 3)
        self._plan_status = QLabel("PLAN MODE · project changes are blocked")
        self._plan_status.setStyleSheet(f"color:{C.ACC2};padding:4px")
        plan_layout.addWidget(self._plan_status)
        self._plan_task_summary = QLabel("Tasks appear when the plan includes an Implementation Plan list.")
        self._plan_task_summary.setStyleSheet(f"color:{C.TEXT_DIM};padding:3px")
        plan_layout.addWidget(self._plan_task_summary)
        self._plan_tasks = QTreeWidget()
        self._plan_tasks.setColumnCount(3)
        self._plan_tasks.setHeaderLabels(["IMPLEMENTATION TASK", "STATUS", "FILES"])
        self._plan_tasks.setMaximumHeight(155)
        self._plan_tasks.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:3px}}")
        self._task_board_loading = False
        plan_layout.addWidget(self._plan_tasks)
        plan_actions = QHBoxLayout()
        self._generate_plan_button = QPushButton("Generate Plan")
        self._generate_plan_button.setStyleSheet(_BUTTON)
        self._generate_plan_button.clicked.connect(self._generate_plan)
        plan_actions.addWidget(self._generate_plan_button)
        self._save_plan_button = QPushButton("Save Draft")
        self._save_plan_button.setStyleSheet(_BUTTON)
        self._save_plan_button.clicked.connect(self._save_plan_draft)
        plan_actions.addWidget(self._save_plan_button)
        self._approve_plan_button = QPushButton("Approve & Build")
        self._approve_plan_button.setStyleSheet(_BUTTON)
        self._approve_plan_button.clicked.connect(self._approve_and_build)
        plan_actions.addWidget(self._approve_plan_button)
        plan_layout.addLayout(plan_actions)
        self._workspace_tabs.addTab(plan_page, "PLAN / APPROVAL")

        feed_page = QWidget()
        feed_layout = QVBoxLayout(feed_page)
        feed_row = QHBoxLayout()
        feed_row.addWidget(QLabel("DEVELOPER SESSION"))
        self._session_picker = QComboBox()
        self._session_picker.currentIndexChanged.connect(self._refresh_session_feed)
        feed_row.addWidget(self._session_picker, 1)
        self._session_search = QLineEdit()
        self._session_search.setPlaceholderText("Filter this session…")
        self._session_search.textChanged.connect(self._filter_session_feed)
        feed_row.addWidget(self._session_search, 1)
        self._session_export_button = QPushButton("Export JSON")
        self._session_export_button.setStyleSheet(_BUTTON)
        self._session_export_button.clicked.connect(self._export_session_feed)
        feed_row.addWidget(self._session_export_button)
        feed_layout.addLayout(feed_row)
        replay_row = QHBoxLayout()
        self._session_replay_status = QLabel("Replay is read-only and uses redacted event metadata")
        self._session_replay_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        replay_row.addWidget(self._session_replay_status, 1)
        self._session_replay_previous = QPushButton("◀ Previous")
        self._session_replay_previous.setStyleSheet(_BUTTON)
        self._session_replay_previous.clicked.connect(lambda: self._step_session_replay(-1))
        replay_row.addWidget(self._session_replay_previous)
        self._session_replay_next = QPushButton("Next ▶")
        self._session_replay_next.setStyleSheet(_BUTTON)
        self._session_replay_next.clicked.connect(lambda: self._step_session_replay(1))
        replay_row.addWidget(self._session_replay_next)
        feed_layout.addLayout(replay_row)
        self._session_replay_index = -1
        self._session_feed_status = QLabel("Choose a project to load its local session history.")
        self._session_feed_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        feed_layout.addWidget(self._session_feed_status)
        self._session_feed = QTreeWidget()
        self._session_feed.setColumnCount(3)
        self._session_feed.setHeaderLabels(["TIME", "EVENT", "SAFE DETAILS"])
        self._session_feed.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:4px}}")
        feed_layout.addWidget(self._session_feed, 1)
        self._workspace_tabs.addTab(feed_page, "SESSION FEED")

        policy_page = QWidget()
        policy_layout = QVBoxLayout(policy_page)
        policy_layout.addWidget(QLabel("PROJECT TOOL PERMISSIONS"))
        policy_note = QLabel(
            "Allow still requires project trust and an approved Build plan. "
            "Project runs always show an exact-command approval. Ask fails closed when no interactive approval bridge is available.")
        policy_note.setWordWrap(True)
        policy_note.setStyleSheet(f"color:{C.TEXT_DIM};padding:6px")
        policy_layout.addWidget(policy_note)
        self._policy_status = QLabel("Select a project to view its policy.")
        self._policy_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        policy_layout.addWidget(self._policy_status)
        self._policy_controls = {}
        policy_scroll = QScrollArea()
        policy_scroll.setWidgetResizable(True)
        policy_scroll.setFrameShape(QFrame.Shape.NoFrame)
        policy_host = QWidget()
        self._policy_form = QFormLayout(policy_host)
        from core.developer.policies import RULES as _POLICY_RULES
        for tool_name, (_default, description) in _POLICY_RULES.items():
            control = QComboBox()
            for mode, label in (("allow", "Always Allow"), ("ask", "Ask Each Time"),
                                ("deny", "Deny")):
                control.addItem(label, mode)
            control.currentIndexChanged.connect(
                lambda _index, name=tool_name, combo=control:
                self._save_tool_policy(name, str(combo.currentData())))
            control.setToolTip(description)
            self._policy_controls[tool_name] = control
            self._policy_form.addRow(tool_name, control)
        policy_scroll.setWidget(policy_host)
        policy_layout.addWidget(policy_scroll, 1)
        self._workspace_tabs.addTab(policy_page, "PERMISSIONS")

        search_page = QWidget()
        search_layout = QVBoxLayout(search_page)
        search_layout.addWidget(QLabel("⌕  SEARCH PROJECT FILES"))
        search_row = QHBoxLayout()
        self._project_search_input = QLineEdit()
        self._project_search_input.setPlaceholderText(
            "Search text across project files (minimum 2 characters)")
        self._project_search_input.returnPressed.connect(self._search_project)
        search_row.addWidget(self._project_search_input, 1)
        self._project_search_button = QPushButton("Search")
        self._project_search_button.setStyleSheet(_BUTTON)
        self._project_search_button.clicked.connect(self._search_project)
        search_row.addWidget(self._project_search_button)
        search_layout.addLayout(search_row)
        self._project_search_status = QLabel(
            "Search is bounded and excludes credentials, databases, and generated folders.")
        self._project_search_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        search_layout.addWidget(self._project_search_status)
        self._project_search_results = QTreeWidget()
        self._project_search_results.setColumnCount(3)
        self._project_search_results.setHeaderLabels(["FILE", "LINE", "MATCH"])
        self._project_search_results.setColumnWidth(0, 260)
        self._project_search_results.setStyleSheet(
            f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:4px}}")
        self._project_search_results.itemDoubleClicked.connect(
            self._open_project_search_result)
        search_layout.addWidget(self._project_search_results, 1)
        self._workspace_tabs.addTab(search_page, "SEARCH")
        self._search_generation = 0
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(350)
        self._search_debounce.timeout.connect(self._search_project)
        self._project_search_input.textChanged.connect(
            lambda _text: self._search_debounce.start())

        source_control_page = QWidget()
        self._source_control_page = source_control_page
        source_control_layout = QVBoxLayout(source_control_page)
        source_control_header = QHBoxLayout()
        source_control_header.addWidget(QLabel("⑂  SOURCE CONTROL"))
        self._source_control_branch = QLabel("No repository loaded")
        self._source_control_branch.setStyleSheet(f"color:{C.TEXT_MED};padding:4px")
        source_control_header.addWidget(self._source_control_branch, 1)
        self._source_control_refresh = QPushButton("Refresh")
        self._source_control_refresh.setStyleSheet(_BUTTON)
        self._source_control_refresh.clicked.connect(self._refresh_source_control)
        source_control_header.addWidget(self._source_control_refresh)
        source_control_layout.addLayout(source_control_header)
        self._source_control_tree = QTreeWidget()
        self._source_control_tree.setColumnCount(2)
        self._source_control_tree.setHeaderLabels(["STATUS", "FILE"])
        self._source_control_tree.setColumnWidth(0, 72)
        self._source_control_tree.currentItemChanged.connect(
            self._load_source_control_diff)
        self._source_control_tree.itemDoubleClicked.connect(
            self._open_source_control_file)
        self._source_control_tree.setStyleSheet(
            f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:4px}}")
        source_control_layout.addWidget(self._source_control_tree, 1)
        self._source_control_diff = QPlainTextEdit()
        self._source_control_diff.setReadOnly(True)
        self._source_control_diff.setFont(mono_font(9))
        self._source_control_diff.setPlaceholderText(
            "Select a changed file to inspect its Git diff.")
        self._source_control_diff.setMaximumHeight(230)
        self._source_control_diff.setStyleSheet(
            f"QPlainTextEdit{{background:{C.BG};color:{C.TEXT};border:1px solid {C.BORDER};padding:6px}}")
        source_control_layout.addWidget(self._source_control_diff)
        source_control_actions = QHBoxLayout()
        self._git_stage_button = QPushButton("Stage Selected")
        self._git_stage_button.setStyleSheet(_BUTTON)
        self._git_stage_button.clicked.connect(lambda: self._source_control_action("stage"))
        source_control_actions.addWidget(self._git_stage_button)
        self._git_unstage_button = QPushButton("Unstage Selected")
        self._git_unstage_button.setStyleSheet(_BUTTON)
        self._git_unstage_button.clicked.connect(lambda: self._source_control_action("unstage"))
        source_control_actions.addWidget(self._git_unstage_button)
        self._git_commit_button = QPushButton("Commit Staged…")
        self._git_commit_button.setStyleSheet(_BUTTON)
        self._git_commit_button.clicked.connect(lambda: self._source_control_action("commit"))
        source_control_actions.addWidget(self._git_commit_button)
        source_control_layout.addLayout(source_control_actions)
        self._workspace_tabs.addTab(source_control_page, "SOURCE CONTROL")
        self._source_control_cache = {}
        self._source_control_busy = False

        self._workspace_tabs.currentChanged.connect(self._workspace_tab_changed)
        self._session_feed_timer = QTimer(self)
        self._session_feed_timer.setSingleShot(True)
        self._session_feed_timer.setInterval(250)
        self._session_feed_timer.timeout.connect(self._refresh_session_feed)
        center_layout.addWidget(self._workspace_tabs, 1)

        right = self._panel("AI ASSISTANT")
        self._assistant_panel = right
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 8, 8, 8)
        assistant_header = QHBoxLayout()
        self._assistant_reactor = _ReactorCore()
        self._assistant_reactor.setMinimumSize(120, 90)
        self._assistant_reactor.setMaximumHeight(128)
        self._assistant_reactor.start_animation()
        assistant_header.addWidget(self._assistant_reactor, 1)
        assistant_state = QVBoxLayout()
        self._mode = QLabel("● DEVELOPER MODE")
        self._mode.setStyleSheet("font-weight:600;color:#89d185")
        self._assistant_voice_status = QLabel("MICROPHONE MUTED")
        self._assistant_voice_status.setStyleSheet(f"color:{_IDE_MUTED};font-size:10px")
        assistant_state.addWidget(self._mode)
        assistant_state.addWidget(self._assistant_voice_status)
        assistant_state.addStretch(1)
        assistant_header.addLayout(assistant_state, 1)
        right_layout.addLayout(assistant_header)
        self._chat = QTreeWidget()
        self._chat.setHeaderHidden(True)
        self._chat.setStyleSheet(f"QTreeWidget{{{_PANEL}}} QTreeWidget::item{{padding:7px}}")
        self._chat.addTopLevelItem(QTreeWidgetItem(["JARVIS: Developer workspace ready. Open a project folder, then ask me to analyze, plan, debug, or improve it."]))
        right_layout.addWidget(self._chat, 1)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Ask about this project…")
        self._input.returnPressed.connect(self._send_input)
        self._input.setStyleSheet(f"QLineEdit{{{_PANEL} padding:9px}}")
        right_layout.addWidget(self._input)
        self._stop_agent_button = QPushButton("■  Stop Coding Agent")
        self._stop_agent_button.setStyleSheet(_BUTTON)
        self._stop_agent_button.setEnabled(False)
        self._stop_agent_button.clicked.connect(self._stop_agent_job)
        right_layout.addWidget(self._stop_agent_button)
        send = QPushButton("Send to JARVIS  ➤")
        send.setStyleSheet(_BUTTON)
        send.clicked.connect(self._send_input)
        right_layout.addWidget(send)
        agent_row = QGridLayout()
        agent_specs = (("Analyze", "developer_analyst", "Explain the selected source file and its role in the project."),
                       ("Review", "code_reviewer", "Review the selected source file for actionable bugs or risks."),
                       ("Plan Tests", "test_planner", "Create a focused verification plan for the selected source file."),
                       ("Debug", "developer_debugger", "Diagnose the selected source file using the error details I provide."))
        for index, (caption, agent, request) in enumerate(agent_specs):
            agent_button = QPushButton(caption)
            agent_button.setStyleSheet(_BUTTON)
            agent_button.clicked.connect(
                lambda _checked=False, name=agent, text=request: self._ask_agent(name, text))
            agent_row.addWidget(agent_button, index // 2, index % 2)
        right_layout.addLayout(agent_row)

        center_stack = QSplitter(Qt.Orientation.Vertical)
        center_stack.setChildrenCollapsible(False)
        center_stack.setHandleWidth(5)
        center_stack.addWidget(center)
        self._center_stack = center_stack
        body.addWidget(left)
        body.addWidget(center_stack)
        body.addWidget(right)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 2)
        body.setStretchFactor(2, 6)
        body.setStretchFactor(3, 3)
        body.setSizes([48, 240, 850, 340])
        outer.addWidget(body, 1)

        terminal = self._panel("⌁  ACTIVITY / TERMINAL")
        self._terminal_panel = terminal
        terminal.setMinimumHeight(120)
        terminal_layout = QVBoxLayout(terminal)
        terminal_layout.setContentsMargins(10, 8, 10, 8)
        command_row = QHBoxLayout()
        self._run_command = QLineEdit()
        self._run_command.setPlaceholderText("Select a project to suggest a command; edit it before running")
        self._run_command.setStyleSheet(f"QLineEdit{{{_PANEL}padding:7px}}")
        command_row.addWidget(self._run_command, 1)
        self._run_command_history = []
        self._run_command_history_index = 0
        self._history_up_shortcut = QShortcut(QKeySequence("Ctrl+Up"), self._run_command)
        self._history_up_shortcut.activated.connect(
            lambda: self._cycle_command_history(-1))
        self._history_down_shortcut = QShortcut(QKeySequence("Ctrl+Down"), self._run_command)
        self._history_down_shortcut.activated.connect(
            lambda: self._cycle_command_history(1))
        self._run_button = QPushButton("▶  Run")
        self._run_button.setStyleSheet(_BUTTON)
        self._run_button.clicked.connect(self._request_project_run)
        command_row.addWidget(self._run_button)
        self._stop_button = QPushButton("■  Stop")
        self._stop_button.setStyleSheet(_BUTTON)
        self._stop_button.setEnabled(False)
        self._stop_button.clicked.connect(self._stop_project_process)
        command_row.addWidget(self._stop_button)
        self._restart_button = QPushButton("↻  Restart")
        self._restart_button.setStyleSheet(_BUTTON)
        self._restart_button.setEnabled(False)
        self._restart_button.clicked.connect(self._request_project_run)
        command_row.addWidget(self._restart_button)
        self._process_status = QLabel("NO PROJECT PROCESS")
        self._process_status.setMinimumWidth(125)
        self._process_status.setStyleSheet(f"color:{C.TEXT_DIM}")
        command_row.addWidget(self._process_status)
        self._preview_url = ""
        self._preview_button = QPushButton("Open Preview")
        self._preview_button.setStyleSheet(_BUTTON)
        self._preview_button.setEnabled(False)
        self._preview_button.clicked.connect(self._open_local_preview)
        command_row.addWidget(self._preview_button)
        self._new_terminal_button = QPushButton("＋ Terminal")
        self._new_terminal_button.setStyleSheet(_BUTTON)
        self._new_terminal_button.clicked.connect(self._new_terminal_session)
        command_row.addWidget(self._new_terminal_button)
        terminal_layout.addLayout(command_row)
        self._terminal_tabs = QTabWidget()
        self._terminal_tabs.setTabsClosable(True)
        self._terminal_tabs.tabCloseRequested.connect(self._close_terminal_session)
        self._terminal_tabs.currentChanged.connect(self._select_terminal_session)
        terminal_layout.addWidget(self._terminal_tabs)
        terminal_input_row = QHBoxLayout()
        self._terminal_input = QLineEdit()
        self._terminal_input.setPlaceholderText(
            "Send a line to the selected process stdin; input is not echoed into the log")
        self._terminal_input.returnPressed.connect(self._send_terminal_input)
        terminal_input_row.addWidget(self._terminal_input, 1)
        self._terminal_input_button = QPushButton("Send")
        self._terminal_input_button.setStyleSheet(_BUTTON)
        self._terminal_input_button.clicked.connect(self._send_terminal_input)
        terminal_input_row.addWidget(self._terminal_input_button)
        self._terminal_input_button.hide()
        terminal_layout.addLayout(terminal_input_row)
        self._center_stack.addWidget(terminal)
        self._center_stack.setStretchFactor(0, 7)
        self._center_stack.setStretchFactor(1, 3)
        self._center_stack.setSizes([650, 250])
        self._workspace_tabs.setCurrentIndex(1)
        self._navigate_workspace("CODE EDITOR")

        self._terminal_sessions = {}
        self._active_terminal_id = ""
        self._next_terminal_session_number = 1
        self._process_run_started = {}
        self._register_terminal_session(
            "Terminal 1", "Developer activity and approved project process output will appear here.")
        self._process_started_at = None
        self._process_run_count = 0
        self._process_success_count = 0
        self._process_last_duration = 0.0
        self._run_command.textChanged.connect(self._update_run_controls)
        self._update_run_controls()
        self._emit_developer_event("session.started", surface="developer_dashboard")

        self._refresh_policy_controls()

    @staticmethod
    def _panel(title: str) -> QFrame:
        panel = QFrame()
        panel.setStyleSheet(f"QFrame{{{_PANEL}}}")
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setProperty("title", title)
        return panel

    def _navigate_workspace(self, tab_name: str):
        if tab_name == "AI ASSISTANT":
            visible = self._assistant_panel.isHidden()
            self._assistant_panel.setVisible(visible)
            if visible:
                self._assistant_reactor.start_animation()
            else:
                self._assistant_reactor.stop_animation()
        else:
            for index in range(self._workspace_tabs.count()):
                if self._workspace_tabs.tabText(index) == tab_name:
                    self._workspace_tabs.setCurrentIndex(index)
                    break
        for name, button in self._activity_buttons.items():
            button.setChecked(name == tab_name)

    def _show_ai_sidebar(self):
        self._assistant_panel.show()
        self._assistant_reactor.start_animation()
        for name, button in self._activity_buttons.items():
            button.setChecked(name == "AI ASSISTANT")

    def _toggle_problems_panel(self):
        visible = self._problems.isHidden()
        self._set_problems_panel_visible(visible)
        if visible:
            self._check_python_project()

    def _set_problems_panel_visible(self, visible: bool):
        for widget in (self._diagnostics_title, self._diagnostics_status,
                       self._check_python_button, self._problems):
            widget.setVisible(visible)

    def _focus_find(self):
        self._find_input.show()
        self._find_button.show()
        self._replace_input.hide()
        self._replace_button.hide()
        self._close_find_button.show()
        self._find_input.setFocus()
        self._find_input.selectAll()

    def _focus_replace(self):
        self._find_input.show()
        self._find_button.show()
        self._replace_input.show()
        self._replace_button.show()
        self._close_find_button.show()
        self._replace_input.setFocus()
        self._replace_input.selectAll()

    def _close_find_bar(self):
        for widget in (self._find_input, self._find_button, self._replace_input,
                       self._replace_button, self._close_find_button):
            widget.hide()
        if self._code_editor is not None:
            self._code_editor.setFocus()

    def _attach_editor_context_menu(self, editor):
        editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        editor.customContextMenuRequested.connect(
            lambda position, source=editor: self._show_editor_context_menu(source, position))

    def _show_editor_context_menu(self, editor, position):
        self._activate_editor(editor)
        standard = editor.createStandardContextMenu()
        standard.addSeparator()
        for label, callback in (
                ("Explain Selection", self._explain_selection),
                ("Edit Selection", self._edit_selection),
                ("Refactor Selection", self._refactor_selection),
                ("Add Tests for Selection", self._add_tests_for_selection)):
            standard.addAction(label, callback)
        standard.exec(editor.mapToGlobal(position))

    def _register_terminal_session(self, name: str, initial_text: str = ""):
        output = QPlainTextEdit()
        output.setPlainText(initial_text)
        output.setReadOnly(True)
        output.setMaximumBlockCount(500)
        output.setFont(mono_font(10))
        output.setStyleSheet(
            f"QPlainTextEdit{{color:{C.GREEN};background:{C.BG};padding:8px;border:0}}")
        runner = ProjectProcess(self)
        session_id = f"terminal-{self._next_terminal_session_number}"
        self._next_terminal_session_number += 1
        output.setProperty("terminal_session_id", session_id)
        self._terminal_sessions[session_id] = {
            "name": name, "output": output, "runner": runner, "status": "IDLE"}
        runner.output.connect(
            lambda stream, text, key=session_id, widget=output:
            self._handle_project_output(stream, text, widget, key))
        runner.status.connect(
            lambda status, key=session_id, process=runner:
            self._set_process_status(status, key, process))
        runner.completed.connect(
            lambda code, state, key=session_id, process=runner:
            self._project_process_completed(code, state, key, process))
        runner.error.connect(
            lambda message, key=session_id, widget=output:
            self._handle_process_error(message, key, widget))
        index = self._terminal_tabs.addTab(output, name)
        self._terminal_tabs.setCurrentIndex(index)
        return session_id

    def _new_terminal_session(self):
        number = len(self._terminal_sessions) + 1
        session_id = self._register_terminal_session(f"Terminal {number}")
        self.append_terminal(f"Opened {self._terminal_sessions[session_id]['name']}.")

    def _select_terminal_session(self, index: int):
        widget = self._terminal_tabs.widget(index)
        if widget is None:
            return
        session_id = str(widget.property("terminal_session_id") or "")
        session = self._terminal_sessions.get(session_id)
        if not session:
            return
        self._active_terminal_id = session_id
        self._terminal = session["output"]
        self._process_runner = session["runner"]
        self._process_status.setText(
            session["status"] if self._process_runner.is_running else "NO PROJECT PROCESS")
        self._update_run_controls()

    def _close_terminal_session(self, index: int):
        widget = self._terminal_tabs.widget(index)
        if widget is None:
            return
        session_id = str(widget.property("terminal_session_id") or "")
        session = self._terminal_sessions.get(session_id)
        if not session:
            return
        if session["runner"].is_running:
            QMessageBox.information(
                self, "Terminal is running",
                "Stop this terminal process before closing its session.")
            return
        if len(self._terminal_sessions) <= 1:
            self.append_terminal("Keep at least one terminal session open.")
            return
        runner = session["runner"]
        del self._terminal_sessions[session_id]
        self._terminal_tabs.removeTab(index)
        widget.deleteLater()
        runner.deleteLater()

    def _any_project_process_running(self) -> bool:
        return any(session["runner"].is_running
                   for session in self._terminal_sessions.values())

    def _emit_developer_event(self, event_type: str, **data):
        try:
            event = developer_events.emit(
                event_type, self._developer_session_id, self._project, **data)
            if self._workspace_tabs.currentIndex() == 4:
                self._session_feed_timer.start()
            return event
        except Exception as exc:
            self.append_terminal(f"Developer event could not be recorded: {exc}")
            return None

    def _refresh_session_feed(self, *_):
        if not hasattr(self, "_session_feed"):
            return
        user_selected = bool(_ and isinstance(_[0], int) and _[0] >= 0)
        if user_selected:
            self._session_replay_index = -1
        preferred_session = (self._session_picker.currentData() if user_selected
                             else self._developer_session_id)
        self._session_feed.clear()
        self._session_picker.blockSignals(True)
        self._session_picker.clear()
        selected_session = preferred_session or self._developer_session_id
        try:
            if not self._project:
                self._session_feed_status.setText("Choose a project to load its local session history.")
                self._session_picker.blockSignals(False)
                return
            sessions = developer_events.list_sessions(self._project)
            for session in sessions:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(session["updated"]))
                self._session_picker.addItem(
                    f"{stamp} · {session['events']} events · {session['session_id'][:8]}",
                    session["session_id"],
                )
            index = self._session_picker.findData(selected_session)
            self._session_picker.setCurrentIndex(index if index >= 0 else 0)
        except Exception as exc:
            self._session_feed_status.setText(f"Session history unavailable: {exc}")
            self._session_picker.blockSignals(False)
            return
        self._session_picker.blockSignals(False)
        session_id = str(self._session_picker.currentData() or selected_session)
        try:
            rows = developer_events.read_session_events(self._project, session_id)
            for row in rows[-500:]:
                when = time.strftime("%H:%M:%S", time.localtime(float(row["time"])))
                details = json.dumps(row.get("data", {}), ensure_ascii=False, sort_keys=True)
                item = QTreeWidgetItem([when, row["type"], details[:800]])
                item.setData(0, Qt.ItemDataRole.UserRole, row["event_id"])
                self._session_feed.addTopLevelItem(item)
            self._session_feed_status.setText(
                f"LOCAL HISTORY · {len(rows)} event(s) · raw chat, terminal output, and command text are excluded")
            self._filter_session_feed()
        except Exception as exc:
            self._session_feed_status.setText(f"Could not read this session: {exc}")

    def _refresh_policy_controls(self):
        if not hasattr(self, "_policy_controls"):
            return
        from core import developer_workspace
        trusted = bool(self._project and developer_workspace.current() == (self._project, True))
        try:
            from core.developer.policies import get_policy, RULES
            values = get_policy(self._project) if self._project else {}
            for tool_name, control in self._policy_controls.items():
                control.blockSignals(True)
                index = control.findData(values.get(tool_name, RULES[tool_name][0]))
                control.setCurrentIndex(max(0, index))
                control.setEnabled(trusted)
                control.blockSignals(False)
            self._policy_status.setText(
                "Trusted project · changes save to .jarvis/tool_policy.json"
                if trusted else "Trust this project to edit its permission policy. Defaults are shown read-only.")
        except Exception as exc:
            self._policy_status.setText(f"Could not load project policy: {exc}")

    def _save_tool_policy(self, tool_name: str, mode: str):
        from core import developer_workspace, audit
        if not self._project or developer_workspace.current() != (self._project, True):
            self._refresh_policy_controls()
            return
        try:
            from core.developer.policies import set_rule
            set_rule(self._project, tool_name, mode)
            audit.record("developer_tool_policy", {"project": self._project,
                         "tool": tool_name, "policy": mode},
                         "reversible_write", "user", "saved")
            self._emit_developer_event("policy.updated", tool=tool_name, policy=mode)
            self._policy_status.setText(f"Saved {tool_name}: {mode.upper()}")
        except Exception as exc:
            self._policy_status.setText(f"Could not save tool policy: {exc}")

    def _filter_session_feed(self, *_):
        if not hasattr(self, "_session_feed"):
            return
        query = self._session_search.text().strip().casefold()
        for index in range(self._session_feed.topLevelItemCount()):
            item = self._session_feed.topLevelItem(index)
            item.setHidden(bool(query) and not any(
                query in item.text(column).casefold() for column in range(3)))

    def _step_session_replay(self, delta: int):
        visible = [self._session_feed.topLevelItem(index)
                   for index in range(self._session_feed.topLevelItemCount())
                   if not self._session_feed.topLevelItem(index).isHidden()]
        if not visible:
            self._session_replay_index = -1
            self._session_replay_status.setText("No visible events to replay")
            return
        target = self._session_replay_index + int(delta)
        if target < 0 or target >= len(visible):
            self._session_replay_status.setText(
                "Beginning of filtered session" if target < 0 else "End of filtered session")
            return
        self._session_replay_index = target
        item = visible[target]
        self._session_feed.setCurrentItem(item)
        self._session_feed.scrollToItem(item)
        self._session_replay_status.setText(
            f"REPLAY · {target + 1}/{len(visible)} · {item.text(1)} · {item.text(0)}")

    def _export_session_feed(self):
        if not self._project or not self._session_picker.currentData():
            self.append_terminal("Choose a project session before exporting its history.")
            return
        session_id = str(self._session_picker.currentData())
        try:
            rows = developer_events.read_session_events(self._project, session_id)
            default = str(Path(self._project) / f"jarvis-session-{session_id[:8]}.json")
            target, _filter = QFileDialog.getSaveFileName(
                self, "Export developer session", default, "JSON files (*.json)")
            if not target:
                return
            Path(target).write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
            self.append_terminal(f"Exported {len(rows)} safe session events to {target}")
        except Exception as exc:
            self.append_terminal(f"Could not export developer session: {exc}")

    def _choose_project(self):
        selected = QFileDialog.getExistingDirectory(self, "Select project folder", self._project or str(Path.home()))
        if selected:
            self.set_project(selected)

    @staticmethod
    def _suggest_run_command(project: Path) -> str:
        """Suggest only a simple, direct entry-point command we can identify."""
        python = sys.executable
        for candidate in (project / ".venv" / "Scripts" / "python.exe",
                          project / "venv" / "Scripts" / "python.exe",
                          project / ".venv" / "bin" / "python",
                          project / "venv" / "bin" / "python"):
            if candidate.is_file():
                python = str(candidate)
                break
        for entry in ("main.py", "app.py"):
            if (project / entry).is_file():
                parts = [python, entry]
                return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)
        for entry in ("index.js", "server.js"):
            if (project / entry).is_file():
                parts = ["node", entry]
                return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)
        if (project / "index.html").is_file():
            parts = [sys.executable, "-m", "http.server", "8000"]
            return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)
        return ""

    def _update_run_controls(self):
        from core import developer_workspace
        trusted_here = developer_workspace.can_build(self._project)
        idle = not self._process_runner.is_running
        command_ready = bool(self._run_command.text().strip())
        can_run = bool(self._project and trusted_here and idle and command_ready)
        self._run_button.setEnabled(can_run)
        self._editor_run_action.setEnabled(can_run)
        self._restart_button.setEnabled(can_run)
        self._stop_button.setEnabled(not idle)
        self._update_editor_permissions()

    def _update_editor_permissions(self):
        from core import developer_workspace
        editable = bool(self._project and developer_workspace.can_build(self._project)
                        and not self._any_project_process_running())
        for editor in self._editor_sessions:
            editor.setReadOnly(not editable)
        if not self._editor_sessions:
            self._code_editor.setReadOnly(True)
        self._save_file_action.setEnabled(editable and self._editor_path is not None)
        self._reload_file_action.setEnabled(self._editor_path is not None)
        self._editor_run_action.setEnabled(editable and not self._any_project_process_running()
                                           and bool(self._run_command.text().strip()))

    def _work_mode_changed(self, label: str):
        from core import developer_workspace
        mode = str(label).split(" ·", 1)[0].lower()
        if mode == "auto":
            mode = "plan"
        if mode == "build":
            if not self._current_plan_id or self._current_plan_status not in {"approved", "building"}:
                self._set_work_mode_combo("plan")
                self._plan_status.setText("BUILD LOCKED · approve a saved plan first")
                return
        if self._any_editor_dirty() and mode != developer_workspace.work_mode():
            answer = QMessageBox.question(
                self, "Unsaved source changes",
                "Save your source changes before changing work mode?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                self._set_work_mode_combo(developer_workspace.work_mode())
                return
            dirty_editors = [editor for editor, state in self._editor_sessions.items()
                             if state["dirty"]]
            if answer == QMessageBox.StandardButton.Save:
                previous = self._editor_tabs.currentIndex()
                for editor in dirty_editors:
                    self._editor_tabs.setCurrentWidget(editor)
                    if not self._save_editor_file():
                        self._editor_tabs.setCurrentIndex(previous)
                        self._set_work_mode_combo(developer_workspace.work_mode())
                        return
                self._editor_tabs.setCurrentIndex(previous)
            elif answer == QMessageBox.StandardButton.Discard:
                self._discard_editor_changes(dirty_editors)
        if not developer_workspace.set_work_mode(mode, self._current_plan_id):
            self._set_work_mode_combo(developer_workspace.work_mode())
            self._plan_status.setText("This work mode is not available for the selected plan.")
            return
        self._update_editor_permissions()
        self._update_run_controls()
        self._plan_status.setText(
            f"{mode.upper()} MODE · " +
            ("approved plan active" if mode == "build" else "project changes are blocked"))

    def _set_work_mode_combo(self, mode: str):
        self._work_mode_combo.blockSignals(True)
        self._work_mode_combo.setCurrentText(str(mode).title())
        self._work_mode_combo.blockSignals(False)

    def _refresh_saved_plans(self, select_latest: bool = False):
        previous = self._current_plan_id
        self._saved_plan_combo.blockSignals(True)
        self._saved_plan_combo.clear()
        self._saved_plan_combo.addItem("New plan…", "")
        plans = []
        try:
            if self._project:
                from core.developer.plans import list_plans
                plans = list_plans(self._project)
            for plan in plans:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(plan["updated"]))
                self._saved_plan_combo.addItem(
                    f"{when} · {plan['status'].upper()} · {plan['id'][:8]}", plan["id"])
            index = -1 if select_latest else self._saved_plan_combo.findData(previous)
            self._saved_plan_combo.setCurrentIndex(index if index >= 0 else 0)
        except Exception as exc:
            self._saved_plan_combo.addItem(f"Could not load plans: {exc}", "")
        self._saved_plan_combo.blockSignals(False)
        if self._saved_plan_combo.currentData():
            self._load_saved_plan(self._saved_plan_combo.currentIndex())
        elif not previous:
            self._current_plan_id = ""
            self._current_plan_status = "draft"

    def _load_saved_plan(self, index: int):
        plan_id = self._saved_plan_combo.itemData(index)
        if not plan_id or not self._project:
            return
        try:
            from core.developer.plans import get_plan
            plan = get_plan(self._project, str(plan_id))
            self._current_plan_id = plan["id"]
            self._current_plan_status = plan["status"]
            self._plan_content.blockSignals(True)
            self._plan_content.setPlainText(plan["content"])
            self._plan_content.blockSignals(False)
            if plan["status"] in {"approved", "building"}:
                self._approved_plan_hash = hashlib.sha256(
                    plan["content"].encode("utf-8")).hexdigest()
                from core import developer_workspace
                developer_workspace.set_work_mode("build", plan["id"])
                self._set_work_mode_combo("build")
            else:
                from core import developer_workspace
                developer_workspace.set_work_mode("plan", plan["id"])
                self._set_work_mode_combo("plan")
            self._plan_status.setText(
                f"{plan['status'].upper()} · {plan['id']} · saved in .jarvis/plans/")
            self._refresh_task_board()
            self._update_run_controls()
        except Exception as exc:
            self._plan_status.setText(f"Could not open saved plan: {exc}")

    def _plan_content_changed(self):
        self._refresh_task_board()
        if self._current_plan_status not in {"approved", "building"}:
            return
        current_hash = hashlib.sha256(
            self._plan_content.toPlainText().encode("utf-8")).hexdigest()
        if current_hash != self._approved_plan_hash:
            if self._sequential_build is not None:
                self._stop_agent_job()
            from core import developer_workspace
            developer_workspace.set_work_mode("plan", self._current_plan_id)
            self._current_plan_status = "draft"
            self._set_work_mode_combo("plan")
            self._plan_status.setText("PLAN EDITED · approval revoked; approve again to build")
            self._update_run_controls()

    def _refresh_task_board(self):
        if not hasattr(self, "_plan_tasks"):
            return
        self._task_board_loading = True
        self._plan_tasks.clear()
        try:
            from core.developer.tasks import load_tasks
            plan_id = self._current_plan_id
            tasks = (load_tasks(self._project, plan_id, self._plan_content.toPlainText())
                     if self._project and plan_id else [])
            if not plan_id:
                from core.developer.tasks import parse_tasks
                tasks = parse_tasks(self._plan_content.toPlainText())
            status_text = {"todo": "TO DO", "in_progress": "IN PROGRESS",
                           "review": "NEEDS REVIEW", "done": "DONE", "blocked": "BLOCKED"}
            for task in tasks:
                files = ", ".join(task["files"])
                item = QTreeWidgetItem([task["title"], "", files])
                item.setData(0, Qt.ItemDataRole.UserRole, task["id"])
                combo = QComboBox()
                for value, label in status_text.items():
                    combo.addItem(label, value)
                combo.setCurrentIndex(max(0, combo.findData(task["status"])))
                combo.currentIndexChanged.connect(
                    lambda _index, task_id=task["id"], control=combo:
                    self._set_plan_task_status(task_id, str(control.currentData())))
                self._plan_tasks.addTopLevelItem(item)
                self._plan_tasks.setItemWidget(item, 1, combo)
            done = sum(task["status"] == "done" for task in tasks)
            self._plan_task_summary.setText(
                f"TASK CHECKLIST · {done}/{len(tasks)} marked done · status is tracked separately from agent verification"
                if tasks else "No implementation tasks parsed yet. Add numbered or bulleted tasks under ## Implementation Plan.")
        except Exception as exc:
            self._plan_task_summary.setText(f"Task checklist unavailable: {exc}")
        finally:
            self._task_board_loading = False

    def _set_plan_task_status(self, task_id: str, status: str):
        if self._task_board_loading or not self._project or not self._current_plan_id:
            return
        try:
            from core.developer.tasks import set_task_status
            set_task_status(self._project, self._current_plan_id,
                            self._plan_content.toPlainText(), task_id, status)
            self._emit_developer_event("task.updated", plan=self._current_plan_id,
                                       task=task_id, status=status)
            self._refresh_task_board()
        except Exception as exc:
            self._plan_task_summary.setText(f"Could not save task status: {exc}")

    def _save_sequential_task_status(self, task_id: str, status: str):
        from core.developer.tasks import set_task_status
        set_task_status(self._project, self._current_plan_id,
                        self._plan_content.toPlainText(), task_id, status)
        self._emit_developer_event("task.updated", plan=self._current_plan_id,
                                   task=task_id, status=status, source="sequential_build")
        self._refresh_task_board()

    def _start_sequential_build(self, plan_id: str):
        """Run approved plan tasks one at a time through the existing coding agent."""
        if not self._command_callback:
            self._plan_status.setText(
                "Plan approved. The JARVIS command channel is not connected, so no task was sent.")
            return
        if self._sequential_build is not None:
            self._plan_status.setText("A sequential task batch is already active.")
            return
        try:
            from actions.dev_agent import coding_job_state
            active_job = coding_job_state()
            if active_job and active_job.get("finished") is None:
                self._plan_status.setText(
                    "A coding-agent job is already active. Stop it before starting a plan batch.")
                return
            from core.developer.tasks import load_tasks
            tasks = load_tasks(self._project, plan_id, self._plan_content.toPlainText())
            pending = [task for task in tasks if task["status"] == "todo"]
            if not pending:
                self._plan_status.setText(
                    "No TODO tasks remain. Review agent changes and update checklist statuses before continuing.")
                return
            batch = pending[:_MAX_BUILD_TASKS]
            self._sequential_build = {
                "project": str(Path(self._project).resolve()),
                "plan_id": plan_id,
                "tasks": batch,
                "remaining_count": len(pending) - len(batch),
                "index": 0,
                "awaiting_since": None,
                "job_started": None,
                "handled_job_started": None,
            }
            self._dispatch_sequential_task()
        except Exception as exc:
            self._sequential_build = None
            self._plan_status.setText(f"Could not start sequential tasks: {exc}")

    def _dispatch_sequential_task(self):
        state = self._sequential_build
        if not state:
            return
        if (self._project != state["project"] or
                self._current_plan_id != state["plan_id"]):
            self._sequential_build = None
            self._sequential_wait_timer.stop()
            return
        from core import developer_workspace
        if not developer_workspace.can_build(self._project):
            self._sequential_build = None
            self._sequential_wait_timer.stop()
            self._plan_status.setText("Task sequence stopped because Build Mode approval is no longer valid.")
            return
        index = int(state["index"])
        if index >= len(state["tasks"]):
            remaining = int(state.get("remaining_count", 0))
            self._sequential_build = None
            self._stop_agent_button.setEnabled(False)
            self._plan_status.setText(
                f"Batch finished: {len(state['tasks'])} task(s) are in review. "
                + ("Press Approve & Build to start the next TODO batch." if remaining else
                   "Review each change, then mark verified checklist items DONE."))
            return
        task = state["tasks"][index]
        try:
            self._stop_agent_button.setEnabled(True)
            self._save_sequential_task_status(task["id"], "in_progress")
            state["awaiting_since"] = time.time()
            state["job_started"] = None
            state["handled_job_started"] = None
            self._plan_task_summary.setText(
                f"BUILD TASK {index + 1}/{len(state['tasks'])} · waiting for coding agent start")
            self.append_terminal(
                f"BUILD TASK {index + 1}/{len(state['tasks'])} · {task['title']}")
            self._ask(
                "Implement exactly one task from the approved Developer Mode plan. "
                "Do not start any later task. Keep all edits inside the selected project. "
                "Use the project coding agent so its checkpoint, static checks, and review diff are recorded. "
                "Do not install dependencies or run the project; tests follow the project approval policy. "
                "Report verification limits and leave this task for human review; never claim the checklist is done.\n\n"
                f"Approved plan: {state['plan_id']}\n"
                f"Task {index + 1}: {task['title']}\n"
                "When this task completes, JARVIS will send the next TODO task in order.")
            self._sequential_wait_timer.start()
        except Exception as exc:
            self._sequential_wait_timer.stop()
            self._sequential_build = None
            self._plan_status.setText(f"Could not dispatch the approved task: {exc}")

    def _sequential_task_start_timed_out(self):
        state = self._sequential_build
        if not state or state.get("job_started") is not None:
            return
        task = state["tasks"][state["index"]]
        try:
            self._save_sequential_task_status(task["id"], "blocked")
        except Exception:
            pass
        self._sequential_build = None
        self._stop_agent_button.setEnabled(False)
        self._plan_status.setText(
            "No coding-agent job started within three minutes. The task is BLOCKED; review the JARVIS reply and retry manually.")

    def _sync_sequential_build(self, job: dict) -> bool:
        state = self._sequential_build
        if not state or not isinstance(job, dict) or not job.get("path"):
            return False
        try:
            if Path(str(job["path"])).resolve() != Path(state["project"]).resolve():
                return False
            started = float(job.get("started") or 0)
            if started < float(state.get("awaiting_since") or float("inf")):
                return False
            if state.get("job_started") is None:
                state["job_started"] = started
                self._sequential_wait_timer.stop()
                index = int(state["index"])
                self._plan_task_summary.setText(
                    f"BUILD TASK {index + 1}/{len(state['tasks'])} · coding agent active")
            if job.get("finished") is None or state.get("handled_job_started") == started:
                return False
            state["handled_job_started"] = started
            task = state["tasks"][state["index"]]
            file_states = job.get("files") if isinstance(job.get("files"), dict) else {}
            changed = any(isinstance(info, dict) and info.get("state") == "done"
                          for info in file_states.values())
            clean = str(job.get("status", "")).casefold() == "done" and changed
            status = "review" if clean else "blocked"
            self._save_sequential_task_status(task["id"], status)
            self.append_terminal(
                f"BUILD TASK {state['index'] + 1}/{len(state['tasks'])} · "
                f"{status.upper()} · {job.get('status', 'unknown')} · inspect changes and checks")
            if not clean:
                self._sequential_build = None
                self._stop_agent_button.setEnabled(False)
                self._plan_status.setText(
                    f"Task {state['index'] + 1} is BLOCKED because the coding job did not finish cleanly. "
                    "Review its output and checkpoint before retrying.")
                return True
            state["index"] += 1
            state["awaiting_since"] = None
            state["job_started"] = None
            state["handled_job_started"] = None
            QTimer.singleShot(0, self._dispatch_sequential_task)
            return True
        except Exception as exc:
            self._sequential_wait_timer.stop()
            self._sequential_build = None
            self._plan_status.setText(f"Sequential task tracking stopped safely: {exc}")
            return True

    def sync_agent_task_activity(self, job: dict):
        """Reflect touched planned files as active/review work, never as verified."""
        self._record_agent_lifecycle(job)
        if self._sync_sequential_build(job):
            return
        if (not self._project or not self._current_plan_id or
                not isinstance(job, dict) or not job.get("path")):
            return
        try:
            project = Path(self._project).resolve()
            if Path(str(job["path"])).resolve() != project:
                return
            from core.developer.tasks import load_tasks, set_task_status
            tasks = load_tasks(self._project, self._current_plan_id,
                               self._plan_content.toPlainText())
            file_states = job.get("files") if isinstance(job.get("files"), dict) else {}
            changed = {str(path).replace("\\", "/").casefold(): value
                       for path, value in file_states.items() if isinstance(value, dict)}
            finished = bool(job.get("finished"))
            failed_job = str(job.get("status", "")).casefold() == "failed"
            updated = False
            for task in tasks:
                if task["status"] == "done":
                    continue
                related = [changed[file_name.replace("\\", "/").casefold()]
                           for file_name in task.get("files", [])
                           if file_name.replace("\\", "/").casefold() in changed]
                if not related:
                    continue
                if failed_job and finished:
                    status = "blocked"
                elif finished:
                    status = "review" if any(item.get("state") == "done"
                                              for item in related) else "blocked"
                elif any(item.get("state") in {"writing", "fixing"} for item in related):
                    status = "in_progress"
                elif any(item.get("state") == "done" for item in related):
                    status = "review"
                else:
                    continue
                if task["status"] == status:
                    continue
                set_task_status(self._project, self._current_plan_id,
                                self._plan_content.toPlainText(), task["id"], status)
                self._emit_developer_event("task.updated", plan=self._current_plan_id,
                                           task=task["id"], status=status, source="dev_agent")
                updated = True
            if updated:
                self._refresh_task_board()
                if finished:
                    self._plan_task_summary.setText(
                        "Agent file changes are ready for review; mark a task DONE only after you verify its acceptance criteria.")
        except Exception as exc:
            self.append_terminal(f"Could not sync agent task activity: {exc}")

    def _record_agent_lifecycle(self, job: dict):
        """Publish bounded job metrics without persisting prompts or source paths."""
        if not self._project or not isinstance(job, dict) or not job.get("path"):
            return
        try:
            if Path(str(job["path"])).resolve() != Path(self._project).resolve():
                return
            started = float(job.get("started") or 0)
            if started <= 0:
                return
            key = f"{Path(self._project).resolve()}:{started:.6f}"
            if key not in self._agent_event_started:
                self._agent_event_started.add(key)
                self._emit_developer_event("agent.started", kind=str(job.get("kind", "coding"))[:40])
            if job.get("finished") is None or key in self._agent_event_finished:
                return
            self._agent_event_finished.add(key)
            files = job.get("files") if isinstance(job.get("files"), dict) else {}
            changed = sum(1 for value in files.values()
                          if isinstance(value, dict) and value.get("state") == "done")
            duration = max(0.0, float(job["finished"]) - started)
            self._emit_developer_event(
                "agent.finished", status=str(job.get("status", "unknown"))[:40],
                duration_seconds=round(duration, 3), changed_files=changed)
            if len(self._agent_event_started) > 128:
                self._agent_event_started.clear()
                self._agent_event_started.add(key)
                self._agent_event_finished.intersection_update({key})
        except Exception as exc:
            self.append_terminal(f"Could not record coding-agent lifecycle: {exc}")

    def _generate_plan(self):
        if not self._project:
            self._plan_status.setText("Choose a project folder before drafting its plan.")
            return
        answers = {
            "Goal": self._plan_goal.text().strip(),
            "Users": self._plan_users.text().strip() or "Not specified (assume the project owner)",
            "Platform": self._plan_platform.currentText(),
            "Features": self._plan_features.toPlainText().strip(),
            "Authentication": self._plan_auth.currentText(),
            "Database": self._plan_database.currentText(),
            "Stack": self._plan_stack.text().strip(),
            "Design": self._plan_design.currentText(),
            "Deployment": self._plan_deploy.currentText(),
            "Deadline": self._plan_deadline.text().strip(),
            "Budget": self._plan_budget.text().strip(),
        }
        missing = [key for key in ("Goal", "Platform", "Features")
                   if not answers[key] or answers[key] == "Choose a platform…"]
        if missing:
            self._plan_status.setText("Answer only these missing items: " + ", ".join(missing))
            return
        from core import developer_workspace
        developer_workspace.set_work_mode("plan")
        self._set_work_mode_combo("plan")
        self._update_run_controls()
        prompt = (
            "Create a reviewable software requirements document and implementation plan. "
            "Do not write or change code. Use these headings exactly: # Project Plan, "
            "## Requirements, ## User Stories, ## Functional Requirements, "
            "## Non-Functional Requirements, ## Tech Stack, ## Data Model, "
            "## API List, ## Screens, ## Risks, ## Out of Scope, "
            "## Implementation Plan. Under Implementation Plan, give milestones and "
            "tasks; every task needs an estimate, likely files touched, and acceptance "
            "criteria. State assumptions explicitly and identify unresolved decisions.\n\n"
            f"Selected project folder: {self._project}\n"
            + "\n".join(f"{key}: {value}" for key, value in answers.items())
        )
        self._generate_plan_button.setEnabled(False)
        self._plan_status.setText("Generating a draft plan… no project files are being changed.")

        def work():
            try:
                from core import gemini
                result = gemini.text(prompt, tier=gemini.SMART)
                if not result or not str(result).strip():
                    raise RuntimeError("the selected model returned no plan")
                self.plan_result.emit(str(result).strip(), "")
            except Exception as exc:
                self.plan_result.emit("", f"Plan generation failed: {type(exc).__name__}: {exc}")

        threading.Thread(target=work, daemon=True, name="developer-plan-draft").start()

    def _apply_generated_plan(self, content: str, error: str):
        self._generate_plan_button.setEnabled(True)
        if error:
            self._plan_status.setText(error)
            return
        self._current_plan_id = ""
        self._current_plan_status = "draft"
        self._plan_content.setPlainText(content)
        from core import developer_workspace
        developer_workspace.set_work_mode("plan")
        self._set_work_mode_combo("plan")
        self._plan_status.setText("DRAFT GENERATED · edit it, then Save Draft or Approve & Build")

    def _save_plan_draft(self):
        content = self._plan_content.toPlainText().strip()
        if len(content) < 40:
            self._plan_status.setText("Write or generate a plan before saving a draft.")
            return
        try:
            if not self._project:
                raise ValueError("choose a project folder first")
            from core.developer.plans import save_plan
            plan = save_plan(self._project, content, "draft", self._current_plan_id)
            self._current_plan_id = plan["id"]
            self._current_plan_status = "draft"
            self._approved_plan_hash = ""
            from core import developer_workspace, audit
            developer_workspace.set_work_mode("plan", plan["id"])
            audit.record("developer_plan_save", {"project": self._project,
                         "plan": plan["id"]}, "reversible_write", "user", "draft saved")
            self._emit_developer_event("plan.updated", plan=plan["id"], status="draft")
            self._plan_status.setText(f"DRAFT SAVED · .jarvis/plans/{plan['id']}.md")
            self._set_work_mode_combo("plan")
            self._refresh_saved_plans()
            self._refresh_task_board()
        except Exception as exc:
            self._plan_status.setText(f"Could not save plan draft: {exc}")

    def _approve_and_build(self):
        content = self._plan_content.toPlainText().strip()
        low = content.lower()
        if (len(content) < 100 or "requirements" not in low or
                "implementation plan" not in low):
            self._plan_status.setText(
                "Add a Requirements section and an Implementation Plan with tasks before approval.")
            return
        if not self._project:
            self._plan_status.setText("Choose a project folder before approving a plan.")
            return
        from core.developer.tasks import parse_tasks
        if not parse_tasks(content):
            self._plan_status.setText(
                "Add at least one numbered or bulleted task under Implementation Plan before approval.")
            return
        from core import developer_workspace, audit
        selected, trusted = developer_workspace.current()
        if selected != self._project or not trusted:
            self._plan_status.setText("Trust this project before approving build access.")
            return
        try:
            from core.developer.plans import save_plan
            plan = save_plan(self._project, content, "approved", self._current_plan_id)
            if not developer_workspace.set_work_mode("build", plan["id"]):
                self._plan_status.setText("Could not activate the approved plan.")
                return
            self._current_plan_id = plan["id"]
            self._current_plan_status = "approved"
            self._approved_plan_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            audit.record("developer_plan_approval", {"project": self._project,
                         "plan": plan["id"]}, "reversible_write", "user", "approved")
            self._emit_developer_event("plan.approved", plan=plan["id"])
            self._set_work_mode_combo("build")
            self._plan_status.setText(
                f"APPROVED · Build Mode is active for plan {plan['id'][:8]}. "
                "Run commands still require their own approval.")
            self._refresh_saved_plans()
            self._update_run_controls()
            self._refresh_task_board()
            self._start_sequential_build(plan["id"])
        except Exception as exc:
            self._plan_status.setText(f"Could not approve plan: {exc}")

    def set_project(self, path: str):
        if self._sequential_build is not None:
            try:
                next_project = Path(path).expanduser().resolve(strict=True)
                active_project = Path(self._sequential_build["project"]).resolve()
            except (OSError, RuntimeError, TypeError, ValueError):
                next_project = active_project = None
            if next_project != active_project:
                QMessageBox.information(
                    self, "Task sequence active",
                    "Stop the active task sequence before switching project folders.")
                return
        if self._any_project_process_running():
            QMessageBox.information(
                self, "Project is running",
                "Stop all project terminal processes before switching project folders.",
            )
            return
        if self._any_editor_dirty() and not self._confirm_all_editor_changes():
            return
        try:
            project = Path(path).expanduser().resolve(strict=True)
            if not project.is_dir():
                raise ValueError("not a directory")
        except (OSError, RuntimeError, TypeError, ValueError):
            self.append_terminal("Could not open that project folder.")
            return
        self._project = str(project)
        self._search_generation += 1
        self._search_debounce.stop()
        self._project_search_results.clear()
        self._project_search_status.setText(
            "Search is bounded and excludes credentials, databases, and generated folders.")
        self._selected_file = ""
        self._preview_url = ""
        self._preview_button.setEnabled(False)
        self._preview_button.setToolTip("Start a local dev server to detect a preview URL.")
        self._current_plan_id = ""
        self._current_plan_status = "draft"
        self._approved_plan_hash = ""
        self._developer_session_id = developer_events.new_session_id()
        self._emit_developer_event("session.started", surface="developer_dashboard")
        self._emit_developer_event("project.selected", path=self._project)
        self._clear_editor()
        self._run_command.setText(self._suggest_run_command(project))
        self._process_status.setText("NO PROJECT PROCESS")
        self._process_status.setStyleSheet(f"color:{C.TEXT_DIM}")
        from core import developer_workspace
        developer_workspace.select(self._project)
        self._plan_content.blockSignals(True)
        self._plan_content.clear()
        self._plan_content.blockSignals(False)
        self._refresh_task_board()
        self._set_work_mode_combo("plan")
        self._plan_status.setText("PLAN MODE · project changes are blocked")
        for handler in (self._trust_project, self._revoke_trust):
            try:
                self._trust_button.clicked.disconnect(handler)
            except (TypeError, RuntimeError):
                pass
        self._trust_button.clicked.connect(self._trust_project)
        self._project_label.setText(str(project))
        self._trust.setText("◉  PROJECT SELECTED · NOT TRUSTED")
        self._trust.setStyleSheet(f"color:{C.ACC2}")
        self._trust_button.setText("Trust Project")
        self._trust_button.setEnabled(True)
        self._tree.clear()
        root = QTreeWidgetItem([project.name])
        root.setData(0, Qt.ItemDataRole.UserRole, str(project))
        root.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        self._tree.addTopLevelItem(root)
        root.addChild(QTreeWidgetItem(["Expand to load files…"]))
        root.setExpanded(True)
        self._update_run_controls()
        self._refresh_checkpoints()
        self._refresh_saved_plans()
        self._refresh_policy_controls()
        self.append_terminal(f"Project selected: {project}")
        self._refresh_git()

    def set_agent_status(self, status: str):
        text = str(status or "").lower()
        active = not any(word in text for word in
                         ("done", "failed", "cancelled", "finished", "nothing changed"))
        self._reactor_core.set_active(active)
        self._assistant_reactor.set_active(active)
        self._mode.setToolTip(f"Coding agent: {status}")

        if hasattr(self, "_stop_agent_button"):
            self._stop_agent_button.setEnabled(active and "cancelling" not in text)

    def set_listening_state(self, listening: bool):
        """Mirror the main HUD microphone state in the dashboard reactor."""
        active = bool(listening)
        self._assistant_reactor.set_listening(active)
        self._assistant_voice_status.setText(
            "MICROPHONE LISTENING" if active else "MICROPHONE MUTED")
        self._assistant_voice_status.setStyleSheet(
            f"color:{'#89d185' if active else _IDE_MUTED};font-size:10px")

    def _stop_agent_job(self):
        sequence = self._sequential_build
        if sequence is not None:
            self._sequential_build = None
            self._sequential_wait_timer.stop()
            try:
                from actions.dev_agent import cancel_current_job
                cancelled = cancel_current_job()
            except Exception:
                cancelled = False
            if (sequence.get("job_started") is None and
                    sequence.get("awaiting_since") is not None):
                try:
                    task = sequence["tasks"][sequence["index"]]
                    self._save_sequential_task_status(task["id"], "blocked")
                except Exception:
                    pass
            self.append_terminal(
                "Task sequence stopped. " +
                ("Cancellation requested; the active coding step may reach its next safe boundary first."
                 if cancelled else "No active coding step was cancelled; no later task will be dispatched."))
            self._plan_status.setText(
                "TASK SEQUENCE STOPPED · inspect any partial changes in Changes / Review.")
            self._stop_agent_button.setEnabled(False)
            return
        try:
            from actions.dev_agent import cancel_current_job
            if cancel_current_job():
                self._stop_agent_button.setEnabled(False)
                self.append_terminal(
                    "Stop requested. The agent will stop at its next safe boundary; review its checkpoint for any completed writes.")
            else:
                self.append_terminal("No background coding job is available to stop.")
        except Exception as exc:
            self.append_terminal(f"Could not stop the coding agent: {exc}")

    def _load_tree_children(self, item):
        if item.data(0, Qt.ItemDataRole.UserRole + 1) is not True:
            return
        item.setData(0, Qt.ItemDataRole.UserRole + 1, False)
        while item.childCount():
            item.takeChild(0)
        folder = Path(str(item.data(0, Qt.ItemDataRole.UserRole) or ""))
        excluded = {".git", ".venv", "venv", "node_modules", "__pycache__",
                    ".jarvis_backup", "dist", "build", ".idea",
                    ".ssh", ".secrets", "secrets", "credentials"}
        try:
            entries = []
            with os.scandir(folder) as scan:
                for entry in scan:
                    if entry.name.lower() in excluded or entry.is_symlink():
                        continue
                    if not entry.is_dir(follow_symlinks=False) and _is_sensitive_project_file(
                            Path(entry.path), Path(self._project)):
                        continue
                    if entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False):
                        entries.append(entry)
            entries.sort(key=lambda entry: (not entry.is_dir(follow_symlinks=False), entry.name.lower()))
            if len(entries) > 300:
                self.append_terminal(f"Showing first 300 entries in {folder.name}.")
            for entry in entries[:300]:
                is_dir = entry.is_dir(follow_symlinks=False)
                child = QTreeWidgetItem([("▸  " if is_dir else "·  ") + entry.name])
                child.setData(0, Qt.ItemDataRole.UserRole, entry.path)
                if is_dir:
                    child.setData(0, Qt.ItemDataRole.UserRole + 1, True)
                    child.addChild(QTreeWidgetItem(["Expand to load files…"]))
                item.addChild(child)
        except OSError as exc:
            self.append_terminal(f"Could not list {folder.name}: {exc}")

    def _show_file_context_menu(self, position):
        item = self._tree.itemAt(position)
        if item is None:
            return
        self._tree.setCurrentItem(item)
        path = Path(str(item.data(0, Qt.ItemDataRole.UserRole) or ""))
        menu = QMenu(self)
        if path.is_file():
            menu.addAction("Open File", self._open_selected_file)
        menu.addAction("New File…", self._create_project_file)
        menu.addAction("New Folder…", self._create_project_folder)
        if path.is_dir() and path.resolve() != Path(self._project).resolve():
            menu.addAction("Rename Empty Folder…", self._rename_project_folder)
            menu.addAction("Delete Empty Folder…", self._delete_project_folder)
        elif path.is_file() and path.resolve() != Path(self._project).resolve():
            menu.addAction("Rename…", self._rename_project_file)
            menu.addAction("Delete…", self._delete_project_file)
        menu.exec(self._tree.viewport().mapToGlobal(position))

    def _focus_project_search(self):
        index = self._workspace_tabs.indexOf(self._project_search_input.parentWidget())
        if index >= 0:
            self._workspace_tabs.setCurrentIndex(index)
        self._project_search_input.setFocus()
        self._project_search_input.selectAll()

    def _search_project(self):
        query = self._project_search_input.text().strip()
        self._search_generation += 1
        generation = self._search_generation
        self._project_search_results.clear()
        if not self._project:
            self._project_search_status.setText("Choose a project folder before searching.")
            return
        if len(query) < 2:
            self._project_search_status.setText("Enter at least two characters to search.")
            return
        project = self._project
        self._project_search_status.setText("Searching project text files…")

        def search():
            try:
                results = _search_project_files(project, query)
            except Exception as exc:
                results = [{"error": str(exc)}]
            self.project_search_result.emit(generation, project, query, results)

        threading.Thread(target=search, daemon=True,
                         name="developer-project-search").start()

    def _apply_project_search(self, generation: int, project: str, query: str, results):
        if (generation != self._search_generation or project != self._project or
                query != self._project_search_input.text().strip()):
            return
        self._project_search_results.clear()
        if results and isinstance(results[0], dict) and results[0].get("error"):
            self._project_search_status.setText(
                f"Search failed: {results[0]['error']}")
            return
        for result in results:
            item = QTreeWidgetItem([result["relative"], str(result["line"]),
                                    result["snippet"]])
            item.setData(0, Qt.ItemDataRole.UserRole, result["path"])
            item.setData(0, Qt.ItemDataRole.UserRole + 1, int(result["line"]))
            self._project_search_results.addTopLevelItem(item)
        suffix = " (showing first 200)" if len(results) >= 200 else ""
        self._project_search_status.setText(
            f"{len(results)} match(es) for {query!r}{suffix}")

    def _open_project_search_result(self, item, _column):
        path = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        line = int(item.data(0, Qt.ItemDataRole.UserRole + 1) or 1)
        if not self.open_file(path):
            return
        block = self._code_editor.document().findBlockByNumber(max(0, line - 1))
        if block.isValid():
            cursor = QTextCursor(block)
            self._code_editor.setTextCursor(cursor)
            self._code_editor.centerCursor()
            self._update_cursor_status()

    def _show_command_palette(self):
        commands = (
            ("Open Explorer", lambda: self._navigate_workspace("CODE EDITOR")),
            ("Open Search", lambda: self._navigate_workspace("SEARCH")),
            ("Open Source Control", lambda: self._navigate_workspace("SOURCE CONTROL")),
            ("Open Plan and Approvals", lambda: self._navigate_workspace("PLAN / APPROVAL")),
            ("Open Changes and Review", lambda: self._navigate_workspace("CHANGES / REVIEW")),
            ("Open Session Feed", lambda: self._navigate_workspace("SESSION FEED")),
            ("Open Permissions", lambda: self._navigate_workspace("PERMISSIONS")),
            ("Open Project Overview", lambda: self._navigate_workspace("CORE")),
            ("Toggle AI Assistant", lambda: self._navigate_workspace("AI ASSISTANT")),
            ("Toggle Python Problems", self._toggle_problems_panel),
            ("Explain Selection", self._explain_selection),
            ("Edit Selection", self._edit_selection),
            ("Refactor Selection", self._refactor_selection),
            ("Add Tests for Selection", self._add_tests_for_selection),
            ("Open Project Folder", self._choose_project),
            ("Create Project File", self._create_project_file),
            ("Create Project Folder", self._create_project_folder),
            ("Save Current File", self._save_editor_file),
            ("Search Project", self._focus_project_search),
            ("Go to Symbol in File", self._go_to_symbol),
            ("Run Project", self._request_project_run),
            ("Stop Project", self._stop_project_process),
            ("Refresh Git Status", self._refresh_git),
            ("Check Python Problems", self._check_python_project),
            ("Generate Development Plan", self._generate_plan),
            ("Approve Plan and Build", self._approve_and_build),
            ("Ask JARVIS to Debug", self._run_selected_file),
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Command Palette")
        dialog.resize(560, 420)
        dialog.setStyleSheet(
            f"QDialog{{background:{_IDE_PANEL};color:{_IDE_TEXT};border:1px solid {_IDE_BORDER}}}"
            f"QLineEdit{{background:{_IDE_BG};color:{_IDE_TEXT};border:1px solid {_IDE_BLUE};"
            "padding:9px;font-size:14px}"
            f"QListWidget{{background:{_IDE_PANEL};color:{_IDE_TEXT};border:0}}"
            f"QListWidget::item{{padding:7px}} QListWidget::item:selected{{background:#094771}}")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(10, 10, 10, 10)
        query = QLineEdit()
        query.setPlaceholderText("Type a command to search…")
        listing = QListWidget()
        for label, callback in commands:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, callback)
            listing.addItem(item)
        listing.setCurrentRow(0)
        layout.addWidget(query)
        layout.addWidget(listing, 1)

        def filter_commands(text):
            needle = text.strip().casefold()
            first_visible = -1
            for index in range(listing.count()):
                item = listing.item(index)
                visible = needle in item.text().casefold()
                item.setHidden(not visible)
                if visible and first_visible < 0:
                    first_visible = index
            listing.setCurrentRow(first_visible)

        query.textChanged.connect(filter_commands)
        query.returnPressed.connect(dialog.accept)
        listing.itemActivated.connect(lambda _item: dialog.accept())
        query.setFocus()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            current = listing.currentItem()
            callback = current.data(Qt.ItemDataRole.UserRole) if current else None
            if callable(callback):
                callback()

    def _run_selected_file(self):
        if not self._selected_file:
            self.append_terminal("Select a source file in the project tree first.")
            return
        self._ask(f"Help me run or debug this selected project file: {self._selected_file}.")

    def _request_project_run(self):
        if not self._project:
            self.append_terminal("Choose a project folder before starting a project process.")
            return
        from core import developer_workspace, audit
        from core.developer.policies import get_rule
        if get_rule(self._project, "project.run") == "deny":
            self.append_terminal("Project run is denied by this project's tool policy.")
            return
        selected, trusted = developer_workspace.current()
        if selected != self._project or not trusted:
            QMessageBox.warning(
                self, "Trust required",
                "Trust this project for this session before starting its code. "
                "Each run still requires a separate command approval.",
            )
            return
        if not developer_workspace.can_build(self._project):
            self.append_terminal("Run blocked: approve a saved project plan and enter Build Mode first.")
            self._workspace_tabs.setCurrentIndex(3)
            return
        if self._process_runner.is_running:
            self.append_terminal("A project process is already active. Stop it before restarting.")
            return
        if self._any_editor_dirty():
            answer = QMessageBox.question(
                self, "Unsaved editor changes",
                "Save all open files before starting the project?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save,
            )
            if answer != QMessageBox.StandardButton.Save:
                return
            previous = self._editor_tabs.currentIndex()
            for editor, state in list(self._editor_sessions.items()):
                if not state["dirty"]:
                    continue
                self._editor_tabs.setCurrentWidget(editor)
                if not self._save_editor_file():
                    self._editor_tabs.setCurrentIndex(previous)
                    return
            self._editor_tabs.setCurrentIndex(previous)
        command = self._run_command.text().strip()
        if not command:
            self.append_terminal("Enter a project command in the Run panel first.")
            return
        effects = _project_command_effects(command)
        denied = [tool for tool in effects if get_rule(self._project, tool) == "deny"]
        if denied:
            self.append_terminal("Run blocked by project policy: " + ", ".join(denied))
            return
        effect_text = "\n".join(
            f"• {tool}: {description} ({get_rule(self._project, tool)})"
            for tool, description in effects.items())
        answer = QMessageBox.warning(
            self, "Approve project command?",
            "This starts the exact command below in the selected project folder. "
            "It runs with your Windows account permissions and is not sandboxed. "
            "The command is started directly; shell operators and redirection are not evaluated.\n\n"
            + (f"Detected effects:\n{effect_text}\n\n" if effect_text else "") +
            f"Project:\n{self._project}\n\nCommand:\n{command}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.append_terminal("Project command not approved.")
            return
        digest = hashlib.sha256(command.encode("utf-8", errors="replace")).hexdigest()[:16]
        try:
            audit.record("developer_project_command", {"path": self._project,
                         "command_digest": digest, "effects": sorted(effects)},
                         "system_admin", "user", "approved for this run")
        except Exception as exc:
            self.append_terminal(f"Could not write the command audit record: {exc}")
            return
        self._emit_developer_event("command.approved", command_digest=digest)
        if not self._run_command_history or self._run_command_history[-1] != command:
            self._run_command_history.append(command)
            self._run_command_history = self._run_command_history[-100:]
        self._run_command_history_index = len(self._run_command_history)
        self.append_terminal(f"\n[run] {command}\n[cwd] {self._project}\n")
        if not self._process_runner.start(command, self._project):
            return
        self._update_run_controls()

    def _stop_project_process(self):
        if self._process_runner.stop():
            self._emit_developer_event("process.stop_requested")
            self.append_terminal("\n[process] Stop requested; waiting for shutdown…\n")
            try:
                from core import audit
                audit.record("developer_project_process_stop", {"path": self._project},
                             "reversible_write", "user", "stop requested")
            except Exception:
                pass

    def _send_terminal_input(self):
        value = self._terminal_input.text()
        if not self._process_runner.write_input(value + "\n"):
            self.append_terminal("No active process accepts stdin in this terminal session.")
            return
        self._terminal_input.clear()
        self._emit_developer_event("process.stdin_sent", character_count=len(value) + 1,
                                   terminal=self._terminal_sessions.get(
                                       self._active_terminal_id, {}).get("name", "Terminal"))

    def _cycle_command_history(self, delta: int):
        history = self._run_command_history
        if not history:
            return
        self._run_command_history_index = max(
            0, min(len(history), self._run_command_history_index + int(delta)))
        if self._run_command_history_index == len(history):
            self._run_command.clear()
        else:
            self._run_command.setText(history[self._run_command_history_index])
            self._run_command.selectAll()

    def _handle_project_output(self, stream: str, text: str,
                               output: QPlainTextEdit | None = None,
                               session_id: str | None = None):
        if not text:
            return
        self._emit_developer_event("process.output", stream=stream,
                                   character_count=len(text),
                                   terminal=(self._terminal_sessions.get(session_id or "", {})
                                            .get("name", "Terminal")))
        target = output or self._terminal
        target.moveCursor(target.textCursor().MoveOperation.End)
        if stream == "stderr":
            target.insertPlainText("[stderr] ")
        target.insertPlainText(text)
        target.ensureCursorVisible()
        match = re.search(r"https?://(?:localhost|127\.0\.0\.1):(\d{1,5})(?:[/\w?&=#.%+-]*)?", text,
                          re.IGNORECASE)
        if match:
            port = int(match.group(1))
            if 1 <= port <= 65535:
                self._preview_url = f"http://127.0.0.1:{port}"
                self._preview_button.setEnabled(True)
                self._preview_button.setToolTip(
                    "Open this project-reported localhost address in your system browser: " +
                    self._preview_url)
                self._emit_developer_event("preview.detected", port=port)

    def _open_local_preview(self):
        if not self._preview_url:
            return
        opened = QDesktopServices.openUrl(QUrl(self._preview_url))
        self.append_terminal(
            f"Opened local preview: {self._preview_url}" if opened else
            f"Could not open local preview in the system browser: {self._preview_url}")
        if opened:
            self._emit_developer_event("preview.opened", port=int(self._preview_url.rsplit(":", 1)[1]))

    def _set_process_status(self, status: str, session_id: str | None = None,
                            runner: ProjectProcess | None = None):
        session_id = session_id or self._active_terminal_id
        session = self._terminal_sessions.get(session_id, {})
        runner = runner or session.get("runner", self._process_runner)
        session["status"] = status
        if status == "RUNNING":
            started = time.monotonic()
            self._process_run_started[session_id] = started
            self._process_run_count += 1
            if session_id == self._active_terminal_id:
                self._process_started_at = started
            digest = hashlib.sha256(runner.command.encode(
                "utf-8", errors="replace")).hexdigest()[:16]
            self._emit_developer_event("process.started", command_digest=digest,
                                       terminal=session.get("name", "Terminal"))
        if session_id == self._active_terminal_id:
            self._process_status.setText(status)
            color = C.ACC2 if status in ("STARTING", "STOPPING") else (
                C.GREEN if status == "RUNNING" else C.RED if "FAIL" in status else C.TEXT_DIM)
            self._process_status.setStyleSheet(f"color:{color}")
            self._update_run_controls()

    def _handle_process_error(self, message: str, session_id: str | None = None,
                              output: QPlainTextEdit | None = None):
        session_id = session_id or self._active_terminal_id
        self._emit_developer_event("process.error", message=str(message)[:1000])
        (output or self._terminal).appendPlainText(str(message))
        if session_id == self._active_terminal_id:
            self._update_run_controls()

    def _project_process_completed(self, code: int, state: str,
                                   session_id: str | None = None,
                                   runner: ProjectProcess | None = None):
        session_id = session_id or self._active_terminal_id
        session = self._terminal_sessions.get(session_id, {})
        runner = runner or session.get("runner", self._process_runner)
        target = session.get("output", self._terminal)
        target.appendPlainText(f"\n[process] {state.upper()} · exit code {code}\n")
        started = self._process_run_started.pop(session_id, None)
        duration = max(0.0, time.monotonic() - started) if started is not None else 0.0
        if session_id == self._active_terminal_id:
            self._process_started_at = None
        self._process_last_duration = duration
        if int(code) == 0 and state == "normal":
            self._process_success_count += 1
        self._emit_developer_event("process.exited", exit_code=int(code), state=state,
                                   duration_seconds=round(duration, 3),
                                   terminal=session.get("name", "Terminal"))
        self._set_process_status(f"EXIT {code}", session_id, runner)
        try:
            from core import audit
            audit.record("developer_project_process_exit",
                         {"path": self._project,
                          "command_digest": hashlib.sha256(
                              runner.command.encode(
                                  "utf-8", errors="replace")).hexdigest()[:16],
                          "exit_code": code, "state": state},
                         "read_only", "system", "observed")
        except Exception:
            pass
        self._refresh_git()

    def _trust_project(self):
        if not self._project:
            return
        answer = QMessageBox.question(
            self,
            "Trust this project?",
            "Trust this folder for JARVIS project edits and user-approved run commands during this session?\n\n"
            "The project may contain scripts or instructions. Review it before trusting.\n\n"
            f"{self._project}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        from core import developer_workspace, audit
        if developer_workspace.trust(self._project):
            self._trust.setText("●  TRUSTED FOR EDITS · THIS SESSION")
            self._trust.setStyleSheet(f"color:{C.GREEN}")
            self._trust_button.setText("Revoke Trust")
            audit.record("developer_workspace_trust", {"path": self._project},
                         "reversible_write", "user", "trusted for this session")
            self._emit_developer_event("project.trust_granted")
            self.append_terminal("Project trust granted for this session.")
            self._update_run_controls()
            self._refresh_policy_controls()
            try:
                self._trust_button.clicked.disconnect(self._trust_project)
            except Exception:
                pass
            self._trust_button.clicked.connect(self._revoke_trust)

    def _revoke_trust(self):
        from core import developer_workspace, audit
        for session in self._terminal_sessions.values():
            if session["runner"].is_running:
                session["runner"].stop()
        developer_workspace.untrust()
        self._trust.setText("◉  PROJECT SELECTED · NOT TRUSTED")
        self._trust.setStyleSheet(f"color:{C.ACC2}")
        self._trust_button.setText("Trust Project")
        audit.record("developer_workspace_trust", {"path": self._project},
                     "reversible_write", "user", "trust revoked")
        self._emit_developer_event("project.trust_revoked")
        self.append_terminal("Project trust revoked.")
        self._update_run_controls()
        self._refresh_policy_controls()
        try:
            self._trust_button.clicked.disconnect(self._revoke_trust)
        except (TypeError, RuntimeError):
            pass
        self._trust_button.clicked.connect(self._trust_project)

    def _refresh_git(self):
        project = self._project
        if not project:
            self.git_message.emit("Select a project to inspect Git status.")
            return
        self._refresh_source_control()

        def inspect():
            try:
                status = subprocess.run(["git", "status", "--short", "--branch"],
                                        cwd=project, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=8)
                if status.returncode:
                    self.git_message.emit("Git status unavailable: " +
                                          (status.stderr.strip() or "not a Git repository")[:220])
                    return
                diff = subprocess.run(["git", "diff", "--stat"], cwd=project,
                                      capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=8)
                summary = status.stdout.strip().replace("\n", " · ") or "Clean working tree"
                if diff.returncode == 0 and diff.stdout.strip():
                    summary += " · " + diff.stdout.strip().splitlines()[-1]
                self.git_message.emit("GIT: " + summary[:500])
            except Exception as exc:
                self.git_message.emit(f"Git inspection failed: {exc}")

        threading.Thread(target=inspect, daemon=True, name="developer-git-status").start()

    def _show_git_status(self, message: str):
        self._trust.setToolTip(message)
        self.append_terminal(message)

    def _refresh_source_control(self):
        if not self._project:
            self._source_control_branch.setText("Choose a project folder")
            self._source_control_tree.clear()
            self._source_control_diff.clear()
            return
        project = self._project
        self._source_control_branch.setText("Loading Git status…")

        def inspect():
            try:
                result = _git_status(project)
            except Exception as exc:
                result = {"error": str(exc), "changes": []}
            self.source_control_result.emit(project, result)

        threading.Thread(target=inspect, daemon=True,
                         name="developer-source-control-status").start()

    def _apply_source_control(self, project: str, result):
        if project != self._project:
            return
        self._source_control_cache = result if isinstance(result, dict) else {}
        self._source_control_tree.clear()
        if result.get("error"):
            self._source_control_branch.setText(
                f"Git unavailable · {str(result['error'])[:180]}")
            self._source_control_diff.setPlainText(
                "Initialize or select a Git repository to use Source Control.")
            return
        branch = str(result.get("branch") or "unknown branch")
        count = len(result.get("changes", []))
        hidden = " · sensitive staged files present" if result.get("sensitive_staged") else ""
        self._source_control_branch.setText(
            f"{branch} · {count} visible change(s){hidden}")
        for change in result.get("changes", []):
            item = QTreeWidgetItem([change["status"], change["path"]])
            item.setData(0, Qt.ItemDataRole.UserRole, change)
            self._source_control_tree.addTopLevelItem(item)
        if self._source_control_tree.topLevelItemCount():
            self._source_control_tree.setCurrentItem(
                self._source_control_tree.topLevelItem(0))
        else:
            self._source_control_diff.setPlainText("Working tree clean.")

    def _load_source_control_diff(self, current, _previous):
        if current is None or not self._project:
            self._source_control_diff.clear()
            return
        change = current.data(0, Qt.ItemDataRole.UserRole) or {}
        relative = str(change.get("path") or "")
        if not relative:
            return
        project = self._project
        self._source_control_diff.setPlainText("Loading diff…")

        def inspect():
            try:
                path = (Path(project) / relative).resolve()
                path.relative_to(Path(project).resolve())
                if _is_sensitive_project_file(path, Path(project)):
                    raise PermissionError("sensitive file diffs are hidden")
                if change.get("untracked"):
                    if path.stat().st_size > 1_500_000:
                        raise ValueError("file is larger than the diff preview limit")
                    raw = path.read_bytes()
                    if b"\0" in raw[:4096]:
                        content = "Binary untracked file; contents are not displayed."
                    else:
                        text = raw.decode("utf-8-sig", errors="replace")
                        content = "UNTRACKED FILE · preview\n\n" + "\n".join(
                            "+ " + line for line in text.splitlines()[:1500])
                else:
                    chunks = []
                    if change.get("staged"):
                        staged = subprocess.run(
                            ["git", "diff", "--cached", "--", relative], cwd=project,
                            capture_output=True, timeout=12)
                        if staged.returncode:
                            raise RuntimeError(staged.stderr.decode("utf-8", errors="replace"))
                        if staged.stdout:
                            chunks.append("STAGED CHANGES\n" + staged.stdout.decode(
                                "utf-8", errors="replace"))
                    if change.get("unstaged"):
                        unstaged = subprocess.run(
                            ["git", "diff", "--", relative], cwd=project,
                            capture_output=True, timeout=12)
                        if unstaged.returncode:
                            raise RuntimeError(unstaged.stderr.decode("utf-8", errors="replace"))
                        if unstaged.stdout:
                            chunks.append("UNSTAGED CHANGES\n" + unstaged.stdout.decode(
                                "utf-8", errors="replace"))
                    content = "\n\n".join(chunks) or "No text diff is available for this change."
            except Exception as exc:
                content = f"Could not read Git diff: {exc}"
            self.source_control_diff.emit(project, relative, content[:180_000])

        threading.Thread(target=inspect, daemon=True,
                         name="developer-source-control-diff").start()

    def _apply_source_control_diff(self, project: str, relative: str, content: str):
        if project != self._project:
            return
        item = self._source_control_tree.currentItem()
        if item is None:
            return
        change = item.data(0, Qt.ItemDataRole.UserRole) or {}
        if change.get("path") == relative:
            self._source_control_diff.setPlainText(content)

    def _open_source_control_file(self, item, _column):
        change = item.data(0, Qt.ItemDataRole.UserRole) or {}
        path = Path(self._project) / str(change.get("path") or "")
        if path.is_file():
            self.open_file(str(path))

    def _source_control_action(self, action: str):
        if self._source_control_busy:
            self.append_terminal("A Git operation is already running.")
            return
        project = self._project
        if not project:
            self.append_terminal("Choose a project before using Git operations.")
            return
        if self._any_project_process_running():
            self.append_terminal("Stop the project process before staging or committing changes.")
            return
        from core import developer_workspace
        if developer_workspace.current() != (project, True):
            QMessageBox.warning(self, "Trust required",
                                "Trust this project for the current session before changing its Git index or creating a commit.")
            return
        change = None
        relative = ""
        if action in {"stage", "unstage"}:
            item = self._source_control_tree.currentItem()
            change = item.data(0, Qt.ItemDataRole.UserRole) if item else None
            if not isinstance(change, dict):
                self.append_terminal("Select a changed file first.")
                return
            relative = str(change.get("path") or "")
            path = (Path(project) / relative).resolve()
            try:
                path.relative_to(Path(project).resolve())
            except ValueError:
                self.append_terminal("Git operation blocked because the selected path leaves the project.")
                return
            if _is_sensitive_project_file(path, Path(project)):
                self.append_terminal("Git operations on credential, database, and secret files are blocked.")
                return
            if action == "unstage" and not change.get("staged"):
                self.append_terminal("The selected file has no staged change to unstage.")
                return
            verb = "Stage" if action == "stage" else "Unstage"
            answer = QMessageBox.warning(
                self, f"{verb} project change?",
                f"{verb} this file in the project's Git index?\n\n{relative}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            args = (["add", "--", relative] if action == "stage" else
                    ["restore", "--staged", "--", relative])
        elif action == "commit":
            if self._source_control_cache.get("sensitive_staged"):
                QMessageBox.warning(
                    self, "Sensitive file staged",
                    "A staged credential, database, or secret file is hidden from this dashboard. Unstage it from Git before committing.")
                return
            if not any(change.get("staged") for change in
                       self._source_control_cache.get("changes", [])):
                self.append_terminal("Stage at least one visible change before committing.")
                return
            message, accepted = QInputDialog.getText(self, "Commit staged changes", "Commit message")
            message = message.strip()
            if not accepted or not message:
                return
            answer = QMessageBox.warning(
                self, "Create Git commit?",
                f"Commit staged changes on {self._source_control_cache.get('branch', 'the current branch')}?\n\n"
                f"Message: {message}\n\nGit hooks configured by this repository may run.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            args = ["commit", "-m", message]
        else:
            self.append_terminal("Unknown Git operation.")
            return

        self._source_control_busy = True

        def operate():
            try:
                result = subprocess.run(["git", *args], cwd=project,
                                        capture_output=True, timeout=30)
                output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
                code = int(result.returncode)
            except Exception as exc:
                output, code = str(exc), 1
            self.source_control_operation.emit(project, action, relative, code, output)

        threading.Thread(target=operate, daemon=True,
                         name=f"developer-git-{action}").start()

    def _apply_source_control_operation(self, project: str, action: str,
                                        relative: str, code: int, output: str):
        self._source_control_busy = False
        if project != self._project:
            return
        if code == 0:
            try:
                from core import audit
                audit.record("developer_git_operation",
                             {"project": project, "action": action,
                              "path": relative or None},
                             "reversible_write", "user", "completed")
            except Exception as exc:
                self.append_terminal(f"Git changed successfully, but audit logging failed: {exc}")
            self.append_terminal(f"Git {action} completed.\n{output[-2500:]}")
        else:
            self.append_terminal(f"Git {action} failed.\n{output[-2500:]}")
        self._refresh_git()

    def _ask(self, request: str):
        if self._project:
            request += f" Project folder: {self._project}."
        if self._selected_file and self._selected_file not in request:
            request += f" Selected source file: {self._selected_file}."
        self._chat.addTopLevelItem(QTreeWidgetItem([f"YOU: {request}"]))
        self._chat.scrollToBottom()
        self._emit_developer_event("chat.requested", character_count=len(request))
        callback = self._command_callback
        if callback:
            threading.Thread(target=callback, args=(request,), daemon=True,
                             name="developer-dashboard-command").start()
        else:
            self.append_terminal("JARVIS command channel is not connected.")

    def _on_file_selected(self, current, _previous):
        path = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        self._selected_file = str(path) if path and Path(path).is_file() else ""

    def _file_mutation_allowed(self, tool_name: str) -> bool:
        from core import developer_workspace
        if not self._project or not developer_workspace.can_build(self._project):
            self.append_terminal("File changes require a trusted project and an approved Build Mode plan.")
            return False
        from core.developer.policies import get_rule
        decision = get_rule(self._project, tool_name)
        if decision == "deny":
            self.append_terminal(f"{tool_name} is denied by this project's tool policy.")
            return False
        if decision == "ask" and tool_name != "file.delete":
            answer = QMessageBox.question(
                self, f"Approve {tool_name.replace('.', ' ')}?",
                f"Allow {tool_name.replace('.', ' ')} in this project for this action?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.append_terminal(f"{tool_name} not approved.")
                return False
        if self._any_project_process_running():
            self.append_terminal("Stop the project process before changing project files.")
            return False
        return True

    def _undo_scope_prefix(self) -> str:
        digest = hashlib.sha256(str(Path(self._project).resolve()).casefold().encode("utf-8")).hexdigest()[:10]
        return f"[developer:{digest}] "

    def _selected_project_directory(self) -> Path:
        root = Path(self._project).resolve(strict=True)
        item = self._tree.currentItem()
        candidate = Path(str(item.data(0, Qt.ItemDataRole.UserRole))) if item else root
        try:
            candidate = candidate.resolve(strict=True)
            candidate.relative_to(root)
            return candidate if candidate.is_dir() else candidate.parent
        except (OSError, ValueError):
            return root

    def _close_open_file_for_mutation(self, path: Path) -> bool:
        for editor, state in list(self._editor_sessions.items()):
            if state["path"] != path:
                continue
            if state["dirty"]:
                answer = QMessageBox.question(
                    self, "Unsaved editor changes",
                    f"Save changes to {path.name} before changing its file entry?",
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                    QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer == QMessageBox.StandardButton.Cancel:
                    return False
                if answer == QMessageBox.StandardButton.Save:
                    self._editor_tabs.setCurrentWidget(editor)
                    if not self._save_editor_file():
                        return False
                state["dirty"] = False
                editor.document().setModified(False)
            index = self._editor_tabs.indexOf(editor)
            if index >= 0:
                self._close_editor_tab(index)
        return True

    def _rebuild_file_tree(self):
        if not self._project:
            return
        root_path = Path(self._project).resolve()
        self._tree.clear()
        root = QTreeWidgetItem([root_path.name])
        root.setData(0, Qt.ItemDataRole.UserRole, str(root_path))
        root.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        self._tree.addTopLevelItem(root)
        root.addChild(QTreeWidgetItem(["Expand to load files…"]))
        root.setExpanded(True)

    def _create_project_file(self):
        if not self._file_mutation_allowed("file.create"):
            return
        folder = self._selected_project_directory()
        name, accepted = QInputDialog.getText(self, "Create project file", "File name")
        name = name.strip()
        if not accepted:
            return
        if not name or name in {".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
            self.append_terminal("Use a file name without directory components.")
            return
        target = folder / name
        try:
            target.resolve().relative_to(Path(self._project).resolve())
            if _is_sensitive_project_file(target, Path(self._project)):
                raise PermissionError("secret and credential files cannot be created from the editor")
            with target.open("x", encoding="utf-8", newline="\n"):
                pass
            created_hash = hashlib.sha256(target.read_bytes()).hexdigest()
            def undo_create():
                if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != created_hash:
                    return "The new file has since changed; kept its contents."
                target.unlink()
                return f"Removed the unchanged new file {target.name}."
            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"create project file {target.name}", undo_create)
            from core import audit
            audit.record("developer_file_create", {"path": str(target)},
                         "reversible_write", "user", "created")
            self.append_terminal(f"Created project file: {target.name}")
            self._rebuild_file_tree()
            self.open_file(str(target))
        except FileExistsError:
            self.append_terminal("That project file already exists.")
        except Exception as exc:
            self.append_terminal(f"Could not create project file: {exc}")

    def _create_project_folder(self):
        if not self._file_mutation_allowed("file.create"):
            return
        folder = self._selected_project_directory()
        name, accepted = QInputDialog.getText(self, "Create project folder", "Folder name")
        name = name.strip()
        if not accepted:
            return
        blocked = {".git", ".venv", "venv", "env", "node_modules", ".jarvis",
                   ".ssh", ".secrets", "secrets", "credentials"}
        if (not name or name in {".", ".."} or Path(name).name != name or
                "/" in name or "\\" in name or name.casefold() in blocked or
                _is_sensitive_project_file(folder / name, Path(self._project))):
            self.append_terminal("Use a folder name without path components or reserved names.")
            return
        target = folder / name
        try:
            target.resolve().relative_to(Path(self._project).resolve())
            target.mkdir()

            def undo_create_folder():
                if not target.is_dir():
                    return "The new folder is no longer present."
                try:
                    target.rmdir()
                except OSError:
                    return "The new folder contains files; kept the folder and its contents."
                return f"Removed the empty folder {target.name}."

            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"create project folder {target.name}",
                      undo_create_folder)
            from core import audit
            audit.record("developer_folder_create", {"path": str(target)},
                         "reversible_write", "user", "created")
            self.append_terminal(f"Created project folder: {target.name}")
            self._rebuild_file_tree()
        except FileExistsError:
            self.append_terminal("That project folder already exists.")
        except Exception as exc:
            self.append_terminal(f"Could not create project folder: {exc}")

    def _rename_project_folder(self):
        if not self._file_mutation_allowed("file.rename"):
            return
        item = self._tree.currentItem()
        root = Path(self._project).resolve(strict=True)
        try:
            source = Path(str(item.data(0, Qt.ItemDataRole.UserRole))).resolve(strict=True)
            source.relative_to(root)
            if (not source.is_dir() or source == root or source.is_symlink() or
                    any(source.iterdir())):
                raise ValueError("only empty project folders can be renamed safely")
        except Exception as exc:
            self.append_terminal(f"Could not rename project folder: {exc}")
            return
        name, accepted = QInputDialog.getText(
            self, "Rename project folder", "New folder name", text=source.name)
        if not accepted:
            return
        blocked = {".git", ".venv", "venv", "env", "node_modules", ".jarvis",
                   ".ssh", ".secrets", "secrets", "credentials"}
        if (not name or name in {".", ".."} or Path(name).name != name or
                "/" in name or "\\" in name or name.casefold() in blocked or
                _is_sensitive_project_file(source.with_name(name), root)):
            self.append_terminal("Use a folder name without path components or reserved names.")
            return
        target = source.with_name(name)
        try:
            source.rename(target)

            def undo_rename_folder():
                if not target.is_dir() or source.exists() or any(target.iterdir()):
                    return "The folder changed after rename; kept the current project state."
                target.rename(source)
                return f"Renamed folder {target.name} back to {source.name}."

            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"rename project folder {source.name}",
                      undo_rename_folder)
            from core import audit
            audit.record("developer_folder_rename", {"from": str(source), "to": str(target)},
                         "reversible_write", "user", "renamed")
            self.append_terminal(f"Renamed project folder to: {target.name}")
            self._rebuild_file_tree()
        except Exception as exc:
            self.append_terminal(f"Could not rename project folder: {exc}")

    def _delete_project_folder(self):
        if not self._file_mutation_allowed("file.delete"):
            return
        item = self._tree.currentItem()
        root = Path(self._project).resolve(strict=True)
        try:
            source = Path(str(item.data(0, Qt.ItemDataRole.UserRole))).resolve(strict=True)
            source.relative_to(root)
            if (not source.is_dir() or source == root or source.is_symlink() or
                    any(source.iterdir())):
                raise ValueError("only empty project folders can be deleted from here")
        except Exception as exc:
            self.append_terminal(f"Could not delete project folder: {exc}")
            return
        answer = QMessageBox.warning(
            self, "Delete empty project folder?", f"Delete this empty folder?\n\n{source}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            source.rmdir()

            def undo_delete_folder():
                if source.exists():
                    return "A path now exists at the deleted folder; kept the newer path."
                source.mkdir()
                return f"Restored empty folder {source.name}."

            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"delete project folder {source.name}",
                      undo_delete_folder)
            from core import audit
            audit.record("developer_folder_delete", {"path": str(source)},
                         "destructive", "user", "empty folder deleted with confirmation")
            self.append_terminal(f"Deleted empty project folder: {source.name}")
            self._rebuild_file_tree()
        except Exception as exc:
            self.append_terminal(f"Could not delete project folder: {exc}")

    def _rename_project_file(self):
        if not self._file_mutation_allowed("file.rename"):
            return
        if not self._selected_file:
            self.append_terminal("Select a project file to rename.")
            return
        source = Path(self._selected_file).resolve(strict=True)
        root = Path(self._project).resolve(strict=True)
        try:
            source.relative_to(root)
            if not source.is_file() or _is_sensitive_project_file(source, root):
                raise ValueError("only visible project files can be renamed")
        except Exception as exc:
            self.append_terminal(f"Could not rename project file: {exc}")
            return
        name, accepted = QInputDialog.getText(self, "Rename project file", "New file name",
                                              text=source.name)
        name = name.strip()
        if not accepted:
            return
        if not name or name in {".", ".."} or Path(name).name != name or "/" in name or "\\" in name:
            self.append_terminal("Use a file name without directory components.")
            return
        target = source.with_name(name)
        if target == source:
            return
        try:
            if _is_sensitive_project_file(target, root):
                raise PermissionError("secret and credential file names are blocked")
            if target.exists():
                raise FileExistsError(target.name)
            if not self._close_open_file_for_mutation(source):
                return
            source.rename(target)
            def undo_rename():
                if not target.is_file() or source.exists():
                    return "The renamed file or original path changed; kept the current files."
                target.rename(source)
                return f"Renamed {target.name} back to {source.name}."
            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"rename project file {source.name}", undo_rename)
            self._selected_file = ""
            from core import audit
            audit.record("developer_file_rename", {"from": str(source), "to": str(target)},
                         "reversible_write", "user", "renamed")
            self.append_terminal(f"Renamed project file to: {target.name}")
            self._rebuild_file_tree()
        except Exception as exc:
            self.append_terminal(f"Could not rename project file: {exc}")

    def _delete_project_file(self):
        if not self._file_mutation_allowed("file.delete"):
            return
        if not self._selected_file:
            self.append_terminal("Select a project file to delete.")
            return
        source = Path(self._selected_file).resolve(strict=True)
        root = Path(self._project).resolve(strict=True)
        try:
            source.relative_to(root)
            if not source.is_file() or _is_sensitive_project_file(source, root):
                raise ValueError("only visible project files can be deleted")
        except Exception as exc:
            self.append_terminal(f"Could not delete project file: {exc}")
            return
        answer = QMessageBox.warning(
            self, "Delete project file?", f"Permanently delete this file?\n\n{source}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if not self._close_open_file_for_mutation(source):
                return
            from core.developer.checkpoints import create_checkpoint, restore_files
            relative = source.relative_to(root).as_posix()
            checkpoint = create_checkpoint(root, "Before dashboard file delete")
            source.unlink()
            def undo_delete():
                if source.exists():
                    return "A file now exists at the deleted path; kept the newer file."
                restore_files(root, checkpoint["id"], [relative])
                return f"Restored deleted project file {source.name}."
            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() + f"delete project file {source.name}", undo_delete)
            self._selected_file = ""
            from core import audit
            audit.record("developer_file_delete", {"path": str(source)},
                         "destructive", "user", "deleted with confirmation")
            self.append_terminal(f"Deleted project file: {source.name}")
            self._rebuild_file_tree()
        except Exception as exc:
            self.append_terminal(f"Could not delete project file: {exc}")

    def _tree_file_double_clicked(self, item, _column):
        self._on_file_selected(item, None)
        self._open_selected_file()

    def _open_selected_file(self):
        if not self._selected_file:
            self.append_terminal("Select a source file in the project tree first.")
            return
        self.open_file(self._selected_file)

    def _check_python_project(self):
        self._set_problems_panel_visible(True)
        if not self._project:
            self._diagnostics_status.setText("Choose a project first")
            return
        project = self._project
        self._check_python_button.setEnabled(False)
        self._diagnostics_status.setText("Scanning Python syntax…")
        self._problems.clear()

        def scan():
            try:
                findings = _python_diagnostics(project)
            except Exception as exc:
                findings = [{"path": project, "line": 1,
                             "message": f"Diagnostics failed: {exc}"}]
            self.diagnostics_result.emit(project, findings)

        threading.Thread(target=scan, daemon=True,
                         name="developer-python-diagnostics").start()

    def _show_diagnostics(self, project: str, findings):
        self._check_python_button.setEnabled(True)
        if project != self._project:
            return
        self._problems.clear()
        root = Path(project).resolve()
        for finding in findings:
            path = Path(finding["path"])
            try:
                relative = path.resolve().relative_to(root).as_posix()
            except (OSError, ValueError):
                relative = path.name
            item = QTreeWidgetItem([relative, str(finding["line"]), finding["message"]])
            item.setData(0, Qt.ItemDataRole.UserRole, str(path))
            item.setData(1, Qt.ItemDataRole.UserRole, int(finding["line"]))
            self._problems.addTopLevelItem(item)
        if findings:
            self._diagnostics_status.setText(f"{len(findings)} problem(s) · syntax and encoding only")
        else:
            self._diagnostics_status.setText("No Python syntax problems · syntax and encoding only")
        self.append_terminal(self._diagnostics_status.text())

    def _open_diagnostic(self, item, _column):
        path = item.data(0, Qt.ItemDataRole.UserRole)
        line = int(item.data(1, Qt.ItemDataRole.UserRole) or 1)
        if not path or not self.open_file(str(path)):
            return
        cursor = self._code_editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        for _ in range(max(0, line - 1)):
            if not cursor.movePosition(QTextCursor.MoveOperation.Down):
                break
        self._code_editor.setTextCursor(cursor)
        self._code_editor.centerCursor()
        self._update_cursor_status()

    def _go_to_symbol(self):
        state = self._active_editor_state()
        if not state:
            self._editor_status.setText("Open a source file before navigating to a symbol.")
            return
        symbols = _symbols_in_source(self._code_editor.toPlainText(),
                                     state["path"].suffix)
        if not symbols:
            self._editor_status.setText("No declarations found in the active file.")
            return
        labels = [f"{symbol['name']}  ·  {symbol['kind']}  ·  line {symbol['line']}"
                  for symbol in symbols]
        selected, accepted = QInputDialog.getItem(
            self, "Go to Symbol", "Declarations in the current file:", labels, 0, False)
        if not accepted:
            return
        index = labels.index(selected)
        block = self._code_editor.document().findBlockByNumber(
            max(0, symbols[index]["line"] - 1))
        if block.isValid():
            cursor = QTextCursor(block)
            self._code_editor.setTextCursor(cursor)
            self._code_editor.centerCursor()
            self._update_cursor_status()

    def _find_next(self):
        needle = self._find_input.text()
        if not needle:
            return
        if not self._code_editor.find(needle):
            cursor = self._code_editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self._code_editor.setTextCursor(cursor)
            if not self._code_editor.find(needle):
                self._editor_status.setText(f"NOT FOUND · {needle}")

    def _replace_next(self):
        needle = self._find_input.text()
        if not needle:
            self._editor_status.setText("Enter text to find before replacing.")
            return
        if self._code_editor.isReadOnly():
            self._editor_status.setText("Replace is available after approving a plan in Build Mode.")
            return
        cursor = self._code_editor.textCursor()
        if cursor.selectedText() != needle and not self._code_editor.find(needle):
            self._editor_status.setText(f"NOT FOUND · {needle}")
            return
        cursor = self._code_editor.textCursor()
        cursor.insertText(self._replace_input.text())
        self._code_editor.setTextCursor(cursor)

    def _set_editor_zoom(self, delta: int):
        self._code_editor.set_editor_font_size(self._code_editor._font_size + delta)
        self._zoom_label.setText(f"{self._code_editor._font_size} pt")

    def _active_editor_state(self):
        return self._editor_sessions.get(self._code_editor)

    def _selection_location(self):
        state = self._active_editor_state()
        if not self._project or not state:
            self._editor_status.setText("Open a project source file first")
            return None
        if state.get("dirty"):
            self._editor_status.setText("Save this file before requesting AI help for selected lines")
            return None
        cursor = self._code_editor.textCursor()
        if not cursor.hasSelection():
            self._editor_status.setText("Select one or more lines in the editor first")
            return None
        path = Path(state["path"]).resolve(strict=True)
        root = Path(self._project).resolve(strict=True)
        try:
            relative = path.relative_to(root).as_posix()
            if _is_sensitive_project_file(path, root):
                raise PermissionError("sensitive files are excluded from AI editor actions")
        except (OSError, ValueError, PermissionError) as exc:
            self._editor_status.setText(f"AI editor request blocked: {exc}")
            return None
        start_pos = cursor.selectionStart()
        end_pos = max(start_pos, cursor.selectionEnd() - 1)
        first_line = self._code_editor.document().findBlock(start_pos).blockNumber() + 1
        last_line = self._code_editor.document().findBlock(end_pos).blockNumber() + 1
        self._selected_file = str(path)
        return relative, first_line, last_line

    def _explain_selection(self):
        location = self._selection_location()
        if not location:
            return
        relative, first_line, last_line = location
        self._ask(
            f"Explain the selected code in {relative}, lines {first_line}-{last_line}. "
            "Read the selected project file and explain its behavior, data flow, and edge cases. "
            "This is a read-only explanation; do not edit files.")

    def _refactor_selection(self):
        location = self._selection_location()
        if not location:
            return
        from core import developer_workspace
        if not developer_workspace.can_build(self._project):
            self._editor_status.setText(
                "Refactor requires a trusted project and an approved Build Mode plan")
            return
        goal, accepted = QInputDialog.getText(
            self, "Refactor selection", "Refactoring goal:",
            text="Improve clarity without changing behavior")
        if not accepted or not goal.strip():
            return
        relative, first_line, last_line = location
        self._ask(
            f"Refactor the selected code in {relative}, lines {first_line}-{last_line}. "
            f"Goal: {goal.strip()}. Preserve behavior, run only checks authorized by the project policy, "
            "and make changes through the approved plan, coding-agent checkpoint, and dashboard diff review.")

    def _edit_selection(self):
        location = self._selection_location()
        if not location:
            return
        from core import developer_workspace
        if not developer_workspace.can_build(self._project):
            self._editor_status.setText(
                "Edit requires a trusted project and an approved Build Mode plan")
            return
        goal, accepted = QInputDialog.getText(
            self, "Edit selection", "Requested change:",
            text="Apply the requested change while preserving unrelated behavior")
        if not accepted or not goal.strip():
            return
        relative, first_line, last_line = location
        self._ask(
            f"Edit the selected code in {relative}, lines {first_line}-{last_line}. "
            f"Requested change: {goal.strip()}. Keep the edit scoped to this task, "
            "use the approved plan and coding-agent checkpoint, and leave the diff for review.")

    def _add_tests_for_selection(self):
        location = self._selection_location()
        if not location:
            return
        relative, first_line, last_line = location
        self._ask(
            f"Add focused tests for the selected code in {relative}, lines {first_line}-{last_line}. "
            "Follow the project's existing test conventions. Require the approved plan and checkpoint "
            "review for file changes, and do not execute the tests automatically.")

    def _editor_tab_changed(self, index: int):
        editor = self._editor_tabs.widget(index) if index >= 0 else None
        self._activate_editor(editor)

    def _split_editor_tab_changed(self, index: int):
        if index >= 0:
            self._activate_editor(self._split_editor_tabs.widget(index))

    def _activate_editor(self, editor):
        if editor is None:
            self._editor_path = None
            self._editor_dirty = False
            self._editor_path_label.setText("Select a file from PROJECT FILES")
            self._editor_status.setText("READ ONLY UNTIL A PROJECT FILE IS OPEN")
            self._cursor_status.setText("Ln 1, Col 1")
            self._update_editor_permissions()
            return
        self._code_editor = editor
        state = self._editor_sessions.get(editor)
        if state is None:
            self._editor_path = None
            self._editor_dirty = False
            self._editor_path_label.setText("Select a file from PROJECT FILES")
            self._editor_status.setText("READ ONLY UNTIL A PROJECT FILE IS OPEN")
            self._cursor_status.setText("Ln 1, Col 1")
        else:
            self._editor_path = state["path"]
            self._editor_newline = state["newline"]
            self._editor_bom = state["bom"]
            self._editor_dirty = state["dirty"]
            try:
                relative = self._editor_path.relative_to(Path(self._project).resolve())
            except Exception:
                relative = self._editor_path
            self._editor_path_label.setText(str(relative))
            suffix = " · MODIFIED" if state["dirty"] else " · SAVED"
            newline = "CRLF" if state["newline"] == "\r\n" else "LF"
            self._editor_status.setText(f"OPEN · UTF-8 · {newline}{suffix}")
            self._syntax_highlighter = state["highlighter"]
            self._update_cursor_status()
        self._update_editor_permissions()

    def _open_editor_to_side(self):
        state = self._active_editor_state()
        if state is None:
            self.append_terminal("Open a project file before opening it to the side.")
            return
        source = self._code_editor
        # Replace an existing side view only after it is safe to close.
        if self._split_editor_tabs.count():
            side = self._split_editor_tabs.widget(0)
            side_state = self._editor_sessions.get(side)
            if side_state and side_state["dirty"]:
                answer = QMessageBox.question(
                    self, "Unsaved code changes", "Save changes before replacing the side editor?",
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                    QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
                if answer == QMessageBox.StandardButton.Cancel:
                    return
                if answer == QMessageBox.StandardButton.Save and not self._save_editor_file():
                    return
            self._remove_split_view(0)
        replica = CodeEditor()
        replica.setDocument(source.document())
        self._attach_editor_context_menu(replica)
        replica.setReadOnly(source.isReadOnly())
        replica.set_editor_font_size(source._font_size)
        self._editor_sessions[replica] = state
        replica.textChanged.connect(lambda source=replica: self._editor_changed(source))
        replica.cursorPositionChanged.connect(self._update_cursor_status)
        self._split_editor_tabs.addTab(replica, state["path"].name)
        self._split_editor_tabs.show()
        self._editor_splitter.setSizes([1, 1])
        self._split_editor_tabs.setCurrentWidget(replica)

    def _remove_split_view(self, index: int):
        replica = self._split_editor_tabs.widget(index)
        if replica is None:
            return
        self._split_editor_tabs.removeTab(index)
        self._editor_sessions.pop(replica, None)
        replica.deleteLater()
        if self._split_editor_tabs.count() == 0:
            self._split_editor_tabs.hide()
            primary = self._editor_tabs.currentWidget()
            if primary is not None:
                self._activate_editor(primary)

    def _close_split_editor_tab(self, index: int):
        replica = self._split_editor_tabs.widget(index)
        state = self._editor_sessions.get(replica)
        if state and state["dirty"]:
            self._activate_editor(replica)
            if not self._confirm_editor_change():
                return
        self._remove_split_view(index)

    def _update_cursor_status(self):
        if self._code_editor is None:
            return
        cursor = self._code_editor.textCursor()
        self._cursor_status.setText(
            f"Ln {cursor.blockNumber() + 1}, Col {cursor.positionInBlock() + 1}")

    def _close_editor_tab(self, index: int):
        editor = self._editor_tabs.widget(index)
        state = self._editor_sessions.get(editor)
        if state and state["dirty"]:
            self._editor_tabs.setCurrentIndex(index)
            if not self._confirm_editor_change():
                return
        for side_index in reversed(range(self._split_editor_tabs.count())):
            if self._editor_sessions.get(self._split_editor_tabs.widget(side_index)) is state:
                self._remove_split_view(side_index)
        self._editor_sessions.pop(editor, None)
        self._editor_tabs.removeTab(index)
        editor.deleteLater()
        if not self._editor_sessions:
            self._editor_tabs.setTabsClosable(False)
            placeholder = CodeEditor()
            placeholder.setReadOnly(True)
            self._editor_tabs.addTab(placeholder, "NO FILE")
            self._code_editor = placeholder
        self._editor_tab_changed(self._editor_tabs.currentIndex())

    def _any_editor_dirty(self) -> bool:
        return any(state["dirty"] for state in {id(item): item for item in self._editor_sessions.values()}.values())

    def _confirm_all_editor_changes(self) -> bool:
        dirty = list({id(state): state for state in self._editor_sessions.values() if state["dirty"]}.values())
        if not dirty:
            return True
        answer = QMessageBox.question(
            self, "Unsaved code changes",
            f"Save changes in {len(dirty)} open file(s) before switching projects?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Discard:
            return True
        previous = self._editor_tabs.currentIndex()
        for state in dirty:
            editor = state["editor"]
            self._editor_tabs.setCurrentWidget(editor)
            if not self._save_editor_file():
                self._editor_tabs.setCurrentIndex(previous)
                return False
        self._editor_tabs.setCurrentIndex(previous)
        return True

    def _discard_editor_changes(self, editors):
        states = {id(self._editor_sessions.get(editor)): self._editor_sessions.get(editor)
                  for editor in list(editors) if self._editor_sessions.get(editor)}
        for state in states.values():
            if not state:
                continue
            state["dirty"] = False
            state["editor"].document().setModified(False)
            self.open_file(str(state["path"]), force_reload=True)

    def _refresh_checkpoints(self, select_latest: bool = False):
        self._change_tree.clear()
        self._diff_view.clear()
        previous_id = self._checkpoint_combo.currentData()
        self._checkpoint_combo.blockSignals(True)
        self._checkpoint_combo.clear()
        try:
            if not self._project:
                self._checkpoint_combo.addItem("Select a project first", "")
                return
            from core.developer.checkpoints import list_checkpoints
            checkpoints = list_checkpoints(self._project)
            if not checkpoints:
                self._checkpoint_combo.addItem("No checkpoints yet", "")
                return
            self._checkpoint_combo.addItem("Choose checkpoint…", "")
            for checkpoint in checkpoints:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(checkpoint["created"]))
                label = (f"{when} · {checkpoint['label']} · "
                         f"{checkpoint['files']} files")
                self._checkpoint_combo.addItem(label, checkpoint["id"])
            index = -1 if select_latest else self._checkpoint_combo.findData(previous_id)
            self._checkpoint_combo.setCurrentIndex(index if index >= 0 else 1)
        except Exception as exc:
            self._checkpoint_combo.addItem(f"Checkpoint list unavailable: {exc}", "")
        finally:
            self._checkpoint_combo.blockSignals(False)
        self._refresh_checkpoint_changes()

    def refresh_checkpoint_review(self):
        """Public Qt-thread entry point used when an agent job completes."""
        self._refresh_checkpoints(select_latest=False)

    def _refresh_checkpoint_changes(self, *_):
        self._change_tree.clear()
        self._diff_view.clear()
        checkpoint_id = self._checkpoint_combo.currentData()
        if not self._project or not checkpoint_id:
            return
        try:
            from core.developer.checkpoints import changed_files
            changes = changed_files(self._project, str(checkpoint_id))
            for change in changes:
                item = QTreeWidgetItem([
                    change["path"], change["kind"].upper(),
                    "REVIEWED" if change.get("reviewed") else "UNREVIEWED",
                ])
                item.setData(0, Qt.ItemDataRole.UserRole, change["path"])
                self._change_tree.addTopLevelItem(item)
            if changes:
                self._change_tree.setCurrentItem(self._change_tree.topLevelItem(0))
            else:
                self._diff_view.setPlainText("No project file changes since this checkpoint.")
        except Exception as exc:
            self._diff_view.setPlainText(f"Could not compare this checkpoint: {exc}")

    def _show_change_diff(self, current, _previous):
        checkpoint_id = self._checkpoint_combo.currentData()
        relative = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        if not self._project or not checkpoint_id or not relative:
            self._diff_view.clear()
            return
        try:
            from core.developer.checkpoints import unified_diff
            diff = unified_diff(self._project, str(checkpoint_id), str(relative))
            self._diff_view.setPlainText(diff or "No textual diff is available for this file.")
        except Exception as exc:
            self._diff_view.setPlainText(f"Could not read file diff: {exc}")

    def _selected_change_paths(self) -> list[str]:
        return list(dict.fromkeys(
            str(item.data(0, Qt.ItemDataRole.UserRole))
            for item in self._change_tree.selectedItems()
            if item.data(0, Qt.ItemDataRole.UserRole)))

    def _mark_selected_reviewed(self):
        paths = self._selected_change_paths()
        checkpoint_id = self._checkpoint_combo.currentData()
        if not paths or not checkpoint_id or not self._project:
            self.append_terminal("Select changed files to mark as reviewed.")
            return
        try:
            from core.developer.checkpoints import mark_reviewed
            marked = mark_reviewed(self._project, str(checkpoint_id), paths)
            from core import audit
            audit.record("developer_diff_review", {"project": self._project,
                         "checkpoint": str(checkpoint_id), "files": marked},
                         "read_only", "user", "reviewed")
            self._emit_developer_event("checkpoint.reviewed", checkpoint=str(checkpoint_id),
                                       files=marked)
            self.append_terminal(f"Marked {len(marked)} file(s) reviewed.")
            self._refresh_checkpoint_changes()
        except Exception as exc:
            self.append_terminal(f"Could not mark files reviewed: {exc}")

    def _restore_selected_changes(self):
        paths = self._selected_change_paths()
        checkpoint_id = self._checkpoint_combo.currentData()
        if not paths or not checkpoint_id or not self._project:
            self.append_terminal("Select changed files to restore.")
            return
        path_list = "\n".join(f"• {path}" for path in paths)
        answer = QMessageBox.warning(
            self, "Restore selected project files?",
            "This replaces selected files with their checkpoint versions and "
            "removes selected files that were created after the checkpoint. "
            "This cannot be undone by the editor.\n\n" + path_list,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        root = Path(self._project).resolve()
        editors_to_reload = {}
        dirty_affected = []
        for editor, state in self._editor_sessions.items():
            try:
                relative = state["path"].resolve().relative_to(root).as_posix()
            except (ValueError, OSError):
                continue
            if relative in paths:
                editors_to_reload[relative] = state["path"]
                if state["dirty"]:
                    dirty_affected.append(editor)
        if dirty_affected:
            discard = QMessageBox.question(
                self, "Unsaved editor changes",
                "Restoring these files will discard their unsaved editor contents. Continue?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if discard != QMessageBox.StandardButton.Discard:
                return
            for editor in dirty_affected:
                self._editor_sessions[editor]["dirty"] = False
                editor.document().setModified(False)
        before_restore = None
        try:
            from core.developer.checkpoints import create_checkpoint, restore_files
            before_restore = create_checkpoint(self._project, "Before dashboard restore")
            restored = restore_files(self._project, str(checkpoint_id), paths)
            root = Path(self._project).resolve(strict=True)
            expected = {}
            for relative in restored:
                target = (root / relative).resolve()
                expected[relative] = (hashlib.sha256(target.read_bytes()).hexdigest()
                                      if target.is_file() else None)

            def undo_restore():
                for relative, digest in expected.items():
                    target = (root / relative).resolve()
                    current = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
                    if current != digest:
                        return ("A restored file changed after the restore; "
                                "kept the newer project contents.")
                files = restore_files(root, before_restore["id"], restored)
                return f"Returned {len(files)} file(s) to their pre-restore contents."

            from core.undo import push_undo
            push_undo(self._undo_scope_prefix() +
                      "restore selected project files from a checkpoint", undo_restore)
            from core import audit
            audit.record("developer_checkpoint_restore",
                         {"project": self._project, "checkpoint": str(checkpoint_id),
                          "files": restored}, "destructive", "user", "restored")
            self._emit_developer_event("checkpoint.restored", checkpoint=str(checkpoint_id),
                                       files=restored)
            self.append_terminal(f"Restored {len(restored)} file(s) from checkpoint.")
            for relative in restored:
                path = editors_to_reload.get(relative)
                if path is not None:
                    self.open_file(str(path), force_reload=True)
            self._refresh_checkpoint_changes()
            self._refresh_git()
        except Exception as exc:
            if before_restore:
                try:
                    from core.developer.checkpoints import restore_files
                    restore_files(self._project, before_restore["id"], paths)
                except Exception:
                    pass
            self.append_terminal(f"Could not restore selected files: {exc}")

    def open_file(self, file_path: str, force_reload: bool = False) -> bool:
        """Open a project file in the built-in editor, preserving unsaved work."""
        try:
            root = Path(self._project).resolve(strict=True)
            path = Path(file_path).expanduser().resolve(strict=True)
            path.relative_to(root)
            if _is_sensitive_project_file(path, root):
                raise PermissionError("credential, database, and secret files are hidden from the editor")
            if not path.is_file():
                raise ValueError("not a file")
            if path.stat().st_size > 1_500_000:
                raise ValueError("file is larger than the 1.5 MB editor limit")
        except Exception as exc:
            self.append_terminal(f"Could not open file in editor: {exc}")
            return False
        state = next((item for item in self._editor_sessions.values()
                      if item["path"] == path), None)
        if state and not force_reload:
            self._editor_tabs.setCurrentWidget(state["editor"])
            self._workspace_tabs.setCurrentIndex(1)
            return True
        if state:
            self._editor_tabs.setCurrentWidget(state["editor"])
            if state["dirty"] and not self._confirm_editor_change():
                return False
        try:
            raw = path.read_bytes()
            if b"\0" in raw[:8192]:
                raise ValueError("binary files cannot be opened in the code editor")
            bom = raw.startswith(b"\xef\xbb\xbf")
            text = raw.decode("utf-8-sig")
        except Exception as exc:
            self.append_terminal(f"Could not read {path.name}: {exc}")
            return False

        if state:
            editor = state["editor"]
            editor.blockSignals(True)
            editor.setPlainText(text.replace("\r\n", "\n").replace("\r", "\n"))
            editor.document().setModified(False)
            editor.blockSignals(False)
            state.update(newline="\r\n" if "\r\n" in text else "\n",
                         bom=bom, dirty=False)
            state["highlighter"].rehighlight()
            tab_index = self._editor_tabs.indexOf(editor)
            self._editor_tabs.setTabText(tab_index, path.name)
        else:
            if self._editor_tabs.count() == 1 and not self._editor_sessions:
                placeholder = self._editor_tabs.widget(0)
                self._editor_tabs.removeTab(0)
                placeholder.deleteLater()
            editor = CodeEditor()
            self._attach_editor_context_menu(editor)
            editor.blockSignals(True)
            editor.setPlainText(text.replace("\r\n", "\n").replace("\r", "\n"))
            editor.document().setModified(False)
            editor.blockSignals(False)
            highlighter = _CodeHighlighter(editor.document())
            state = {"editor": editor, "path": path,
                     "newline": "\r\n" if "\r\n" in text else "\n",
                     "bom": bom, "dirty": False, "highlighter": highlighter}
            self._editor_sessions[editor] = state
            editor.textChanged.connect(lambda source=editor: self._editor_changed(source))
            editor.cursorPositionChanged.connect(self._update_cursor_status)
            self._editor_tabs.addTab(editor, path.name)
            self._editor_tabs.setTabsClosable(True)
        self._editor_tabs.setCurrentWidget(editor)
        self._workspace_tabs.setCurrentIndex(1)
        self._editor_tab_changed(self._editor_tabs.currentIndex())
        self.append_terminal(f"Opened in built-in editor: {path.name}")
        return True

    def _confirm_editor_change(self) -> bool:
        answer = QMessageBox.question(
            self, "Unsaved code changes",
            "Save changes to the current file before switching files?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._save_editor_file()
        return answer == QMessageBox.StandardButton.Discard

    def _editor_changed(self, editor=None):
        source = editor or self._code_editor
        state = self._editor_sessions.get(source)
        if state is None:
            return
        state["dirty"] = True
        source.document().setModified(True)
        for tabs in (self._editor_tabs, self._split_editor_tabs):
            tab_index = tabs.indexOf(source)
            if tab_index >= 0:
                tabs.setTabText(tab_index, state["path"].name + " *")
        if source == self._code_editor:
            self._editor_dirty = True
            self._editor_status.setText("● MODIFIED · NOT SAVED")
            self._editor_status.setStyleSheet(f"color:{C.ACC2};padding:4px")

    def _save_editor_file(self) -> bool:
        state = self._active_editor_state()
        path = state["path"] if state else None
        editor = self._code_editor
        if path is None or state is None:
            self.append_terminal("Open a project source file before saving.")
            return False
        from core import developer_workspace
        if not developer_workspace.can_build(self._project):
            self.append_terminal(
                "Editor saves are blocked. Approve a project plan and trust this workspace first.")
            return False
        temporary = ""
        try:
            root = Path(self._project).resolve(strict=True)
            path = path.resolve(strict=True)
            path.relative_to(root)
            if _is_sensitive_project_file(path, root):
                raise PermissionError("credential and secret files cannot be saved in this editor")
            text = editor.toPlainText().replace("\r\n", "\n").replace("\r", "\n")
            if state["newline"] == "\r\n":
                text = text.replace("\n", "\r\n")
            data = (("\ufeff" if state["bom"] else "") + text).encode("utf-8")
            fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
            os.replace(temporary, path)
            temporary = ""
        except Exception as exc:
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
            self.append_terminal(f"Could not save {path.name}: {exc}")
            return False
        state["dirty"] = False
        editor.document().setModified(False)
        for tabs in (self._editor_tabs, self._split_editor_tabs):
            index = tabs.indexOf(editor)
            if index >= 0:
                tabs.setTabText(index, path.name)
        self._editor_dirty = False
        self._editor_status.setText("SAVED · UTF-8" + (" · CRLF" if state["newline"] == "\r\n" else " · LF"))
        self._editor_status.setStyleSheet(f"color:{C.GREEN};padding:4px")
        self._update_editor_permissions()
        self.append_terminal(f"Saved from built-in editor: {path}")
        try:
            from core import audit
            audit.record("developer_editor_save", {"path": str(path)},
                         "reversible_write", "user", "saved", "atomic replace")
        except Exception:
            pass
        return True

    def _reload_editor_file(self):
        if self._editor_path is not None:
            self.open_file(str(self._editor_path), force_reload=True)

    def _clear_editor(self):
        self._split_editor_tabs.blockSignals(True)
        while self._split_editor_tabs.count():
            widget = self._split_editor_tabs.widget(0)
            self._split_editor_tabs.removeTab(0)
            widget.deleteLater()
        self._split_editor_tabs.blockSignals(False)
        self._split_editor_tabs.hide()
        self._editor_tabs.blockSignals(True)
        while self._editor_tabs.count():
            widget = self._editor_tabs.widget(0)
            self._editor_tabs.removeTab(0)
            widget.deleteLater()
        self._editor_tabs.blockSignals(False)
        self._editor_sessions.clear()
        self._code_editor = CodeEditor()
        self._code_editor.setReadOnly(True)
        self._editor_tabs.addTab(self._code_editor, "NO FILE")
        self._editor_tabs.setTabsClosable(False)
        self._editor_path = None
        self._editor_dirty = False
        self._editor_newline = "\n"
        self._editor_bom = False
        self._editor_path_label.setText("Select a file from PROJECT FILES")
        self._editor_status.setText("READ ONLY UNTIL A PROJECT FILE IS OPEN")
        self._editor_status.setStyleSheet(f"color:{C.TEXT_DIM};padding:4px")
        self._save_file_action.setEnabled(False)
        self._reload_file_action.setEnabled(False)

    def _workspace_tab_changed(self, index: int):
        if index == 0 and self.isVisible():
            self._reactor_core.start_animation()
        else:
            self._reactor_core.stop_animation()
        if index == 2:
            self._refresh_checkpoints()
        if index == 4:
            self._refresh_session_feed()
        if index == self._workspace_tabs.indexOf(self._source_control_page):
            self._refresh_source_control()

    def _ask_agent(self, agent: str, task: str):
        if not self._selected_file:
            self.append_terminal("Select a source file in the project tree first.")
            return
        request = (f"Start a background task with agent {agent}. Task: {task} "
                   f"Project: {self._project}. Attach this file: {self._selected_file}. "
                   "Keep the task read-only and return a concise report.")
        self._ask(request)

    def _send_input(self):
        request = self._input.text().strip()
        if request:
            self._input.clear()
            if request.startswith("/") and self._run_slash_command(request):
                return
            self._ask(request)

    def _run_slash_command(self, request: str) -> bool:
        command, _, argument = request.partition(" ")
        command = command.casefold()
        argument = argument.strip()
        if command in {"/help", "/commands"}:
            builtins = ("/plan · /build · /review · /test · /lint · /format · "
                        "/typecheck · /fix · /explain · /refactor · /add-tests · /undo · /clear")
            custom = []
            if self._project:
                try:
                    from core.developer.commands import list_commands
                    custom = ["/" + item["name"] for item in list_commands(self._project)]
                except Exception as exc:
                    self.append_terminal(f"Could not load project commands: {exc}")
            self.append_terminal("Commands: " + builtins +
                                 (" · Project: " + " · ".join(custom) if custom else
                                  " · No custom commands. Add Markdown files in .jarvis/commands/"))
            return True
        if command == "/plan":
            from core import developer_workspace
            self._workspace_tabs.setCurrentIndex(3)
            if argument:
                self._plan_goal.setText(argument)
            self._work_mode_combo.setCurrentText("Plan")
            self._plan_status.setText(
                "PLAN MODE · review requirements and tasks before approval"
                if developer_workspace.work_mode() == "plan" else
                "Current work mode was kept because open editor changes need attention.")
            return True
        if command == "/review":
            self._workspace_tabs.setCurrentIndex(2)
            self._work_mode_combo.setCurrentText("Review")
            from core import developer_workspace
            self.append_terminal(
                "Review Mode active. Project writes and runs are blocked."
                if developer_workspace.work_mode() == "review" else
                "Review Mode was not activated; resolve open editor changes first.")
            return True
        if command == "/build":
            from core import developer_workspace
            if not developer_workspace.can_build(self._project):
                self.append_terminal("Build is locked. Trust the project and approve a saved plan first.")
                self._workspace_tabs.setCurrentIndex(3)
                return True
            self._approve_and_build()
            return True
        if command in {"/test", "/lint", "/format", "/typecheck"}:
            if not self._project:
                self.append_terminal("Choose a project before selecting a check command.")
                return True
            try:
                from core.developer.checks import command_for
                check_command = command_for(self._project, command[1:])
            except Exception as exc:
                self.append_terminal(f"Could not prepare that check: {exc}")
                return True
            self._run_command.setText(check_command)
            self.append_terminal(
                f"Suggested {command[1:]} command: {check_command} · Review it, then press Run and approve. "
                "Required check tools are not installed automatically.")
            return True
        if command == "/undo":
            from core import undo
            label = undo.peek()
            if self._project and label.startswith(self._undo_scope_prefix()):
                self.append_terminal(undo.undo_last())
            else:
                self.append_terminal("There is no reversible file action for this selected project to undo.")
            return True
        if command == "/clear":
            self._chat.clear()
            self.append_terminal("Developer chat cleared. Session event history is retained.")
            return True
        if command == "/explain":
            target = argument or self._selected_file
            if not target:
                self.append_terminal("Select a file or use /explain <question>.")
            else:
                self._ask(f"Explain this project source or question: {target}")
            return True
        if command == "/fix":
            target = argument or self._selected_file
            if not target:
                self.append_terminal("Select a file or use /fix <issue>.")
            else:
                self._ask(f"Diagnose and fix this project issue: {target}")
            return True
        if command in {"/refactor", "/add-tests"}:
            target = argument or self._selected_file
            if not target:
                self.append_terminal(
                    f"Select a source file or use {command} <target> first.")
            elif command == "/refactor":
                self._ask(
                    f"Refactor the selected project source with this goal: {target}. "
                    "Keep behavior compatible, explain the intended change, and make edits "
                    "only through the approved Developer Mode plan and checkpoint review.")
            else:
                self._ask(
                    f"Add focused tests for this project target: {target}. "
                    "Use the existing test conventions, do not execute tests automatically, "
                    "and route all file edits through the approved plan and checkpoint review.")
            return True
        if self._project:
            try:
                from core.developer.commands import get_command, render_prompt
                custom = get_command(self._project, command)
            except Exception as exc:
                self.append_terminal(f"Could not load project command: {exc}")
                return True
            if custom:
                prompt = render_prompt(custom, argument)
                answer = QMessageBox.question(
                    self, f"Run /{custom['name']}?",
                    f"{custom['title']}\n\nDeclared effects: {custom['effects']}\n\n"
                    f"This sends the following request to JARVIS. Agent writes and project commands "
                    f"still require their normal approvals.\n\n{prompt[:4000]}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self._emit_developer_event("chat.requested", command_name=custom["name"],
                                               character_count=len(prompt))
                    self._ask(prompt)
                else:
                    self.append_terminal(f"/{custom['name']} cancelled.")
                return True
        return False

    def append_terminal(self, message: str):
        self._terminal.appendPlainText(str(message))

    def append_activity(self, message: str):
        self.append_terminal(message)
        text = str(message or "")
        lowered = text.lower()
        if "checkpoint created:" in lowered:
            match = re.search(r"checkpoint created:\s*([a-f0-9]{32})", text, re.IGNORECASE)
            self._emit_developer_event("checkpoint.created",
                                       checkpoint=match.group(1) if match else "")
            self._refresh_checkpoints(select_latest=True)
        if "background task started" in lowered:
            self._reactor_core.set_active(True)
        elif any(word in lowered for word in ("background task finished", "background task cancelled", "background task failed")):
            self._reactor_core.set_active(False)
        if ": " in text and not text.startswith(("SYS:", "ERR:", "You: ", "[")):
            self._chat.addTopLevelItem(QTreeWidgetItem([text]))
            self._chat.scrollToBottom()

    def set_mode(self, mode: str):
        active = mode == "open"
        self._mode.setText("● DEVELOPER MODE" if active else "○ ASSISTANT MODE")
        self._mode.setStyleSheet(f"color:{C.GREEN if active else C.TEXT_DIM};padding:8px;border:1px solid {C.BORDER}")
        if active:
            self.show()
            self.raise_()
            self.activateWindow()
            self._assistant_reactor.start_animation()
            if self._workspace_tabs.currentIndex() == 0:
                self._reactor_core.start_animation()
            else:
                self._reactor_core.stop_animation()
        else:
            self._reactor_core.stop_animation()
            self._assistant_reactor.stop_animation()
            self.hide()

    def _close_mode(self):
        self.set_mode("close")
        self.exit_requested.emit()

    def closeEvent(self, event):
        # The window's close button hides this workspace; the main HUD stays up.
        event.ignore()
        self._reactor_core.stop_animation()
        self._assistant_reactor.stop_animation()
        self.hide()
        self.exit_requested.emit()
