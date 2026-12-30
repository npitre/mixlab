# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The screen (mixlab/screen.py): rows from a view, scrolling, the cursor"""

from mixlab.screen import LineEdit, Page, Region, Scroll, View, render


def lines_of(text):
    """Lines from (style, text) pairs, or a string, whose text has
    newlines (a final one ends the last line)"""
    if isinstance(text, str):
        text = [('', text)]
    lines = [[]]
    for fragment in text:
        style, chunk = fragment[0], fragment[1]
        parts = chunk.split('\n')
        for k, part in enumerate(parts):
            if k:
                lines.append([])
            if part:
                lines[-1].append((style, part))
    if len(lines) > 1 and not lines[-1]:
        lines.pop()
    return lines


def text_view(text, cursor=None, wrap=False):
    """A view of one region: text with newlines, cursor (line, column)"""
    return View([Region(lines_of(text), cursor, wrap)])


def texts(rows):
    return ["".join(t for _, t in row) for row in rows]


def items(n, selected):
    return "".join(f"{'>' if i == selected else ' '} item {i}\n" for i in range(n))


def test_a_page_marks_the_cursor_on_the_line_written():
    page = Page()
    page.title("Things")
    for k in range(3):
        page.line(f"thing {k}", ('class:bold', " (on)"), style='class:selected' if k == 1 else '',
                  at=k == 1)
    page.blank()
    view = page.view()
    assert view.cursor == (0, 4, 0)
    assert view.regions[0].lines[4] == [('class:selected', "thing 1"), ('class:bold', " (on)")]
    # No line marked: the cursor given, or none
    assert Page().view().cursor is None and Page().view(cursor=(0, 0)).cursor == (0, 0, 0)


def test_a_long_list_scrolls_only_as_much_as_the_cursor_needs():
    scroll = Scroll()

    def show(selected):
        rows, cursor = render(text_view(items(30, selected), (selected, 0)), 20, 5, scroll)
        return texts(rows), cursor

    # (cut off: "↑ More" above, "↓ More" below, rows of their own)
    rows, cursor = show(0)
    assert rows == ["> item 0", "  item 1", "  item 2", "  item 3", "↓ More"] and cursor == (0, 0)
    # Down within the rows shown: no scrolling
    rows, cursor = show(3)
    assert rows[0] == "  item 0" and cursor == (3, 0)
    # One further: scrolled, "↑ More" now taking a row too
    rows, cursor = show(4)
    assert rows == ["↑ More", "  item 2", "  item 3", "> item 4", "↓ More"] and cursor == (3, 0)
    # One further: one row
    rows, cursor = show(5)
    assert rows[1] == "  item 3" and rows[3] == "> item 5" and cursor == (3, 0)
    # Back up within them: where it was
    rows, cursor = show(3)
    assert rows[1] == "> item 3" and cursor == (1, 0)
    # Above them: the cursor's row at the top
    rows, cursor = show(0)
    assert rows[0] == "> item 0" and cursor == (0, 0)
    # The end: the last row at the bottom, nothing below
    rows, cursor = show(29)
    assert rows == ["↑ More", "  item 26", "  item 27", "  item 28", "> item 29"] and cursor == (4, 0)


def test_a_list_opens_with_its_selected_row_in_the_middle():
    def opened(count, selected, height=7):
        rows, cursor = render(text_view(items(count, selected), (selected, 0)), 20, height, Scroll())
        assert texts(rows)[cursor[0]] == f"> item {selected}"
        return texts(rows)
    assert opened(30, 20) == ["↑ More", "  item 18", "  item 19", "> item 20", "  item 21",
                              "  item 22", "↓ More"]
    # Near an end: no empty rows
    assert opened(30, 1)[0] == "  item 0" and opened(30, 28)[-1] == "  item 29"
    # It fits: all of it, from the top
    for selected in range(7):
        assert [r[2:] for r in opened(7, selected)] == [f"item {i}" for i in range(7)]


def test_a_list_shortened_shows_no_empty_rows_below_its_end():
    scroll = Scroll()
    render(text_view(items(30, 29), (29, 0)), 20, 5, scroll)
    # (filtered down to 7: scrolled back so that the last one is at the bottom)
    rows, cursor = render(text_view(items(7, 6), (6, 0)), 20, 5, scroll)
    assert texts(rows) == ["↑ More"] + [f"  item {i}" for i in range(3, 6)] + ["> item 6"]
    # Shorter than the room: from the top, the rest empty
    rows, _ = render(text_view(items(3, 0), (0, 0)), 20, 5, scroll)
    assert texts(rows) == ["> item 0", "  item 1", "  item 2", "", ""]


def test_long_lines_wrap_or_are_cut_and_the_cursor_follows():
    text = "0123456789abcdefghij\nnext\n"
    # Wrapped: the cursor on the second row of the first line
    rows, cursor = render(text_view(text, (0, 13), wrap=True), 8, 6, Scroll())
    assert texts(rows)[:4] == ["01234567", "89abcdef", "ghij", "next"]
    assert cursor == (1, 5)
    # Cut: the line shifted to show the cursor, the others from the start
    rows, cursor = render(text_view(text, (0, 13), wrap=False), 8, 6, Scroll())
    assert texts(rows)[:2] == ["6789abcd", "next"] and cursor == (0, 7)
    rows, cursor = render(text_view(text, (1, 0)), 8, 6, Scroll())
    assert texts(rows)[:2] == ["01234567", "next"] and cursor == (1, 0)


def test_wrapping_breaks_lines_between_words():
    from mixlab.screen import height_of
    text = "the quick brown fox jumps\n"
    rows, cursor = render(text_view(text, (0, 16), wrap=True), 10, 4, Scroll())
    # (broken after a space; a space at the break is not shown)
    assert [t.rstrip() for t in texts(rows)[:3]] == ["the quick", "brown fox", "jumps"]
    assert cursor == (1, 6)                  # the f of fox
    rows, cursor = render(text_view(text, (0, 9), wrap=True), 10, 4, Scroll())
    assert cursor == (0, 9)                  # the space after quick
    assert height_of(lines_of(text), 10) == 3 and height_of(lines_of(text), 40) == 1


def test_wrapped_lines_scroll_by_rows():
    # A wrapped line below the rows shown: scrolled to show its row
    text = "".join(f"line {i} " + "x" * 10 + "\n" for i in range(10))
    scroll = Scroll()
    rows, cursor = render(text_view(text, (9, 0), wrap=True), 10, 4, scroll)
    assert texts(rows)[cursor[0]].startswith("line 9")


def test_fixed_regions_stay_and_the_list_takes_the_room_left():
    scroll = Scroll()
    view = View([Region(lines_of("Title\n> typed"), (1, 7), fixed=True),
                 Region(lines_of(items(50, 40)), None, fixed=False)])
    rows, cursor = render(view, 30, 6, scroll)
    assert texts(rows)[:2] == ["Title", "> typed"] and cursor == (1, 7)
    assert len(rows) == 6 and texts(rows)[2] == "  item 0" and texts(rows)[5] == "↓ More"
    # The cursor in the list: it scrolls, the title stays
    view.regions[0].cursor = None
    view.regions[1].cursor = (40, 0)
    rows, cursor = render(view, 30, 6, scroll)
    assert texts(rows) == ["Title", "> typed", "↑ More", "  item 39", "> item 40", "↓ More"]
    assert cursor == (4, 0)
    # A set height: that many rows, the rest below
    view = View([Region(lines_of(items(50, 0)), (0, 0), height=3),
                 Region(lines_of("info"), fixed=True)])
    rows, _ = render(view, 30, 6, Scroll())
    assert texts(rows)[:4] == ["> item 0", "  item 1", "↓ More", "info"]


def test_wide_characters_take_two_columns():
    rows, cursor = render(text_view("日本語abc", (0, 3), wrap=True), 4, 3, Scroll())
    assert texts(rows)[:3] == ["日本", "語ab", "c"] and cursor == (1, 2)


def test_a_line_being_typed():
    seen = []
    edit = LineEdit("abc")
    edit.on_change.append(lambda e: seen.append(e.text))
    assert edit.cursor_position == 3
    edit.move(-1)
    edit.insert_text("X")
    assert (edit.text, edit.cursor_position) == ("abXc", 3)
    assert edit.delete_before_cursor() == "X" and edit.text == "abc"
    assert edit.delete() == "c" and edit.delete() == ""
    edit.text = "a"
    assert edit.cursor_position == 1
    edit.set("hello")
    assert edit.cursor_position == 5
    line, at = edit.line("> ")
    assert line == [('', "> "), ('', "hello")] and at == 7
    assert seen == ["abXc", "abc", "ab", "a", "hello"]


def test_a_list_keeps_its_selection_in_sight_while_the_cursor_is_elsewhere():
    scroll = Scroll()
    view = View([Region(lines_of("> filter"), (0, 8), fixed=True),
                 Region(lines_of(items(40, 30)), (30, 0), height=4)], focus=0)
    rows, cursor = render(view, 30, 6, scroll)
    assert cursor == (0, 8) and texts(rows)[1:] == ["↑ More", "  item 29", "> item 30", "↓ More", ""]
    view.focus = 1
    rows, cursor = render(view, 30, 6, scroll)
    assert cursor == (3, 0)


def test_a_selected_block_is_kept_in_sight_below_its_line():
    # The selected line's block (an effect's parameters) shown with it
    # when there is room; the cursor first when there is not
    text = items(20, 10)
    view = View([Region(lines_of(text), (10, 0), through=13)])
    rows, cursor = render(view, 30, 6, Scroll())
    assert texts(rows) == ["↑ More", "> item 10", "  item 11", "  item 12", "  item 13", "↓ More"]
    assert cursor == (1, 0)
    view = View([Region(lines_of(text), (10, 0), through=19)])
    rows, cursor = render(view, 30, 6, Scroll())
    assert cursor == (1, 0) and texts(rows)[1] == "> item 10"


def test_no_more_lines_in_a_region_of_fewer_than_three_rows():
    rows, cursor = render(text_view(items(10, 5), (5, 0)), 20, 2, Scroll())
    assert texts(rows) == ["  item 4", "> item 5"] and cursor == (1, 0)


def test_a_pages_head_and_foot_stay_while_its_list_scrolls():
    page = Page()
    page.line("Things (30)")
    page.line("  # Name")
    page.head()
    for k in range(30):
        page.line(f"{'>' if k == 20 else ' '} item {k}", at=k == 20)
    page.foot()
    page.line("Enter opens it, d d deletes it, Left/Right the other views")
    rows, cursor = render(page.view(), 30, 9, Scroll())
    rows = texts(rows)
    assert rows[:2] == ["Things (30)", "  # Name"] and rows[2] == "↑ More"
    assert rows[cursor[0]] == "> item 20" and rows[cursor[0] + 1] == "  item 21"
    # (the keys wrapped at the bottom)
    assert [r.rstrip() for r in rows[-2:]] == ["Enter opens it, d d deletes", "it, Left/Right the other views"]
    # A short list: the keys right under it
    page = Page()
    page.line("Things (1)")
    page.head()
    page.line("> item 0", at=True)
    page.foot()
    page.line("Enter opens it")
    rows, cursor = render(page.view(), 30, 9, Scroll())
    assert texts(rows)[:3] == ["Things (1)", "> item 0", "Enter opens it"] and cursor == (1, 0)


def test_the_filtered_list_puts_the_earliest_matches_first():
    from mixlab.widgets.selector import ranked
    items = [("Advanced driver for audio output", "a"), ("HDMI audio", "b"),
             ("Audio output", "c"), ("Studioaudio", "d"), ("Nothing here", "e")]
    # At the start, then at a word's start further in, then inside a word;
    # the item matched elsewhere (its value) last
    assert [v for _, v in ranked(items, "audio")] == ["c", "b", "a", "d", "e"]
    # Several words: their places summed; no words: the order kept
    assert [v for _, v in ranked(items[:3], "audio output")] == ["c", "a", "b"]
    assert ranked(items, "  ") == items


def test_a_grouped_filtered_list_keeps_its_groups_together():
    from mixlab.widgets.selector import ranked
    items = [("Builtin: Gain", "g"), ("Dynamics: Big compressor", "c1"),
             ("Dynamics: Compressor", "c2"), ("Reverb: Room", "r"),
             ("EQ: Compressor-friendly EQ", "e")]
    category = lambda item: item[0].split(": ", 1)[0]  # noqa: E731
    # The categories in the order of their best entries (measured after
    # the category's name: its length does not count; ties: the list's
    # order), each one's entries the closest first
    assert [v for _, v in ranked(items, "compressor", category)] == ["c2", "c1", "e", "g", "r"]
    assert [v for _, v in ranked(items, "reverb", category)][0] == "r"
    # Typing a category's name: its entries ranked by the rest
    dyn = [("Dynamics: Deesser", "d"), ("Dynamics: Gate for dynamics", "g"),
           ("Dynamics: Dynamics processor", "p")]
    assert [v for _, v in ranked(dyn, "dynamics", category)] == ["p", "g", "d"]
    # A category named by a word typed comes first
    both = [("Calf: Reverb thing", "x"), ("Reverb: Calf Reverb", "y")]
    assert [v for _, v in ranked(both, "reverb", category)] == ["y", "x"]
    # Groups given first come before even that, when they match
    delays = [("Delay: Echo delay", "e"), ("Builtin: Gain", "g"), ("Builtin: Delay", "d")]
    assert [v for _, v in ranked(delays, "delay", category, first=("Builtin",))] == ["d", "g", "e"]
    assert [v for _, v in ranked(delays, "echo", category, first=("Builtin",))][0] == "e"


def test_a_text_too_long_loses_its_middle():
    """fit: the start and the end kept, as many columns as given at most;
    column: filled with spaces"""
    from mixlab.screen import column, fit
    from mixlab.terminal import text_width
    assert fit("Lead vocal 12", 13) == "Lead vocal 12"
    assert fit("Lead vocal 12", 9) == "Lead\u2026l 12"
    assert [len(fit("abcdef", n)) for n in range(8)] == [0, 1, 2, 3, 4, 5, 6, 6]
    assert column("ab", 4) == "ab  "
    for n in range(9):
        assert text_width(fit("\u6f22\u5b57\u6f22\u5b57\u6f22", n)) <= n
        assert text_width(column("\u6f22\u5b57\u6f22\u5b57\u6f22", n)) == n
