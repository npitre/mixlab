# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""GenericSelector - Reusable text input + filtered list mode

This mode provides a text input field with a filtered list below it.
Used for file selection, effect selection, command selection, etc.
MultiSelector: the same, to choose several items.
"""

import re
from typing import Any, Optional, Callable, Iterable, List, Set, Tuple, TYPE_CHECKING


if TYPE_CHECKING:
    from ..interface import MixLabInterface
    from ..modes.base import KeyBinding

# Import Mode base class
from ..modes.base import Mode
from ..screen import Line, LineEdit, Page, Region, View, rule, styled


# (beyond any line's length: a word's start anywhere before inside a word,
# inside a word before not at all)
MID_WORD = 10_000
ABSENT = 100_000


def match_rank(display: str, words) -> int:
    """How far into display the words typed are found: for each, where it
    first starts a word (else where it first appears, after every
    word-start match), summed; not there at all (it matched the item's
    value, say): last"""
    text = display.lower()
    rank = 0
    for word in words:
        starts = [m.start() for m in re.finditer(re.escape(word), text)]
        at_word = [i for i in starts if i == 0 or not text[i - 1].isalnum()]
        rank += at_word[0] if at_word else (MID_WORD + starts[0] if starts else ABSENT)
    return rank


def matching(items: List[Tuple[str, Any]], filter_text: str) -> List[Tuple[str, Any]]:
    """The items whose text has every word typed, in any order"""
    words = filter_text.lower().split()
    return [item for item in items if all(w in item[0].lower() for w in words)]


def ranked(items, filter_text: str, group=None, first=()):
    """The items, those whose words typed come earliest first (the
    others' order kept): typing "audio" puts "Audio output" before
    "Advanced driver for audio output".  group(item): its group (an
    effect's category): a group's items stay together, ranked among
    themselves by what follows the group's name; the groups whose name
    has a word typed first, then in the order of their best items (ties:
    in the list's order).  first: groups put before any other when they
    match (the builtin effects, before plugins of a category named by a
    word typed)"""
    words = filter_text.lower().split()
    if not words:
        return items
    rank = [match_rank(item[0], words) for item in items]
    if group is None:
        order = sorted(range(len(items)), key=lambda i: rank[i])
    else:
        groups = [group(item) for item in items]
        # (each item on what follows its group's name, which all its
        # group's items share)
        inside = [match_rank(item[0][len(g):] if item[0].startswith(g) else item[0], words)
                  for item, g in zip(items, groups)]
        best, first_at = {}, {}
        for i, g in enumerate(groups):
            best[g] = min(best.get(g, inside[i]), inside[i])
            first_at.setdefault(g, i)
        # A group named by a word typed first ("reverb": the Reverb
        # category), then by their best items
        named = {g: not any(match_rank(g, [w]) < MID_WORD for w in words) for g in best}
        order = sorted(range(len(items)),
                       key=lambda i: (not (groups[i] in first and best[groups[i]] < ABSENT),
                                      named[groups[i]],
                                      best[groups[i]], first_at[groups[i]], inside[i]))
    return [items[i] for i in order]


class GenericSelector(Mode):
    """Generic selector mode with text input and filtered list

    This is a Mode, not just a widget. It handles all its own key bindings
    and layout, making it self-contained and reusable.

    Features:
    - Text input field at top
    - Filtered list below (updates as you type)
    - Up/Down to navigate list
    - Enter to confirm selection
    - ESC to cancel
    - Left/Right/Home/End for text cursor movement
    - Backspace/Delete for text editing

    Focus management:
    - When typing: cursor is in text field
    - When pressing Up/Down: focus switches to list, cursor moves to selected item
    - When typing again: focus returns to text field
    """

    def __init__(
        self,
        interface: 'MixLabInterface',
        title: str,
        get_items: Callable[[str], List[Tuple[str, str]]],  # (display, value)
        on_select: Callable[[str], None],
        on_cancel: Callable[[], None],
        prompt: str = "> ",
        list_height: int = 10,
        selected: Optional[str] = None,
        group: Optional[Callable[[Tuple[str, str]], str]] = None,
        first: Tuple[str, ...] = (),
        unmatched: str = "Nothing in the list matches"
    ):
        """get_items(filter text) gives (display, value) pairs; on_select
        gets the value chosen; list_height: the list's items shown at
        most; selected: the value selected at first (the cursor then on
        it in the list), if it is listed; unmatched: said, with the text
        typed, when Enter finds nothing to take"""
        super().__init__(interface)
        self.name = title  # Use title as mode name
        self.title = title
        self.get_items_func = get_items
        self.on_select_callback = on_select
        self.on_cancel_callback = on_cancel
        self.list_height = list_height
        self.prompt = prompt
        self.selected = selected
        self.group = group          # (see ranked)
        self.first = first
        self.unmatched = unmatched

        # The text typed, which filters the list
        self.text_input = LineEdit()
        self.text_input.on_change.append(lambda _: self.on_text_change())

        # Current state
        self.focus = "input"  # "input" or "list"
        self.filtered_items: List[Tuple[str, str]] = []  # (display, value) tuples
        self.selected_index = 0  # Index in filtered_items
        self._filtered_by = ""      # (the text they were last filtered by)

        # Initial filter
        self._update_filtered_items()

    def _update_filtered_items(self):
        """Update the filtered items list based on current text input"""
        filter_text = self.text_input.text
        old = self.filtered_items[self.selected_index][1] \
            if self.selected_index < len(self.filtered_items) else None
        self.filtered_items = ranked(self.get_items_func(filter_text), filter_text, self.group,
                                     self.first)

        # Another text: the first item found; none: the one it was on
        if filter_text != self._filtered_by:
            self._filtered_by = filter_text
            values = [value for _, value in self.filtered_items]
            self.selected_index = 0 if filter_text.strip() or old not in values else values.index(old)
        if self.filtered_items:
            self.selected_index = min(self.selected_index, len(self.filtered_items) - 1)
        else:
            self.selected_index = 0

    def _ring_bell(self):
        """Ring the terminal bell"""
        self.interface.bell()

    def _find_common_prefix(self) -> str:
        """The longest common start of the items' display names that start
        with the text typed (a directory's trailing / kept)"""
        if not self.filtered_items:
            return ""

        current_text = self.text_input.text.lower()

        # Filter to only items that start with the current text
        matching_items = []
        for display, value in self.filtered_items:
            if display.lower().startswith(current_text):
                matching_items.append(display)

        if not matching_items:
            return ""

        if len(matching_items) == 1:
            # Only one match - return it fully (preserving trailing /)
            return matching_items[0]

        # Find common prefix among matching items
        prefix = matching_items[0]
        for name in matching_items[1:]:
            # Find where they differ (case-insensitive)
            i = 0
            while i < len(prefix) and i < len(name) and prefix[i].lower() == name[i].lower():
                i += 1
            prefix = prefix[:i]
            if not prefix:
                break

        return prefix

    def _list_page(self) -> Page:
        """The items, the selected one marked (> only while the keys go
        to the list); the cursor on it either way, so that the list keeps
        it in sight while a filter is typed"""
        page = Page()
        if not self.filtered_items:
            page.line('  (no matches)', style='class:empty', at=True)
        for i, (display, value) in enumerate(self.filtered_items):
            if i == self.selected_index and self.focus == "list":
                page.line(f'> {self._row_text(display, value)}', style='class:selected', at=True)
            else:
                page.line(f'  {self._row_text(display, value)}', at=i == self.selected_index)
        return page

    def _row_text(self, display: str, value: str) -> str:
        """An item as its line shows it"""
        return display

    def _list_info(self, shown: int) -> Line:
        """How many items; cut off: which one is selected ("item 8 of 43")"""
        total = len(self.filtered_items)
        text = f'  {total} {"item" if total == 1 else "items"}'
        if total > shown and self.filtered_items:
            # (cut off: where the selection is in them)
            text = f'  item {self.selected_index + 1} of {total}'
        return styled('class:list-info', text)

    def get_key_bindings(self) -> List['KeyBinding']:
        """Return key bindings for GenericSelector"""
        from ..modes.base import KeyBinding
        return [
            KeyBinding('escape', lambda k: self._handle_escape(), "Cancel", "Navigation"),
            KeyBinding('up', lambda k: self._handle_up(), "Previous item or switch to list", "Navigation"),
            KeyBinding('down', lambda k: self._handle_down(), "Next item or switch to list", "Navigation"),
            KeyBinding('enter', lambda k: self._handle_enter(), "Select item", "Actions"),
            KeyBinding('tab', lambda k: self._handle_tab(), "Autocomplete", "Editing"),
            KeyBinding('c-i', lambda k: self._handle_tab(), "Autocomplete", "Editing"),  # Tab alternative
            KeyBinding('home', lambda k: self._handle_home(), "Jump to start", "Navigation"),
            KeyBinding('end', lambda k: self._handle_end(), "Jump to end", "Navigation"),
            KeyBinding('backspace', lambda k: self._handle_backspace(), "Delete character before cursor", "Editing"),
            KeyBinding('delete', lambda k: self._handle_delete(), "Delete character at cursor", "Editing"),
            KeyBinding('left', lambda k: self._handle_left(), "Move cursor left", "Editing"),
            KeyBinding('right', lambda k: self._handle_right(), "Move cursor right", "Editing"),
            KeyBinding('<printable>', lambda k: self._handle_printable(k), "Insert character", "Editing"),
            KeyBinding('<any>', lambda k: True, "(other keys ignored)", "Internal"),
        ]

    def _handle_escape(self) -> bool:
        """ESC - cancel"""
        self.on_cancel_callback()
        return True

    def _handle_up(self) -> bool:
        """Up - move to previous item or switch focus to list"""
        if self.focus == "input":
            # Switch focus to list
            self.focus = "list"
        else:
            # Navigate up in list
            if self.filtered_items:
                if 0 <= self.selected_index - 1 < len(self.filtered_items):
                    self.selected_index = self.selected_index - 1
                else:
                    self.interface.notice("Already at top")
        return True

    def _handle_down(self) -> bool:
        """Down - move to next item or switch focus to list"""
        if self.focus == "input":
            # Switch focus to list
            self.focus = "list"
        else:
            # Navigate down in list
            if self.filtered_items:
                if 0 <= self.selected_index + 1 < len(self.filtered_items):
                    self.selected_index = self.selected_index + 1
                else:
                    self.interface.notice("Already at bottom")
        return True

    def _handle_enter(self) -> bool:
        """Enter - confirm selection (behavior depends on focus)"""
        if self.focus == "list":
            # Focus is in list - select the highlighted item
            if self.filtered_items:
                _, value = self.filtered_items[self.selected_index]
                self.on_select_callback(value)
            else:
                self._no_match()
        else:
            # Focus is in text field - check for exact match
            text = self.text_input.text.strip()

            # Look for exact match in filtered items
            exact_match = None
            for display, value in self.filtered_items:
                # Check if display name matches exactly (ignoring case)
                # Try matching both with and without trailing '/'
                display_clean = display.rstrip('/')
                if (display.lower() == text.lower() or
                    display_clean.lower() == text.lower() or
                    value.lower() == text.lower()):
                    exact_match = value
                    break

            if exact_match:
                # Exact match found - select it
                self.on_select_callback(exact_match)
            elif len(self.filtered_items) == 1 and text:
                # Typed text narrowed the list down to one item: take it
                self.on_select_callback(self.filtered_items[0][1])
            elif self.filtered_items:
                # No exact match but items exist - ring bell and move focus to list for disambiguation
                self._ring_bell()
                self.selected_index = 0
                self.focus = "list"
            else:
                self._no_match()
        return True

    def _no_match(self):
        """Enter with nothing listed: said, and the text stays, to be
        corrected; an empty list: closed"""
        text = self.text_input.text.strip()
        if text:
            self.interface.notice(f"{self.unmatched}: {text}")
        else:
            self.on_cancel_callback()

    def _handle_tab(self) -> bool:
        """Tab - autocomplete with common prefix"""
        if self.filtered_items and self.focus == "input":
            # Find common prefix among all filtered items
            common_prefix = self._find_common_prefix()
            current_len = len(self.text_input.text)

            if common_prefix and len(common_prefix) > current_len:
                # Can extend - check if it's complete (unique)
                self.text_input.text = common_prefix
                self.text_input.cursor_position = len(common_prefix)

                # Ring bell if not unique (multiple items still match)
                if len(self.filtered_items) > 1:
                    self._ring_bell()
            elif len(self.filtered_items) == 1:
                # Only one match - complete it fully
                display, value = self.filtered_items[0]
                # Use the display name (without trailing /)
                completion = display.rstrip('/')
                self.text_input.text = completion
                self.text_input.cursor_position = len(completion)
            else:
                # No completion possible - ring bell
                self._ring_bell()
        return True

    def _handle_printable(self, key: str) -> bool:
        """Printable characters - switch back to input if in list mode, then insert"""
        if self.focus == "list":
            self.focus = "input"
        # Forward to buffer
        self.text_input.insert_text(key)
        return True

    def _handle_home(self) -> bool:
        """Home - jump to first item in list, or beginning of text in input"""
        if self.focus == "list":
            # Jump to first item in list
            if self.filtered_items:
                self.selected_index = 0
        else:
            # Jump to beginning of text
            self.text_input.cursor_position = 0
        return True

    def _handle_end(self) -> bool:
        """End - jump to last item in list, or end of text in input"""
        if self.focus == "list":
            # Jump to last item in list
            if self.filtered_items:
                self.selected_index = len(self.filtered_items) - 1
        else:
            # Jump to end of text
            self.text_input.cursor_position = len(self.text_input.text)
        return True

    def _handle_backspace(self) -> bool:
        """Backspace - switch back to input if in list mode, then delete"""
        if self.focus == "list":
            self.focus = "input"
        # Forward to buffer (with beep on boundary)
        if self.text_input.cursor_position > 0:
            self.text_input.delete_before_cursor()
        else:
            self._ring_bell()
        return True

    def _handle_delete(self) -> bool:
        """Delete - switch back to input if in list mode, then delete"""
        if self.focus == "list":
            self.focus = "input"
        # Forward to buffer (with beep on boundary)
        if self.text_input.cursor_position < len(self.text_input.text):
            self.text_input.delete()
        else:
            self._ring_bell()
        return True

    def _handle_left(self) -> bool:
        """Left arrow - switch back to input if in list mode, then move cursor"""
        if self.focus == "list":
            self.focus = "input"
        # Forward to buffer (with beep on boundary)
        if self.text_input.cursor_position > 0:
            self.text_input.cursor_position -= 1
        else:
            self._ring_bell()
        return True

    def _handle_right(self) -> bool:
        """Right arrow - switch back to input if in list mode, then move cursor"""
        if self.focus == "list":
            self.focus = "input"
        # Forward to buffer (with beep on boundary)
        if self.text_input.cursor_position < len(self.text_input.text):
            self.text_input.cursor_position += 1
        else:
            self._ring_bell()
        return True

    def on_text_change(self):
        """The text typed changed: the list follows"""
        self._update_filtered_items()

    def view(self):
        """The title, the text typed, how many items, the list (list_height
        rows, scrolled to keep the selection in sight); the cursor where
        the keys go (focus)"""
        line, at = self.text_input.line(self.prompt)
        top = [styled('class:title', self.title), rule(), line, rule()]
        # (the list's rows: list_height, fewer on a short screen; the
        # interface's header and status line take two)
        size = getattr(self.interface, '_size', None)
        room = size()[1] - 2 - len(top) - 1 if size else self.list_height
        shown = max(1, min(self.list_height, room))
        top = Region(top + [self._list_info(shown)], (2, at), fixed=True)
        # (long entries wrapped, not cut)
        items = self._list_page().region(wrap=True)
        # (cut off: "↑ More" and "↓ More" take rows of their own, the
        # items keep theirs)
        items.height = shown if len(self.filtered_items) <= shown else min(shown + 2, max(1, room))
        return View([top, items], focus=0 if self.focus == "input" else 1)

    # ===================================================================
    # Mode interface methods
    # ===================================================================

    def on_enter(self):
        # Set status message
        self.interface.status_message = f"{self.title} - Type to filter, arrows to navigate, Enter to select, ESC to cancel"

        # Clear text and reset to input focus
        self.text_input.text = ""
        self._update_filtered_items()
        self.focus = "input"
        values = [value for _, value in self.filtered_items]
        if self.selected in values:
            self.selected_index = values.index(self.selected)
            self.focus = "list"


class MultiSelector(GenericSelector):
    """A list to choose several items from, each with a box: Space ticks
    or unticks the item selected, * all those listed, Enter applies.

    The keys go to the list at first; typing filters it, as in the other
    lists, and the ticks stay, on the items filtered out too.  In the
    text, Space is a space, and Enter goes to the item found, ticked if it
    is the only one: Enter never applies while a filter is being typed.
    """

    def __init__(self, interface: 'MixLabInterface', title: str,
                 get_items: Callable[[str], List[Tuple[str, str]]],
                 on_done: Callable[[Set[str]], None], on_cancel: Callable[[], None],
                 ticked: Iterable[str] = (), prompt: str = "Selection filter: ",
                 not_all: Iterable[str] = ()):
        """on_done gets the values ticked, once they are not those ticked
        at first.  not_all: those * leaves alone, to be ticked by
        themselves"""
        self.not_all = frozenset(not_all)
        self.ticked = set(ticked)
        self.ticked_first = frozenset(self.ticked)
        self.on_done = on_done
        super().__init__(interface, title, get_items, on_select=self._toggle,
                         on_cancel=on_cancel, prompt=prompt, list_height=16)

    def get_key_bindings(self) -> List['KeyBinding']:
        from ..modes.base import KeyBinding
        changed = {
            'enter': KeyBinding('enter', lambda k: self._handle_enter(),
                                "Apply what is ticked; after a filter typed: to the list", "Actions"),
        }
        return [
            KeyBinding(' ', lambda k: self._handle_space(), "Tick or untick the item", "Actions"),
            KeyBinding('*', lambda k: self._toggle_all(), "Tick all those listed, or untick them",
                       "Actions"),
        ] + [changed.get(kb.key, kb) for kb in super().get_key_bindings()]

    def _row_text(self, display: str, value: str) -> str:
        return f"[{'x' if value in self.ticked else ' '}] {display}"

    def _list_info(self, shown: int) -> Line:
        text = "".join(part for _, part in super()._list_info(shown))
        return styled('class:list-info', f"{text}, {len(self.ticked)} ticked")

    def _handle_space(self) -> bool:
        if self.focus == "input" and self.text_input.text:
            return self._handle_printable(' ')      # (a filter of several words)
        self.focus = "list"
        if self.filtered_items:
            self._toggle(self.filtered_items[self.selected_index][1])
        return True

    def _toggle(self, value: str):
        self.ticked ^= {value}
        name = next((d for d, v in self.filtered_items if v == value), "")
        self._say(f"{name}: {'ticked' if value in self.ticked else 'not ticked'}")

    def _toggle_all(self) -> bool:
        """All those listed (a filter leaves the others as they are)"""
        listed = {value for _, value in self.filtered_items}
        listed = listed - self.not_all or listed
        if not listed:
            self._no_match()
            return True
        self.focus = "list"
        untick = listed <= self.ticked
        self.ticked = self.ticked - listed if untick else self.ticked | listed
        self._say(f"{len(listed)} listed: {'not ticked' if untick else 'ticked'}")
        return True

    def _say(self, what: str):
        # (the cursor stays on the item, whose box shows it)
        self.interface.quiet_status(f"{what}, {len(self.ticked)} in all; Enter applies")

    def _handle_enter(self) -> bool:
        if self.focus == "input" and self.text_input.text:
            if len(self.filtered_items) == 1:
                # The only one found: ticked, and the whole list again
                value = self.filtered_items[0][1]
                self.text_input.text = ""
                self.selected_index = [v for _, v in self.filtered_items].index(value)
                if value not in self.ticked:
                    self._toggle(value)
            elif not self.filtered_items:
                self._no_match()
                return True
            self.focus = "list"
        elif self.ticked == self.ticked_first:
            self.interface.notice("Nothing changed: Space ticks or unticks, then Enter applies; "
                                  "ESC leaves")
        else:
            self.on_done(self.ticked)
        return True

    def on_enter(self):
        super().on_enter()
        self.focus = "list"
        self.interface.status_message = (f"{self.title} - Space ticks, * all, Enter applies, "
                                         "type to filter, ESC cancels")


def _keyed(rows) -> List[Tuple[str, str]]:
    """(text, value) rows as a selector lists them: it deals in strings,
    which can be typed, so that a value goes by its row's index"""
    return [(row[0], f"\x00{i}") for i, row in enumerate(rows)]


def _closed(interface, then) -> Callable[[], None]:
    """What cancelling does: the list closed, then a text said, or a
    function called"""
    def cancel():
        interface.mode_manager.pop_mode()
        if callable(then):
            then()
        else:
            interface.status_message = then
    return cancel


def choose(interface, title: str, rows: List[Tuple[str, Any]], chosen: Callable[[Any], None],
           cancelled, selected: Optional[int] = None):
    """One of some (text, value) rows chosen in a list: chosen gets its
    value.  cancelled: what is said then, or a function.  selected: the
    index of the row the list opens on, if any"""
    keyed = _keyed(rows)

    def select(key):
        interface.mode_manager.pop_mode()
        chosen(rows[int(key[1:])][1])
    interface.mode_manager.push_mode(GenericSelector(
        interface, title, lambda text: matching(keyed, text), select,
        _closed(interface, cancelled), prompt="Selection filter: ",
        selected=None if selected is None else keyed[selected][1]))


def choose_several(interface, title: str, rows: List[Tuple[str, Any]], ticked: Iterable[int],
                   chosen: Callable[[Set[int]], None], cancelled, not_all: Iterable[int] = ()):
    """Several of some (text, value) rows chosen: chosen gets the indexes
    of those ticked.  ticked: those ticked at first; not_all: those that *
    leaves alone"""
    keyed = _keyed(rows)

    def done(found):
        interface.mode_manager.pop_mode()
        chosen({int(key[1:]) for key in found})
    interface.mode_manager.push_mode(MultiSelector(
        interface, title, lambda text: matching(keyed, text), done,
        _closed(interface, cancelled), ticked=[keyed[i][1] for i in ticked],
        not_all=[keyed[i][1] for i in not_all]))
