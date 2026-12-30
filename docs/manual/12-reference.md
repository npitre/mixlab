# Reference: every key and command

This chapter lists every key and every command, screen by screen.  Each
section points to the chapter that explains them.

In MixLab itself, `?` shows the keys of the current screen, and `:` its
actions and all the commands.

A name that starts with `:` is run from the `:` list: press `:`, type the
name, and press Enter.  "d twice" means that the first press asks for
confirmation.

- [Everywhere](#everywhere)
- [Commands](#commands)
- [Lists and text fields](#lists-and-text-fields)
- The top views: [their keys](#the-top-views), [tracks](#the-tracks-view),
  [markers](#the-markers-view), [scenes](#the-scenes-view),
  [devices](#the-devices-view).
- Tracks: [a track](#a-tracks-screen),
  [an effect](#an-effects-parameters), [a value](#the-adjust-screen),
  [pieces](#the-list-of-a-tracks-pieces),
  [sources of a bus](#the-list-of-a-buss-sources).
- Automation: [a marker](#a-markers-screen), [a scene](#a-scenes-screen),
  [the default ramps](#the-default-ramps).
- [A device](#a-devices-screen), [the export](#the-export-screen),
  [the log](#the-log).
- By ear: [a place](#choosing-a-place-by-ear),
  [a marker](#placing-a-marker-by-ear),
  [an offset](#tuning-a-tracks-offset-by-ear),
  [a join](#tuning-a-join-by-ear),
  [a join of the whole project](#tuning-a-join-of-the-whole-project-by-ear).

## Everywhere

These keys work on every screen, except where a screen uses the same key
for itself.  They do not work while you type, in a list, in the help or in
the log: close it first.  Ctrl+Space and Ctrl+L work even there.  While you
record, only a few keys work: see
[chapter 7](07-recording.md#what-you-can-do-meanwhile).

| Key | Action | Chapter |
|-----|--------|---------|
| Space | Play or pause.  While recording: stop | [2](02-listening.md#playing-and-stopping) |
| Backspace | Play backward, or forward again | [2](02-listening.md#playing-backward) |
| Insert / Delete | Back / forward by 1 second | [2](02-listening.md#moving-in-time) |
| Home / End | Back / forward by 8 seconds | [2](02-listening.md#moving-in-time) |
| PageUp / PageDown | Back / forward by 1 minute | [2](02-listening.md#moving-in-time) |
| Shift+F / Shift+V | The same as Insert / Delete | [2](02-listening.md#moving-in-time) |
| Shift+G / Shift+B | The same as Home / End | [2](02-listening.md#moving-in-time) |
| Shift+H / Shift+N | The same as PageUp / PageDown | [2](02-listening.md#moving-in-time) |
| Tab / Shift+Tab | Next / previous marker | [5](05-markers-and-automation.md#going-to-a-marker) |
| 0 to 9 | The marker with that quick key | [5](05-markers-and-automation.md#going-to-a-marker) |
| g | Go to a marker or to a time, typed or chosen in the list | [2](02-listening.md#moving-in-time) |
| r | Repeat what was just heard, or stop repeating | [2](02-listening.md#repeating-a-passage) |
| , / . | Repeat a shorter / longer passage | [2](02-listening.md#repeating-a-passage) |
| Ctrl+Left / Ctrl+Right | Slower / faster | [2](02-listening.md#speed) |
| Ctrl+Down / Ctrl+Up | Normal speed / the previous speed again | [2](02-listening.md#speed) |
| m | Mute the current track | [2](02-listening.md#mute) |
| s | Solo the current track | [2](02-listening.md#hearing-one-track-alone-solo) |
| p | Probe | [2](02-listening.md#hearing-inside-a-track-the-probe) |
| = or + / - | Volume of the current track up / down | [3](03-tracks-buses-outputs.md#volume-and-pan) |
| j / k / l | Pan to the left / to the centre / to the right | [3](03-tracks-buses-outputs.md#volume-and-pan) |
| Shift+A | Automate the parameter from the current marker | [5](05-markers-and-automation.md#automations-from-a-marker-on) |
| Shift+U | A stretch from the current marker until another | [5](05-markers-and-automation.md#stretches-from-a-marker-until-another) |
| Shift+S | Use a scene from the current marker, or make one | [5](05-markers-and-automation.md#scenes) |
| Shift+E | Choose where changes go | [5](05-markers-and-automation.md#where-a-change-goes) |
| Shift+X | Remove the value where changes go | [5](05-markers-and-automation.md#where-a-change-goes) |
| Shift+L | Link the parameter with another, or list those linked with it | [6](06-links-and-ducking.md#linked-parameters) |
| Shift+R | Record a take, or stop | [7](07-recording.md#recording-a-take) |
| Shift+P | Record the passage again | [7](07-recording.md#recording-a-passage-again) |
| Shift+M | Hear the input through a monitor track | [7](07-recording.md#hearing-yourself-through-mixlab) |
| Ctrl+Space | Stop everything | [1](01-screens-and-projects.md#stopping-everything-ctrlspace) |
| Ctrl+Z / Ctrl+Y | Undo / redo | [11](11-undo-and-trouble.md#undo-and-redo) |
| Shift+Left / Shift+Right | The previous / next top view | [1](01-screens-and-projects.md#the-four-top-views) |
| ? | The keys of the current screen | [1](01-screens-and-projects.md#finding-a-key-or-a-command) |
| : | The actions of the current screen, and the commands | [1](01-screens-and-projects.md#finding-a-key-or-a-command) |
| Ctrl+L | Draw the screen again | [11](11-undo-and-trouble.md#usual-troubles) |
| q | Quit | [1](01-screens-and-projects.md#quitting) |

## Commands

These work from every screen where `:` opens their list: not while you
type or record, nor in the help or the log.  The commands of one screen only are in its
own section.

| Command | Action | Chapter |
|---------|--------|---------|
| `:load` | Open a project | [1](01-screens-and-projects.md#opening) |
| `:save` / `:save-as` | Save the project / under another file name | [1](01-screens-and-projects.md#saving) |
| `:project-name` | Change the project's name | [1](01-screens-and-projects.md#naming) |
| `:sample-rate` | Change the project's sample rate | [1](01-screens-and-projects.md#the-sample-rate) |
| `:reload-files` | Read the audio files again | [1](01-screens-and-projects.md#files-changed-by-another-program) |
| `:quit` or `:exit` | Quit | [1](01-screens-and-projects.md#quitting) |
| `:quit!` or `:exit!` or `:q!` | Quit without saving | [1](01-screens-and-projects.md#quitting) |
| `:x` | Save and quit | [1](01-screens-and-projects.md#quitting) |
| `:help` | The same as ? | [1](01-screens-and-projects.md#finding-a-key-or-a-command) |
| `:refresh` | Draw the screen again | [11](11-undo-and-trouble.md#usual-troubles) |
| `:play` / `:pause` | Play / pause | [2](02-listening.md#playing-and-stopping) |
| `:stop` | Stop, and go back to the start | [2](02-listening.md#playing-and-stopping) |
| `:goto` | Go to a time | [2](02-listening.md#moving-in-time) |
| `:output` | Where the master mix plays | [3](03-tracks-buses-outputs.md#the-device-of-the-master-mix) |
| `:set-marker-key` | Choose the key that makes a new marker | [5](05-markers-and-automation.md#making-a-marker) |
| `:default-ramps` | The project's default ramps | [5](05-markers-and-automation.md#the-default-ramps) |
| `:scene-from-marker` | Make a scene of the current marker's automations | [5](05-markers-and-automation.md#scenes) |
| `:input` | Choose what to record from | [7](07-recording.md#choosing-the-input) |
| `:measure-latency` | Measure how late the input records | [9](09-devices.md#an-inputs-latency) |
| `:cut-show` | Take a passage out of every track | [8](08-pieces.md#taking-a-passage-out) |
| `:copy-show` | Play a passage again elsewhere, in every track | [8](08-pieces.md#playing-a-passage-again) |
| `:tune-show-join` | Move what follows such a cut or copy by ear | [8](08-pieces.md#the-beat-across-the-join) |
| `:export` | Export the mix | [10](10-exporting.md) |
| `:undo` / `:redo` | Undo / redo | [11](11-undo-and-trouble.md#undo-and-redo) |
| `:history` | The list of changes | [11](11-undo-and-trouble.md#the-history) |
| `:log` | The log: errors and warnings | [11](11-undo-and-trouble.md#the-log) |
| `:dump` | Describe what is playing, in the log | [11](11-undo-and-trouble.md#the-log) |
| `:control` | Turn remote control on or off | [11](11-undo-and-trouble.md#remote-control) |
| `:control-undo` | Undo the last remote change | [11](11-undo-and-trouble.md#remote-control) |

## Lists and text fields

See [chapter 1](01-screens-and-projects.md#lists-text-and-values).

| Key | In a list | In a text field |
|-----|-----------|-----------------|
| Up / Down | Select a row | |
| Any character | Shorten the list | Type it |
| Tab | Complete what is typed | |
| Left / Right | Move in what is typed | Move in the text |
| Home / End | The first / last row | The start / end of the text |
| Backspace / Delete | Erase a character | Erase a character |
| Ctrl+U | | Erase it all |
| Enter | Choose | Accept |
| ESC | Close, and change nothing | Cancel |

In a list where you can choose several rows, each has a box:

| Key | Action |
|-----|--------|
| Space | Tick or untick the row (while you type: a space) |
| * | Tick all the rows listed, or untick them |
| Enter | Apply (while you type: go back to the list) |

## The top views

In the tracks, markers, scenes and devices views.  See
[chapter 1](01-screens-and-projects.md#the-four-top-views).

| Key | Action |
|-----|--------|
| Left or Shift+Left | The previous view |
| Right or Shift+Right | The next view |
| ESC | End a repeat |

The **new marker key**, the one above Enter on many keyboards (in a terminal
window, the one that types `\`), makes a marker at the position
heard.  It works in the top views, on a track's screen and in the list of
its pieces.  `:set-marker-key` chooses another key: see
[chapter 5](05-markers-and-automation.md#making-a-marker).

## The tracks view

See [chapter 3](03-tracks-buses-outputs.md#tracks).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a track |
| Shift+Up / Shift+Down | Move it in the list |
| Enter | Open it |
| a | Add a track |
| d twice | Delete it |
| `:new-bus` | Make a bus |
| `:rename` | Rename it |
| `:duplicate` | Copy it |
| `:link-track` | Link its parameters with those of other tracks |
| `:duck` | Lower something else while it is heard |
| `:comp` | Choose by ear which take plays a passage |

## A track's screen

The effects are in [chapter 4](04-effects.md#the-list-of-effects), the
details and sends in [chapter 3](03-tracks-buses-outputs.md#a-tracks-screen),
the pieces in [chapter 8](08-pieces.md), and ducking in
[chapter 6](06-links-and-ducking.md).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a detail, an effect or the output |
| Enter | Open the effect, or change the detail or the output |
| a | Add an effect after the selected one |
| b | Bypass the effect, or not |
| d twice | Delete the effect |
| Shift+Up / Shift+Down | Move the effect |
| `:rename` | Rename the effect, or the track from its details |
| `:send` | Send a copy of the sound to a bus or a sidechain input |
| `:send-elsewhere` | Change where the selected send goes |
| `:envelope-send` | Move any parameter with this track's sound |
| `:duck` | Lower something else while this track is heard |
| f | Tune the track's offset by ear |
| x | Cut the track here |
| [ / ] | The piece starts / ends here |
| `:splice-out` | Take out a passage |
| `:comp` | Choose by ear which take plays a passage |
| `:comp-scene` | Play every use of a scene from another take |
| `:insert-take` | Play a whole take here, what follows later |
| `:link-fades` | One length for all the fades |
| `:unpiece` | One piece left: a plain track again |
| `:move-here` / `:copy-here` | On a piece: it, or a copy, starts here |
| `:hear-join` | On a piece: repeat its join with the one before |
| `:tune-join` | On a piece: move that join by ear |
| `:link-join` | On a piece: link that join with those of other tracks |
| `:fit-join` | On a piece: shift its sound to continue the one before |
| Left or ESC | Back |

## An effect's parameters

See [chapter 4](04-effects.md#an-effects-parameters).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a parameter |
| Enter | Change it; on what automates it, moves it or is linked with it, go there |
| z | Its default value |
| t | The automation's type at the current marker |
| `:rename` | Rename the effect |
| Left or ESC | Back to the effects |

## The linked parameters

See [chapter 6](06-links-and-ducking.md#the-list-of-linked-parameters).

| Key | Action |
|-----|--------|
| Up / Down | Select a parameter |
| Enter | Open its track, on its effect |
| v | Change its value |
| t | Change how it follows the first one |
| a | Link one more |
| d twice | Unlink it |
| Left or ESC | Back |

## The adjust screen

See [chapter 4](04-effects.md#changing-a-value).

| Key | Action |
|-----|--------|
| Up / Down | One step up / down |
| Shift+Up / Shift+Down | Ten steps |
| Ctrl+Up / Ctrl+Down | A tenth of a step |
| Ctrl+Shift+Up / Ctrl+Shift+Down | The maximum / the minimum |
| 0-9 . - + | Type a value |
| Left / Right | Move in what is typed |
| Backspace / Ctrl+U | Erase a character / all of it |
| Enter | Keep the value |
| ESC | Put it back as it was |

## The list of a track's pieces

See [chapter 8](08-pieces.md).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a piece, and go to its start |
| Enter | The piece's screen |
| d twice | Take it out, and close the gap |
| Shift+D twice | Take it out, and leave a silence |
| x | Cut the track here |
| [ / ] | The piece starts / ends here |
| `:splice-out` | Take out a passage |
| `:comp` | Choose by ear which take plays a passage |
| `:comp-scene` | Play every use of a scene from another take |
| `:insert-take` | Play a whole take here, what follows later |
| `:link-fades` | One length for all the fades |
| `:unpiece` | One piece left: a plain track again |
| `:move-here` / `:copy-here` | It, or a copy of it, starts here |
| `:hear-join` | Repeat its join with the one before |
| `:tune-join` | Move that join by ear |
| `:link-join` | Link that join with those of other tracks |
| `:fit-join` | Shift its sound to continue the one before |
| Left or ESC | Back to the track |

## The list of a bus's sources

See [chapter 3](03-tracks-buses-outputs.md#what-reaches-a-bus).

| Key | Action |
|-----|--------|
| Up / Down | Select a source |
| Enter | Open its track |
| Left or ESC | Back to the bus |

## The markers view

See [chapter 5](05-markers-and-automation.md#the-markers-view).

| Key or command | Action |
|----------------|--------|
| Up / Down | Go to a marker |
| Enter | Open it |
| f | Place it by ear |
| b | Give it a quick key |
| `:rename` | Rename it |
| d twice | Delete it |

## A marker's screen

See [chapter 5](05-markers-and-automation.md#the-markers-screen).

| Key | Action |
|-----|--------|
| Up / Down | Select a line |
| Enter | Change the line |
| h | Move the marker here |
| f | Place it by ear |
| b | Give it a quick key |
| t | The automation's type |
| c | Copy the automation to other tracks |
| i / o | The stretch's ramp inside / outside |
| d twice | Remove the line |
| Left or ESC | Back to the markers |

## The scenes view

See [chapter 5](05-markers-and-automation.md#the-scenes-screens).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a scene |
| Enter | Open it |
| a | Add a scene |
| `:rename` | Rename it |
| d twice | Delete it |

## A scene's screen

See [chapter 5](05-markers-and-automation.md#the-scenes-screens).

| Key or command | Action |
|----------------|--------|
| Up / Down | Select a line |
| Enter | Change the line |
| `:rename` | Rename the scene |
| i / o | The ramp inside / outside |
| d twice | Remove the value |
| Left or ESC | Back to the scenes |

## The default ramps

See [chapter 5](05-markers-and-automation.md#the-default-ramps).

| Key | Action |
|-----|--------|
| Up / Down | Select a line |
| Enter | Change a length, or the side of the steps |
| i / o | The stretches' ramp inside / outside |
| Left or ESC | Back |

## The devices view

See [chapter 9](09-devices.md#the-devices-view).

| Key | Action |
|-----|--------|
| Up / Down | Select a device |
| Enter | Open it |

## A device's screen

See [chapter 9](09-devices.md#a-devices-screen).

| Key | Action |
|-----|--------|
| Up / Down | Select a line |
| Enter | Do what the line offers |
| Left or ESC | Back to the devices |

## The export screen

See [chapter 10](10-exporting.md#the-export-screen).  While it exports, ESC
cancels.

| Key | Action |
|-----|--------|
| Up / Down | Select a line |
| Enter | Change the line, or export |
| Left or ESC | Back |

## The log

See [chapter 11](11-undo-and-trouble.md#the-log).

| Key | Action |
|-----|--------|
| Up / Down | Move by a line |
| PageUp / PageDown | Move by a page |
| Home / End | The first / last message |
| t | Show or hide the times |
| w | Write it to a file |
| c | Clear it |
| q | Quit MixLab |
| Left or ESC | Leave |

## Choosing a place by ear

See [chapter 2](02-listening.md#choosing-a-place-by-ear).  Shift with F, G, H,
V, B and N does the same as Insert, Home, PageUp, Delete, End and PageDown,
and the new marker key puts Here where the playback is.  Once something is
typed, these keys edit it, but Space still plays when you are in the list.

| Key | Action |
|-----|--------|
| Up / Down | Select a place, and go there |
| Tab / Shift+Tab | The next / previous marker |
| Space | Play or pause |
| Backspace | Play backward, or forward again.  With a text typed: erase a character |
| Insert / Delete | Back / forward 1 second |
| Home / End | Back / forward 8 seconds |
| PageUp / PageDown | Back / forward 1 minute |
| Left / Right | Move in the text |
| Enter | Choose the place |
| ESC | Choose none, and go back to where you were |

## Placing a marker by ear

See [chapter 5](05-markers-and-automation.md#placing-a-marker-by-ear).  On
all the "by ear" screens, Backspace plays the loop backward, and Ctrl+Left
and Ctrl+Right change its speed.  Shift with F, G, H, V, B and N does the
same as Insert, Home, PageUp, Delete, End and PageDown there too.

| Key | Action |
|-----|--------|
| Insert / Delete | 1 millisecond earlier / later |
| Home / End | 10 milliseconds earlier / later |
| PageUp / PageDown | 100 milliseconds earlier / later |
| Left / Right | The loop before, across or after |
| , / . | A shorter / longer loop |
| Space | Stop or start the loop |
| Tab / Shift+Tab | The next / previous marker |
| u | Put this marker back |
| Enter | Keep the new places |
| ESC | Put every marker back |

## Tuning a track's offset by ear

See [chapter 3](03-tracks-buses-outputs.md#the-offset).

| Key | Action |
|-----|--------|
| Insert / Delete | 1 millisecond earlier / later |
| Home / End | 10 milliseconds earlier / later |
| PageUp / PageDown | 100 milliseconds earlier / later |
| Left / Right | The loop before, across or after |
| , / . | A shorter / longer loop |
| Space | Stop or start the loop |
| u | Put the offset back, and stay |
| Enter | Keep the new offset |
| ESC | Put the old one back |

## Choosing a take

`:comp` opens this list.  See
[chapter 8](08-pieces.md#comping-the-best-of-several-takes).  `s`, `m`,
Backspace and the speed keys work as everywhere, and Shift with F, G, H, V, B
and N does the same as Insert, Home, PageUp, Delete, End and PageDown.

| Key | Action |
|-----|--------|
| Up / Down | Hear the passage from another take |
| Enter | Keep it, or choose a file on the last line |
| ESC | Put back what was there |
| Space | Play or pause |
| r | Repeat, or not |
| . / , | Hear more / less before and after |
| Insert / Delete | Back / forward 1 second |
| Home / End | Back / forward 8 seconds |
| PageUp / PageDown | Back / forward 1 minute |

## Tuning a join by ear

See [chapter 8](08-pieces.md#moving-a-join-by-ear).

| Key | Action |
|-----|--------|
| Insert / Delete | 1 millisecond earlier / later |
| Home / End | 10 milliseconds earlier / later |
| PageUp / PageDown | 100 milliseconds earlier / later |
| Left / Right | The loop before, across or after |
| , / . | A shorter / longer loop |
| Space | Stop or start the loop |
| u | Put the join back, and stay |
| Enter | Keep the new join |
| ESC | Put the old one back |

## Tuning a join of the whole project by ear

See [chapter 8](08-pieces.md#the-beat-across-the-join).

| Key | Action |
|-----|--------|
| Insert / Delete | What follows, 1 millisecond earlier / later |
| Home / End | 10 milliseconds earlier / later |
| PageUp / PageDown | 100 milliseconds earlier / later |
| Left / Right | The loop before, across or after |
| , / . | A shorter / longer loop |
| Space | Stop or start the loop |
| a | Search again for the best fit |
| u | Put it back, and stay |
| Enter | Keep it |
| ESC | Put it back as it was |

---

Copyright (c) 2026 Nicolas Pitre.  This manual is part of MixLab, and is
under the same license: the GNU General Public License, version 3 or
later.
