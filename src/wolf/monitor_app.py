"""`wolf monitor` -- a real full-screen Textual TUI for watching a WOLF
run's live progress.

Kept separate from `wolf.commands.monitor` so Textual is only imported
when this specific subcommand actually runs, not on every WOLF
invocation (same convention as `wolf.config_menu`/`wolf.env_menu`).

This is a richer sibling of `wolf status --watch` (`wolf.commands.status`),
not a replacement -- that one stays the simple, scriptable, non-interactive
choice (pipeable, works over a flaky SSH session, no keyboard event loop).
`wolf monitor` instead gives arrow-key navigation: one real table of
stage rows (Status/Elapsed/QoR), each expandable in place into its own
step detail -- a single nested tree-table, not a table alongside a
separate detail pane -- with only one stage expanded at a time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import os

from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.widgets import Footer, Header, Static, Tree
from textual.widgets.tree import TreeNode

from wolf.backend import get_backend
from wolf.status import (
    RunStatus, _format_elapsed, _process_table, _STATE_MARKERS, _STATE_STYLES, elapsed_fields,
    load_status, termination_text,
)
from wolf.ui import WOLF_HEADER, _banner_text

_POLL_SECONDS = 1.5
# The most of a log the panel ever reads back from its end.
_TAIL_BYTES = 262144


def tail_lines(path: Path, count: int) -> list[str]:
    """The last `count` lines of a text file, read from its end (a tool
    log runs to gigabytes), without line endings. [] when unreadable."""
    if count <= 0:
        return []
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            end = handle.tell()
            data = b""
            position = end
            while position > 0 and data.count(b"\n") <= count and end - position < _TAIL_BYTES:
                step = min(8192, position)
                position -= step
                handle.seek(position)
                data = handle.read(step) + data
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").replace("\r", "").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if position > 0 and lines:
        lines = lines[1:]  # Most likely a partial first line.
    return [line.expandtabs() for line in lines[-count:]]


def _log_title(run_directory: Path, log: Path) -> str:
    """"flow.latest.log → logs/cts.log1": the link and where it points
    now, relative to the run directory (just the file name when it
    points outside it)."""
    if not log.is_symlink():
        try:
            return log.relative_to(run_directory).as_posix()
        except ValueError:
            return log.name
    try:
        target = log.resolve()
        shown = target.relative_to(run_directory.resolve()).as_posix()
    except (OSError, ValueError):
        shown = log.resolve().name
    return f"{log.name} → {shown}"

# Fixed column widths -- the header Static and every stage row are
# built from the same widths, so a stage row's own columns line up
# with the header above it. A child step row is deliberately NOT
# forced into these same column boundaries (it has no QoR of its own,
# and Tree's own per-depth indent already pushes it right) -- just a
# marker, name, and optional elapsed.
_COLUMNS = (("Stage", 14), ("Status", 11), ("Elapsed", 12),
            ("Area (mm²)", 11), ("WNS (ps)", 9), ("TNS (ps)", 10),
            ("Viol", 5), ("Power (mW)", 11))


def _row_text(cells: tuple[str, ...], *, style: Optional[str] = None):
    from rich.text import Text

    text = Text(style=style or "")
    for (_, width), cell in zip(_COLUMNS, cells):
        text.append(f"{cell:<{width}} ")
    return text


def _header_text():
    from rich.text import Text

    text = Text(style="bold cyan")
    for name, width in _COLUMNS:
        text.append(f"{name:<{width}} ")
    return text


def _stage_row_cells(stage, qor_by_stage: dict, active_stage_elapsed: Optional[float]) -> tuple[str, ...]:
    if stage.status == "running" and active_stage_elapsed is not None:
        elapsed = _format_elapsed(active_stage_elapsed)
    else:
        elapsed = _format_elapsed(stage.elapsed_seconds)
    marker = _STATE_MARKERS.get(stage.status, "○")
    kinds = qor_by_stage.get(stage.name, {})
    area = kinds.get("area", {})
    timing = kinds.get("timing", {})
    power = kinds.get("power", {})
    return (
        stage.name,
        f"{marker} {stage.status}",
        elapsed,
        f"{area['total_area_um2'] / 1e6:.2f}" if "total_area_um2" in area else "-",
        f"{timing['worst_slack_ps']:g}" if "worst_slack_ps" in timing else "-",
        f"{timing['total_negative_slack_ps']:g}" if "total_negative_slack_ps" in timing else "-",
        f"{int(timing['failing_endpoints'])}" if "failing_endpoints" in timing else "-",
        f"{power['total_w'] * 1000:.1f}" if "total_w" in power else "-",
    )


def _step_row_text(label: str, state: str, elapsed: Optional[float]):
    """A finished step's own elapsed is a static historical duration,
    not something ticking up live -- only a "running" step's own
    elapsed blinks."""
    from rich.text import Text

    style = _STATE_STYLES.get(state, "dim")
    marker = _STATE_MARKERS.get(state, "○")
    text = Text(f"{marker} {label}", style=style)
    if elapsed is not None:
        text.append(" — ", style="dim")
        elapsed_style = f"{style} blink" if state == "running" else style
        text.append(_format_elapsed(elapsed), style=elapsed_style)
    return text


class MonitorApp(App[None]):
    """`wolf monitor` -- one merged tree-table: every stage is a row,
    with QoR columns, expandable in place into its own step detail."""

    CSS = """
    Screen { background: $surface; }
    #info { padding: 0 1; }
    #columns-header { padding: 1 1 0 1; }
    #stages { padding: 0 1; height: auto; max-height: 60%; }
    #processes { padding: 1 1 0 1; height: auto; }
    #log {
        height: 1fr; min-height: 4; margin: 1 1 0 1; padding: 0 1;
        border: round $primary; border-title-color: $text-muted;
    }
    """
    TITLE = "WOLF monitor"
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        # One key, two labels: only the one that applies is shown.
        Binding("s", "hide_skipped", "Hide skipped"),
        Binding("s", "show_skipped", "Show skipped"),
    ]

    def __init__(self, run_directory: Path):
        super().__init__()
        self._run_directory = run_directory
        self._expanded_stage: Optional[str] = None
        self._auto_expand_done = False
        self._hide_skipped = False
        self._status: Optional[RunStatus] = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="banner")
        yield Static(id="info")
        yield Static(_header_text(), id="columns-header")
        yield Tree("Stages", id="stages")
        yield Static(id="processes")
        yield Static(id="log")
        yield Footer()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> Optional[bool]:
        if action == "hide_skipped":
            return not self._hide_skipped
        if action == "show_skipped":
            return self._hide_skipped
        return True

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        if self._hide_skipped:
            yield SystemCommand(
                "Show skipped stages and steps", "List stages and steps the run leaves out again (s)",
                self.action_show_skipped,
            )
        else:
            yield SystemCommand(
                "Hide skipped stages and steps", "Leave out stages and steps the run skips (s)",
                self.action_hide_skipped,
            )

    def action_hide_skipped(self) -> None:
        self._set_hide_skipped(True)

    def action_show_skipped(self) -> None:
        self._set_hide_skipped(False)

    def _set_hide_skipped(self, hide: bool) -> None:
        self._hide_skipped = hide
        self.refresh_bindings()
        if self._status is not None:
            self._update_tree(self._status)

    def on_resize(self) -> None:
        # The log panel shows as many lines as fit: redraw it at once.
        self.call_after_refresh(self._update_log)

    def on_mount(self) -> None:
        self.query_one("#banner", Static).update(_banner_text(WOLF_HEADER))
        tree = self.query_one("#stages", Tree)
        tree.show_root = False
        tree.guide_depth = 3
        # Expand/collapse is driven entirely by our own
        # on_tree_node_selected -> _expanded_stage -> _refresh loop
        # (the single-stage-at-a-time invariant lives there); Tree's
        # own native toggle-on-select would just get immediately
        # overridden by the next rebuild anyway, so turn it off rather
        # than race it.
        tree.auto_expand = False
        self._refresh()
        self.set_interval(_POLL_SECONDS, self._refresh)

    def _refresh(self) -> None:
        status = load_status(self._run_directory)
        self._status = status
        self._update_info(status)
        if not self._auto_expand_done:
            running = next((stage.name for stage in status.stages if stage.status == "running"), None)
            if running:
                self._expanded_stage = running
                self._auto_expand_done = True
        self._update_tree(status)
        self._update_processes(status)
        self.call_after_refresh(self._update_log)

    def _update_processes(self, status: RunStatus) -> None:
        """The run's processes (PID, tool, stage, elapsed, RSS, state)
        under the stage table; empty when there are none to show."""
        from rich.console import Group
        from rich.text import Text

        table = _process_table(status)
        widget = self.query_one("#processes", Static)
        widget.display = table is not None
        if table is not None:
            widget.update(Group(Text("Processes", style="bold cyan"), table))

    def _update_log(self) -> None:
        """The tail of the run's current log, as many lines as fit the
        panel, following the log link to each new session's log."""
        from rich.text import Text

        widget = self.query_one("#log", Static)
        log = None
        if self._status is not None:
            try:
                log = get_backend(self._status.backend).latest_log(self._run_directory)
            except (ValueError, AttributeError, OSError):
                log = None
        if log is None:
            widget.border_title = "Log"
            widget.update(Text("No log yet.", style="dim"))
            return
        widget.border_title = _log_title(self._run_directory, log)
        lines = tail_lines(log, max(widget.content_size.height, 1))
        # Tool logs carry ANSI colours; never Rich markup.
        widget.update(Text.from_ansi("\n".join(lines), no_wrap=True, overflow="ellipsis"))

    def _update_info(self, status: RunStatus) -> None:
        from rich.console import Group
        from rich.text import Text

        def kv(key: str, value: object) -> Text:
            line = Text("  ")
            line.append(key, style="bold #ad4ce5")
            line.append(": ")
            line.append(str(value))
            return line

        lines = [
            kv("Environment", status.environment or "unknown"),
            kv("Run", status.run_name),
            kv("Backend", status.backend),
            kv("Status", status.state),
        ]
        lines.extend(kv(label, value) for label, value in elapsed_fields(status))
        if status.failed_stage:
            lines.append(kv("Failed stage", status.failed_stage))
        if status.killed_stage:
            lines.append(kv("Killed", termination_text(status) or status.killed_stage))
        if status.stalled_stage:
            lines.append(kv(
                "Stalled stage",
                f"{status.stalled_stage} (no process is working in the run directory anymore)",
            ))
        current_activity = status.metrics.get("cadence.current_activity")
        if current_activity:
            lines.append(kv("Activity", current_activity))
        self.query_one("#info", Static).update(Group(*lines))

    def _update_tree(self, status: RunStatus) -> None:
        tree = self.query_one("#stages", Tree)
        cursor_stage = tree.cursor_node.data if tree.cursor_node else None
        tree.root.remove_children()
        qor_by_stage = status.metrics.get("cadence.qor_by_stage") or {}
        active_stage_elapsed = status.metrics.get("cadence.active_stage_elapsed_seconds")
        backend = get_backend(status.backend)
        cursor_target: Optional[TreeNode] = None
        for stage in status.stages:
            if self._hide_skipped and stage.status == "skipped":
                continue
            cells = _stage_row_cells(stage, qor_by_stage, active_stage_elapsed)
            style = {
                "complete": "green", "running": "yellow", "failed": "red", "killed": "red",
            }.get(stage.status, "")
            node = tree.root.add(_row_text(cells, style=style), data=stage.name, allow_expand=True)
            if stage.name == cursor_stage:
                cursor_target = node
            if stage.name == self._expanded_stage:
                node.expand()
                try:
                    detail = backend.stage_step_detail(self._run_directory, stage.name)
                except (ValueError, AttributeError, OSError):
                    detail = ()
                for label, state, elapsed in detail:
                    if self._hide_skipped and state == "skipped":
                        continue
                    node.add_leaf(_step_row_text(label, state, elapsed))
            else:
                node.collapse()
        if cursor_target is not None:
            # TreeNode._line (what move_cursor reads to pick a line) is
            # only populated when Tree's own _tree_lines is actually
            # built -- lazily, on next access, not synchronously when a
            # node is added. Referencing it here first forces that
            # build immediately; skipping this makes move_cursor read
            # a stale _line of -1, which Tree's own cursor-line
            # validation then clamps to 0 -- the real bug behind the
            # cursor always snapping back to the first row on refresh.
            tree._tree_lines  # noqa: B018 -- forces the lazy rebuild, see above
            tree.move_cursor(cursor_target)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.parent is not self.query_one("#stages", Tree).root:
            return  # A leaf step row -- nothing to toggle.
        stage_name = event.node.data
        self._expanded_stage = None if stage_name == self._expanded_stage else stage_name
        self._refresh()
