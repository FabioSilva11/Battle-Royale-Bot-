"""Parsing puro de comandos do Telegram (sem bot, sem estado)."""
import re
from typing import Any, List, Optional, Tuple

_INT_RE = re.compile(r"^[0-9]+$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")


def parse_positive_int(token: Any, max_value: int) -> Optional[int]:
    if not isinstance(token, str) or len(token) > 12 or not _INT_RE.match(token):
        return None
    value = int(token)
    return value if 1 <= value <= max_value else None


def parse_mention(token: Any) -> Optional[str]:
    if not isinstance(token, str) or not token:
        return None
    name = token[1:] if token.startswith("@") else token
    if not _USERNAME_RE.match(name) or name.isdigit():
        return None
    return name


def split_command(text: Any) -> Optional[Tuple[str, Optional[str], List[str]]]:
    if not isinstance(text, str):
        return None
    parts = text.strip().split()
    if not parts or not parts[0].startswith("/") or len(parts[0]) < 2:
        return None
    command, at, suffix = parts[0][1:].partition("@")
    if not command:
        return None
    return command.lower(), (suffix if at else None), parts[1:]


