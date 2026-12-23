# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The process's name, as top and ps show it (its "comm"): "python3"
unless changed, since that is the program run"""

import ctypes
import ctypes.util

PR_SET_NAME = 15


def set_process_name(name: str) -> bool:
    """Name the calling thread: the main one names the process; the kernel
    keeps 15 bytes.  Linux's prctl; False if it could not be done."""
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        return libc.prctl(PR_SET_NAME, name.encode()[:15], 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False
