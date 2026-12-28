# Using MixLab

One page to start with.  Then:

- The [lessons](docs/howto/README.md) show how to do things, step by step.
- The [manual](docs/manual/README.md) documents every feature.  Its last
  chapter lists [every key and command](docs/manual/12-reference.md).
- The [demos](demos/README.md) are six multitrack recordings to try it on, if
  you have none of your own at hand.

## Starting

```bash
mixlab                   # start with an empty project
mixlab song.mixlab       # open a project
mixlab --help            # the other options
```

If MixLab is not installed, run `./mixlab.py` from its directory instead of
`mixlab`.

The first line of the screen says what MixLab is doing and where you are in
the project.  The last one says what just happened.

## The keys to know first

| Key | Action |
|-----|--------|
| ? | List the keys of the current screen |
| : | List everything you can do here.  Type a word, choose with Up and Down, then press Enter |
| Ctrl+Space | Stop everything: too loud, a howl, a sound you do not expect |
| Ctrl+Z | Undo the last change |
| Up / Down | Select a track, or a line |
| Enter | Open what is selected, or change it |
| Left or ESC | Go back |
| Space | Play or pause |
| Insert / Delete | Back / forward by 1 second |
| Home / End | Back / forward by 8 seconds |
| PageUp / PageDown | Back / forward by 1 minute |
| Shift+F, G, H / Shift+V, B, N | The same as those six keys, for laptop keyboards |
| = / - | Volume of the current track up / down |
| m / s | Mute / solo the current track |
| a | In the list of tracks: add one.  On a track's screen: add an effect |
| q | Quit |

Some actions have a name but no key.  To save, press `:`, type `save`, and
press Enter.  The documents write this `:save`.

## Where to find the rest

| To | Read |
|----|------|
| Find an action, open and save projects | [1. Screens and projects](docs/manual/01-screens-and-projects.md) |
| Repeat a passage, slow down, hear one track alone | [2. Listening](docs/manual/02-listening.md) |
| Group tracks, share a reverb, choose where the sound goes | [3. Tracks, buses and outputs](docs/manual/03-tracks-buses-outputs.md) |
| Change the sound | [4. Effects](docs/manual/04-effects.md) |
| Change values along the project | [5. Markers and automation](docs/manual/05-markers-and-automation.md) |
| Make one thing move another | [6. Links, ducking and envelope sends](docs/manual/06-links-and-ducking.md) |
| Record | [7. Recording](docs/manual/07-recording.md) |
| Cut, move, and use the best of several takes | [8. Cutting and comping](docs/manual/08-pieces.md) |
| Set up speakers, headphones and microphones | [9. Devices](docs/manual/09-devices.md) |
| Write the mix to a file | [10. Exporting](docs/manual/10-exporting.md) |
| Go back, recover after a crash, solve a problem | [11. Undo, recovery and trouble](docs/manual/11-undo-and-trouble.md) |
