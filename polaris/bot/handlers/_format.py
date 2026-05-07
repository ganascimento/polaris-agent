"""Strip markdown markers from LLM responses before posting to Telegram.

The orchestrator's `reply_text(...)` calls do not pass `parse_mode`, so any
markdown the LLM produces is rendered literally — `**bold**` shows the
asterisks. The system prompt asks for plain text, but as a safety net we
sanitize the output here.

Scope: handle the markers LLMs reach for most often (bold/italic/code/headers/
links). Tables and bullets are left alone — they read fine as plain text and
removing the column pipes risks mangling legitimate content."""

from __future__ import annotations

import re

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_BOLD_UNDERSCORE_RE = re.compile(r"__(.+?)__", re.DOTALL)
_ITALIC_STAR_RE = re.compile(r"(?<![*\w])\*([^*\n]+?)\*(?!\*)")
_ITALIC_UNDERSCORE_RE = re.compile(r"(?<![_\w])_([^_\n]+?)_(?!_)")
_CODE_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9]+\n)?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+?)`")
_HEADER_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def strip_markdown(text: str) -> str:
    """Remove the markdown markers Telegram renders literally without parse_mode.

    Order matters: code blocks first so their contents aren't misinterpreted
    as bold/italic. Bold before italic so `**foo**` collapses to `foo` rather
    than `*foo*`."""
    if not text:
        return text
    text = _CODE_BLOCK_RE.sub(r"\1", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _BOLD_RE.sub(r"\1", text)
    text = _BOLD_UNDERSCORE_RE.sub(r"\1", text)
    text = _ITALIC_STAR_RE.sub(r"\1", text)
    text = _ITALIC_UNDERSCORE_RE.sub(r"\1", text)
    text = _HEADER_RE.sub("", text)
    text = _LINK_RE.sub(r"\1 (\2)", text)
    return text
