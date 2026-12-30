# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A track's pieces, in a screen of their own: the track made of pieces
lists them on one line of its screen, Enter there opens this list"""

from typing import TYPE_CHECKING, List, Optional

from .base import Mode, KeyBinding
from ..screen import Page, column, fit
from ..terminal import text_width

if TYPE_CHECKING:
    from ..interface import MixLabInterface


def open_piece(interface: 'MixLabInterface', piece) -> bool:
    """A piece's own screen (its effects), on its first fade: where it is
    cut"""
    from .effect import EffectListMode
    from ..fades import is_fade
    index = interface.index_of_track(piece)
    if index is None:
        return True
    screen = EffectListMode(interface, index)
    fades = [i for i, e in enumerate(piece.effects) if is_fade(e.effect_id)]
    if fades:
        screen.selected_effect_idx = fades[0]
    else:
        screen.on_output = True
    interface.mode_manager.push_mode(screen)
    return True


def pieces_text(interface: 'MixLabInterface', track) -> str:
    """For the track's line: "3, 0:00.000 to 1:05.300\""""
    from .. import pieces
    from ..interface import format_time
    from ..pieces_ui import _resolve
    found = pieces.pieces(interface.project, track, _resolve(interface))
    if not found:
        return "none"
    resolve = _resolve(interface)
    start = min(pieces.span(p, resolve)[0] for p in found)
    end = max(pieces.span(p, resolve)[1] for p in found)
    until = "its end" if end == float("inf") else format_time(end)
    return f"{len(found)}, {format_time(start)} to {until}"


class PieceListMode(Mode):
    """The pieces of a track made of pieces, by where they start, a line
    each: its name, where it plays, from which file, its fades.

    The selection is the piece heard, following the playback (among
    pieces heard together at a join, the one picked last).

    Key bindings:
    - Up/Down: select a piece and go to its start
    - Enter: the piece's screen (its fades, its offset)
    - d d: take the piece out, the gap closed; Shift+D twice: a gap left
    - x, [ and ]: cut the track, trim the piece heard, at the position heard
    - the : list: the joins (:hear-join, :tune-join, :link-join,
      :fit-join) and :move-here, :copy-here on the piece selected;
      :splice-out, :comp, :comp-scene, :insert-take, :link-fades, :unpiece
      on the track
    - Left/ESC: back to the track's screen
    """

    moves_playback = ('up', 'down')

    def __init__(self, interface: 'MixLabInterface', track):
        self.track = track
        super().__init__(interface)
        self.name = "Pieces"
        self._chosen = None     # (the piece picked: among pieces heard together)
        self._join_heard = None     # (the piece whose join :hear-join repeats)

    def get_key_bindings(self) -> List[KeyBinding]:
        from .top import marker_binding
        return [
            marker_binding(self.interface),
            KeyBinding('up', lambda k: self._navigate(-1), "Previous piece (and go to its start)", "Pieces"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next piece (and go to its start)", "Pieces"),
            KeyBinding('enter', lambda k: self._open(), "The piece's screen: its fades and offset", "Pieces"),
            KeyBinding('d', lambda k: self._remove(close_gap=True),
                       "Take the piece out, what follows played earlier (press twice)", "Pieces"),
            KeyBinding('D', lambda k: self._remove(close_gap=False),
                       "Take the piece out, a gap left (press twice)", "Pieces"),
            KeyBinding('left', lambda k: self._exit(), "Back to the track", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back to the track", "Navigation"),
            # At the position heard, on the track
            KeyBinding('x', lambda k: self._on_track('split_here'),
                       "Cut the track in two at the position heard", "Track"),
            KeyBinding('[', lambda k: self._on_track('trim_here', end=False),
                       "The piece heard starts at the position heard", "Track"),
            KeyBinding(']', lambda k: self._on_track('trim_here', end=True),
                       "The piece heard ends at the position heard", "Track"),
            KeyBinding('@splice-out', lambda k: self._on_track('splice_out'),
                       "Take out a passage, its two ends chosen by ear, what follows "
                       "played earlier", "Track"),
            KeyBinding('@comp', lambda k: self._on_track('comp_here'),
                       "Play a passage, its two ends chosen by ear, from another take",
                       "Track"),
            KeyBinding('@comp-scene', lambda k: self._on_track('comp_scene'),
                       "Play every passage where a scene is used from another take", "Track"),
            KeyBinding('@insert-take', lambda k: self._on_track('insert_here'),
                       "Play a take whole where you are, what follows later by its length", "Track"),
            KeyBinding('@link-fades', lambda k: self._on_track('link_fades'),
                       "Link the lengths of all the track's fades: one length for its joins", "Track"),
            KeyBinding('@unpiece', lambda k: self._on_track('unpiece'),
                       "A track made of one piece made a plain track again", "Track"),
            # On the piece selected
            KeyBinding('@hear-join', lambda k: self._on_piece('hear_join'),
                       "Repeat the piece's join with the one before: a second each side", "Piece"),
            KeyBinding('@tune-join', lambda k: self._on_piece('tune_join'),
                       "Move the piece's join with the one before by ear, a loop across it",
                       "Piece"),
            KeyBinding('@link-join', lambda k: self._on_piece('link_join'),
                       "Link the piece's join with other tracks' at the same place: they move "
                       "together", "Piece"),
            KeyBinding('@fit-join', lambda k: self._on_piece('fit_join'),
                       "The piece's sound slid to best continue the piece before it at their join",
                       "Piece"),
            KeyBinding('@move-here', lambda k: self._on_piece('place_here', copy=False),
                       "The piece starts at the position heard", "Piece"),
            KeyBinding('@copy-here', lambda k: self._on_piece('place_here', copy=True),
                       "A copy of the piece starts at the position heard", "Piece"),
        ]

    # -- the pieces -------------------------------------------------------

    def _resolve(self):
        return self.interface.controller._resolve_file

    def _pieces(self) -> list:
        from .. import pieces
        return pieces.pieces(self.interface.project, self.track, self._resolve())

    def _selected_row(self) -> int:
        """The piece heard (the one picked, if it is heard too); in a gap,
        the last one before; before them all, the first"""
        from .. import pieces
        found = self._pieces()
        if not found:
            return 0
        time = self.interface.controller.current_position
        resolve = self._resolve()
        chosen = self._chosen
        if chosen in found:
            start, end = pieces.span(chosen, resolve)
            if start - pieces.SAME_CUT < time < end:
                return found.index(chosen)
        heard = pieces.piece_at(self.interface.project, self.track, time, resolve)
        if heard is not None:
            return found.index(heard)
        before = [i for i, p in enumerate(found) if pieces.span(p, resolve)[0] < time + pieces.SAME_CUT]
        return before[-1] if before else 0

    def _selected(self):
        found = self._pieces()
        if not found:
            self.interface.notice(f"{self.track.name}: no pieces")
            return None
        return found[self._selected_row()]

    def gone(self) -> Optional[str]:
        from ..pieces import is_pieced
        if self.interface.index_of_track(self.track) is None:
            return "The track is gone"
        if not is_pieced(self.track):
            return f"{self.track.name} is no longer made of pieces"
        return None

    # -- actions ----------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        from .. import pieces
        from ..interface import format_time
        found = self._pieces()
        if not found:
            self.interface.notice(f"{self.track.name}: no pieces")
            return True
        row = self._selected_row() + delta
        if row < 0:
            self.interface.notice("Already at top")
            return True
        if row >= len(found):
            self.interface.notice("Already at bottom")
            return True
        piece = found[row]
        self._chosen, self._join_heard = piece, None
        start = pieces.span(piece, self._resolve())[0]
        self.interface.controller.seek(start)
        self.interface.status_message = f"{piece.name} at {format_time(start)}"
        return True

    def _open(self) -> bool:
        piece = self._selected()
        return open_piece(self.interface, piece) if piece is not None else True

    def _remove(self, close_gap: bool) -> bool:
        from ..pieces_ui import remove_piece
        piece = self._selected()
        if piece is None:
            return True
        key = "d" if close_gap else "Shift+D"
        how = "what follows played earlier" if close_gap else "a gap left"
        if not self.confirm(('remove piece', piece, close_gap),
                            f"Take out {piece.name}, {how}? Press {key} again to confirm"):
            return True
        if self._chosen is piece:
            self._chosen = None
        return remove_piece(self.interface, piece, close_gap)

    def _on_track(self, action: str, **kwargs) -> bool:
        from .. import pieces_ui
        return getattr(pieces_ui, action)(self.interface, self.track, **kwargs)

    def _near_join(self, piece) -> bool:
        """Whether the position heard is in what :hear-join repeats around
        a piece's start"""
        from .. import pieces, pieces_ui
        if not any(piece is p for p in self._pieces()):
            return False
        start = pieces.span(piece, self._resolve())[0]
        return abs(self.interface.controller.current_position - start) <= pieces_ui.JOIN_HEARD + 0.1

    def _on_piece(self, action: str, **kwargs) -> bool:
        from .. import pieces_ui
        piece = self._selected()
        if piece is None:
            return True
        if action.endswith('_join'):
            # (its join being heard, the selection goes from the piece
            # before it to it: the join meant is the one heard)
            if self._near_join(self._join_heard):
                piece = self._join_heard
            self._join_heard = piece
        return getattr(pieces_ui, action)(self.interface, piece, **kwargs)

    def _follow(self):
        """The track listed is the current one (m, s, =, Shift+R)"""
        index = self.interface.index_of_track(self.track)
        if index is not None:
            self.interface.current_track_idx = index

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    def on_enter(self):
        self._follow()
        self.interface.status_message = (f"Pieces of {self.track.name}: "
                                         f"{pieces_text(self.interface, self.track)}")

    # -- display ----------------------------------------------------------

    def view(self):
        """A row each: its name, where it plays, its file; under the one
        selected, the rest: its offset and fades, and its file in full
        when the row had no room for it"""
        from .. import pieces
        from ..interface import format_time
        from ..pieces_ui import fades_text
        from .track import offset_text
        found = self._pieces()
        selected = self._selected_row()
        resolve = self._resolve()
        names = min(24, max([5, *(text_width(p.name) for p in found)]))
        files = max(12, self.columns() - names - 30)
        page = Page()
        page.line(f"Pieces - {self.track.name} ({len(found)})", style='class:bold')
        page.line(f"  {'Piece':<{names}}  {'Start':>11}  {'End':>11}  File")
        page.head()
        if not found:
            page.line("  (no pieces)", style='class:empty', at=True)
        for i, piece in enumerate(found):
            at = i == selected
            start, end = pieces.span(piece, resolve)
            until = "its end" if end == float("inf") else format_time(end)
            missing = "missing: " if self.interface.controller.file_missing(piece) else ""
            page.line(f"{'> ' if at else '  '}{column(piece.name, names)}  {format_time(start):>11}  "
                      f"{until:>11}  {fit(missing + piece.file, files)}",
                      style='class:selected' if at else '', at=at)
            if at:
                if text_width(missing + piece.file) > files:
                    page.line(f"      File: {piece.file}", style='class:info')
                fades = fades_text(piece)
                page.line(f"      Offset: {offset_text(piece.offset)}"
                          + (f"; fades {fades}" if fades else ""), style='class:info')
                page.keep()
        return page.view(wrap=True)
