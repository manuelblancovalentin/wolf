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
separate detail pane -- with only one stage expanded at a time. Below it
are the run's processes and a log pane (see `wolf.log_view`).
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Optional

from rich.cells import cell_len
from rich.text import Text
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, Static, Tree
from textual.widgets.tree import TreeNode

from wolf.backend import get_backend
from wolf.log_view import LogView
from wolf.status import (
    QOR_HEADERS, RunStatus, _format_elapsed, _process_table, _STATE_MARKERS, _STATE_STYLES,
    elapsed_fields, load_status, qor_cells, termination_text,
)
from wolf.ui import WOLF_HEADER, fitted_banner

_POLL_SECONDS = 1.5

# (pane name, widget id, key, footer label, palette title)
_PANES = (
    ("banner", "#banner", "1", "Banner", "banner"),
    ("info", "#info", "2", "Info", "run info"),
    ("stages", "#stages-pane", "3", "Stages", "stage table"),
    ("processes", "#processes", "4", "Procs", "processes"),
    ("log", "#log", "5", "Log", "log"),
)
# The stage table's own columns, before the QoR ones.
_COLUMNS = ("Stage", "Status", "Elapsed", *QOR_HEADERS)
# How far Tree draws a stage's label and a step's label from its left
# edge (the expand marker, and the guide lines of the second level).
_STAGE_INDENT = 2
_STEP_INDENT = 3


def _log_title(run_directory: Path, log: Path) -> str:
    """"flow.latest.log → logs/cts.log1": the link and where it points
    now, relative to the run directory (just the file name when it
    points outside it)."""
    if not log.is_symlink():
        try:
            return log.resolve().relative_to(run_directory.resolve()).as_posix()
        except (OSError, ValueError):
            return log.name
    try:
        target = log.resolve()
        shown = target.relative_to(run_directory.resolve()).as_posix()
    except (OSError, ValueError):
        shown = log.resolve().name
    return f"{log.name} → {shown}"


def _column_widths(rows) -> list[int]:
    """Each column as wide as its widest entry, header included. `rows`
    holds (indent beyond a stage's own, cells) pairs; the first column
    also has to take a step's extra indent."""
    widths = [cell_len(name) for name in _COLUMNS]
    for indent, cells in rows:
        for number, cell in enumerate(cells):
            widths[number] = max(widths[number], cell_len(cell) + (indent if number == 0 else 0))
    return widths


def _pad(cell: str, width: int) -> str:
    return cell + " " * max(width - cell_len(cell), 0)


def _row_text(cells, widths, *, style: str = "", indent: int = 0) -> Text:
    text = Text(style=style)
    for number, (cell, width) in enumerate(zip(cells, widths)):
        text.append(_pad(cell, width - (indent if number == 0 else 0)) + " ")
    return text


def _header_text(widths, offset: int = 0) -> Text:
    line = " " * _STAGE_INDENT + "".join(_pad(name, width) + " " for name, width in zip(_COLUMNS, widths))
    return Text(line[offset:], style="bold cyan", no_wrap=True, overflow="crop")


def _stage_row_cells(stage, active_stage_elapsed: Optional[float]) -> tuple[str, ...]:
    if stage.status == "running" and active_stage_elapsed is not None:
        elapsed = _format_elapsed(active_stage_elapsed)
    else:
        elapsed = _format_elapsed(stage.elapsed_seconds)
    marker = _STATE_MARKERS.get(stage.status, "○")
    return (stage.name, f"{marker} {stage.status}", elapsed, *qor_cells(stage.qor))


def _step_cells(label: str, state: str, elapsed: Optional[float]) -> tuple[str, ...]:
    return (label, f"{_STATE_MARKERS.get(state, '○')} {state}", _format_elapsed(elapsed))


def _step_row_text(cells, state: str, widths) -> Text:
    """A step lines up under the Stage, Status and Elapsed columns. A
    finished step's elapsed is a historical duration; only a running
    step's blinks."""
    style = _STATE_STYLES.get(state, "dim")
    text = _row_text(cells[:2], widths, style=style, indent=_STEP_INDENT - _STAGE_INDENT)
    if cells[2] != "-":
        text.append(_pad(cells[2], widths[2]), style=f"{style} blink" if state == "running" else style)
    return text


class Banner(Static):
    """The WOLF banner, cut to its own width -- which is less than the
    window's while the screen has a scrollbar."""

    def on_resize(self, event) -> None:
        self.update(fitted_banner(WOLF_HEADER, event.size.width))


class MonitorApp(App[None]):
    """`wolf monitor` -- a banner, the run's fields, a tree-table of
    stages (each expandable into its steps), the run's processes and a
    log, each of which can be turned off."""

    CSS = """
    Screen { background: $surface; }
    #banner { height: auto; text-wrap: nowrap; text-overflow: clip; }
    #info { height: auto; padding: 0 1; }
    #stages-pane, #processes, #log {
        margin: 0 1; padding: 0 1;
        border: round $primary; border-title-color: $text-muted;
        border-subtitle-color: $warning;
    }
    #stages-pane, #processes { height: auto; }
    #columns-header { height: 1; }
    #stages { height: auto; }
    #log { height: 1fr; min-height: 4; scrollbar-size: 1 1; }
    #stages-pane.fill { height: 1fr; }
    #stages-pane.fill #stages { height: 1fr; }
    """
    TITLE = "WOLF monitor"
    # Focus is given in on_mount, without scrolling a short window down
    # to the focused widget.
    AUTO_FOCUS = None
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        *(Binding(key, f"toggle_pane('{name}')", label) for name, _, key, label, _ in _PANES),
        # One key, two labels: only the one that applies is shown.
        Binding("s", "hide_skipped", "Hide skipped"),
        Binding("s", "show_skipped", "Show skipped"),
        Binding("l", "latest_log", "Latest log"),
        # The log scrolls with these wherever the focus is.
        Binding("pageup", "scroll_log('page_up')", "Log up", show=False, priority=True),
        Binding("pagedown", "scroll_log('page_down')", "Log down", show=False, priority=True),
        Binding("home", "scroll_log('home')", "Log start", show=False, priority=True),
        Binding("end", "scroll_log('end')", "Log end", show=False, priority=True),
    ]

    def __init__(self, run_directory: Path):
        super().__init__()
        self._run_directory = run_directory
        self._expanded_stage: Optional[str] = None
        self._auto_expand_done = False
        self._hide_skipped = False
        self._hidden: set[str] = set()
        # (stage, step or None) whose log is open; None follows the
        # run's latest log.
        self._log_of: Optional[tuple[str, Optional[str]]] = None
        self._widths: list[int] = [cell_len(name) for name in _COLUMNS]
        self._status: Optional[RunStatus] = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Banner(fitted_banner(WOLF_HEADER, self.size.width), id="banner")
        yield Static(id="info")
        with Vertical(id="stages-pane"):
            yield Static(id="columns-header")
            yield Tree("Stages", id="stages")
        yield Static(id="processes")
        yield LogView(id="log")
        yield Footer()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> Optional[bool]:
        if action == "hide_skipped":
            return not self._hide_skipped
        if action == "show_skipped":
            return self._hide_skipped
        if action == "latest_log":
            return self._log_of is not None
        if action == "scroll_log":
            return "log" not in self._hidden
        return True

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        for name, _, key, _, title in _PANES:
            verb = "Show" if name in self._hidden else "Hide"
            yield SystemCommand(
                f"{verb} {title}", f"{verb} the {title} pane ({key})",
                partial(self.action_toggle_pane, name),
            )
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
        if self._log_of is not None:
            yield SystemCommand(
                "Follow the latest log", "Go back to the run's current log (l)", self.action_latest_log,
            )

    def action_toggle_pane(self, name: str) -> None:
        self._hidden ^= {name}
        self.refresh_bindings()
        if self._status is not None:
            self._update_processes(self._status)
        self._apply_layout()
        self.call_after_refresh(self._update_log)

    def action_hide_skipped(self) -> None:
        self._set_hide_skipped(True)

    def action_show_skipped(self) -> None:
        self._set_hide_skipped(False)

    def _set_hide_skipped(self, hide: bool) -> None:
        self._hide_skipped = hide
        self.refresh_bindings()
        if self._status is not None:
            self._update_tree(self._status)

    def action_latest_log(self) -> None:
        self._log_of = None
        self.refresh_bindings()
        view = self.query_one("#log", LogView)
        view.follow = True
        self._update_log()
        view.call_after_refresh(view.follow_end)

    def action_scroll_log(self, where: str) -> None:
        view = self.query_one("#log", LogView)
        if where == "home":
            view.scroll_home(animate=False, force=True)
        elif where == "end":
            view.follow_end()
        elif where == "page_up":
            view.scroll_page_up(animate=False, force=True)
        else:
            view.scroll_page_down(animate=False, force=True)

    def _apply_layout(self) -> None:
        """Show the panes that are on. The stage table takes at most
        most of the screen while the log is shown below it, and the
        space the log leaves when it is not."""
        for name, selector, *_ in _PANES:
            if name != "processes":
                self.query_one(selector).display = name not in self._hidden
        pane = self.query_one("#stages-pane")
        tree = self.query_one("#stages", Tree)
        fill = "log" in self._hidden
        pane.set_class(fill, "fill")
        tree.styles.max_height = None if fill else max(int(self.size.height * 0.5), 5)

    def on_resize(self) -> None:
        self._apply_layout()

    def on_mount(self) -> None:
        self.query_one("#stages-pane").border_title = "Stages"
        self.query_one("#processes").border_title = "Processes"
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
        # The column header sits outside the tree: move it along when
        # the tree scrolls sideways.
        self.watch(tree, "scroll_x", self._update_header, init=False)
        self._apply_layout()
        self._refresh()
        tree.focus(scroll_visible=False)
        self.set_interval(_POLL_SECONDS, self._refresh)

    def _update_header(self) -> None:
        offset = int(self.query_one("#stages", Tree).scroll_x)
        self.query_one("#columns-header", Static).update(_header_text(self._widths, offset))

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
        """The run's processes (PID, tool, stage, elapsed, RSS, state);
        the pane is left out when there are none to show."""
        table = _process_table(status)
        widget = self.query_one("#processes", Static)
        widget.display = table is not None and "processes" not in self._hidden
        if table is not None:
            widget.update(table)

    def _update_log(self) -> None:
        """The log picked in the stage table, or else the run's current
        one, followed across each new session."""
        view = self.query_one("#log", LogView)
        if "log" in self._hidden or self._status is None:
            return
        log, pattern = None, None
        try:
            backend = get_backend(self._status.backend)
            if self._log_of is None:
                log = backend.latest_log(self._run_directory)
            else:
                found = backend.stage_log(self._run_directory, *self._log_of)
                if found is not None:
                    log, pattern = found
        except (ValueError, AttributeError, OSError):
            log = None
        view.border_title = "Log" if log is None else _log_title(self._run_directory, log)
        view.show(log, message="No log yet.", find=pattern)
        self._update_follow_note()

    def _update_follow_note(self) -> None:
        view = self.query_one("#log", LogView)
        notes = []
        if self._log_of is not None:
            notes.append("l: latest log")
        if view.path is not None and not view.follow:
            notes.append("scrolled · End: follow")
        view.border_subtitle = " · ".join(notes)

    def on_log_view_follow_changed(self) -> None:
        self._update_follow_note()

    def _open_log(self, stage: str, step: Optional[str]) -> None:
        """Open a stage's or step's log in the log pane, keeping the one
        already open when it has none."""
        try:
            found = get_backend(self._status.backend).stage_log(self._run_directory, stage, step)
        except (ValueError, AttributeError, OSError):
            found = None
        if found is None:
            self.notify(f"No log for {step or stage} yet.", markup=False)
            return
        self._log_of = (stage, step)
        self.refresh_bindings()
        view = self.query_one("#log", LogView)
        if found[1] and view.path == found[0].resolve():
            view.show(None)  # Reopen, to go to the step's first line.
        self._update_log()

    def _update_info(self, status: RunStatus) -> None:
        from rich.console import Group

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
        cursor_data = tree.cursor_node.data if tree.cursor_node else None
        active_stage_elapsed = status.metrics.get("cadence.active_stage_elapsed_seconds")
        backend = get_backend(status.backend)
        rows = []
        for stage in status.stages:
            if self._hide_skipped and stage.status == "skipped":
                continue
            steps = []
            if stage.name == self._expanded_stage:
                try:
                    detail = backend.stage_step_detail(self._run_directory, stage.name)
                except (ValueError, AttributeError, OSError):
                    detail = ()
                steps = [
                    (label, state, _step_cells(label, state, elapsed))
                    for label, state, elapsed in detail
                    if not (self._hide_skipped and state == "skipped")
                ]
            rows.append((stage, _stage_row_cells(stage, active_stage_elapsed), steps))
        self._widths = _column_widths(
            [(0, cells) for _, cells, _ in rows]
            + [(_STEP_INDENT - _STAGE_INDENT, step[2]) for _, _, steps in rows for step in steps]
        )
        self._update_header()
        tree.root.remove_children()
        cursor_target: Optional[TreeNode] = None
        for stage, cells, steps in rows:
            style = {
                "complete": "green", "running": "yellow", "failed": "red", "killed": "red",
            }.get(stage.status, "")
            node = tree.root.add(
                _row_text(cells, self._widths, style=style), data=stage.name, allow_expand=True,
            )
            if stage.name == cursor_data:
                cursor_target = node
            if stage.name == self._expanded_stage:
                node.expand()
                for label, state, step_cells in steps:
                    leaf = node.add_leaf(
                        _step_row_text(step_cells, state, self._widths), data=(stage.name, label),
                    )
                    if leaf.data == cursor_data:
                        cursor_target = leaf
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
        data = event.node.data
        if isinstance(data, tuple):  # A step row.
            self._open_log(*data)
            return
        self._expanded_stage = None if data == self._expanded_stage else data
        self._refresh()
        self._open_log(data, None)
