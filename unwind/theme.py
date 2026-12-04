"""All terminal colour lives here, one place.

Colours are copied verbatim from the brand lock (BRAND.lock app=blast-radius v=1,
lock-sha256 ea130025fc3b...). Never invent or tweak a colour here; change the lock.
Colour is used only when stdout is a TTY and NO_COLOR is not set.
UNWIND_THEME=light picks the light palette (default: dark, most terminals).
"""
import os
import re
import sys

# Verbatim from the brand lock's LIGHT_RGB / DARK_RGB (only the roles we use).
LIGHT_RGB = {"muted": (92, 87, 77), "accent": (70, 76, 36), "highlight": (198, 129, 83),
             "success": (46, 107, 58), "warn": (138, 90, 0), "error": (163, 38, 30)}
DARK_RGB = {"muted": (163, 157, 144), "accent": (181, 190, 106), "highlight": (221, 160, 122),
            "success": (124, 201, 138), "warn": (224, 180, 90), "error": (240, 138, 128)}

# role -> (brand token, bold)
ROLES = {
    "agent": ("accent", True),
    "bad": ("error", False),        # tainted / direct bad write
    "hop": ("highlight", False),    # derived (hop >= 1)
    "revert": ("success", False),
    "review": ("warn", False),
    "keep": ("muted", False),
    "muted": ("muted", False),
    "title": (None, True),
}


def _sgr(role: str) -> str:
    pal = LIGHT_RGB if os.environ.get("UNWIND_THEME", "").lower() == "light" else DARK_RGB
    token, bold = ROLES[role]
    parts = ["1"] if bold else []
    if token:
        r, g, b = pal[token]
        parts.append(f"38;2;{r};{g};{b}")
    return ";".join(parts)


THEME = {role: _sgr(role) for role in ROLES}


def use_colour(stream=None) -> bool:
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty() and not os.environ.get("NO_COLOR")


def paint(text: str, role: str, enabled: bool) -> str:
    if not enabled or role not in ROLES:
        return text
    return f"\033[{_sgr(role)}m{text}\033[0m"


_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def safe(text) -> str:
    """Escape every C0/C1 control character (tab and newline included) as \\xNN.

    Values come from the target database and may hold anything (an outside edit
    could store "\\x1b[2J"); every printed value goes through here so stored data
    can never drive the terminal."""
    return _CTRL.sub(lambda m: "\\x%02x" % ord(m.group()), str(text))
