#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Drive MixLab inside a detached tmux session to see the UI without a
# terminal of your own (handy for automated checks or AI assistants).
#
# Usage:
#   tools/tui.sh start [project.mixlab] [mixlab options...]
#                                 start MixLab (silent "none" output by default)
#   tools/tui.sh keys KEY...     send keys, then print the screen
#   tools/tui.sh screen          print the screen
#   tools/tui.sh log             print MixLab's stderr
#   tools/tui.sh stop            kill the session
#
# KEY uses tmux send-keys names: plain text ("ab"), Enter, Escape, Tab,
# BTab, Up, Down, Left, Right, PPage, NPage, Space, C-u, ...  Each KEY is
# sent separately with a short pause so the UI can react.
#
# Environment:
#   MIXLAB_TUI_SESSION   tmux session name (default: mixlab-tui)
#   MIXLAB_TUI_SIZE      terminal size as COLSxROWS (default: 100x40)
#   MIXLAB_TUI_OUTPUT    output device (default: none; auto to hear it)
#   MIXLAB_TUI_DELAY     pause after each key in seconds (default: 0.3)

set -e

SESSION=${MIXLAB_TUI_SESSION:-mixlab-tui}
SIZE=${MIXLAB_TUI_SIZE:-100x40}
OUTPUT=${MIXLAB_TUI_OUTPUT:-none}
DELAY=${MIXLAB_TUI_DELAY:-0.3}
MIXLAB=$(cd "$(dirname "$0")/.." && pwd)/mixlab.py
STDERR=${TMPDIR:-/tmp}/$SESSION.stderr
# (tmux takes a session's name as a prefix, or a pattern, when no session
# has it exactly: "=" asks for that one only, never another's)
TARGET="=$SESSION"

screen() {
    # Print the pane without its trailing empty lines
    tmux capture-pane -t "$TARGET:" -p | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}'
}

cmd=${1:-}
shift || true

case "$cmd" in
start)
    tmux kill-session -t "$TARGET" 2>/dev/null || true
    args=(--output "$OUTPUT" "$@")
    quoted=$(printf ' %q' "${args[@]}")
    tmux new-session -d -s "$SESSION" -x "${SIZE%x*}" -y "${SIZE#*x}" -c "$PWD" \
        "python3 $(printf %q "$MIXLAB")$quoted 2>$(printf %q "$STDERR"); echo \"[mixlab exited with status \$?]\"; sleep 3600"
    sleep 3
    screen
    ;;
keys)
    for k in "$@"; do
        tmux send-keys -t "$TARGET:" "$k"
        sleep "$DELAY"
    done
    sleep 0.5
    screen
    ;;
screen)
    screen
    ;;
log)
    cat "$STDERR"
    ;;
stop)
    tmux kill-session -t "$TARGET"
    ;;
*)
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0"
    exit 1
    ;;
esac
