# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""VU Meter widget for displaying audio levels"""

import math
import threading
from typing import Optional
from collections import deque


def level_text(db: float) -> str:
    """A level in 9 columns, one decimal, the decimal point always in the
    same column (a braille display shows the digits in the same cells):
    " -12.3 dB", "-102.1 dB", "  -inf dB", "  +1.5 dB"""
    if db == -math.inf:
        return f"{'-inf':>6} dB"
    # (no "-0.0"; a float32 sample is never below -999 dB)
    db = max(-999.9, round(db, 1)) + 0.0
    return f"{db:>+6.1f} dB"


class VUMeter:
    """VU Meter with peak hold, smooth display, and caching

    Maintains a rolling history of peak values for smoother display.
    Updated 8 times a second (MixEngineController.TICK), 8 samples hold a peak for 1 second.
    Caches formatted display to avoid recomputation.
    """

    def __init__(self, history_size: int = 8):
        """history_size: the recent peaks kept (the dB shown is their highest)"""
        self.history: deque = deque(maxlen=history_size)
        self.current_track_idx: Optional[int] = None
        self._cached_display: Optional[str] = None
        self._lock = threading.Lock()

    def update(self, track_idx: Optional[int], peak_linear: Optional[float]) -> None:
        """A new peak (linear amplitude); None clears the meter"""
        with self._lock:
            # Invalidate cache when new data arrives
            self._cached_display = None

            # If track changed, flush history
            if self.current_track_idx is not None and self.current_track_idx != track_idx:
                self.history.clear()

            self.current_track_idx = track_idx

            # If None, clear history (used on pause/stop)
            if peak_linear is None:
                self.history.clear()
            else:
                # Add new peak to history (including 0.0 for silence)
                self.history.append(peak_linear)

    def format(self, width: int = 20, label: bool = True) -> str:
        """The meter as text: dB, then a bar of width characters (label:
        "VU:" first, unless in a column of meters).  Cached."""
        with self._lock:
            # Return cached display if available
            key = (width, label)
            if self._cached_display is not None and self._cached_display[0] == key:
                return self._cached_display[1]
            text = self._format(width)
            if not label:
                text = text[len("VU: "):]
            self._cached_display = (key, text)
            return text

    def _format(self, width: int) -> str:
        """The meter, labelled (format: cached, under the lock)"""

        # Get values from history
        if not self.history:
            # No peak data - show empty meter
            #empty_bar = "░" * width
            empty_bar = " " * width
            return f"VU: {level_text(-math.inf)}  [{empty_bar}]"

        # For dB display: use maximum from history (peak hold)
        max_peak_linear = max(self.history)
        # For bar graph: use most recent value (current level)
        current_peak_linear = self.history[-1]

        # The peak held, for the level shown (a zero peak: -inf)
        peak_db = 20.0 * math.log10(max_peak_linear) if max_peak_linear > 0.0 else -math.inf

        # Convert current peak to dB for bar graph
        if current_peak_linear > 0.0:
            current_db = 20.0 * math.log10(current_peak_linear)
        else:
            current_db = -60.0

        # Clamp to reasonable range (-60 to +6 dB)
        clamped_db = max(-60.0, min(6.0, current_db))

        # Normalize to 0-1 range for bar graph
        normalized = (clamped_db + 60.0) / 66.0
        filled = int(normalized * width)

        # Build bar with color zones
        bar = ""
        for i in range(width):
            if i < filled:
                # Determine zone: green (-60 to -18dB), yellow (-18 to -6dB), red (-6 to +6dB)
                db_at_position = (i / width) * 66.0 - 60.0
                if db_at_position < -18.0:
                    #bar += "█"  # Green zone
                    bar += "-"  # Green zone
                elif db_at_position < -6.0:
                    #bar += "▓"  # Yellow zone
                    bar += "="  # Yellow zone
                else:
                    #bar += "▒"  # Red zone (approaching clipping)
                    bar += "#"  # Red zone (approaching clipping)
            else:
                #bar += "░"  # Empty
                bar += " "  # Empty

        return f"VU: {level_text(peak_db)}  [{bar}]"
