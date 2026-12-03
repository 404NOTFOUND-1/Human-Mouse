"""Zero-dependency human-like Windows mouse controller using native SendInput."""

from .backend import DryRunBackend, MouseBackend, RecordedEvent, ScreenBounds
from .controller import FailsafeTriggered, HumanMouse
from .profiles import PROFILES, HumanProfile, get_profile
from .trajectory import KeyStep, Point, ScrollStep, TrajectoryStep
from .updater import (
    UpdateInfo,
    apply_patch_update,
    apply_update,
    check_for_updates,
    clear_patch,
    download_update,
    is_newer_version,
    is_running_patched,
    load_settings,
    parse_version,
    save_settings,
)
from .version import __version__
from .win11_theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    FluentPalette,
    detect_system_theme,
    get_palette,
    resolve_theme,
)
from .win32_backend import (
    Win32MouseBackend,
    enable_dpi_awareness,
    encode_utf16_units,
    resolve_vk,
)
from .workflow import (
    ACTION_SPECS,
    PRESET_TEMPLATES,
    WorkflowResult,
    WorkflowRunner,
    format_action_label,
    format_action_summary,
    load_workflow,
    parse_hotkey_text,
    save_workflow,
    validate_action,
)

__all__ = [
    "ACTION_SPECS",
    "DARK_PALETTE",
    "DryRunBackend",
    "FailsafeTriggered",
    "FluentPalette",
    "HumanMouse",
    "HumanProfile",
    "KeyStep",
    "LIGHT_PALETTE",
    "MouseBackend",
    "PRESET_TEMPLATES",
    "PROFILES",
    "Point",
    "RecordedEvent",
    "ScreenBounds",
    "ScrollStep",
    "TrajectoryStep",
    "UpdateInfo",
    "Win32MouseBackend",
    "WorkflowResult",
    "WorkflowRunner",
    "__version__",
    "apply_patch_update",
    "apply_update",
    "check_for_updates",
    "clear_patch",
    "detect_system_theme",
    "download_update",
    "enable_dpi_awareness",
    "encode_utf16_units",
    "format_action_label",
    "format_action_summary",
    "get_palette",
    "get_profile",
    "is_newer_version",
    "is_running_patched",
    "load_settings",
    "load_workflow",
    "parse_hotkey_text",
    "parse_version",
    "resolve_theme",
    "resolve_vk",
    "save_settings",
    "save_workflow",
    "validate_action",
]
