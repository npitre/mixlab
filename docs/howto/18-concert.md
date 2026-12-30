# Lesson 18: Mixing a concert

A concert is long: twenty songs, and someone who talks between them.  During
the songs, you want to hear the singers' microphones, and not the one of the
host.  During the talks, you want the opposite.  You could turn microphones
on and off forty times.  In this lesson, you say once what a talk is, and
use it at every talk.

It goes in four steps:

1. You mark where the talks and the songs start.
2. You give each microphone a switch, so that it can be silent for a passage.
3. You make a scene, "Talk", which says who is silent and who is not.
4. You use this scene at every talk.

This lesson uses markers ([lesson 4](04-markers.md)), changes along the song
([lesson 8](08-automation.md)) and scenes ([lesson 9](09-scenes.md)).

## A small concert to practise with

You probably have no concert at hand, so the demo song, "Go Go Go", will play
the part of one.  You will pretend that:

- the song up to the solo is the first song;
- the solo is a talk;
- what comes after the solo is the second song;
- the Outro, at the end, is another talk;
- the track "Stage lip" is the host's microphone.  It is a real microphone,
  which stood at the front of the stage.

Of course nobody talks during the solo, and the band goes on playing.  But
you will hear the microphones go on and off, and this is what matters here.

Open the song as in [lesson 1](01-getting-around.md).  Then save it under
another name, so that the demo project stays as it is:

1. Type `:save-as` and press Enter.
2. Press Ctrl+U or Backspace to erase the name offered, type `concert`, and
   press Enter.

## Mark the talk and the second song

The Outro has a marker already.  Make the two others:

1. From the tracks view, press the Right arrow key to go to the markers view.
2. Press `g`, type `1:50.06` and press Enter, to go to the start of the solo.
3. Press the [new marker key](04-markers.md#the-new-marker-key).
4. Type `:rename` and press Enter.  Press Ctrl+U or Backspace to erase the
   name offered, type `Talk`, and press Enter.
5. Press `g`, type `2:16.77` and press Enter, to go to the end of the solo.
6. Press the new marker key, and name this marker `Song 2` in the same way.
7. Press the Left arrow key to go back to the tracks view.

## Give each microphone a switch

You know `m`, which mutes a track.  But it does so for the whole concert.
To silence a track only for a passage, you need something that can change
along the song: the Amplitude effect.  It is a volume that goes from 0%,
which is silence, to 100%, which is the sound as it is.

Why not use the Volume/Gain that each track already has?  For two reasons.
Lowering decibels never quite reaches silence.  And the volume that you
chose for the singer stays as it is, ready for when they come back.

### The singers

There are three: "Lead vocal", "Backing vocal 1" and "Backing vocal 2".
Start with the first:

1. Select "Lead vocal" with the Up and Down arrow keys, and press Enter to
   open it.
2. The first effect, Volume/Gain, is selected.  If not, go to it with the Up
   or Down arrow key.  The new effect will come right after it.
3. Press `a`, to add an effect.  A list opens.  Type `amplitude` to shorten
   it, and press Enter to take the first one, "Builtin: Amplitude".
4. The status line says "Added effect: Amplitude".  It is at 100%, so
   nothing has changed in what you hear.
5. Press the Left arrow key to go back to the tracks view.

Do the same for "Backing vocal 1", then for "Backing vocal 2".

### The host

The host's microphone needs an Amplitude too.  But this one must be silent
from the start, since it is only for the talks:

1. Select "Stage lip" and press Enter to open it.
2. With Volume/Gain selected, press `a`, type `amplitude`, and press Enter.
3. Press Enter on this new effect, to list its parameters.  The first one,
   "amplitude: 100 %", is selected.
4. Press Enter to change it, type `0`, and press Enter.
5. Press the Left arrow key twice to go back to the tracks view.

You now have a concert where the host is never heard, and where the singers
always are.  This is right for the songs.  The next step is for the talks.

## Make the Talk scene

A scene goes from one marker to another.  Here, from the marker Talk to the
marker Song 2:

1. Press `g`, type `talk` and press Enter, to go to the start of the talk.
2. Press Shift+S.  The list of scenes opens.  Press the Down arrow key until
   you are on "New scene...", and press Enter.
3. Type the name of the scene, `Talk`, and press Enter.
4. MixLab asks until which marker the scene lasts, with a list of the markers
   that follow.  The next one, Song 2, is selected.  Press Enter.

The scene and the marker have the same name here, but they are two things:
the marker is a place, and the scene says what happens there.  For the
moment, it is empty, and the status line says so: "no values yet".

### Turn the host on

1. Select "Stage lip" and press Enter to open it.
2. Go to Amplitude with the Up or Down arrow key, and press Enter.  You are
   on its value, 0%.
3. Press Shift+E, which chooses where the next changes go.  The status line
   first says "edits go to: Talk at M2 only", which means this talk and no
   other.  (Your marker may have another number.)
4. Press Shift+E again, until it says "edits go to: Talk scene: all uses".
   This is what you want: what you change now is for every talk.
5. Press Enter, type `100`, and press Enter.  The status line says
   "amplitude 100 % (Talk scene: all uses)".
6. Press the Left arrow key twice to go back to the tracks view.

### Turn the singers off

1. Select "Lead vocal" and press Enter to open it.
2. Go to Amplitude and press Enter.
3. Under the value, a line should already say "edits go to Talk scene: all
   uses", because this is what you chose last.  If it says something else,
   press Shift+E until it does.
4. Press Enter, type `0`, and press Enter.  The status line says "amplitude 0
   % (Talk scene: all uses)".
5. Press the Left arrow key twice to go back to the tracks view.

Do the same for "Backing vocal 1" and "Backing vocal 2".

## Listen to it

First, the host alone:

1. Select "Stage lip" and press `s`, for "solo", to hear only this track.
2. Press `g`, type `talk` and press Enter, to go to the start of the talk.
3. Press Home to go back 8 seconds, into the end of the first song.
4. Press Space to play.  You hear nothing for 8 seconds.  Then the talk
   starts, and the microphone is on.
5. Press Space to pause.  Press `g`, type `song 2` and press Enter, then Home
   to go back 8 seconds, into the talk.
6. Press Space to play.  You hear the microphone, and it goes off when the
   second song starts.
7. Press Space to pause, and `s` again to hear all the tracks.

Now try a singer: select "Lead vocal" and press `s`, then do steps 2 to 7
again.  It is the opposite: the voice is there in the song, it is silent in
the talk, and it comes back with the second song.  You may hear a little
reverb ring on when the talk starts.  This is natural: it is the end of the
last word.

## Use it at the other talk

You will not have to do all that again.  The second talk is the Outro:

1. Press `g`, type `outro` and press Enter.
2. Press Shift+S.  The list now has "Talk": go to it with the Down arrow key
   and press Enter.
3. There is no marker after this one, so the list has only one line, "The end of
   the project".  Press Enter.

Listen: press Home to go back 8 seconds, then Space to play.  When the Outro
starts, the singers go silent, and only the band is left.  With all these
voices, the difference is much easier to hear than in the solo.  You still
hear them from far away, since the microphones of the drums caught them too.
Press Space to pause.

In a concert, you would do these three steps at each of the twenty talks.

## Change every talk at once

Say that the host is not loud enough:

1. Press `g`, type `outro` and press Enter, to be in a talk.
2. Select "Stage lip".
3. Press Shift+E until the status line says "gain-db edits go to: Talk scene:
   all uses".  "gain-db" is the volume of the track.
4. Press `=` six times.  Each press makes the volume 1 dB louder.  The status
   line ends with "(Talk scene: all uses)".

Now go to the other talk, in the solo, and look at the volume of "Stage lip"
there: press `g`, type `talk` and press Enter.  It is louder by 6 dB there
too, although you did not touch this talk.

The reverb is another good thing to lower in a talk.  It makes a singer
sound as if in a large hall, but it makes speech hard to follow.  Select the
"Reverb" bus, press Shift+E until the status line says "Talk scene: all
uses", and press `-` six times.

## Softer changes

When a talk starts, the microphones do not go on and off at once, which could
make a click.  They take a fifth of a second.  For something more gentle:

1. From the tracks view, press the Right arrow key twice, to go to the scenes
   view.
2. Select Talk and press Enter.  This opens the screen of the scene.  It has
   its name, then its two ramps, then all the values that you gave it.  A
   ramp is the time that a change takes: "Entry ramp" is for when the talk
   starts, and "Exit ramp" for when it ends.
3. Press the Down arrow key to go to "Entry ramp", and press Enter.  Type a
   time in seconds, such as `1`, and press Enter.
4. Press Left to leave this screen, then Left twice to go back to the tracks
   view.

Listen to the start of a talk again: the singers now fade away, during the
second that comes before the marker.

## A level for each song

The lead singer does not sing as loud in every song.  You can give each song
its own level:

1. Press `g`, type `song 2` and press Enter, to go to the start of the second
   song.
2. Select "Lead vocal".
3. Press `=` then `-`.  This changes nothing in the end, but it tells MixLab
   that you are working on the volume of this track.
4. Press Shift+A.  It makes a change that starts at this marker.  The status
   line names the volume, "Volume/Gain.gain-db", and the marker, Song 2.
5. Press `-` three times.  The status line says "(marker 3)", the number of
   the marker Song 2: the first song does not change.

This level holds until another marker changes it.  So with a third song, you
would go to its marker and do the same.

Type `:save` and press Enter: [lesson 19](19-two-versions.md) goes on with
this concert.

## Export one song

Say that the singer asks for the second song alone:

1. Type `:export` and press Enter.  This opens the export screen, as in
   [lesson 11](11-exporting.md).
2. Go up to the Start line with the Up arrow key, and press Enter.  Type
   `song 2` and press Enter.
3. Go down to the End line and press Enter.  Type `outro` and press Enter.
   The song ends where the next talk starts.
4. Go down to the File line and press Enter.  Press Ctrl+U to erase the name
   offered, type `song-2`, and press Enter.
5. Go down to the Export line and press Enter.

When the status line says "Exported to song-2.flac", the file is ready.  It
is beside the project.

## With a concert of your own

The steps are the same, but the recording is longer.  A few things make it
easier.

### Find the songs quickly

You need a marker at the start of each song and of each talk.  You do not
have to listen to everything for that:

- End goes ahead by 8 seconds, and PageDown by a minute.  When you hear that
  the next song has started, go back to its beginning: Home goes back 8
  seconds, and Insert one second.
- Ctrl+Right plays faster, and voices keep their pitch.  You can press it
  more than once.  Ctrl+Down goes back to the normal speed.

Press the new marker key when you are close enough.  Name the markers after
the songs, and the others "Talk 1", "Talk 2" and so on, so that you can go to
each of them with `g`.  Then place them exactly with `f`, as in
[lesson 6](06-by-ear.md#place-a-marker-exactly): on the first note for a
song, and right after the applause for a talk.

### Take out the wait before the show

The recording often starts long before the first song, while people come in
and musicians tune.  To take this out of all the tracks at once:

1. Go to where the show should start, such as the first applause, and press
   the new marker key.  Name this marker "Show", with `:rename`.
2. Press `0` to go to the start of the project.
3. Type `:cut-show` and press Enter.  MixLab asks where the passage to cut starts,
   with a list of the markers.  You are at the start of the project, so "Start" is
   selected: press Enter.
4. MixLab then asks where the passage ends.  Type `show` and press Enter.  It does
   not matter if there are other markers in between.

All that is between the start and your marker is taken out, and the rest comes
earlier, with its markers.  [Lesson 17](17-rearranging.md) says more about it.

The intermission can go in the same way.

### Export it in two halves

If you keep the intermission as a break between two files, put a marker where
it starts and one where it ends.  Then export twice: first from the start of
the project to the first of these markers, then from the second one to the
end of the project.  Give each file its own name on the File line, or the
second one replaces the first.

### Do you want to hear the room in the talks?

With the singers' microphones off, the host is very clear.  But these
microphones also caught the applause and the laughs, which are now gone.  The
next lesson shows how to keep them.

## What you learned

- An Amplitude effect can silence a track for a passage, while mute silences
  it everywhere.
- A scene says once what a talk is.  Shift+S uses it at each talk.
- Shift+E chooses where a change goes, and "all uses" means every talk.
- The screen of a scene has its ramps, the time that its changes take.
- Shift+A at the start of a song gives this song its own level.
- An export can go from one marker to another, to have one song in a file.

Next: [Lesson 19: Two versions of one voice](19-two-versions.md).
