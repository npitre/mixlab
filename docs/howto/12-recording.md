# Lesson 12: Recording yourself

In this lesson you start a project from nothing, by recording yourself
reading a few sentences.  The next two lessons edit that recording, so
keep it.

You need a microphone: the one in your laptop or headset will do, a
better one is nicer.

## Start in a folder of its own

Make a folder for the project and start MixLab there, without a
project:

```bash
mkdir reading
cd reading
mixlab
```

The tracks view says "No tracks".  Recordings go into a `takes` folder
inside this one.

## Choose the microphone

Type `:input` and Enter: the list shows what MixLab can record from.
Choose your microphone and press Enter.  MixLab remembers it for every
project.

## Something to read

Read this, or any text you like.  If you stumble on a sentence, do not
stop: pause a moment, read that sentence again, and go on.  The next
lesson takes the stumble out.

> The old lighthouse stood at the end of the pier for a hundred years.
> Every night its keeper climbed the stairs and lit the lamp.  Ships
> far out at sea saw the light and knew where the rocks were.  One
> winter, a storm broke the windows at the top.  The keeper fixed them
> before the next night came.

## Record

1. Press Shift+R.  The header says RECORDING, and the status line shows
   the time recorded and how loud you are.
2. Wait a second, then read.
3. When you are done, wait a second again, then press Shift+R (or
   Space) to stop.

The recording is now a track named "Take 1".  Give it a better name:
type `:rename` and Enter, press Ctrl+U to erase the name offered, type
`Reading`, and press Enter.

If the status line says the sound clips, you were too loud: move away
from the microphone, or turn its level down, and record again.

## Listen

Press `0` to go back to the start, then Space to play.  You hear your voice.

Not happy with it?  Press `d` twice on the track to delete it, and
record again.

## Save

Type `:save` and Enter.  MixLab asks for a file name, and offers
`project.mixlab` in this folder.  Press Ctrl+U to erase it, type
`reading`, and press Enter.  The project is saved as `reading.mixlab`,
beside its `takes` folder.

## What you learned

- `mixlab` with no project starts from nothing.
- `:input` chooses the microphone.
- Shift+R starts and stops a recording, which becomes a track.
- `:rename` names it.

Next: [Lesson 13: Cutting and joining](13-cutting.md).
