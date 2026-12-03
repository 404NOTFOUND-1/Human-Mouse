"""Zero-console Windows launcher for HumanMouse Studio (source & frozen hot-patchable EXE)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap_imports():
    if not getattr(sys, "frozen", False):
        root = Path(__file__).resolve().parent
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from human_mouse.gui import main

        return main

    # Frozen EXE mode: load hot-patch from %LOCALAPPDATA%\HumanMouseStudio\patch if valid.
    override = os.environ.get("HUMAN_MOUSE_APP_DIR", "").strip()
    app_dir = (
        Path(override)
        if override
        else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HumanMouseStudio"
    )
    patch_dir = app_dir / "patch"
    patch_init = patch_dir / "human_mouse" / "__init__.py"

    if patch_init.is_file():
        patch_str = str(patch_dir)
        if patch_str not in sys.path:
            sys.path.insert(0, patch_str)
        try:
            from human_mouse.gui import main

            return main
        except Exception:
            if patch_str in sys.path:
                sys.path.remove(patch_str)
            for mod_name in [
                k for k in list(sys.modules) if k == "human_mouse" or k.startswith("human_mouse.")
            ]:
                sys.modules.pop(mod_name, None)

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
