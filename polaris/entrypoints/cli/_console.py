"""Shared Rich console for CLI subcommands.

Auto-degrades to plain text when stdout is not a TTY (Rich's default), so
`polaris users list | grep ...` keeps working. Section headers preserve the
`[Name]` shape so existing tooling/grep stays compatible.
"""

from __future__ import annotations

from rich.console import Console

console = Console(highlight=False, soft_wrap=True)
err_console = Console(stderr=True, highlight=False, soft_wrap=True)


def section(title: str, rows: list[tuple[str, str]]) -> None:
    console.print(rf"[bold cyan]\[{title}][/bold cyan]")
    for key, value in rows:
        console.print(f"[dim]{key}:[/dim] {value}")


def status_badge(value: str, *, ok: set[str] | None = None, warn: set[str] | None = None) -> str:
    ok = ok or {"set", "known", "ok", "true"}
    warn = warn or {"unknown", "bootstrap"}
    lower = value.lower()
    if any(lower.startswith(token) for token in ok) or lower in ok:
        return f"[green]{value}[/green]"
    if any(lower.startswith(token) for token in warn) or lower in warn:
        return f"[yellow]{value}[/yellow]"
    if lower in {"not set", "missing", "error", "false"}:
        return f"[red]{value}[/red]"
    return value


def success(message: str) -> None:
    console.print(f"[green]✓[/green] {message}")


def warning(message: str) -> None:
    console.print(f"[yellow]![/yellow] {message}")


def error(message: str) -> None:
    err_console.print(f"[red]✗[/red] {message}")
