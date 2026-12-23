#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""MixLab - Accessible Text-Based DAW

Main entry point for the MixLab application.
"""

import argparse
import os
import sys
from pathlib import Path

# Add mixlab package to path
sys.path.insert(0, str(Path(__file__).parent))

from mixlab import __version__
from mixlab.interface import MixLabInterface
from mixlab.logger import get_logger
from mixlab.process_name import set_process_name


def main():
    # (top and ps show "mixlab", not "python3")
    set_process_name("mixlab")
    parser = argparse.ArgumentParser(description='MixLab - Accessible Text-Based DAW')
    parser.add_argument('project', nargs='?', help='Project file to load')
    parser.add_argument('--version', action='version', version=f'MixLab {__version__}')
    parser.add_argument('--output', default=os.environ.get('MIXLAB_OUTPUT') or None,
                        help='the master mix\'s output device for this session, instead of '
                             'the project\'s: a PipeWire sink, e.g. "ALSA Default Sink '
                             '(dmix)" (see --list-outputs), "auto" (the system default: where '
                             'ALSA\'s default goes, else PipeWire\'s default), "silent" '
                             '(the master mix heard nowhere, the devices of their own still '
                             'playing) or "none" (no sound at all).  Default: $MIXLAB_OUTPUT, '
                             'else the project\'s')
    parser.add_argument('--list-outputs', action='store_true',
                        help='list the output devices mixengine can play to, and exit')
    parser.add_argument('--input', default=os.environ.get('MIXLAB_INPUT') or None,
                        help='what to record from: a PipeWire source (see --list-inputs), '
                             '"<sink>.monitor" (what plays there) or "default".  Default: '
                             '$MIXLAB_INPUT, else the input last chosen (:input), else default')
    parser.add_argument('--list-inputs', action='store_true',
                        help='list what can be recorded from, and exit')
    parser.add_argument('--log-debug', action='store_true', help='Enable debug logging')
    parser.add_argument('--control', action='store_true',
                        help='open the remote control socket (see mixlab-ctl; also :control)')
    args = parser.parse_args()

    from mixlab.engine import import_mixengine
    try:
        import_mixengine()
    except RuntimeError as e:
        sys.exit(f"mixlab: {e}")

    if args.list_outputs:
        from mixlab.devices import pw_objects
        from mixlab.engine import choose_device, output_devices
        if not pw_objects():
            sys.exit("mixlab: PipeWire does not answer: is it running?")
        auto = choose_device("auto")
        for d in output_devices():
            mark = " (auto)" if d["name"] == auto else ""
            print(f"{d['label']}{mark}: {d['name']}")
        if auto == "":
            print("(auto: PipeWire's default output)")
        return

    if args.list_inputs:
        from mixlab.devices import pw_objects
        from mixlab.engine import input_devices
        if not pw_objects():
            sys.exit("mixlab: PipeWire does not answer: is it running?")
        for d in input_devices(all_monitors=True):
            print(f"{d['label']}: {d['name']}")
        return

    logger = get_logger()
    if args.log_debug:
        logger.set_debug_enabled(True)

    # (no --input nor MIXLAB_INPUT: the input last chosen on this machine)
    interface = MixLabInterface(output=args.output,
                                input=None if args.input is None
                                else "" if args.input == "default" else args.input)

    if args.project:
        path = Path(args.project)
        for suffix in (".mixlab", ".yaml"):
            if not path.exists() and Path(args.project + suffix).exists():
                path = Path(args.project + suffix)
        if path.exists():
            # The cursor at the start of the line, where a braille display
            # shows it; what plugins or the audio server might write goes
            # to the log instead of onto it
            interface.capture_stderr()
            print(f"Loading project: {path}", end="\r", flush=True)
            interface.load_project(path)
        else:
            # A new project so named: nothing written until saved (a name
            # mistyped costs nothing, quitting)
            if path.suffix not in (".mixlab", ".yaml"):
                path = path.with_name(path.name + ".mixlab")
            interface.new_project(path)
            logger.warning(f"Project file not found: {args.project}: a new project, {path}")
            if not interface.recovery_offered:
                interface.status_message = (f"No project file {args.project}: "
                                            "next save will create it on disk")

    # Every plugin installed, for the list of effects to add: scanned in
    # the background once the project is loaded (which described its own
    # effects alone), so that opening it does not wait for them
    from mixlab.effects import scan_catalog
    scan_catalog()

    if not args.project:
        # (a project never saved that a crash left changes of)
        interface.offer_recovery(None)

    if args.control:
        interface.set_control(True)
        if interface.recovery_offered:
            # (the question stays on the status line, where a braille
            # display shows it)
            interface.status_message = interface.recovery_question

    interface.run()


if __name__ == "__main__":
    main()
