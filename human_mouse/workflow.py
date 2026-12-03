"""Workflow validation, formatting, JSON serialization, presets, and execution runner."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .backend import DryRunBackend, MouseBackend
from .controller import FailsafeTriggered, HumanMouse
from .profiles import get_profile
from .win32_backend import VK_ESCAPE, resolve_vk

ACTION_SPECS: list[tuple[str, str]] = [
    ("click", "点击坐标"),
    ("double_click", "双击坐标"),
    ("right_click", "右键点击"),
    ("move", "移动鼠标"),
    ("move_rel", "相对移动"),
    ("drag", "拖拽操作"),
    ("type", "输入文本"),
    ("press", "按下单键"),
    ("hotkey", "组合快捷键"),
    ("scroll", "滚动滚轮"),
    ("pause", "等待停顿"),
    ("open_url", "打开网址"),
    ("loop", "循环组合"),
]

_ACTION_LABELS: dict[str, str] = dict(ACTION_SPECS)
_BUTTON_LABELS: dict[str, str] = {"left": "左键", "right": "右键", "middle": "中键"}
_VALID_BUTTONS = frozenset(_BUTTON_LABELS)


def format_action_label(action_type: str) -> str:
    """Return the human-readable Chinese label for an action type."""
    return _ACTION_LABELS.get(action_type.strip().lower(), action_type)


def parse_hotkey_text(text: str) -> list[str]:
    """Parse a hotkey string like 'ctrl+l' or 'ctrl, shift, s' into validated key names."""
    if not isinstance(text, str):
        raise ValueError("组合键必须是字符串，例如 ctrl+l")
    tokens = [tok.strip().lower() for tok in re.split(r"[+,\s]+", text.strip()) if tok.strip()]
    if not tokens:
        raise ValueError("请输入至少一个快捷键，例如 ctrl+l")
    for tok in tokens:
        resolve_vk(tok)
    return tokens


def format_hotkey_text(keys: list[str | int]) -> str:
    """Format a list of keys into a '+'-joined display string."""
    return "+".join(str(k) for k in keys)


def _as_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"字段 {field_name} 必须是整数，当前为 {value!r}")
    return int(round(value))


def _as_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"字段 {field_name} 必须是数字，当前为 {value!r}")
    return float(value)


def _validate_optional_xy(
    item: dict[str, Any],
    x_key: str = "x",
    y_key: str = "y",
) -> tuple[int | None, int | None]:
    raw_x = item.get(x_key)
    raw_y = item.get(y_key)
    if (raw_x is None) != (raw_y is None):
        raise ValueError(f"坐标 {x_key} 和 {y_key} 必须同时填写或同时留空")
    if raw_x is None:
        return None, None
    return _as_int(raw_x, x_key), _as_int(raw_y, y_key)


def _validate_button(raw: Any, default: str = "left") -> str:
    btn = default if raw is None else str(raw).strip().lower()
    if btn not in _VALID_BUTTONS:
        raise ValueError(f"不支持的鼠标按键 {raw!r}，可选: left / right / middle")
    return btn


def _validate_positive_speed(raw: Any) -> float:
    speed = 1.0 if raw is None else _as_float(raw, "speed")
    if speed <= 0.0:
        raise ValueError("速度倍率 speed 必须大于 0")
    return speed


def _validate_nonneg_float(raw: Any, field_name: str, default: float = 0.0) -> float:
    val = default if raw is None else _as_float(raw, field_name)
    if val < 0.0:
        raise ValueError(f"{field_name} 不能小于 0")
    return val


def validate_action(item: dict[str, Any], _depth: int = 0) -> dict[str, Any]:
    """Validate and canonicalize a single workflow action dict."""
    if _depth > 5:
        raise ValueError("循环嵌套层数不能超过 5 层")
    if not isinstance(item, dict):
        raise ValueError("步骤配置必须是字典/JSON 对象")
    raw_kind = item.get("action")
    if not isinstance(raw_kind, str) or not raw_kind.strip():
        raise ValueError("缺少 action 类型")
    kind = raw_kind.strip().lower()

    if kind in ("click", "double_click", "right_click"):
        x, y = _validate_optional_xy(item, "x", "y")
        default_btn = "right" if kind == "right_click" else "left"
        btn = "right" if kind == "right_click" else _validate_button(item.get("button"), default_btn)
        radius = _validate_nonneg_float(item.get("radius"), "radius", 0.0)
        speed = _validate_positive_speed(item.get("speed"))
        out: dict[str, Any] = {"action": kind, "button": btn, "radius": radius, "speed": speed}
        if x is not None and y is not None:
            out["x"] = x
            out["y"] = y
        return out

    if kind == "move":
        if item.get("x") is None or item.get("y") is None:
            raise ValueError("移动鼠标需要填写目标 X 和 Y 坐标")
        x = _as_int(item["x"], "x")
        y = _as_int(item["y"], "y")
        radius = _validate_nonneg_float(item.get("radius"), "radius", 0.0)
        speed = _validate_positive_speed(item.get("speed"))
        return {"action": "move", "x": x, "y": y, "radius": radius, "speed": speed}

    if kind == "move_rel":
        if item.get("dx") is None or item.get("dy") is None:
            raise ValueError("相对移动需要填写偏移 dX 和 dY")
        dx = _as_int(item["dx"], "dx")
        dy = _as_int(item["dy"], "dy")
        speed = _validate_positive_speed(item.get("speed"))
        return {"action": "move_rel", "dx": dx, "dy": dy, "speed": speed}

    if kind == "drag":
        to_x_raw = item.get("to_x", item.get("x"))
        to_y_raw = item.get("to_y", item.get("y"))
        if to_x_raw is None or to_y_raw is None:
            raise ValueError("拖拽操作需要填写终点 X 和 Y 坐标")
        to_x = _as_int(to_x_raw, "to_x")
        to_y = _as_int(to_y_raw, "to_y")
        fx_raw = item.get("from_x", item.get("start_x"))
        fy_raw = item.get("from_y", item.get("start_y"))
        if (fx_raw is None) != (fy_raw is None):
            raise ValueError("拖拽起点 X 和起点 Y 必须同时填写或同时留空")
        btn = _validate_button(item.get("button"), "left")
        speed = _validate_positive_speed(item.get("speed"))
        out = {"action": "drag", "to_x": to_x, "to_y": to_y, "button": btn, "speed": speed}
        if fx_raw is not None and fy_raw is not None:
            out["from_x"] = _as_int(fx_raw, "from_x")
            out["from_y"] = _as_int(fy_raw, "from_y")
        return out

    if kind == "type":
        text = item.get("text")
        if not isinstance(text, str) or not text:
            raise ValueError("输入文本不能为空")
        speed = _validate_positive_speed(item.get("speed"))
        return {"action": "type", "text": text, "speed": speed}

    if kind == "press":
        key = item.get("key")
        if key is None or (isinstance(key, str) and not key.strip()):
            raise ValueError("按下单键需要填写按键名称")
        resolve_vk(key)
        clean_key = key.strip().lower() if isinstance(key, str) else int(key)
        return {"action": "press", "key": clean_key}

    if kind == "hotkey":
        raw_keys = item.get("keys")
        if isinstance(raw_keys, str):
            keys = parse_hotkey_text(raw_keys)
        elif isinstance(raw_keys, list) and raw_keys:
            keys = []
            for k in raw_keys:
                resolve_vk(k)
                keys.append(k.strip().lower() if isinstance(k, str) else k)
        else:
            raise ValueError("组合快捷键需要填写非空的按键列表，例如 ctrl+l")
        return {"action": "hotkey", "keys": keys}

    if kind == "scroll":
        if item.get("clicks") is None:
            raise ValueError("滚动滚轮需要填写滚动格数 clicks")
        clicks = _as_int(item["clicks"], "clicks")
        x, y = _validate_optional_xy(item, "x", "y")
        horizontal = bool(item.get("horizontal", False))
        out = {"action": "scroll", "clicks": clicks, "horizontal": horizontal}
        if x is not None and y is not None:
            out["x"] = x
            out["y"] = y
        return out

    if kind == "pause":
        if item.get("seconds") is None:
            raise ValueError("等待停顿需要填写等待秒数")
        seconds = _validate_nonneg_float(item["seconds"], "seconds")
        jitter = _validate_nonneg_float(item.get("jitter"), "jitter", 0.0)
        return {"action": "pause", "seconds": seconds, "jitter": jitter}

    if kind == "open_url":
        url = item.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError("打开网址需要填写有效的 URL")
        cleaned = url.strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError("网址必须以 http:// 或 https:// 开头")
        return {"action": "open_url", "url": cleaned}

    if kind == "loop":
        name = str(item.get("name") or "循环组").strip() or "循环组"
        repeat = _as_int(item.get("repeat", 1), "repeat")
        if repeat < 1:
            raise ValueError("循环次数 repeat 必须大于等于 1")
        interval = _validate_nonneg_float(item.get("interval"), "interval", 0.0)
        jitter = _validate_nonneg_float(item.get("jitter"), "jitter", 0.0)
        raw_sub = item.get("actions")
        if not isinstance(raw_sub, list) or not raw_sub:
            raise ValueError("循环组合至少需要包含 1 个子步骤")
        sub_actions = [validate_action(sub, _depth=_depth + 1) for sub in raw_sub]
        return {
            "action": "loop",
            "name": name,
            "repeat": repeat,
            "interval": interval,
            "jitter": jitter,
            "actions": sub_actions,
        }

    raise ValueError(f"不支持的步骤类型: {kind!r}")


def format_action_summary(item: dict[str, Any]) -> str:
    """Format a validated action dict into a concise Chinese summary string."""
    kind = str(item.get("action", "")).strip().lower()

    if kind in ("click", "double_click", "right_click"):
        pos = f"({item['x']}, {item['y']})" if "x" in item and "y" in item else "当前位置"
        btn = _BUTTON_LABELS.get(str(item.get("button", "left")), str(item.get("button")))
        radius = float(item.get("radius", 0.0))
        extra = f" · 半径{radius:g}px" if radius > 0 else ""
        return f"{pos} {btn}{extra}"

    if kind == "move":
        radius = float(item.get("radius", 0.0))
        speed = float(item.get("speed", 1.0))
        parts = [f"-> ({item['x']}, {item['y']})"]
        if radius > 0:
            parts.append(f"半径{radius:g}px")
        if speed != 1.0:
            parts.append(f"{speed:g}x")
        return " · ".join(parts)

    if kind == "move_rel":
        return f"偏移 ({item['dx']:+d}, {item['dy']:+d})"

    if kind == "drag":
        start = f"({item['from_x']}, {item['from_y']})" if "from_x" in item else "当前位置"
        btn = _BUTTON_LABELS.get(str(item.get("button", "left")), str(item.get("button")))
        return f"{start} -> ({item['to_x']}, {item['to_y']}) ({btn})"

    if kind == "type":
        text = str(item.get("text", ""))
        preview = text if len(text) <= 28 else text[:25] + "..."
        return f'"{preview}"'

    if kind == "press":
        return str(item.get("key", ""))

    if kind == "hotkey":
        return format_hotkey_text(list(item.get("keys", [])))

    if kind == "scroll":
        direction = "横向" if item.get("horizontal") else "纵向"
        pos = f" @ ({item['x']}, {item['y']})" if "x" in item and "y" in item else ""
        return f"{direction} {int(item['clicks']):+d} 格{pos}"

    if kind == "pause":
        sec = float(item.get("seconds", 0.0))
        jit = float(item.get("jitter", 0.0))
        return f"等待 {sec:g}s (±{jit:g}s)" if jit > 0 else f"等待 {sec:g}s"

    if kind == "open_url":
        return str(item.get("url", ""))

    if kind == "loop":
        name = str(item.get("name") or "循环组")
        repeat = int(item.get("repeat", 1))
        sub_count = len(item.get("actions", []))
        interval = float(item.get("interval", 0.0))
        jitter = float(item.get("jitter", 0.0))
        base = f"「{name}」×{repeat}次（含{sub_count}步）"
        if interval > 0.0 or jitter > 0.0:
            jit_txt = f"(±{jitter:g}s)" if jitter > 0.0 else ""
            base += f" · 间隔{interval:g}s{jit_txt}"
        return base

    return json.dumps(item, ensure_ascii=False)


def load_workflow(path: Path) -> dict[str, Any]:
    """Load and validate a workflow JSON file (list or config dict)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        raw_actions = data
        profile = "normal"
        repeat = 1
        start_delay = 2.0
    elif isinstance(data, dict) and isinstance(data.get("actions"), list):
        raw_actions = data["actions"]
        profile = str(data.get("profile", "normal"))
        get_profile(profile)
        repeat = _as_int(data.get("repeat", 1), "repeat")
        if repeat < 1:
            raise ValueError("repeat 必须大于等于 1")
        start_delay = _validate_nonneg_float(data.get("start_delay"), "start_delay", 2.0)
    else:
        raise ValueError("工作流 JSON 必须是动作列表或包含 'actions' 的对象")

    validated = [validate_action(a) for a in raw_actions]
    return {
        "profile": profile,
        "repeat": repeat,
        "start_delay": start_delay,
        "actions": validated,
    }


def save_workflow(
    path: Path,
    actions: list[dict[str, Any]],
    profile: str = "normal",
    repeat: int = 1,
    start_delay: float = 2.0,
) -> None:
    """Validate and save workflow configuration as readable UTF-8 JSON."""
    get_profile(profile)
    if repeat < 1:
        raise ValueError("repeat 必须大于等于 1")
    if start_delay < 0.0:
        raise ValueError("start_delay 不能小于 0")
    validated = [validate_action(a) for a in actions]
    payload = {
        "profile": profile,
        "repeat": int(repeat),
        "start_delay": float(start_delay),
        "actions": validated,
    }
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


PRESET_TEMPLATES: dict[str, dict[str, Any]] = {
    "打开浏览器搜索 antigravity": {
        "profile": "normal",
        "repeat": 1,
        "start_delay": 1.5,
        "actions": [
            {"action": "open_url", "url": "https://www.bing.com"},
            {"action": "pause", "seconds": 2.5, "jitter": 0.2},
            {"action": "hotkey", "keys": ["ctrl", "l"]},
            {"action": "pause", "seconds": 0.25, "jitter": 0.05},
            {"action": "type", "text": "搜索antigravity", "speed": 1.0},
            {"action": "pause", "seconds": 0.3, "jitter": 0.08},
            {"action": "press", "key": "enter"},
        ],
    },
    "定点点击并输入文本": {
        "profile": "normal",
        "repeat": 1,
        "start_delay": 2.0,
        "actions": [
            {"action": "click", "x": 960, "y": 540, "button": "left", "radius": 4.0, "speed": 1.0},
            {"action": "pause", "seconds": 0.25, "jitter": 0.05},
            {"action": "type", "text": "搜索antigravity", "speed": 1.0},
            {"action": "press", "key": "enter"},
        ],
    },
    "组合步骤循环示例": {
        "profile": "normal",
        "repeat": 1,
        "start_delay": 1.5,
        "actions": [
            {"action": "open_url", "url": "https://www.bing.com"},
            {"action": "pause", "seconds": 2.5, "jitter": 0.2},
            {
                "action": "loop",
                "name": "翻页浏览",
                "repeat": 3,
                "interval": 0.5,
                "jitter": 0.1,
                "actions": [
                    {"action": "click", "x": 960, "y": 540, "button": "left", "radius": 5.0, "speed": 1.0},
                    {"action": "scroll", "clicks": -4, "horizontal": False},
                    {"action": "pause", "seconds": 0.6, "jitter": 0.15},
                ],
            },
            {"action": "pause", "seconds": 0.5, "jitter": 0.1},
        ],
    },
}


@dataclass(frozen=True)
class WorkflowResult:
    """Execution summary returned by WorkflowRunner.run()."""

    completed_rounds: int
    total_rounds: int
    executed_actions: int
    aborted: bool
    message: str
    dry_run_events: int = 0
    simulated_duration: float = 0.0


class WorkflowRunner:
    """Executes validated action sequences across loops with progress and stop hooks."""

    def run(
        self,
        actions: list[dict[str, Any]],
        profile: str = "normal",
        repeat: int = 1,
        start_delay: float = 0.0,
        dry_run: bool = False,
        enable_failsafe: bool = True,
        enable_takeover: bool = True,
        seed: int | None = None,
        stop_event: threading.Event | None = None,
        backend: MouseBackend | None = None,
        on_log: Callable[[str], None] | None = None,
        on_step: Callable[[int, int, int, int, dict[str, Any]], None] | None = None,
        on_tree_step: Callable[[int, int, tuple[int, ...], dict[str, Any], str], None] | None = None,
    ) -> WorkflowResult:
        if not actions:
            raise ValueError("任务步骤列表不能为空")
        if repeat < 1:
            raise ValueError("循环次数必须大于等于 1")

        validated = [validate_action(a) for a in actions]
        active_backend = backend if backend is not None else (DryRunBackend() if dry_run else None)

        mouse = HumanMouse(
            profile=profile,
            backend=active_backend,
            failsafe_key=VK_ESCAPE if enable_failsafe else None,
            takeover_threshold_px=50.0 if enable_takeover else None,
            seed=seed,
            stop_event=stop_event,
        )

        def log(msg: str) -> None:
            if on_log is not None:
                on_log(msg)

        executed = 0
        completed_rounds = 0
        try:
            if not dry_run and start_delay > 0.0:
                log(f"倒计时 {start_delay:g}s 后开始执行（按 ESC 或移动物理鼠标可立即中止）...")
                mouse.pause(start_delay)

            total_actions = len(validated)
            for round_idx in range(1, repeat + 1):
                if repeat > 1:
                    log(f"开始第 {round_idx}/{repeat} 轮执行（共 {total_actions} 步）")

                def _step_path_cb(
                    step_path: tuple[int, ...], item: dict[str, Any], loop_ctx: str
                ) -> None:
                    nonlocal executed
                    kind = str(item["action"])
                    step_label = ".".join(str(i + 1) for i in step_path)
                    ctx_part = f" · {loop_ctx}" if loop_ctx else ""

                    if on_tree_step is not None:
                        on_tree_step(round_idx, repeat, step_path, item, loop_ctx)

                    if kind == "loop":
                        log(
                            f"[{round_idx}/{repeat}{ctx_part} · 步骤 {step_label}] "
                            f"进入{format_action_label(kind)}: {format_action_summary(item)}"
                        )
                        return

                    executed += 1
                    if on_step is not None and len(step_path) == 1:
                        on_step(round_idx, repeat, step_path[0], total_actions, item)
                    log(
                        f"[{round_idx}/{repeat}{ctx_part} · 步骤 {step_label}] "
                        f"{format_action_label(kind)}: {format_action_summary(item)}"
                    )

                mouse.run_actions(validated, on_step_path=_step_path_cb)
                completed_rounds = round_idx

            dry_events = 0
            sim_dur = 0.0
            if isinstance(mouse.backend, DryRunBackend):
                dry_events = len(mouse.backend.events)
                sim_dur = mouse.backend.sim_time
                msg = (
                    f"[演练完成] 共 {completed_rounds}/{repeat} 轮，"
                    f"产生 {dry_events} 个事件，模拟耗时 {sim_dur:.2f}s"
                )
            else:
                msg = f"执行完成：共完成 {completed_rounds}/{repeat} 轮（{executed} 步）"

            log(msg)
            return WorkflowResult(
                completed_rounds=completed_rounds,
                total_rounds=repeat,
                executed_actions=executed,
                aborted=False,
                message=msg,
                dry_run_events=dry_events,
                simulated_duration=sim_dur,
            )
        except FailsafeTriggered as exc:
            msg = f"已安全中止: {exc}"
            log(msg)
            dry_events = len(mouse.backend.events) if isinstance(mouse.backend, DryRunBackend) else 0
            sim_dur = mouse.backend.sim_time if isinstance(mouse.backend, DryRunBackend) else 0.0
            return WorkflowResult(
                completed_rounds=completed_rounds,
                total_rounds=repeat,
                executed_actions=executed,
                aborted=True,
                message=msg,
                dry_run_events=dry_events,
                simulated_duration=sim_dur,
            )
