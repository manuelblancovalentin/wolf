"""The scrollable log pane of `wolf monitor`.

A tool log can run to hundreds of megabytes, so the file is never held
in memory: only where each line starts is indexed (and only the bytes
added since the last look are read), and the lines on screen are read
from the file as they are drawn.
"""

from __future__ import annotations

from array import array
from pathlib import Path
import re
from typing import Optional

from rich.text import Text
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

_CHUNK = 1 << 20
# The longest line drawn, and how far the pane scrolls sideways.
_MAX_LINE = 4000
_CACHE_LINES = 2000


class LineIndex:
    """Where each line of a growing text file starts."""

    def __init__(self, path: Path):
        self.path = path
        self._reset()

    def _reset(self) -> None:
        self.starts = array("Q")
        self.size = 0
        self.longest = 0
        self.inode: Optional[int] = None
        # True when the next byte read begins a new line.
        self._at_line_start = True

    def __len__(self) -> int:
        return len(self.starts)

    def update(self) -> bool:
        """Index what was added since the last call; a file that was
        replaced or truncated is indexed again. True when anything
        changed."""
        try:
            stat = self.path.stat()
            replaced = self.inode is not None and (stat.st_ino != self.inode or stat.st_size < self.size)
            if replaced:
                self._reset()
            self.inode = stat.st_ino
            if stat.st_size == self.size:
                return replaced
            with open(self.path, "rb") as handle:
                handle.seek(self.size)
                while self.size < stat.st_size:
                    data = handle.read(min(_CHUNK, stat.st_size - self.size))
                    if not data:
                        break
                    self._add(data)
        except OSError:
            return False
        return True

    def _add(self, data: bytes) -> None:
        base = self.size
        position = 0
        while position < len(data):
            if self._at_line_start:
                self.starts.append(base + position)
                self._at_line_start = False
            newline = data.find(b"\n", position)
            end = len(data) if newline < 0 else newline
            self.longest = max(self.longest, base + end - self.starts[-1])
            if newline < 0:
                break
            self._at_line_start = True
            position = newline + 1
        self.size = base + len(data)

    def lines(self, first: int, count: int) -> list[str]:
        """Lines `first` .. `first + count - 1`, without line endings."""
        last = min(first + count, len(self.starts))
        if first < 0 or first >= last:
            return []
        result = []
        try:
            with open(self.path, "rb") as handle:
                for index in range(first, last):
                    start = self.starts[index]
                    end = self.starts[index + 1] if index + 1 < len(self.starts) else self.size
                    handle.seek(start)
                    data = handle.read(min(end - start, _MAX_LINE * 4))
                    line = data.decode("utf-8", errors="replace").replace("\r", "").replace("\n", "")
                    result.append(line.expandtabs()[:_MAX_LINE])
        except OSError:
            return []
        return result

    def find(self, pattern: str) -> Optional[int]:
        """The number of the first line `pattern` matches."""
        expression = re.compile(pattern.encode("utf-8"))
        try:
            with open(self.path, "rb") as handle:
                for number, line in enumerate(handle):
                    if number >= len(self.starts):
                        break
                    if expression.search(line):
                        return number
        except OSError:
            return None
        return None


class LogView(ScrollView, can_focus=True):
    """A log file with scrollbars. It follows the end of the file until
    scrolled up, and again once scrolled back to the bottom."""

    def __init__(self, *, id: Optional[str] = None):
        super().__init__(id=id)
        self.follow = True
        self.message = ""
        self._index: Optional[LineIndex] = None
        self._cache: dict[int, str] = {}

    @property
    def path(self) -> Optional[Path]:
        return self._index.path if self._index is not None else None

    @property
    def line_count(self) -> int:
        return len(self._index) if self._index is not None else 0

    def visible_lines(self) -> list[str]:
        """The plain text of the lines on screen."""
        if self._index is None:
            return [self.message] if self.message else []
        first = int(self.scroll_offset.y)
        lines = self._index.lines(first, self.scrollable_content_region.height)
        return [Text.from_ansi(line).plain for line in lines]

    def show(self, path: Optional[Path], *, message: str = "", find: Optional[str] = None) -> None:
        """Show `path` (or `message` when there is none). Showing the
        file already open only reads what it gained. A newly opened
        file is followed from its end, or, with `find`, opened at the
        first line that pattern matches."""
        if path is not None:
            try:
                path = path.resolve()
            except OSError:
                path = None
        if path is None:
            self._index = None
            self.message = message
            self._cache.clear()
            self.virtual_size = Size(0, 0)
            self.refresh()
            return
        opened = self._index is None or self._index.path != path
        if opened:
            self._index = LineIndex(path)
            self._cache.clear()
            self.follow = True
        inode = self._index.inode
        previous = len(self._index)
        changed = self._index.update()
        if not changed and not opened:
            return
        if self._index.inode != inode:
            self._cache.clear()
        else:
            self._cache.pop(previous - 1, None)  # It may have been partial.
        self.virtual_size = Size(min(self._index.longest, _MAX_LINE), len(self._index))
        target = self._index.find(find) if opened and find else None
        if target is not None:
            self.follow = False
            self.call_after_refresh(self.scroll_to, y=target, animate=False, force=True)
        elif self.follow:
            self.call_after_refresh(self.follow_end)
        self.refresh()

    def follow_end(self) -> None:
        self.follow = True
        self.scroll_to(y=self.max_scroll_y, animate=False, force=True)

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if round(new_value) != round(old_value):
            follow = round(new_value) >= self.max_scroll_y
            if follow != self.follow:
                self.follow = follow
                self.post_message(self.FollowChanged())

    class FollowChanged(Message):
        """The pane started or stopped following the end of the log."""

    def on_resize(self) -> None:
        if self.follow:
            self.call_after_refresh(self.follow_end)

    def render_line(self, y: int) -> Strip:
        scroll_x, scroll_y = self.scroll_offset
        width = self.scrollable_content_region.width
        style = self.rich_style
        if self._index is None:
            if y == 0 and self.message:
                text = Text(self.message, style="dim")
                return Strip(text.render(self.app.console)).crop_extend(0, width, style).apply_style(style)
            return Strip.blank(width, style)
        number = int(scroll_y) + y
        if number >= len(self._index):
            return Strip.blank(width, style)
        line = self._cache.get(number)
        if line is None:
            if len(self._cache) > _CACHE_LINES:
                self._cache.clear()
            first = int(scroll_y)
            for offset, value in enumerate(self._index.lines(first, self.scrollable_content_region.height + 1)):
                self._cache[first + offset] = value
            line = self._cache.get(number, "")
        # Tool logs carry ANSI colours; never Rich markup.
        text = Text.from_ansi(line)
        strip = Strip(list(text.render(self.app.console)))
        return strip.crop_extend(int(scroll_x), int(scroll_x) + width, style).apply_style(style)
