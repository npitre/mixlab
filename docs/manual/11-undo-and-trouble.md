# Undo, recovery and trouble

This chapter documents the ways back when something was changed by mistake,
what happens after a crash, and where to look when something does not work.
It also documents remote control, which lets an assistant or a script work
in your session.

- [Undo and redo](#undo-and-redo)
- [The history](#the-history): going back several changes at once.
- [Older versions of the file](#older-versions-of-the-file)
- [After a crash](#after-a-crash)
- [The log](#the-log): errors and warnings.
- [Usual troubles](#usual-troubles)
- [Remote control](#remote-control)

To learn by doing, see the lessons on
[when things go wrong](../howto/23-trouble.md) and
[mixing with an assistant](../howto/24-assistant.md).

## Undo and redo

**Ctrl+Z** undoes the last change, and **Ctrl+Y** does it again.  The status
line says what it was: "Undone: Bass: Volume/Gain 10.2 dB -> 12.2 dB".  You
can undo while playing.

Every change to the project can be undone: values, effects, markers,
automation, scenes, links, tracks, mutes, cuts and takes.

- **Several changes in a row to the same value count as one.**  Press `=` five
  times, and one Ctrl+Z undoes them all.  A pause of 5 seconds, another
  change or a save starts a new one.
- **What only changes the way you listen is not undone**: the position, the
  speed, a repeat, solo.
- **While you adjust a value or type**, finish first with Enter or ESC.
- **While you record**, undo is refused: stop the take first.
- **A value put back where it was** is not a change.
- **Back to the project as it was saved**, the header no longer says
  MODIFIED.

The last 200 changes are kept, until you quit MixLab or open another
project.

## The history

**`:history`** lists the changes, the latest first, with who made each one
and when.  "(now)" is the state you are in, and "(undone)" marks what you
have undone.  The last line is the project as you opened it.

**Enter** on a line puts the project as it was just after that change.
Type words to shorten the list.

Nothing is lost by going back.  If you then change something, the changes
that you went back over stay in the list, and Ctrl+Z can still reach them.

## Older versions of the file

Each save keeps the file it replaces, beside the project:
`song.mixlab.~1~`, then `song.mixlab.~2~`, and so on.  The highest number is
the latest.

`:load` does not list these files.  To go back to one, name it when you
start MixLab, and check that it is the right one:

```bash
mixlab 'song.mixlab.~1~'
```

Then save it under the project's name with `:save-as`: press Ctrl+U to erase
the name offered, and type `song.mixlab`.  You can delete the old files when
you no longer need them.

## After a crash

While you work, MixLab keeps your unsaved changes in a file of its own.  It
writes it 5 seconds after your last change, and at least once a minute.  If
MixLab or the computer stops unexpectedly, the next time you open the
project, MixLab offers three choices:

- **Recover them**: your changes are back.  Save to keep them.  They count as
  one change, so Ctrl+Z goes back to the project as it was saved.  If you
  were recording, the take is recovered too, up to where it was cut off.
- **Leave them for later**: MixLab will ask again.  Until then, your new
  changes are not protected.
- **Discard them**: they are deleted.

For a project that was never saved, MixLab asks when you start it without a
project.

The file is hidden, beside the project: `.song.mixlab.recover`.  For a
project never saved, it is in `~/.local/state/mixlab`.  It is deleted when
you save or quit.

If you open the same project in two MixLabs, only the first one that has
unsaved changes protects them.  The other says in `:log` that it does not.

## The log

MixLab writes in its log what goes wrong.  The status line says it as it
happens, and the header counts what you have not read: "[1 new error, 2 new
warnings]".

**`:log`** opens it, on the first of the new messages.

- **Up, Down, PageUp, PageDown, Home and End** move in it.
- **`t`** shows or hides the time of each message.
- **`w`** writes the log to a file, to send it to someone who can help.  The
  file goes in the directory where you started MixLab, and the status line
  gives its name.
- **`c`** clears it.
- **Left** or **ESC** leaves.

**`:dump`** adds to the log a description of all that is playing, which can
help whoever looks for the cause of a problem.

## Usual troubles

**I hear nothing.**

1. Look at the header: is it PLAYING, and is the time where there is sound?
2. Press Ctrl+Space, then Space.  This ends the probe, a repeat and slow
   speed.  Then see whether a track shows `S`: a solo on a silent track is
   silent.
3. Look at the meters.  If they move, the sound is computed but does not
   reach your ears: choose the device with `:output`, and look at its volume
   and its Mute in the [devices view](09-devices.md#volume-and-other-controls).
4. If only one track is silent, look for an `M` in its row, for an Amplitude
   or a fade in its effects, and at where its Output goes.

**"Sound interrupted" in the log.**  The computer could not compute the mix
in time.  Close other busy programs, or bypass the heaviest effects.  Put a
reverb in one bus, with sends, rather than on each track.

**"Playback paused" in the log.**  The audio files could not be read in time.
Copy the project to a faster disk.

**"non-finite samples" in the log.**  A plugin gave invalid sound, and MixLab
replaced it with silence.  The message names the plugin.  Try other settings,
or another plugin.

**A plugin does not work, or crashes.**  See
[Plugins that misbehave](04-effects.md#plugins-that-misbehave).

**"1 audio file missing" when opening a project.**  The project opens, but
the tracks that play this file are silent.  The tracks view shows
"(missing)" after their names, and `:log` names the files.  You can:

- put the file back where it was, under the same name, then type
  `:reload-files` once it is entirely copied;
- or choose another file on the track's File line.  All the tracks and
  pieces that played the missing file then play the new one.

Nothing is lost meanwhile: the effects and the automation of these tracks
stay in the project.  An export is made without them, and the status line
says so.

**"PipeWire is not running".**  MixLab plays and records through PipeWire,
the sound server.  You can still open projects, change them and export them.
Start PipeWire to hear them.

**My takes land early or late.**  Measure the
[latency of the input](09-devices.md#an-inputs-latency).  For a take that
you have already, change its [offset](03-tracks-buses-outputs.md#the-offset).

**A microphone howls.**  Press Ctrl+Space, then use headphones.

**Shift or Ctrl does nothing with the arrows.**  This happens on a Linux text
console, outside of any window, when the kernel is older than 7.1: `uname -r`
gives its version.  The speed keys, Shift+Left and Shift+Right between the
views, and the larger and smaller steps of a value then act as plain arrows.
MixLab says so in its log, the first time.  Type this in the shell:

```
sudo mixlab-console-keys
```

Over ssh, run it on the computer whose keyboard you use.

The keys then work on every console until the computer restarts.  They send
the same standard sequences as in most terminal windows, so other programs can
use them too.  `man mixlab-console-keys` shows how to do it at each start, and
how to put the keys back as they were.

**The screen is garbled.**  Another program wrote on it.  Press Ctrl+L.

**"The mixengine module is not built".**  Run `make` in MixLab's directory.

## Remote control

Another program can read and change your session while you work in it.
Usually, it is an assistant that you talk with in another terminal: you ask
for a change, and you hear it at once.

It is off unless you turn it on, by starting MixLab with `--control` or with
**`:control`**.  `:control` again turns it off.  Only programs that you run
yourself, on this computer, can connect.

- The changes are made between your key presses.  While you type, adjust a
  value, choose a take, export or record, they are refused, and the assistant has to try
  again later.
- The status line says who changed what: "Claude: lead gain 6 dB".
- Ctrl+Z undoes them like your own.  **`:control-undo`** undoes the last
  remote change, with whatever you changed since.
- MixLab refuses to quit for it, and has no request to record.  An assistant
  can save the project, but is told to do so only when you ask.
- The log has each change.  Every request is also written to a file, in the
  `logs` directory beside the project.

The programs use the command `mixlab-ctl`, documented in
[REMOTE_CONTROL.md](../REMOTE_CONTROL.md).

## All the keys and commands of this chapter

| Key or command | Action |
|----------------|--------|
| Ctrl+Z or `:undo` | Undo the last change |
| Ctrl+Y or `:redo` | Do it again |
| `:history` | The list of changes |
| `:log` | The log |
| `:dump` | Describe what is playing, in the log |
| `:control` | Turn remote control on or off |
| `:control-undo` | Undo the last remote change |
| Ctrl+Space | Stop everything |
| Ctrl+L | Draw the screen again |

In the log:

| Key | Action |
|-----|--------|
| Up / Down, PageUp / PageDown, Home / End | Move |
| t | Show or hide the times |
| w | Write it to a file |
| c | Clear it |
| Left or ESC | Leave |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
