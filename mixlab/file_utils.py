# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""File path handling and filtering utilities

Provides helper functions for file selection in GenericSelector widget.
"""

import os
from typing import List, Tuple


# The audio files the engine reads (mixengine/src/source/mod.rs)
AUDIO_EXTENSIONS = {'.wav', '.flac', '.mp3', '.opus', '.w64', '.rf64', '.bw64'}


def expand_path(path: str) -> str:
    """An absolute path (~, ., .. and relative paths expanded)"""
    # Expand ~ to home directory
    expanded = os.path.expanduser(path)

    # Expand to absolute path
    expanded = os.path.abspath(expanded)

    return expanded


def is_audio_file(path: str) -> bool:
    """Whether a path has an audio file's extension"""
    ext = os.path.splitext(path)[1].lower()
    return ext in AUDIO_EXTENSIONS


def validate_audio_file(path: str) -> Tuple[bool, str]:
    """(True, "") if a path is a readable audio file, else (False, why)"""
    # Expand path
    expanded = expand_path(path)

    # Check if exists
    if not os.path.exists(expanded):
        return False, f"File not found: {path}"

    # Check if it's a file (not directory)
    if not os.path.isfile(expanded):
        return False, f"Not a file: {path}"

    # Check if it's an audio file
    if not is_audio_file(expanded):
        return False, f"Not an audio file: {path}"

    # Check if readable
    if not os.access(expanded, os.R_OK):
        return False, f"File not readable: {path}"

    return True, ""


class FileBrowser:
    """Stateful file browser with directory navigation

    This class maintains the current directory and provides methods
    for navigating directories and filtering files. It's designed to
    work with GenericSelector.

    Example usage:
        browser = FileBrowser(initial_dir="/home/user/music")

        def get_items(filter_text):
            return browser.get_items(filter_text)

        def on_select(path):
            if browser.is_directory(path):
                browser.navigate_to(path)
                # Update selector to show new directory
                selector.text_input.text = ""
                selector._update_filtered_items()
            else:
                # Handle file selection
                process_file(path)
    """

    def __init__(self, initial_dir: str = None, file_filter: callable = None):
        """file_filter(path): whether a file is listed (None: all are)"""
        self.current_dir = os.path.abspath(initial_dir or os.getcwd())
        self.file_filter = file_filter or (lambda path: True)

    def get_current_dir(self) -> str:
        """Get the current directory path"""
        return self.current_dir

    def navigate_to(self, path: str):
        """List another directory"""
        if os.path.isdir(path):
            self.current_dir = os.path.abspath(path)

    def is_directory(self, path: str) -> bool:
        return os.path.isdir(path)

    def get_items(self, filter_text: str) -> List[Tuple[str, str]]:
        """The current directory's items matching filter_text (case
        ignored), as (display name, full path), directories first with a
        trailing /.  filter_text naming a directory (absolute, or starting
        with /) lists that directory."""
        # Determine which directory to list
        list_dir = self.current_dir
        filter_pattern = filter_text
        is_absolute_path_mode = False
        path_prefix = ""

        # Check if filter_text looks like an absolute path
        if filter_text.startswith('/'):
            is_absolute_path_mode = True
            # Expand to absolute path
            expanded = os.path.abspath(filter_text)

            # If filter ends with '/', list contents of that directory
            if filter_text.endswith('/'):
                if os.path.isdir(expanded):
                    list_dir = expanded
                    filter_pattern = ""  # No filtering, just show directory contents
                    path_prefix = expanded.rstrip('/') + '/'
                else:
                    # Path doesn't exist - list parent
                    parent = os.path.dirname(expanded.rstrip('/'))
                    if os.path.isdir(parent):
                        list_dir = parent
                        filter_pattern = ""
                        path_prefix = parent.rstrip('/') + '/'
            else:
                # No trailing slash - it's a potential selection, not a directory to list
                # List the parent directory and filter by basename
                parent = os.path.dirname(expanded)
                if not parent:  # Edge case: "/home" has parent "/"
                    parent = '/'
                if os.path.isdir(parent):
                    list_dir = parent
                    filter_pattern = os.path.basename(expanded)
                    # Path prefix is the directory we're listing
                    path_prefix = parent.rstrip('/') + '/'
        elif filter_text.endswith('/'):
            # Relative path with trailing slash - list contents of that subdirectory
            full_path = os.path.join(self.current_dir, filter_text.rstrip('/'))
            if os.path.isdir(full_path):
                list_dir = full_path
                filter_pattern = ""  # No filtering, just show directory contents
                path_prefix = filter_text  # Prefix entries so they match the typed path

        # List the directory
        try:
            entries = os.listdir(list_dir)
        except (OSError, PermissionError):
            return []

        results = []
        filter_lower = filter_pattern.lower()

        # When listing directory contents (filter ends with /), add current directory as an option
        if filter_text.endswith('/') and path_prefix:
            # Add current directory entry so the path itself can be matched
            results.append((filter_text, list_dir))

        # Parent directory option (unless filtering)
        parent = os.path.dirname(list_dir)
        if parent != list_dir and not filter_pattern:
            results.append(("../  (parent directory)", parent))

        for entry in entries:
            full_path = os.path.join(list_dir, entry)

            # Check filter
            if filter_pattern:
                if is_absolute_path_mode:
                    # Absolute path mode: prefix match (must start with filter)
                    if not entry.lower().startswith(filter_lower):
                        continue
                else:
                    # Relative mode: substring match (can contain filter anywhere)
                    if filter_lower not in entry.lower():
                        continue

            # Create display name (with path prefix if set)
            if path_prefix:
                # Show full path for autocomplete to work
                if os.path.isdir(full_path):
                    display_name = f"{path_prefix}{entry}/"
                else:
                    display_name = f"{path_prefix}{entry}"
            else:
                # Normal mode: just show entry name
                if os.path.isdir(full_path):
                    display_name = f"{entry}/"
                else:
                    display_name = entry

            # Include directories
            if os.path.isdir(full_path):
                results.append((display_name, full_path))
            # Include files that pass the filter
            elif self.file_filter(full_path):
                results.append((display_name, full_path))

        # Sort: parent dir first, then directories, then files, alphabetically
        def sort_key(item):
            display, path = item
            if display.startswith("../"):
                return (0, "")  # Parent dir first
            elif display.endswith('/'):
                return (1, display.lower())  # Directories second
            else:
                return (2, display.lower())  # Files last

        results.sort(key=sort_key)

        return results


def select_file_interactive(
    interface,
    title: str,
    file_filter: callable = None,
    validator: callable = None,
    initial_dir: str = None,
    on_success: callable = None,
    on_cancel: callable = None,
    selected: str = None
):
    """Interactive file selection with directory navigation

    This is a high-level function that launches a file browser mode for selecting
    a file. It handles all directory navigation, filtering, and validation.

    Args:
        interface: The MixLabInterface instance
        title: Title to display in the file browser (e.g., "Select Audio File")
        file_filter: Optional function to filter files (path -> bool)
                    Only files passing this filter will be shown
                    If None, all files are shown
        validator: Optional function to validate selected file (path -> (bool, str))
                  Returns (is_valid, error_message)
                  If None, no validation is performed
        initial_dir: Starting directory (defaults to cwd)
        on_success: Callback when file is selected: on_success(path)
        on_cancel: Callback when selection is cancelled: on_cancel()
        selected: A file selected at first (the current one), if listed

    Example:
        def handle_audio_file(path):
            track = Track(name=os.path.basename(path), file=path)
            project.add_track(track)

        select_file_interactive(
            interface=interface,
            title="Select Audio File for New Track",
            file_filter=is_audio_file,
            validator=validate_audio_file,
            on_success=handle_audio_file,
            on_cancel=lambda: print("Cancelled")
        )
    """
    from .widgets.selector import GenericSelector

    # Create file browser
    browser = FileBrowser(initial_dir=initial_dir, file_filter=file_filter)
    selector_ref = {'selector': None}

    def get_items(filter_text: str):
        """Get filtered list of files/directories"""
        return browser.get_items(filter_text)

    def on_select(path: str):
        """Handle selection of file or directory"""
        # If directory, navigate into it
        if browser.is_directory(path):
            browser.navigate_to(path)
            interface.status_message = f"Browsing: {browser.get_current_dir()}"

            # Update the selector title to show current directory
            if selector_ref['selector']:
                selector_ref['selector'].title = f"{title} - {browser.get_current_dir()}"
                selector_ref['selector'].text_input.text = ""
                selector_ref['selector']._update_filtered_items()
                selector_ref['selector'].selected_index = 0
                selector_ref['selector'].focus = "input"
            return

        # It's a file - validate if validator provided
        if validator:
            is_valid, error_msg = validator(path)
            if not is_valid:
                interface.status_message = error_msg
                return

        # File is valid: leave the selector, then act (what the callback
        # says stays on the status line, the screen below entered first)
        interface.mode_manager.pop_mode()
        if on_success:
            on_success(path)

    def on_cancel_internal():
        """Internal cancel handler"""
        interface.mode_manager.pop_mode()
        if on_cancel:
            on_cancel()

    # Create and push the selector
    selector = GenericSelector(
        interface=interface,
        title=f"{title} - {browser.get_current_dir()}",
        get_items=get_items,
        on_select=on_select,
        on_cancel=on_cancel_internal,
        prompt="Path filter: ",
        selected=os.path.abspath(selected) if selected else None
    )

    selector_ref['selector'] = selector
    interface.mode_manager.push_mode(selector)
