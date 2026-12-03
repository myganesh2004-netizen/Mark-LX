from __future__ import annotations

import asyncio
import importlib.util
import json
import platform
from datetime import datetime, timedelta
from pathlib import Path

from plugins._lviii_helper import approval, json_result, payload


PLUGIN = payload(
    "jarvis_desktop",
    (
        "Unified desktop assistant integration: audit configuration, inspect the screen, "
        "click or type only after approval, capture/OCR, search memory and notes, run "
        "background tasks, and inspect MCP/provider/voice configuration."
    ),
    {
        "action": {
            "type": "STRING",
            "enum": [
                "audit",
                "screen_look",
                "screenshot",
                "ocr",
                "click",
                "type",
                "press",
                "window_list",
                "memory_search",
                "memory_remember",
                "memory_forget",
                "task_start",
                "task_list",
                "task_cancel",
                "task_status",
                "task_result",
                "task_finish",
                "task_steer",
                "task_agents",
                "mcp_list",
                "mcp_call",
                "provider_status",
                "voice_status",
                "second_brain_status",
                "second_brain_setup",
                "second_brain_search",
                "routines_list",
                "routine_add",
                "routine_update",
                "routine_remove",
                "routine_run",
                "modes_list",
                "mode_switch",
                "camera_capture",
                "live_status",
                "live_submit",
                "draw",
            ],
        },
        "query": {"type": "STRING"},
        "text": {"type": "STRING"},
        "title": {"type": "STRING"},
        "element": {"type": "STRING"},
        "role": {"type": "STRING"},
        "eid": {"type": "INTEGER"},
        "x": {"type": "INTEGER"},
        "y": {"type": "INTEGER"},
        "key": {"type": "STRING"},
        "output": {"type": "STRING"},
        "task": {"type": "STRING"},
        "agent": {"type": "STRING"},
        "task_id": {"type": "STRING"},
        "minutes": {"type": "INTEGER"},
        "rounds": {"type": "INTEGER"},
        "server": {"type": "STRING"},
        "transport": {"type": "STRING", "enum": ["stdio", "sse"]},
        "url": {"type": "STRING"},
        "arguments": {"type": "OBJECT"},
        "folder": {"type": "STRING"},
        "mode": {"type": "STRING"},
        "routine_id": {"type": "STRING"},
        "routine_name": {"type": "STRING"},
        "kind": {"type": "STRING", "enum": ["say", "prompt", "task"]},
        "at": {"type": "STRING"},
        "every_minutes": {"type": "INTEGER"},
        "enabled": {"type": "BOOLEAN"},
        "note": {"type": "STRING"},
        "box": {"type": "ARRAY", "items": {"type": "INTEGER"}},
    },
    ["action"],
)


PLUGIN_SETTINGS = {
    "namespace": "jarvis_desktop",
    "title": "Jarvis Desktop Integration",
    "fields": [
        {"key": "second_brain", "label": "Second-brain folder", "type": "text", "default": ""},
        {"key": "default_mode", "label": "Default assistant mode", "type": "text", "default": "assistant"},
        {"key": "allow_screen_actions", "label": "Allow screen actions", "type": "boolean", "default": False},
    ],
}


from project_paths import get_base_dir


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _audit() -> str:
    checks = {}

    try:
        from memory.config_manager import get_gemini_key, is_configured, get_provider_mode
        checks["gemini"] = {
            "configured": bool(get_gemini_key()),
            "provider_mode": get_provider_mode(),
            "app_configured": bool(is_configured()),
        }
    except Exception as exc:
        checks["gemini"] = {"configured": False, "error": str(exc)}

    try:
        from core.screenview import look
        view = look(budget_s=3.0, allow_ocr=False)
        checks["screen_view"] = {
            "available": True,
            "source": view.source,
            "degraded": view.degraded,
            "elements": len(view.elements),
        }
    except Exception as exc:
        checks["screen_view"] = {"available": False, "error": str(exc)}

    try:
        from core.screenact import available
        can_act, reason = available()
        checks["screen_actuation"] = {"available": can_act, "reason": reason}
    except Exception as exc:
        checks["screen_actuation"] = {"available": False, "error": str(exc)}

    checks["camera"] = {"available": _module_available("cv2")}
    checks["screen_capture"] = {"available": _module_available("mss") and _module_available("PIL")}
    checks["ocr"] = {"available": _module_available("pytesseract") or _module_available("rapidocr_onnxruntime")}
    checks["voice"] = {
        "sounddevice": _module_available("sounddevice"),
        "wake_word": _module_available("openwakeword"),
        "platform": platform.system(),
    }
    checks["memory"] = {
        "semantic": _module_available("sqlite3"),
        "tasks": (get_base_dir(__file__, levels=2) / "core" / "tasks").is_dir(),
        "routines": (get_base_dir(__file__, levels=2) / "core" / "routines").is_dir(),
        "knowledge": (get_base_dir(__file__, levels=2) / "core" / "knowledge.py").is_file(),
    }
    checks["mcp"] = {"available": _module_available("mcp")}
    try:
        from plugins import smartphone_access
        package = smartphone_access
        conn = getattr(package, "_connection", None)
        checks["smartphone"] = {
            "available": True,
            "connected": bool(conn and getattr(conn, "connected", False)),
        }
    except Exception as exc:
        checks["smartphone"] = {"available": False, "error": str(exc)}

    try:
        from core.doctor import run_doctor
        doctor = run_doctor()
        checks["doctor"] = doctor
    except Exception as exc:
        checks["doctor"] = {"healthy": False, "error": str(exc)}

    return json_result("done", "jarvis_desktop", audit=checks)


def _screen_look() -> str:
    try:
        from core.screenview import look
        view = look(budget_s=4.0, allow_ocr=True)
        elements = [e.to_dict() for e in view.find(limit=50)]
        return json_result(
            "done",
            "jarvis_desktop",
            source=view.source,
            degraded=view.degraded,
            reason=view.reason,
            app=view.app,
            title=view.title,
            elements=elements,
            windows=view.windows[:40],
        )
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=f"screen inspection failed: {exc}")


def _screenshot(output: str) -> str:
    try:
        if not approval("jarvis_desktop", "reversible_write", "Capture a screen image", None):
            return json_result("failed", "jarvis_desktop", reason="approval denied")
        from actions.screen_processor import _capture_screen
        image, mime = _capture_screen()
        destination = Path(output).expanduser() if output else Path.home() / "Desktop" / "jarvis_screenshot.jpg"
        if not destination.is_absolute():
            destination = Path.home() / destination
        destination = destination.resolve()
        if not destination.is_relative_to(Path.home().resolve()):
            return json_result("failed", "jarvis_desktop", reason="Screenshot path must be inside the home directory")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(image)
        return json_result("done", "jarvis_desktop", path=str(destination), mime=mime)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _ocr() -> str:
    try:
        from actions.screen_processor import _capture_screen
        image, _mime = _capture_screen()
        import io
        from PIL import Image
        import pytesseract

        text = pytesseract.image_to_string(Image.open(io.BytesIO(image)))
        return json_result("done", "jarvis_desktop", text=text[:8000])
    except ImportError:
        return json_result("failed", "jarvis_desktop", reason="OCR dependencies are not installed")
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _resolve_target(element: str, eid, role: str):
    from core import screenview
    view = screenview.look(budget_s=4.0, allow_ocr=False)
    if eid is not None:
        for item in view.elements:
            if item.eid == int(eid):
                return item
    if element:
        matches = view.find(element, role=role, interactable_only=bool(element), limit=10)
        if matches:
            return matches[0]
    return None


def _click(parameters: dict) -> str:
    if not approval("jarvis_desktop", "reversible_write", "Click or activate a desktop control", None):
        return json_result("failed", "jarvis_desktop", reason="approval denied")
    try:
        from core.screenact import click
        eid = parameters.get("eid")
        element = str(parameters.get("element") or "")
        target = _resolve_target(element, eid, str(parameters.get("role") or ""))
        if target is None:
            x, y = parameters.get("x"), parameters.get("y")
            if x is not None and y is not None:
                from core.screenact import Point
                target = Point(int(x), int(y), origin="user")
            else:
                return json_result("failed", "jarvis_desktop", reason="No matching element or coordinate")
        act = click(target)
        return json_result("done" if act.ok else "failed", "jarvis_desktop",
                           action="click", detail=act.detail, target=act.target,
                           point=act.point, origin=act.origin, reason=act.error)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _type_text(parameters: dict) -> str:
    text = str(parameters.get("text") or "")
    if not text:
        return json_result("failed", "jarvis_desktop", reason="text is required")
    if not approval("jarvis_desktop", "reversible_write", "Type text into a desktop application", None):
        return json_result("failed", "jarvis_desktop", reason="approval denied")
    try:
        from core.screenact import type_text
        target = _resolve_target(
            str(parameters.get("element") or ""),
            parameters.get("eid"),
            str(parameters.get("role") or ""),
        )
        act = type_text(text, target=target)
        return json_result("done" if act.ok else "failed", "jarvis_desktop",
                           action="type", detail=act.detail, target=act.target,
                           point=act.point, origin=act.origin, reason=act.error)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _press(parameters: dict) -> str:
    key = str(parameters.get("key") or "")
    if not key:
        return json_result("failed", "jarvis_desktop", reason="key is required")
    if not approval("jarvis_desktop", "reversible_write", f"Send keyboard input: {key}", None):
        return json_result("failed", "jarvis_desktop", reason="approval denied")
    try:
        from core.screenact import press
        act = press(key)
        return json_result("done" if act.ok else "failed", "jarvis_desktop",
                           action="press", detail=act.detail, reason=act.error)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _window_list() -> str:
    try:
        from core.screenview import look
        view = look(budget_s=2.0, allow_ocr=False)
        return json_result("done", "jarvis_desktop", app=view.app, title=view.title, windows=view.windows)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _memory(action: str, parameters: dict) -> str:
    try:
        from core import semantic_memory
        if action == "memory_search":
            rows = semantic_memory.search(str(parameters.get("query") or ""), limit=20)
            return json_result("done", "jarvis_desktop", count=len(rows), rows=rows)
        if action == "memory_remember":
            text = str(parameters.get("text") or "")
            if not text:
                return json_result("failed", "jarvis_desktop", reason="text is required")
            if not approval("jarvis_desktop", "reversible_write", "Save text to semantic memory", None):
                return json_result("failed", "jarvis_desktop", reason="approval denied")
            row = semantic_memory.remember(text, "jarvis-desktop")
            return json_result("done", "jarvis_desktop", row=row)
        count = semantic_memory.forget(str(parameters.get("query") or ""))
        return json_result("done", "jarvis_desktop", forgotten=count)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _task(action: str, parameters: dict, player) -> str:
    try:
        from core.tasks.desktop import ensure
        engine = ensure(player)
        if action == "task_start":
            task = str(parameters.get("task") or "")
            if not task:
                return json_result("failed", "jarvis_desktop", reason="task is required")
            if not approval("jarvis_desktop", "reversible_write", "Start a background task", player):
                return json_result("failed", "jarvis_desktop", reason="approval denied")
            row = engine.start(
                task,
                agent=str(parameters.get("agent") or "general"),
                minutes=parameters.get("minutes"),
                rounds=parameters.get("rounds"),
                deliver="panel",
                origin="plugin",
            )
            return json_result("started", "jarvis_desktop", task=row)
        if action == "task_list":
            return json_result("done", "jarvis_desktop", tasks=engine.list(limit=20))
        if action == "task_agents":
            agents = [
                {"name": name, "title": profile.title, "description": profile.description,
                 "tools": profile.tools, "minutes": profile.minutes}
                for name, profile in engine.agents(reload=True).items()
            ]
            return json_result("done", "jarvis_desktop", agents=agents)
        task_id = str(parameters.get("task_id") or "")
        if not task_id:
            return json_result("failed", "jarvis_desktop", reason="task_id is required")
        if action == "task_status":
            task = engine.get(task_id)
            return json_result("done" if task else "failed", "jarvis_desktop",
                               task=task, reason=None if task else "task not found")
        if action == "task_result":
            task = engine.get(task_id)
            return json_result("done" if task else "failed", "jarvis_desktop",
                               task=task, result=(task or {}).get("result"), report=(task or {}).get("report"))
        if action == "task_steer":
            ok = engine.steer(task_id, str(parameters.get("note") or ""))
            return json_result("done" if ok else "failed", "jarvis_desktop",
                               task_id=task_id, reason=None if ok else "task is not running")
        if action == "task_finish":
            ok = engine.cancel(task_id, finish=True)
            return json_result("done" if ok else "failed", "jarvis_desktop",
                               task_id=task_id, reason=None if ok else "task is not running")
        if action == "task_cancel":
            cancelled = engine.cancel(task_id)
            return json_result("done" if cancelled else "failed", "jarvis_desktop",
                               task_id=task_id, reason=None if cancelled else "task not found")
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _mcp(action: str, parameters: dict) -> str:
    try:
        from core.mcp_client import is_available
        if not is_available():
            return json_result("failed", "jarvis_desktop", reason="MCP package is not installed")

        transport = str(parameters.get("transport") or "stdio")
        location = str(parameters.get("url") or parameters.get("server") or "")
        if not location:
            return json_result("failed", "jarvis_desktop", reason="server or url is required")

        if action == "mcp_call" and not approval(
            "jarvis_desktop", "external_send", "Invoke a tool on an MCP server", None
        ):
            return json_result("failed", "jarvis_desktop", reason="approval denied")

        from core.mcp_client import MCPClient

        async def run():
            client = MCPClient()
            try:
                args = parameters.get("arguments") or []
                if not isinstance(args, list):
                    args = []
                await client.connect(transport, location, args if transport == "stdio" else None)
                if action == "mcp_list":
                    return await client.list_tools()
                tool = str(parameters.get("text") or "")
                if not tool:
                    raise RuntimeError("tool name is required")
                return await client.execute_tool(tool, parameters.get("arguments") or {})
            finally:
                await client.close()

        result = asyncio.run(run())
        if action == "mcp_list":
            return json_result("done", "jarvis_desktop", tools=result)
        return json_result("done", "jarvis_desktop", result=result)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _provider_status() -> str:
    try:
        from memory.config_manager import get_provider_mode, get_providers, get_pipeline, get_gemini_key
        return json_result(
            "done",
            "jarvis_desktop",
            mode=get_provider_mode(),
            providers=get_providers(),
            pipeline=get_pipeline(),
            gemini_configured=bool(get_gemini_key()),
        )
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _voice_status() -> str:
    try:
        from memory.config_manager import (
            get_voice,
            get_wake_word_enabled,
            get_push_to_talk_enabled,
            get_input_device,
            get_output_device,
        )
        return json_result(
            "done",
            "jarvis_desktop",
            voice=get_voice(),
            wake_word=get_wake_word_enabled(),
            push_to_talk=get_push_to_talk_enabled(),
            input_device=get_input_device(),
            output_device=get_output_device(),
        )
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _second_brain_status() -> str:
    try:
        from memory.config_manager import get_plugin_config
        cfg = get_plugin_config("jarvis_desktop")
        raw = str(cfg.get("second_brain") or "").strip()
        if not raw:
            return json_result("done", "jarvis_desktop", configured=False,
                               recommended=str(get_base_dir(__file__, levels=2) / "memory" / "second_brain"))
        root = Path(raw).expanduser().resolve()
        if not root.is_dir():
            return json_result("done", "jarvis_desktop", configured=True, exists=False, root=str(root))
        subdirs = {
            name: str(root / name)
            for name in ("_raw", "_context", "_research", "projects", ".agents")
            if (root / name).is_dir()
        }
        return json_result("done", "jarvis_desktop", configured=True, exists=True,
                           root=str(root), subdirs=subdirs)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _second_brain_setup(parameters: dict) -> str:
    try:
        from memory.config_manager import save_plugin_config
        requested = str(parameters.get("folder") or "").strip()
        root = Path(requested).expanduser().resolve() if requested else (get_base_dir(__file__, levels=2) / "memory" / "second_brain")
        home = Path.home().resolve()
        if not root.is_relative_to(home):
            return json_result("failed", "jarvis_desktop", reason="Second-brain folder must be inside the home directory")
        if not approval("jarvis_desktop", "reversible_write", "Create or configure the second-brain folder", None):
            return json_result("failed", "jarvis_desktop", reason="approval denied")

        subdirs = ("_raw", "_context", "_research", "projects", ".agents")
        root.mkdir(parents=True, exist_ok=True)
        for name in subdirs:
            (root / name).mkdir(parents=True, exist_ok=True)
        agents = root / "AGENTS.md"
        if not agents.exists():
            agents.write_text(
                "# AGENTS.md\n\n"
                "- Read `_context` before answering.\n"
                "- Treat `_raw` as read-only evidence.\n"
                "- Put generated work in `_research`.\n"
                "- Keep projects inside `projects/`.\n"
                "- Keep agent skills under `.agents/skills/`.\n",
                encoding="utf-8",
            )
        context = root / "_context" / "index.md"
        if not context.exists():
            context.write_text("# Context\n\nNo long-term context has been added yet.\n", encoding="utf-8")
        save_plugin_config("jarvis_desktop", {"second_brain": str(root)})
        return json_result("done", "jarvis_desktop", root=str(root), agents=str(agents))
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _second_brain_search(parameters: dict) -> str:
    try:
        from memory.config_manager import get_plugin_config
        from core import knowledge
        cfg = get_plugin_config("jarvis_desktop")
        root = str(cfg.get("second_brain") or "").strip()
        if not root:
            return json_result("failed", "jarvis_desktop", reason="Second brain is not configured")
        count = knowledge.index_folder(root)
        rows = knowledge.search(str(parameters.get("query") or ""), 20)
        return json_result("done", "jarvis_desktop", indexed=count, results=rows)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _routines(action: str, parameters: dict) -> str:
    try:
        from core.routines import desktop
        engine = desktop.engine()
        if engine is None:
            return json_result("failed", "jarvis_desktop", reason="Routine engine is not attached to this session")
        if action == "routines_list":
            rows = engine.list() if hasattr(engine, "list") else []
            return json_result("done", "jarvis_desktop", routines=rows)
        if action == "routine_run":
            rid = str(parameters.get("routine_id") or "")
            if not rid:
                return json_result("failed", "jarvis_desktop", reason="routine_id is required")
            result = engine.run_now(rid)
            return json_result("done", "jarvis_desktop", routine_id=rid, result=result)
        if action == "routine_remove":
            rid = str(parameters.get("routine_id") or "")
            ok = engine.remove(rid)
            return json_result("done" if ok else "failed", "jarvis_desktop",
                               routine_id=rid, reason=None if ok else "routine not found")
        if action == "routine_update":
            rid = str(parameters.get("routine_id") or "")
            fields = {}
            if parameters.get("enabled") is not None:
                fields["enabled"] = bool(parameters["enabled"])
            if parameters.get("text") is not None:
                fields["text"] = str(parameters["text"])
            if not rid or not fields:
                return json_result("failed", "jarvis_desktop", reason="routine_id and a change are required")
            row = engine.update(rid, **fields)
            return json_result("done", "jarvis_desktop", routine=row)
        kind = str(parameters.get("kind") or "say")
        text = str(parameters.get("text") or "")
        trigger = None
        if parameters.get("at"):
            when = None
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%H:%M"):
                try:
                    parsed = datetime.strptime(str(parameters["at"]), fmt)
                    if fmt == "%H:%M":
                        now = datetime.now()
                        parsed = now.replace(hour=parsed.hour, minute=parsed.minute,
                                             second=0, microsecond=0)
                        if parsed <= now:
                            parsed += timedelta(days=1)
                    when = parsed.timestamp()
                    break
                except ValueError:
                    pass
            if when is None:
                return json_result("failed", "jarvis_desktop", reason="Invalid at time")
            trigger = {"type": "time", "rule": {"type": "once", "at_ts": when}}
        elif parameters.get("every_minutes"):
            trigger = {"type": "time", "rule": {"type": "interval",
                                                "minutes": int(parameters["every_minutes"]),
                                                "start": "00:00", "end": "23:59"}}
        if kind not in ("say", "prompt", "task") or trigger is None or not text:
            return json_result("failed", "jarvis_desktop",
                               reason="routine kind, text, and at/every_minutes are required")
        row = engine.add(name=str(parameters.get("routine_name") or text[:40]),
                         kind=kind, text=text, trigger=trigger,
                         deliver="voice", agent=str(parameters.get("agent") or "general"),
                         minutes=int(parameters.get("minutes") or 10))
        return json_result("done", "jarvis_desktop", routine=row)
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _modes(action: str, parameters: dict) -> str:
    try:
        from core import modes
        if action == "modes_list":
            return json_result("done", "jarvis_desktop", modes=modes.list_modes(),
                               current=modes.current_mode())
        slug = str(parameters.get("mode") or "")
        if not slug:
            return json_result("failed", "jarvis_desktop", reason="mode is required")
        ok = modes.switch_mode(slug)
        return json_result("done" if ok else "failed", "jarvis_desktop",
                           mode=slug, reason=None if ok else "unknown mode")
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _camera(player) -> str:
    try:
        from actions.screen_processor import _capture_camera
        image, mime = _capture_camera()
        if player is not None:
            player.show_camera_frame(image)
        return json_result("done", "jarvis_desktop", mime=mime, bytes=len(image))
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _live_status() -> str:
    try:
        from core import gemini
        from memory.config_manager import get_gemini_key
        return json_result(
            "done",
            "jarvis_desktop",
            live_model=gemini.live_model(),
            gemini_configured=bool(get_gemini_key()),
        )
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def _draw(parameters: dict, player) -> str:
    try:
        from actions.screen_processor import _capture_screen
        image, _mime = _capture_screen()
        from PIL import Image, ImageDraw
        import io

        pil = Image.open(io.BytesIO(image)).convert("RGB")
        draw = ImageDraw.Draw(pil)
        box = parameters.get("box")
        text = str(parameters.get("text") or "")
        if box and len(box) == 4:
            draw.rectangle(tuple(int(v) for v in box), outline="#00D4FF", width=5)
        if text:
            draw.rectangle((20, 20, min(pil.width - 20, 700), 90), fill=(18, 24, 38))
            draw.text((32, 38), text[:100], fill=(255, 255, 255))
        output = Path.home() / "Desktop" / "jarvis_annotation.png"
        pil.save(output)
        if player is not None:
            player.show_image(str(output), "JARVIS screen annotation")
        return json_result("done", "jarvis_desktop", path=str(output))
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "")
    try:
        if action == "audit":
            return _audit()
        if action == "screen_look":
            return _screen_look()
        if action == "screenshot":
            return _screenshot(str(parameters.get("output") or ""))
        if action == "ocr":
            return _ocr()
        if action == "click":
            return _click(parameters)
        if action == "type":
            return _type_text(parameters)
        if action == "press":
            return _press(parameters)
        if action == "window_list":
            return _window_list()
        if action in ("memory_search", "memory_remember", "memory_forget"):
            return _memory(action, parameters)
        if action in (
            "task_start", "task_list", "task_cancel", "task_status", "task_result",
            "task_finish", "task_steer", "task_agents",
        ):
            return _task(action, parameters, player)
        if action in ("mcp_list", "mcp_call"):
            return _mcp(action, parameters)
        if action == "provider_status":
            return _provider_status()
        if action == "voice_status":
            return _voice_status()
        if action == "second_brain_status":
            return _second_brain_status()
        if action == "second_brain_setup":
            return _second_brain_setup(parameters)
        if action == "second_brain_search":
            return _second_brain_search(parameters)
        if action in ("routines_list", "routine_add", "routine_update", "routine_remove", "routine_run"):
            return _routines(action, parameters)
        if action in ("modes_list", "mode_switch"):
            return _modes(action, parameters)
        if action == "camera_capture":
            return _camera(player)
        if action == "live_status":
            return _live_status()
        if action == "live_submit":
            text = str(parameters.get("text") or "")
            submit = getattr(player, "submit_text_command", None) if player is not None else None
            if not text or submit is None:
                return json_result("unverified", "jarvis_desktop",
                                   reason="Live text submission is unavailable")
            ok = bool(submit(text))
            return json_result("done" if ok else "unverified", "jarvis_desktop",
                               submitted=text[:500], reason=None if ok else "session did not accept the command")
        if action == "draw":
            return _draw(parameters, player)
        return json_result("failed", "jarvis_desktop", reason=f"unknown action: {action}")
    except Exception as exc:
        return json_result("failed", "jarvis_desktop", reason=str(exc))
