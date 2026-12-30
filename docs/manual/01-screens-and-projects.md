# Screens and projects

This chapter documents what the rest of the manual takes for granted: how
MixLab's screen is laid out, how to find an action, choose from a list or
type a value, and how projects are opened and saved.

- [Starting MixLab](#starting-mixlab): from the command line.
- [What the screen shows](#what-the-screen-shows): the header, the body
  and the status line.
- [Finding a key or a command](#finding-a-key-or-a-command): `?` and `:`.
- [The four top views](#the-four-top-views): tracks, markers, scenes and
  devices.
- [Lists, text and values](#lists-text-and-values): choosing and typing.
- [Projects](#projects): opening, saving, naming, quitting.
- [Stopping everything](#stopping-everything-ctrlspace): Ctrl+Space.

To learn by doing, see the lesson on
[getting around](../howto/01-getting-around.md).

## Starting MixLab

```bash
mixlab                         # start with an empty project
mixlab reading.mixlab          # open a project
```

If MixLab is not installed, run `./mixlab.py` from its directory instead
of `mixlab`, with the same options.

These options change one session, not the project:

| Option | What it is for |
|--------|----------------|
| `--output NAME` | Play the master mix to another device.  `auto` is the system's default, `silent` plays the master mix nowhere, and `none` plays nothing at all |
| `--list-outputs` | List the devices MixLab can play to, and exit |
| `--input NAME` | Record from another input |
| `--list-inputs` | List what MixLab can record from, and exit |
| `--control` | Let another program control the session (see [Remote control](11-undo-and-trouble.md#remote-control)) |
| `--log-debug` | Write more details in the log, to look for the cause of a problem |
| `--version` | Print MixLab's version, and exit |

The environment variables `MIXLAB_OUTPUT` and `MIXLAB_INPUT` do the same
as `--output` and `--input`, when the option is not given.

## What the screen shows

The screen has three parts.

**The header** is the first line.  From left to right:

- what MixLab is doing: STOPPED, PLAYING, PLAYING BACKWARD, REPEATING,
  RECORDING or EXPORTING;
- the speed, when it is not the normal one;
- the time you hear, to the millisecond;
- the number and name of the last marker reached;
- the name of the project;
- `[MODIFIED]`, when the project has changes that are not saved;
- the number of new errors and warnings, until you read them with `:log`.

**The body** is the current view or screen.

**The status line**, at the bottom, says what just happened.  A long
message takes up to three rows.

### Where the cursor goes

The cursor follows what changed, so that a braille display shows it.
When the selection moves, the cursor is on the row selected.  When the
status line has something new to say, the cursor goes to its start, until
the next key brings it back to the selection.  Play, pause and the keys
that move in time leave the cursor where it is.

## Finding a key or a command

You do not need to remember many keys.

**`?`** lists the keys of the current screen, then the keys that work
everywhere.  Up, Down, PageUp, PageDown, Home and End move in the list.
`?`, Left or ESC closes it.

**`:`** lists everything you can do from the current screen, followed by
the commands that work everywhere.  Each action is shown with its key, if
it has one.  Type a word or two to shorten the list, choose with Up and
Down, and press Enter to run the action.

Actions that are not needed often have no key, only a name.  Renaming is
one of them.  When this manual says `:rename`, press `:`, type `rename` or
a part of it, then press Enter.  A name typed in full does not need to be
chosen in the list: Enter runs it at once.

## The four top views

MixLab opens on the tracks view.  Three other views are beside it:

1. **Tracks**: what you mix (see
   [Tracks, buses and outputs](03-tracks-buses-outputs.md)).
2. **Markers**: the named places in the project (see
   [Markers and automation](05-markers-and-automation.md)).
3. **Scenes**: the named sets of values (see
   [Scenes](05-markers-and-automation.md#scenes)).
4. **Devices**: the speakers, headphones and microphones of your
   computer (see [Devices](09-devices.md)).

**Right** goes to the next view and **Left** to the previous one.  They
stop at either end.

**Enter** opens what is selected in a screen of its own.  There, **Left**
or **ESC** comes back.

**Shift+Right** and **Shift+Left** go to the next and previous view from
a screen opened from a view too, without having to come back first.

### The tracks view

Each row is a track, with its number, its name, its volume, its pan, an
`M` if it is muted, an `S` if it is soloed, and its level.  A bus says
"bus", and a track that does not go straight to the master mix says where
it goes ("to Drums").  The first row is the [master
mix](03-tracks-buses-outputs.md#the-master-mix).

The volume and the pan shown are those you hear now: they change on the
screen when automation or an envelope send changes them.

### The current track

The track selected in the tracks view is the *current track*.  Many keys
act on it from any screen: the volume keys, mute, solo, recording.  When
you open a track, the list of its pieces or the list of a bus's sources,
that track becomes the current one, so that the keys act on what you are
looking at.

## Lists, text and values

### Choosing from a list

MixLab often opens a list: of commands, effects, markers, devices, files.
They all work the same way.

- **Up and Down** move in the list.
- **Type** to keep only the rows that hold what you typed.  In most lists,
  you can type several words, or parts of words, in any order.
- **Tab** completes what you typed, as far as the rows agree.
- **Home and End** go to the first and last rows, once you are in the
  list.
- **Enter** chooses, and **ESC** closes the list and changes nothing.
  If several rows are left and you have not gone into the list with Up or
  Down, the bell rings and Enter only goes to the first one: choose it, or
  another.  If no row is left, the status line says so, and you can correct
  what you typed.

### Choosing several in a list

Some lists let you choose several rows at once, such as those of
[`:link-join`](08-pieces.md#moving-the-same-join-on-several-tracks) and
[`:link-track`](06-links-and-ducking.md#linking-whole-tracks).  Each
row starts with a box, `[ ]`, or `[x]` when the row is ticked:

- **Space** ticks the selected row, or unticks it.
- **`*`** ticks all the rows listed.  If they are all ticked already, it
  unticks them.
- **Type** to shorten the list, as in the others.  The rows that you no longer
  see keep their ticks.  While you type, Space is a space, and Enter goes back
  to the list.  If only one row is left, Enter also ticks it, and shows the
  whole list again.  To tick the few rows left all at once, press `*`.
- **Enter** applies all the ticks together.
- **ESC** closes the list and changes nothing.

The line above the list says how many rows are ticked.

### Choosing a file

The list of files shows one directory at a time.  Enter on a directory
opens it, and Enter on "../" goes to the directory above.  Type a part of a
name to shorten the list.  A path that starts with `/` goes there
directly, and Tab completes it.

### Typing text

When MixLab asks for a name, it often offers one.  What you type is added
to it: press **Ctrl+U** first to erase it all.  Left, Right, Home and End
move in the text, Backspace and Delete erase a character, Enter accepts
and ESC cancels.

When MixLab asks for a number or a time, it offers the current one, and
the first character you type takes its place.  To edit what is offered
instead, press Left, Right or Backspace first.

### Pressing twice

Deleting asks for confirmation: the first `d` says what would be deleted,
and the second one does it.  Any other key cancels.  Whatever you delete,
Ctrl+Z brings it back.

## Projects

A project holds the tracks, their settings, the markers and everything
else that makes the mix.  It does not hold the sound: it says which audio
files to play, and never changes them.  Keep the audio files beside the
project file, or in a directory beside it, and you can move them all
together to another place or another computer.

### Opening

Give the project's file on the command line, or use **`:load`**.  `:load`
refuses while the current project has unsaved changes: save them first.

If an audio file is not found, the project opens anyway, and the tracks that
play it are silent.  See
[Usual troubles](11-undo-and-trouble.md#usual-troubles).

### Saving

**`:save`** saves the project.  The first time, it asks for a file name.
Without an extension, `.mixlab` is added.

**`:save-as`** saves it under another name, and goes on with that new
file.  The old one stays as it was last saved.

The file that a save replaces is kept beside the new one, as
`reading.mixlab.~1~`, then `.~2~` and so on: the highest number is the
latest.  See [Older versions of the
file](11-undo-and-trouble.md#older-versions-of-the-file).

You do not need to save often for fear of a crash: MixLab keeps your
unsaved changes in a file of its own (see [After a
crash](11-undo-and-trouble.md#after-a-crash)).

### Naming

The header shows the project's name.  A project that was never named is
called "Untitled", and takes the name of its file when you save it.
**`:project-name`** changes it at any time.  The name is only for you: the
file keeps its own.

### The sample rate

The sample rate is the number of samples per second of the mix, 48000 Hz
for instance.  The first audio file added to a new project sets it.  Files
at other rates can be mixed together freely: MixLab converts them as it
plays.

**`:sample-rate`** changes it.  The list says how many of the project's
files are at each rate, and whether your device can play that rate as it
is.  It is refused while you record.  There is seldom a reason to choose anything other than the rate of
most of your files.  A higher rate needs more computing, and does not make
the recordings better.

### Files changed by another program

MixLab reads the audio files as it plays, and does not notice when another
program changes one.  After such a change, **`:reload-files`** opens them
again.  The project and its unsaved changes stay as they are.  It is refused
while you record.

### Quitting

**`q`**, `:quit` or `:exit` quits.  With unsaved changes, it refuses and
says so.  **`:x`** saves and quits, but refuses if the project has no file
yet: use `:save` first.  **`:quit!`** quits without saving
(`:exit!` and `:q!` are the same).  While you record, all of them refuse:
stop the take first.

## Stopping everything: Ctrl+Space

If the sound is too loud, if a microphone howls, or if you do not
understand what MixLab is playing, press **Ctrl+Space**.  It works from
any screen, even while you type.  It stops:

- the playback, and a repeat with it;
- the recording, and keeps what was recorded;
- the monitoring of microphones;
- the probe.

It also goes back to playing forward, at normal speed.  The status line
says what was stopped.  Nothing in the project is lost: Ctrl+Z turns
the monitoring on again (deal with the howl first), and Ctrl+Up goes back
to the speed you had.

## All the keys and commands of this chapter

| Key or command | Action |
|----------------|--------|
| ? | The keys of the current screen |
| : | The actions of the current screen, and all the commands |
| Left / Right | The previous / next top view, from a top view |
| Shift+Left / Shift+Right | The previous / next top view, from any screen |
| Enter | Open what is selected |
| Left or ESC | Back to the screen before |
| Ctrl+Space | Stop everything |
| Ctrl+L or `:refresh` | Draw the screen again, if something else wrote on it |
| q, `:quit`, `:exit` | Quit |
| `:x` | Save and quit |
| `:quit!`, `:exit!`, `:q!` | Quit without saving |
| `:load` | Open a project |
| `:save`, `:save-as` | Save the project, or save it under another file name |
| `:project-name` | Change the project's name |
| `:sample-rate` | Change the project's sample rate |
| `:reload-files` | Read the audio files again |
| `:help` | The same as ? |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
