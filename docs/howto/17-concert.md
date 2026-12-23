# Lesson 17: Mixing a concert

A concert is long: twenty songs, and someone talking between them.
The songs need the singers' microphones, the talks need the speaker's,
and each song needs its own balance.  This lesson shows how to set that
up once and use it everywhere, with what lessons 4, 8 and 9 taught.

Take your own concert recording, or follow along in your head.  Say
each singer has a microphone, the host speaks into a headset
microphone of their own, and a Reverb bus puts the voices in a room.

## Mark the songs and the talks

Play the concert from the start, and drop a marker (the new marker
key, [lesson 4](04-markers.md)) where each song starts and where each
talk starts.  Name them "Song 1", "Talk", "Song 2", "Talk", and so on.

A concert is long, so go faster:

- End and PageDown skip ahead by 8 seconds and by a minute; when you
  hear the next song has started, come back with Home and Insert.
- Ctrl+Right plays faster, the pitch kept: a talk goes by in half the
  time.  Ctrl+Down comes back to normal speed.

Then put the markers exactly in place with `f` ([lesson
6](06-by-ear.md)): on the first note of each song, and right after the
applause for each talk.

## Take out the wait

A concert recording often starts long before the first song: the
audience coming in, the musicians tuning.  Put a marker where the
recording should start, the first applause say, and take out what is
before it: go to the Start marker and type `:cut-show` ([lesson
16](16-rearranging.md)).  Everything moves earlier, the markers with
it.  The intermission can go the same way, or stay as a break between
two exported halves.

## Turn microphones off for a passage: the Amplitude effect

Muting a track (`m`) silences it for the whole concert.  To silence it
only during the talks, a track needs an Amplitude effect: a volume from
0% (silent) to 100% (as it is).  Add one to each singer's track, right
after its volume: `a`, type `amplitude`, Enter.  At 100%, nothing
changes yet.

The host's headset microphone should be heard only during the talks:
add an Amplitude to it too, and set it to 0%.

## A Talk scene

1. Go to the first Talk marker.
2. Press Shift+S, choose "New scene...", name it "Talk", and press
   Enter on the marker offered: the next song.
3. Press Shift+E until the status line says "Talk scene: all uses".
4. Set the talk's values, each on its track (the Amplitude's value is
   in its parameters):
   - each singer's Amplitude to 0%;
   - the headset's Amplitude to 100%, and its volume as loud as needed;
   - the Reverb bus a little lower: speech sounds odd in a big room.

   Turning the singers' microphones off makes the talks clean, but
   takes the room and the applause away.  Keeping them on, turned up,
   brings them back: [lesson 18](18-two-versions.md) shows how, with
   vocals cleaned up for the songs.

Play the talk, and the beginning of the next song: the singers come
back as the song starts.

## Use it at every talk

Go to the next Talk marker, press Shift+S, choose "Talk", and press
Enter on the marker offered.  Do the same at every talk, including the
one before the first song and the intermission.

From now on, any change to the scene changes every talk: if the host
sounds too loud, lower them once, with Shift+E on "all uses", and every
talk follows.

The changes in and out of a talk ramp over a fifth of a second.  To
make them gentler or quicker, open the scenes view (Right from the
markers view), Enter on Talk: its ramps are there, with their duration
and whether they happen inside or outside the talk.

## A level for each song

The lead singer is not as loud in every song.  At each song's marker,
select the lead's track, press Shift+A, and set the volume for that
song with `=` and `-` ([lesson 8](08-automation.md): the status line
says Volume/Gain, not Pan, or press `=` then `-` first).  It holds until
the next song's marker sets it again.

## Export the concert, or a song

Export it in two halves: `:export`, Start from the beginning, End at
the Intermission marker; then again from the Intermission marker to
the end, under another file name ([lesson 11](11-exporting.md)).

To send one song to the singers, export from its Song marker to the
Talk marker after it, and name the file after the song.

## What you learned

- A marker for every song and every talk, placed by ear.
- An Amplitude effect turns a track off for a passage, where muting
  would silence it everywhere.
- One Talk scene, used at every talk, changes all of them at once.
- Shift+A at each song gives it its own balance.

Next: [Lesson 18: Two versions of one voice](18-two-versions.md).
