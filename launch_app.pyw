"""Zero-console Windows launcher for HumanMouse Studio (source & frozen hot-patchable EXE)."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

_VERSION_TUPLE_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)")
_PATCH_VERSION_LINE_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")


def _parse_version_tuple(version_str: str) -> tuple[int, ...] | None:
    if not isinstance(version_str, str):
        return None
    match = _VERSION_TUPLE_RE.match(version_str.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _is_newer_version(candidate: str | None, builtin: str) -> bool:
    if not candidate:
        return False
    cand = _parse_version_tuple(candidate)
    base = _parse_version_tuple(builtin)
    if cand is None or base is None:
        return False
    max_len = max(len(cand), len(base))
    cand_pad = cand + (0,) * (max_len - len(cand))
    base_pad = base + (0,) * (max_len - len(base))
    return cand_pad > base_pad


def _read_patch_version(patch_dir: Path) -> str | None:
    version_file = patch_dir / "human_mouse" / "version.py"
    if version_file.is_file():
        try:
            text = version_file.read_text(encoding="utf-8")
            match = _PATCH_VERSION_LINE_RE.search(text)
            if match:
                return match.group(1).strip()
        except OSError:
            pass

    meta_file = patch_dir / "patch_meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(meta, dict) and isinstance(meta.get("version"), str):
                ver = meta["version"].strip()
                if ver:
                    return ver
        except (OSError, json.JSONDecodeError):
            pass
    return None


def _clear_loaded_package() -> None:
    for mod_name in [
        k for k in list(sys.modules) if k == "human_mouse" or k.startswith("human_mouse.")
    ]:
        sys.modules.pop(mod_name, None)


def _bootstrap_imports():
    if not getattr(sys, "frozen", False):
        root = Path(__file__).resolve().parent
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from human_mouse.gui import main

        return main

    # Frozen EXE mode: load hot-patch from %LOCALAPPDATA%\HumanMouseStudio\patch if newer than built-in.
    override = os.environ.get("HUMAN_MOUSE_APP_DIR", "").strip()
    app_dir = (
        Path(override)
        if override
        else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HumanMouseStudio"
    )
    patch_dir = app_dir / "patch"
    patch_init = patch_dir / "human_mouse" / "__init__.py"

    if patch_init.is_file():
        from human_mouse.version import __version__ as builtin_version

        patch_ver = _read_patch_version(patch_dir)
        if not _is_newer_version(patch_ver, builtin_version):
            shutil.rmtree(patch_dir, ignore_errors=True)
            from human_mouse.gui import main

            return main

        _clear_loaded_package()
        patch_str = str(patch_dir)
        if patch_str not in sys.path:
            sys.path.insert(0, patch_str)
        try:
            from human_mouse.gui import main

            return main
        except Exception:
            if patch_str in sys.path:
                sys.path.remove(patch_str)
            _clear_loaded_package()

    from human_mouse.gui import main

    return main


def _show_fatal_dialog(message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("HumanMouse Studio 启动失败", message, parent=root)
        root.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main = _bootstrap_imports()
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        if "--self-test" not in sys.argv:
            _show_fatal_dialog(str(exc))
        raise SystemExit(1)
