"""Built-in zero-dependency MCP Server (JSON-RPC 2.0 over stdio) for SkydiveLocal.

Allows external MCP clients (Cursor, Claude Code, Codex, Antigravity, etc.) to drive the
local desktop directly using SkydiveLocal's cross-platform PAL, native Windows OCR,
0~1000 normalized coordinates, and built-in high-risk safety checks.

Run:
    python -m skydive.mcp_server
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from typing import Any

from skydive.core.config import load_config
from skydive.core.engine import find_windows_app_shortcut, focus_windows_app_window
from skydive.core.protocol import Action, ActionType, classify_action_risk
from skydive.pal.factory import create_platform_drivers
from skydive.pal.windows.ocr import get_windows_ocr

_TOOLS: list[dict[str, Any]] = [
    {
        "name": "desktop_capture",
        "description": "Capture the full virtual desktop screenshot (JPEG base64) and return active window name.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "desktop_ocr_elements",
        "description": "Scan current desktop text elements with Windows native OCR and return exact 0~1000 normalized center coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "max_elements": {"type": "integer", "minimum": 1, "maximum": 100, "default": 40}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_click",
        "description": "Click on the desktop using 0~1000 normalized coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
                "clicks": {"type": "integer", "enum": [1, 2], "default": 1},
            },
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_type_text",
        "description": "Type text (supports Chinese/Unicode via clipboard paste) at the current cursor focus.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_hotkey",
        "description": "Press a keyboard shortcut such as ['ctrl', 'l'] or ['enter']. High-risk system hotkeys are blocked.",
        "inputSchema": {
            "type": "object",
            "properties": {"keys": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
            "required": ["keys"],
            "additionalProperties": False,
        },
    },
    {
        "name": "desktop_open_app",
        "description": "Focus an already-running desktop application window or launch it from Start Menu / Desktop shortcuts.",
        "inputSchema": {
            "type": "object",
            "properties": {"app_name": {"type": "string"}},
            "required": ["app_name"],
            "additionalProperties": False,
        },
    },
]


class SkydiveMCPServer:
    """Lightweight stdio MCP server exposing SkydiveLocal's desktop control primitives."""

    def __init__(self) -> None:
        self.cfg = load_config()
        drivers = create_platform_drivers(self.cfg, enable_overlay=False)
        self.capturer = drivers.capturer
        self.executor = drivers.executor
        self.accessibility = drivers.accessibility

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "skydive-local-mcp", "version": "0.2.0"},
                },
            }
        if method == "notifications/initialized":
            return None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _TOOLS}}
        if method == "tools/call":
            name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            try:
                content = self._call_tool(name, args)
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": content, "isError": False}}
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }
        if req_id is not None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return None

    def _call_tool(self, name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
        if name == "desktop_capture":
            frame = self.capturer.capture()
            fg = self.capturer.get_foreground_app_name()
            return [
                {"type": "text", "text": json.dumps({"foreground": fg, "width": frame.width, "height": frame.height}, ensure_ascii=False)},
                {"type": "image", "data": base64.b64encode(frame.jpeg_bytes).decode("ascii"), "mimeType": "image/jpeg"},
            ]
        if name == "desktop_ocr_elements":
            frame = self.capturer.capture()
            limit = int(args.get("max_elements", 40))
            els = get_windows_ocr().recognize_frame(frame, max_elements=limit) if sys.platform == "win32" else []
            out = [
                {
                    "text": el.name,
                    "center": [round((el.box.x1 + el.box.x2) / 2, 1), round((el.box.y1 + el.box.y2) / 2, 1)],
                    "box": [el.box.x1, el.box.y1, el.box.x2, el.box.y2],
                }
                for el in els
            ]
            return [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]
        if name == "desktop_click":
            x = float(args["x"])
            y = float(args["y"])
            button = str(args.get("button", "left"))
            clicks = int(args.get("clicks", 1))
            self.executor.click(x, y, button=button, clicks=clicks)
            return [{"type": "text", "text": f"Clicked ({x:.1f}, {y:.1f}) button={button} clicks={clicks}"}]
        if name == "desktop_type_text":
            text = str(args["text"])
            risk = classify_action_risk(
                Action(type=ActionType.TYPE_TEXT, text=text),
                self.cfg.safety.high_risk_hotkeys,
                self.cfg.safety.high_risk_command_keywords,
            )
            if risk:
                raise PermissionError(f"Blocked high-risk text input: {'; '.join(risk)}")
            self.executor.type_text(text)
            return [{"type": "text", "text": f"Typed {len(text)} chars"}]
        if name == "desktop_hotkey":
            keys = [str(k) for k in args["keys"]]
            risk = classify_action_risk(
                Action(type=ActionType.HOTKEY, keys=keys),
                self.cfg.safety.high_risk_hotkeys,
                self.cfg.safety.high_risk_command_keywords,
            )
            if risk:
                raise PermissionError(f"Blocked high-risk hotkey: {'; '.join(risk)}")
            self.executor.hotkey(keys)
            return [{"type": "text", "text": f"Pressed hotkey {'+'.join(keys)}"}]
        if name == "desktop_open_app":
            app_name = str(args["app_name"]).strip()
            if focus_windows_app_window(app_name):
                return [{"type": "text", "text": f"Focused existing window: {app_name}"}]
            shortcut = find_windows_app_shortcut(app_name)
            if shortcut is not None and sys.platform == "win32":
                os.startfile(str(shortcut))  # type: ignore[attr-defined]
                return [{"type": "text", "text": f"Launched shortcut: {shortcut.stem}"}]
            subprocess.Popen([app_name], shell=(sys.platform == "win32"))
            return [{"type": "text", "text": f"Launched app: {app_name}"}]
        raise ValueError(f"Unknown tool: {name}")


def main() -> None:
    server = SkydiveMCPServer()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        resp = server.handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
