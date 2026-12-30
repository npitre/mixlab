# Remote control: what a script can do

MixLab's remote control lets another program read and change the running
session while the person works in it: in practice, an assistant chatting
in another terminal, applying what is asked live.  The manual ([Remote
control](manual/11-undo-and-trouble.md#remote-control)) covers turning it
on and the rules as the person sees them;
this is the reference for whoever writes the requests.

The examples below are run by the tests (`tests/test_control.py`,
`test_the_remote_control_guide_examples_work`) on the tests' small
project, in the order given: keep them working when changing MixLab.

## Turning it on

Off by default: start MixLab with `--control`, or type `:control` (again
to close it).  The socket is `$XDG_RUNTIME_DIR/mixlab/<pid>.sock` (else
`/tmp/mixlab-<uid>/<pid>.sock`), in a directory only its owner can enter;
only a peer of the same user is served.

## mixlab-ctl

```
mixlab-ctl [-m SAY] [--as WHO] [--pid PID] [--force] OP [ARGS...]
```

| Request | Does |
|---|---|
| `state` | Position, playing or not, the screens open, the track, marker and parameter selected |
| `project` | The whole project, as its file would hold it (JSON) |
| `py 'CODE'` | Run Python inside MixLab (`-`: from stdin); a final expression's value is printed, and so is what the code prints |
| `command NAME` | Run a `:` command (`save`, `history`...; not quitting, nor `control`, nor `control-undo`: use `undo`).  One that opens a screen, a list or a prompt (`export`, `save-as`, `load`...) only opens it in front of the person |
| `play`, `pause`, `stop`, `seek TIME` | Transport; TIME in seconds, M:SS or H:MM:SS |
| `panic` | Everything stops at once, as Ctrl+Space: playback, recording (the take kept), monitoring; the probe, a repeat, playing backward and a changed speed end too |
| `undo [--force]` | Undo the last remote change |
| `history` | The changes kept for undo, the person's and remote ones, oldest first: `who`, `say`, `undone` |

- `-m TEXT`: what the change does, shown on the status line ("Remote:
  TEXT") and logged.  Give one with every change: it is how the person
  knows what happened.
- `--as NAME`: who makes it (default `$MIXLAB_CTL_WHO`, else Remote).
  Give one (`--as Claude`, say): the status line, `:history` and the log
  then tell the person who changed what.
- `--pid N`: which MixLab, when several have their socket open.
- `--force`: undo even though the person changed the project since
  (their changes are undone too, and stay in the history for redo).
- `(project changed)` on stderr, after `py`: the code changed the project
  (`command` gives `changed` in its result).

The protocol under it: one request per connection, a line of JSON
(`{"op": "py", "code": "...", "say": "...", "who": "..."}`), answered by
a line of JSON (`{"ok": true, "result": ...}` or `{"ok": false, "error":
"..."}`).  Any program can speak it.

## The rules

- A request runs in MixLab's event loop, between two key presses, never
  in the middle of one.  It holds the screen meanwhile: keep scripts
  short (a request waits at most 60 s for its turn).
- While the person is typing or adjusting (a prompt, a list, a value
  being adjusted, a marker being tuned, even with the help or the log
  open over it), changes are refused until they are done.  A screen
  showing something a change removed closes, and the status line says
  so.  Reading is always possible.  Refused: say so and try again
  later; never retry in a loop.
- While the person records a take, only `state`, `project`, `history` and
  `panic` are answered.  The others are refused until the take has ended.
- Every change is kept for undo, in the history the person's own
  changes are in (`:history`, Ctrl+Z): `mixlab-ctl undo`, or the
  person's `:control-undo`.  Undo refuses when the person changed the
  project since, unless forced.  It undoes the last remote change in
  force: not one undone already, even when a change followed the undo
  (going back is then a step of its own, "back 1 step", by whoever went
  back).
- **Never save or quit unless the person asks.**  Saving is `command
  save`; quitting is the person's.
- Every request is logged, reads too: `logs/<project>-control-<date>-
  <time>.log` beside the project file (`~/.local/state/mixlab/logs/`
  for a project not saved yet); changes and undos also go to `:log`.
- Don't play sound unasked (`play`): the person may be listening to
  something else.

## What a script sees

| Name | What |
|---|---|
| `project` | The project (`mixlab/project.py`) |
| `ctl` | The audio engine's controller (`mixlab/engine.py`) |
| `params` | The parameter service: values where edits go, refreshes (`mixlab/services.py`) |
| `ui` | The interface (screens, status line, selection; `ui.history`: the changes kept for undo, `mixlab/history.py`: read it, the `undo` request changes it) |
| `layers` | `mixlab/layers.py`: `Stretch`, `Scene`, `Ramp` |
| `services`, `P` | `mixlab/services.py`, `mixlab/project.py` (classes: `P.Track`, `P.Effect`, `P.Automation`) |
| `server` | The control server itself |

Names a script defines are kept for the next request of the session.

### The project

- `project.tracks`: the tracks, in display order; `project.mix_track`:
  the Mix track (track 0 in files); `project.all_tracks()`: both.
- A track: `name`, `file` (relative to the project's folder),
  `track_id`, `mute`, `solo`, `effects` (the chain, in order),
  `volume_effect` and `pan_effect`, never deleted (on a track, the volume
  is first and the pan anywhere after it; on a bus and on the Mix track,
  they are the last two, before the Mix track's limiter: insert effects
  before them),
  `get_effect(effect_id, instance)`, `instance_of(effect)`.
- An effect: `effect_id` (`gain`, `pan`, `amplitude`, `highpass`,
  `ladspa:sc4`...), `name`, `enabled`, `parameters`,
  `get_parameter(name)`.
- A parameter: `name`, `_base_value` (its value where nothing else sets
  it), `automations` (marker automations, by time), `envelope` (what the
  engine plays, rebuilt from all that).
- Markers: `project.markers` (marker 0 is the start), `get_marker(n)`,
  `marker_after(m)`; a marker has `number`, `name`, `time`, `key`,
  `automations`.
- A marker automation (`P.Automation`): `marker`, `track`, `effect`,
  `parameter`, `value`, `type` (`step` or `envelope`), `ramp_duration`,
  `side`, `enabled`; it is in both its marker's and its parameter's
  `automations`.
- Scenes: `project.scenes`, `scene_named(name)`; stretches:
  `project.stretches`, `add_stretch(s)`, `remove_stretch(s)`.  A stretch
  (`layers.Stretch(start, end, scene=None)`) holds values from marker to
  marker; with a scene, the scene's values too.  Both have `values`,
  `own_value(param)`, `set_value(track, effect, param, value)`,
  `remove_value(param)`; ramps in `entry` and `exit` (`layers.Ramp`).
- Linked parameters: `project.links`, managed with `mixlab/links.py`
  (`link`, `unlink`, `group_of`, `pairs`).

### The engine and the values

- `ctl.param_value(track, effect, param, seconds)`: what the engine
  plays for a parameter at a time: the truth, after automations,
  stretches, scenes and links.
- `params.context(track, effect, param).value`: the value at the current
  position; setting it changes what an edit there would change (a
  stretch's value, a marker's automation, the base: see
  [Where a change goes](manual/05-markers-and-automation.md#where-a-change-goes)).
  `track.volume` and `track.pan` do the same for the pinned
  two.
- `params.refresh(track, effect, param)`: rebuild a parameter's envelope
  and send it to the engine; linked parameters follow.
- `ctl.current_position`, `ctl.is_playing`, `ctl.repeating`, `ctl.probe`
  (the point probed: (track, effect index), or None), `ctl._missing` (the effects the engine could not load: (engine track
  index, effect index), shown "(not available)" by `ctl.describe()`),
  `ctl.describe()` (what the engine plays, as text).

**When the engine learns about a change:** when the script ends, MixLab
compares the project with what it was and gives the engine what
changed: new, removed or reordered tracks and files (all reloaded),
effects (the track rebuilt), parameter values, mutes and the solo; linked
parameters are brought in step first.  So a script needn't push
anything.  But inside the script, `ctl.param_value` still answers from
the engine as it was: to check a change in the same script, call
`params.refresh(...)` on it first.

## Examples

Reading what every track's volume plays at 1 s:

```python
[(t.name, ctl.param_value(t, t.volume_effect, t.volume_effect.parameters[0], 1.0))
 for t in project.tracks]
```

Setting a base value (here the first track's pan, at L20):

```python
t = project.tracks[0]
t.pan_effect.parameters[0]._base_value = 30.0      # 0-100, 50 is the centre
```

A value for one part only: a stretch from a marker to the next (as
Shift+U), with the default ramps:

```python
from mixlab.layers import Stretch
start = project.get_marker(1)
s = next((s for s in project.stretches
          if s.start is start and s.end is project.marker_after(start) and s.scene is None), None)
if s is None:
    s = project.add_stretch(Stretch(start, project.marker_after(start)))
t = project.tracks[0]
s.set_value(t, t.pan_effect, t.pan_effect.parameters[0], 70.0)
```

Applying a scene over a part (as Shift+S):

```python
from mixlab.layers import Scene, Stretch
scene = project.scene_named("Quiet") or Scene("Quiet")
if scene not in project.scenes:
    project.scenes.append(scene)
t = project.tracks[1]
scene.set_value(t, t.volume_effect, t.volume_effect.parameters[0], -12.0)
project.add_stretch(Stretch(project.get_marker(2), None, scene))   # to the end
```

A marker automation (as Shift+A):

```python
from mixlab.project import Automation
t, m = project.tracks[1], project.get_marker(1)
e = t.volume_effect; p = e.parameters[0]
a = Automation(m, t, e, p, -3.0)
m.automations.append(a); p.automations.append(a)
p.automations.sort(key=lambda x: x.marker.time)
```

Inserting an effect (here an amplitude after the pan; its parameters as
the catalog has them):

```python
from mixlab.project import Effect
t = project.tracks[0]
amp = Effect("amplitude", "Amplitude")
amp.add_parameter("amplitude", 1.0)
t.effects.insert(2, amp)
```

Copying a track, its effects and values too.  A track's `to_dict()`
holds its effects but not the values others hold for it (marker
automations, stretch and scene values): copy those too, or link the
copy (next example).

```python
from mixlab.project import Track
o = project.tracks[0]
data = o.to_dict()
data["track_id"] = None                  # a new id
c = Track.from_dict(data)
c.name = f"{o.name} copy"
project.add_track(c)
project.tracks.remove(c)
project.tracks.insert(project.tracks.index(o) + 1, c)
```

Linking a track with its copy (as the tracks view's "Link this track's
parameters"), keeping the original's values; then their amplitudes,
mirrored (one is 1 where the other is 0: one of them heard at a time):

```python
from mixlab import links
o = project.tracks[0]
c = next(t for t in project.tracks if t.name == f"{o.name} copy")
pairs, unmatched = links.pairs(o, c)
for here, there in pairs:
    if links.group_of(project, here[2]) is None and links.group_of(project, there[2]) is None:
        links.link(project, here, there, 1.0, 0.0, keep_here=True)
ao = next(e for e in o.effects if e.effect_id == "amplitude")
ac = next(e for e in c.effects if e.effect_id == "amplitude")
links.link(project, (o, ao, ao.parameters[0]), (c, ac, ac.parameters[0]), -1.0, 1.0, keep_here=True)
[e.name for e in unmatched]
```

Checking a change inside the same script:

```python
t = project.tracks[0]
p = t.volume_effect.parameters[0]
p._base_value = -2.0
params.refresh(t, t.volume_effect, p)
ctl.param_value(t, t.volume_effect, p, 0.5)
```

Pointing a track at another file (reloaded when the script ends), and
checking that every file is found (one message per file missing or
unreadable):

```python
project.tracks[1].file = project.tracks[1].file      # e.g. "separated/voice.flac"
```

```python
project.validate_track_files()
```

## Pitfalls

- `_base_value` is the base only: where a stretch, a scene or a marker
  automation sets the parameter, the base is not what plays.  Read
  `ctl.param_value` to know what plays; set through
  `params.context(...).value` to change what an edit there would.
- Plugins' ranges are hints: a value outside the declared range may be
  intended (SC4's threshold works below its declared -30 dB).  Don't
  clamp values you didn't set.
- A track's `to_dict()` doesn't hold marker automations or stretch and
  scene values (see the copy example).
- An automation's `enabled = False` is not saved: the file has no such
  field, so saving (or the copy an undo keeps) drops the automation.
  Remove it instead.
- The solo is not saved either, but the engine follows a script's solo
  (and a remote undo keeps the person's solo).
- A request that times out (60 s waiting for its turn) is never run
  later: trying again does not make the change twice.
- Effects added to one track of a linked pair are not linked: link them
  too (`links.link`).
- A fade's time that a script changes is given to the fades linked with it, on
  other tracks.  To move or remove a piece on one track only, call what the
  commands do (`pieces_ui.remove_piece`...), or `pieces.unlink_moved(project)`
  after functions of `pieces`: its joins then leave the links.
- Long computations (analysing audio files) belong outside MixLab: a
  request holds the screen.  Read the files directly (their paths are
  relative to `project.filepath.parent`).
