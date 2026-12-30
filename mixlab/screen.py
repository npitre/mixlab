# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The screen: what MixLab draws, and where the cursor goes

A screen (a Mode) says what it shows as a View: regions of lines, each
line a list of (style, text) fragments, and where its cursor is, the
selected row or the typing position.  A screen writes its lines with a
Page, marking the line its cursor goes on as it writes it.  render()
makes the rows of the terminal from a view: it wraps long lines
(between words) or cuts them, scrolls a region
taller than the room it has, and gives the cursor's place on the
terminal.  The cursor is what a screen reader and a braille display
follow, so it is placed exactly, never guessed by counting lines: the
history of this code is that of getting it right with wrapping and
scrolling (see MixLabInterface._follow_cursor for where it goes).

Scrolling, as a terminal list does: a region keeps where it was
scrolled to (Scroll, kept by the screen) and moves only as much as the
cursor needs to stay in sight; it never shows empty rows below its end
while it has rows above.  Drawn for the first time, its cursor's row is in
the middle, what is around it in sight.  A region without a cursor stays
where it was.
A region cut off says so: "↑ More" on its first row when rows are
above, "↓ More" on its last when rows are below.

LineEdit is a line of text being typed, with its typing position.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .terminal import char_width as get_cwidth, text_width

Fragment = Tuple[str, str]           # (style, text)
Line = List[Fragment]


@dataclass
class Region:
    """Lines shown together.  cursor: (line, column) in lines, or None.
    wrap: long lines go on below (else they are cut, the cursor's line
    shifted to show it).  height: rows given to it; None: as many as it
    has when fixed, else the room left (a screen's one scrolling region).
    through: the last line of the cursor's block (an effect's parameters
    under it), kept in sight with it when there is room."""
    lines: List[Line]
    cursor: Optional[Tuple[int, int]] = None
    wrap: bool = False
    fixed: bool = False
    height: Optional[int] = None
    through: Optional[int] = None
    # Given the room left: no more rows than it has (what follows it
    # right under it)
    shrink: bool = False


@dataclass
class View:
    """focus: the region the cursor is in (None: the first that has one).
    The others' cursors only keep their row in sight (a list's selection
    while a filter is typed above it)."""
    regions: List[Region]
    focus: Optional[int] = None

    @property
    def focused(self) -> Optional[int]:
        if self.focus is not None:
            return self.focus if self.regions[self.focus].cursor is not None else None
        return next((k for k, r in enumerate(self.regions) if r.cursor is not None), None)

    @property
    def cursor(self) -> Optional[Tuple[int, int, int]]:
        """(region, line, column) of the cursor"""
        k = self.focused
        if k is None:
            return None
        return (k, self.regions[k].cursor[0], self.regions[k].cursor[1])


@dataclass
class Scroll:
    """Where each region of a screen is scrolled to (its first row
    shown), and the rows and columns it had at the last drawing (for Page
    Up and Down)"""
    tops: Dict[int, int] = field(default_factory=dict)
    sizes: Dict[int, int] = field(default_factory=dict)
    width: int = 80

    def page(self, region: int = 0, default: int = 10) -> int:
        """Rows a page of a region moves: those it shows, but one kept"""
        return max(1, self.sizes.get(region, default + 1) - 1)


class Page:
    """A screen's lines as it writes them, and its cursor: the line
    written with at= (True: its start; a number: that column) is where
    the cursor goes, so it never has to be counted.

        page = Page()
        page.title("Tracks")
        for k, track in enumerate(tracks):
            page.line(track.name, style=..., at=k == selected)
        return page.view()

    A list's title and headings can stay at the top while it scrolls
    (head() after writing them), and the keys under it at the bottom
    (foot() before writing them; they wrap).
    """

    def __init__(self):
        self.lines: List[Line] = []
        self.cursor: Optional[Tuple[int, int]] = None
        self.through: Optional[int] = None
        self._head = 0              # lines above: fixed at the top
        self._foot: Optional[int] = None    # lines from: fixed at the bottom

    def head(self):
        """The lines written so far stay at the top (a title, headings)"""
        self._head = len(self.lines)

    def foot(self):
        """The lines written from now on stay at the bottom, wrapped
        (the keys of the screen)"""
        self._foot = len(self.lines)

    def line(self, *parts, style: str = '', at=None) -> int:
        """A line of parts: plain strings (in style) and (style, text)
        fragments.  Returns its number."""
        frags: Line = []
        for part in parts:
            style_, text = (style, part) if isinstance(part, str) else part
            if text:
                frags.append((style_, text))
        self.lines.append(frags)
        number = len(self.lines) - 1
        if at is not None and at is not False:
            self.cursor = (number, 0 if at is True else at)
        return number

    def blank(self, n: int = 1):
        for _ in range(n):
            self.lines.append([])

    def keep(self):
        """The line just written ends the cursor's block: scrolling keeps
        it in sight too when there is room"""
        self.through = len(self.lines) - 1

    def title(self, text: str):
        """A screen's title between two rules"""
        self.line('=' * 70, style='class:header')
        self.line(' ' + text, style='class:header')
        self.line('=' * 70, style='class:header')

    def region(self, wrap: bool = False, cursor=None) -> Region:
        """Its lines as a region (cursor: where it is if no line was
        written with at=)"""
        return Region(self.lines, self.cursor if self.cursor is not None else cursor, wrap,
                      through=self.through if self.cursor is not None else None)

    def view(self, wrap: bool = False, cursor=None) -> 'View':
        if not self._head and self._foot is None:
            return View([self.region(wrap, cursor)])
        # Head, body, foot: the cursor and its block in the one it is in
        at = self.cursor if self.cursor is not None else cursor
        foot = len(self.lines) if self._foot is None else self._foot
        regions = []
        for start, end, fixed, wraps in ((0, self._head, True, False),
                                         (self._head, foot, False, wrap),
                                         (foot, len(self.lines), True, True)):
            if start == end and fixed:
                continue
            inside = at is not None and start <= at[0] < end
            region = Region(self.lines[start:end], (at[0] - start, at[1]) if inside else None,
                            wraps, fixed=fixed, shrink=not fixed)
            if inside and self.through is not None and self.cursor is not None:
                region.through = self.through - start
            regions.append(region)
        return View(regions)


def fit(text: str, width: int) -> str:
    """A text on width columns at most: too long, its middle gives way to
    "\u2026" (the end of a name or of a path tells it from the others as
    much as its start)"""
    if text_width(text) <= width:
        return text
    if width <= 1:
        return "\u2026"[:max(0, width)]
    first, last = width // 2, width - 1 - width // 2
    head = tail = ""
    for ch in text:
        if text_width(head + ch) > first:
            break
        head += ch
    for ch in reversed(text):
        if text_width(ch + tail) > last:
            break
        tail = ch + tail
    return head + "\u2026" + tail


def column(text: str, width: int) -> str:
    """A text in a column: fit, then filled with spaces"""
    text = fit(text, width)
    return text + " " * (width - text_width(text))


def _merge(chars) -> Line:
    out: Line = []
    for style, ch in chars:
        if out and out[-1][0] == style:
            out[-1] = (style, out[-1][1] + ch)
        else:
            out.append((style, ch))
    return out


def _split(line: Line, width: int) -> Tuple[List[Line], List[int]]:
    """A line in rows of width columns (at least one row), broken after
    a space where the row has one, and the character each row starts
    at (a space where a row was broken is not shown)"""
    chars = [(style, ch) for style, text in line for ch in text]
    rows: List[Line] = []
    starts: List[int] = []
    i, n = 0, len(chars)
    while True:
        used, j = 0, i
        while j < n and (used + get_cwidth(chars[j][1]) <= width or j == i):
            used += get_cwidth(chars[j][1])
            j += 1
        nxt = j
        if j < n:
            if chars[j][1] == ' ':
                nxt = j + 1
            else:
                k = j
                while k > i and chars[k - 1][1] != ' ':
                    k -= 1
                if k > i:
                    j = nxt = k
        rows.append(_merge(chars[i:j]))
        starts.append(i)
        i = nxt
        if i >= n:
            return rows, starts


def height_of(lines: List[Line], width: int) -> int:
    """Rows the lines take wrapped on width columns"""
    return sum(len(_split(line, max(1, width))[0]) for line in lines)


def _cut(line: Line, start: int, width: int) -> Line:
    """Columns start to start + width of a line"""
    out: Line = []
    col = 0
    for style, text in line:
        for ch in text:
            w = get_cwidth(ch)
            if col >= start and col + w <= start + width:
                if out and out[-1][0] == style:
                    out[-1] = (style, out[-1][1] + ch)
                else:
                    out.append((style, ch))
            col += w
    return out


def _column(line: Line, chars: int) -> int:
    """The terminal column of a line's character chars (wide characters
    take two)"""
    col = 0
    left = chars
    for _, text in line:
        for ch in text:
            if left <= 0:
                return col
            col += get_cwidth(ch)
            left -= 1
    return col + max(0, left)


def _rows(region: Region, width: int
          ) -> Tuple[List[Line], Optional[Tuple[int, int]], Optional[int]]:
    """A region's rows, where its cursor falls among them (row, column),
    and the last row of its through line (None without one)"""
    rows: List[Line] = []
    cursor = None
    through = None
    for k, line in enumerate(region.lines):
        at = region.cursor if region.cursor is not None and region.cursor[0] == k else None
        col = _column(line, at[1]) if at else 0
        if region.wrap:
            split, starts = _split(line, width)
            if at:
                r = max(n for n, first in enumerate(starts) if first <= at[1])
                c = col - _column(line, starts[r])
                if c >= width:
                    if r == len(split) - 1:
                        # (at the very end of a full row: the next row's start)
                        split.append([])
                        r, c = r + 1, 0
                    else:
                        c = width - 1      # (on a space a row was broken at)
                cursor = (len(rows) + r, c)
            rows.extend(split)
        else:
            start = col - width + 1 if at and col >= width else 0
            if at:
                cursor = (len(rows), col - start)
            rows.append(_cut(line, start, width))
        if k == region.through:
            through = len(rows) - 1
    return rows, cursor, through


def _scrolled(top: int, size: int, total: int, at, through) -> int:
    """A region's first row shown on size rows: where it was, moved as
    little as the cursor (then its block) needs to be in sight"""
    if at is not None:
        if through is not None and through >= top + size:
            # (the block below the cursor in sight, the cursor first)
            top = min(through - size + 1, at[0])
        if at[0] < top:
            top = at[0]
        elif at[0] >= top + size:
            top = at[0] - size + 1
    return max(0, min(top, total - size))


def render(view: View, width: int, height: int, scroll: Scroll
           ) -> Tuple[List[Line], Optional[Tuple[int, int]]]:
    """The rows of a view on width x height, and the cursor's (row,
    column), None without one.  scroll keeps where each region is
    scrolled to, from one drawing to the next."""
    width, height = max(1, width), max(0, height)
    scroll.width = width
    made = [_rows(r, width) for r in view.regions]
    # Rows given to each: the fixed ones and those of a set height
    # first, the room left to the others (shared)
    sizes: List[Optional[int]] = []
    for region, (rows, _, _) in zip(view.regions, made):
        sizes.append(region.height if region.height is not None
                     else len(rows) if region.fixed else None)
    taken = sum(s for s in sizes if s is not None)
    flexible = [k for k, s in enumerate(sizes) if s is None]
    left = max(0, height - taken)
    for n, k in enumerate(flexible):
        sizes[k] = left // len(flexible) + (1 if n < left % len(flexible) else 0)
        if view.regions[k].shrink:
            sizes[k] = min(sizes[k], len(made[k][0]))
    out: List[Line] = []
    cursor = None
    focused = view.focused
    for k, (region, (rows, at, through)) in enumerate(zip(view.regions, made)):
        size = min(sizes[k], height - len(out))
        if size <= 0:
            continue
        # Cut off: "↑ More" over it, "↓ More" under it, in rows of its
        # own (not with fewer than three rows: no room)
        up = down = False
        for _ in range(3):
            room = size - up - down
            first = at[0] - room // 2 if at is not None else 0
            top = _scrolled(scroll.tops.get(k, first), room, len(rows), at, through)
            cut = len(rows) > size and size >= 3
            if (up, down) == (cut and top > 0, cut and top + room < len(rows)):
                break
            up, down = cut and top > 0, cut and top + room < len(rows)
        scroll.tops[k] = top
        scroll.sizes[k] = room
        if up:
            out.append([('class:info', '\u2191 More')])
        shown = rows[top:top + room]
        if at is not None and k == focused and top <= at[0] < top + room:
            cursor = (len(out) + at[0] - top, min(at[1], width - 1))
        out.extend(shown)
        out.extend([] for _ in range(room - len(shown)))
        if down:
            out.append([('class:info', '\u2193 More')])
    out.extend([] for _ in range(height - len(out)))
    return out, cursor


class LineEdit:
    """A line of text being typed: its text and its typing position
    (cursor_position, in characters); on_change is called with it after
    each change of its text"""

    def __init__(self, text: str = ""):
        self._text = text
        self.cursor_position = len(text)
        # A value offered (offer): the first character typed replaces it
        self.offered = False
        self.on_change: List[Callable[['LineEdit'], None]] = []

    @property
    def text(self) -> str:
        return self._text

    @text.setter
    def text(self, value: str):
        """A new text: the typing position stays, within it"""
        self._set(value)
        self.cursor_position = min(self.cursor_position, len(value))

    def _set(self, value: str):
        changed = value != self._text
        self._text = value
        if changed:
            for f in list(self.on_change):
                f(self)

    def set(self, value: str):
        """A new text, typed on at its end"""
        self.cursor_position = len(value)
        self.offered = False
        self._set(value)

    def offer(self, value: str):
        """A value to keep, or to type another in its place: typing starts
        afresh, unless it is edited first (a move in it, Backspace)"""
        self.set(value)
        self.offered = True

    def insert_text(self, text: str):
        if self.offered:
            self._text, self.cursor_position, self.offered = "", 0, False
        p = self.cursor_position
        self.cursor_position = p + len(text)
        self._set(self._text[:p] + text + self._text[p:])

    def delete_before_cursor(self, count: int = 1) -> str:
        self.offered = False
        p = self.cursor_position
        count = min(count, p)
        if not count:
            return ""
        gone = self._text[p - count:p]
        self.cursor_position = p - count
        self._set(self._text[:p - count] + self._text[p:])
        return gone

    def delete(self, count: int = 1) -> str:
        self.offered = False
        p = self.cursor_position
        gone = self._text[p:p + count]
        if gone:
            self._set(self._text[:p] + self._text[p + count:])
        return gone

    def move(self, delta: int):
        self.offered = False
        self.cursor_position = max(0, min(len(self._text), self.cursor_position + delta))

    def line(self, prompt: str = "", style: str = "") -> Tuple[Line, int]:
        """The line it shows after prompt, and where its typing position
        is on it (characters)"""
        frags: Line = []
        if prompt:
            frags.append(('', prompt))
        if self._text:
            frags.append((style, self._text))
        return frags, len(prompt) + self.cursor_position



def rule(width_hint: int = 0) -> Line:
    """A separating line (cut to the screen's width)"""
    return [('class:rule', '─' * max(width_hint, 400))]


def styled(style: str, text: str) -> Line:
    return [(style, text)] if text else []
