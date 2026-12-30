# Lesson 1: Getting around in a song

In this lesson you open a song, play it, and move around in it.  You
need no other knowledge of MixLab.

## Get a song to practise on

The lessons use one of the demo songs: "Go Go Go" by Nicki Bluhm & The
Gramblers, recorded live in a studio, each instrument on its own track.
The demo songs come with MixLab's source code.  From its directory,
download this one's audio once:

```bash
tools/fetch-demos.sh nicki-bluhm
```

Then open it:

```bash
mixlab demos/nicki-bluhm/nicki-bluhm.mixlab
```

## What you see

The top line is the header.  It says what MixLab is doing and where it
is in the song:

```
 STOPPED 0:00.000 - marker 0 Start - Nicki Bluhm & The Gramblers - Go Go Go
```

Below it is the list of tracks: the kick, the snare, the bass, the lead
vocal, and so on.  Each one has its volume, its pan (left or right) and
a level meter.  The first row, Master, is the whole mix.  The two last
rows, Drums and Reverb, are buses: they gather other tracks.  Lesson 7
explains them.

The bottom line is the status line.  It says what just happened, and
gives a hint about the keys of the current screen.

## The four views

The list of tracks is one of four views, side by side.  The Right
arrow key goes to the next view, and the Left arrow key comes back:

1. Tracks: the list of tracks, where MixLab opens.
2. Markers: the named places of the song.  Lesson 4 shows them.
3. Scenes: sets of values used at several places.  Lesson 9 shows
   them.
4. Devices: what MixLab plays to and records from, such as your
   speakers and your microphone.  Lesson 16 shows them.

Press the Right arrow key three times to go through the views, then
the Left arrow key three times to come back to the tracks.  The
lessons start from the tracks view unless they say otherwise.

## Play and pause

Press Space to play.  Press Space again to pause.

## Move in time

Six keys move in time: the block of six keys above the arrows.

|              | 1 second | 8 seconds | 1 minute |
|--------------|:--------:|:---------:|:--------:|
| **Backward** |  Insert  |   Home    |  PageUp  |
| **Forward**  |  Delete  |    End    | PageDown |

The top row goes back, the bottom row goes forward, and the steps grow
from left to right.  They work while playing or paused.

If these keys are missing or hard to reach, as on many laptops, use Shift
with these letters instead.  They have the same shape:

|              | 1 second | 8 seconds | 1 minute |
|--------------|:--------:|:---------:|:--------:|
| **Backward** | Shift+F  |  Shift+G  | Shift+H  |
| **Forward**  | Shift+V  |  Shift+B  | Shift+N  |

The other lessons name the six keys only, but the letters work there too.

Try it: play the song, press End a few times to skip ahead, then Home
to come back.

## Go straight to a place

- Press `g`, type a time such as `1:30`, or a marker's number, then
  Enter.  You can also choose a marker with Up and Down.
- Press Tab to go to the next marker, and Shift+Tab to go to the
  previous one.  Markers are named places in the song.  This song has
  one where the vocals come in, "Vocals 1", and one at the "Outro".
- Press a digit to jump to the marker that has that digit as its quick
  key.  In this song, `1` goes to "Vocals 1", `2` to "Outro", and `0`
  back to the start.

The header always says which marker you are at.

## When you are lost

- `?` lists the keys of the screen you are on.
- `:` lists everything you can do from here.  Type a few letters to
  narrow the list, for instance `exp` to find the export.  Typing a
  word finds every action about it: `marker` lists all you can do with
  markers, each with what it does and its key.  ESC closes the list.
- ESC goes back one step.

You do not need to remember many keys: `?` and `:` are there for the
rest.

## If something sounds wrong

Press Ctrl+Space.  It stops everything at once, from any screen.

## Quit

Press `q`.  If you changed something, MixLab refuses, to protect your
work: lesson 3 shows how to save.  To leave without saving, type
`:quit!` and Enter.

## What you learned

- Space plays and pauses.
- The Left and Right arrow keys go from one view to the next.
- The six keys above the arrows move in time, and so do their six
  letter substitutes, Shift with F, G, H, V, B and N.
- `g`, Tab and the digits go straight to a place.
- `?` and `:` remind you of the rest.

Next: [Lesson 2: Listening closely](02-listening.md).
