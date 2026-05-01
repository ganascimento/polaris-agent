from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ToolContext:
    telegram_user_id: int
    locale: str
    now: datetime


@dataclass
class ToolGroup:
    name: str
    meta_tool_description: str
    get_tools: Callable[["ToolContext | None"], list]


TOOL_GROUPS: dict[str, ToolGroup] = {}


def register_group(group: ToolGroup) -> None:
    if group.name in TOOL_GROUPS:
        raise ValueError(f"tool group already registered: {group.name!r}")
    TOOL_GROUPS[group.name] = group


def get_group(name: str) -> ToolGroup | None:
    return TOOL_GROUPS.get(name)


def all_group_names() -> list[str]:
    return sorted(TOOL_GROUPS.keys())
