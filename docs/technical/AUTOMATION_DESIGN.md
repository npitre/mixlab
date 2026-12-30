# Automation: stretches, ramps and scenes

## Why stretches and scenes

With point automations alone (fixed values set at markers), a real
concert project of 75 markers had these problems:

1. **Coming back means storing a value.**  Markers 3 and 4 dip the lead's
   highpass to 50 Hz and "restore" 400 Hz.  The restore is a copy of the
   base value: change the base before marker 3 and nothing after marker 4
   follows.  Markers 49/50 mute the piano and restore it to 9 dB while its
   base is 10 dB: the copy has already drifted.
2. **Ramps start at their marker.**  For a value that must be back at a
   point, the marker has to be placed a ramp earlier than that point.
3. **The same set of changes is typed again and again.**  About 25 times:
   "Talk" (the presenter: lead +6 to +19 dB and dry, back vocals 16 and 19
   at +15 dB and dry), then back to the song (the lead at the performer's
   level with reverb 0.3, unused back vocals at -20 dB).  5 or 6 values each
   time, entered one by one.
4. **Where an edit goes is not obvious.**  Markers 61, 62, 64 and 65 set
   the lead to 1 dB where it already is; marker 0 turns off reverbs that are
   off.

## Concepts

- **Base value**: a parameter's value when nothing else applies.
- **Point automation**: "from this marker on, the value is X" (the step
  and envelope automations).  Base and point automations
  together make the *underlying curve* of a parameter: right for the
  song-by-song settings, the lead's level for a performer for instance.
- **Stretch**: values in force from one marker *until* another; outside it,
  the parameter is what it would be without the stretch.  A stretch has an
  entry ramp and an exit ramp.
- **Scene**: a named set of values (any tracks, effects, parameters), with
  its usual ramps.  A scene is applied as a stretch between two markers: a
  *use* of the scene.
- **Override**: a use of a scene may replace some of the scene's values
  (this presenter's lead gain) or add others: they follow the use's ramps.
  For a change over part of a use only, a stretch inside it.

A stretch without a scene is a temporary override; with a scene, a scene
use.  It is the same object: an optional scene, its own values (which win
over the scene's), two markers and two ramps.

## Ramps: inner and outer

Each ramp (entry, exit) has a duration and a side:

- **outer**: outside the stretch.  The entry ramp *ends* at the entry
  marker; the exit ramp *starts* at the exit marker.  The stretch's values
  hold fully from marker to marker.
- **inner**: inside the stretch.  The entry ramp *starts* at the entry
  marker; the exit ramp *ends* at the exit marker.  Outside the markers,
  nothing has changed yet / any more.

Defaults: **outer entry, inner exit**: the new state is in place when its
stretch starts, the old one is back when it ends (the presenter's mic is
open when they start talking; the song's levels are back when the
performer starts).  Each value comes from the first that gives it: the
stretch, its scene, the project (`automation_defaults`, below).

Point automations' step ramps get the same choice, as a side relative to
their marker: **after** (starts at the marker, as in version 1 files)
or **before** (arrives at the marker).  By default they ramp **before**
(`automation_defaults.point_side`): the song levels at the end of a Talk
then arrive together with the Talk's inner exit.

## Evaluation

Each stretch is a layer with a *weight* w(t) from 0 to 1: 0 outside the
stretch and its outer ramps, rising linearly over the entry ramp, falling
to 0 over the exit ramp, from the weight reached there.  In a stretch
shorter than its ramps, the weight may never reach 1.  For each parameter
the stretch sets:

    value(t) = below(t) × (1 − w(t)) + stretch value × w(t)

`below` is the underlying curve with the lower layers applied.  A stretch
does nothing to a parameter it does not set.

Layer order, from the bottom: base and point automations; then the
stretches: one inside another (both its markers within the other's span)
is above it; otherwise the one starting later is above; of two starting at
the same time at two markers, the one at the later marker, and at the same
marker, the shorter.  So adjacent stretches (Talk ending where
the next Talk starts) simply crossfade, and colliding ramps stay defined.

Two stretches setting the same parameter and meeting at a marker
crossfade: the first holds until the second is fully in (fading out
under one fading in would let what lies beneath through half way).  A
stretch's exit ramp starts from the weight its entry reached (as a step
automation's ramp takes over from the value reached), so a stretch
shorter than its entry ramp fades out from where it got to.

Values are mixed as numbers in the parameter's own unit (dB for gain, as
ramps are).

### What the engine receives

The engine knows nothing of stretches: Python compiles each parameter
into the breakpoint list the engine plays (`rebuild_parameter_envelope`).
Breakpoints: the underlying curve's, and every ramp's start and end.
Between two breakpoints the result is exact when at most one of `below`
and `w` changes; when both do (a stretch ramping while the curve below it
ramps), it is a curve, sampled every 20 ms.

## File format (version 2)

[PROJECT_FORMAT.md](PROJECT_FORMAT.md) describes the whole file. This
section shows the parts for automation.

Version 1 files are still read: their automations are point
automations, their step ramps "after", their
`default_automation_step_ramp` the default ramp.  Saving writes
version 2.

```yaml
project:
  automation_defaults:          # all optional
    ramp: 1.2                   # version 1: default_automation_step_ramp
    point_side: after           # step automations: before (default) | after
    entry: {side: outer}        # stretches: side and/or ramp
    exit: {side: inner}

scenes:
- name: Talk
  entry: {ramp: 0.5}            # optional: the scene's usual ramps
  automations:                  # as a marker's automations
  - track_id: 15
    effects:
    - effect_id: gain
      params: {gain-db: 8.0}
    - effect_id: ladspa:zita-reverb
      params: {Output mix: 0}
  - track_id: [16, 19]
    effects:
    - effect_id: gain
      params: {gain-db: 15.0}
    - effect_id: ladspa:zita-reverb
      params: {Output mix: 0}

markers:
- number: 3
  time: 390.20
  stretches:
  - until: 4
    exit: {ramp: 0.3}
    automations:
    - track_id: 15
      effects:
      - effect_id: highpass
        params: {cutoff-freq: 50.0}
- number: 15
  time: 610.93
  automations: [...]            # point automations, as in version 1
  stretches:                    # starting at this marker
  - until: 16                   # the end marker's number, or end
    scene: Talk
    automations:                # overrides: same form
    - track_id: 15
      effects:
      - effect_id: gain
        params: {gain-db: 12.0}
```

Marker numbers are those of the file (markers are saved in time order and
renumbered when loaded, stretches follow their marker objects).  A step
automation keeps `type`/`ramp_period` and may say `side`.

## Markers and stretches

- Moving a marker moves the stretches' ends with it.  A move that would put
  a stretch's end before its start is refused, saying which stretch.
- Deleting a stretch's end marker: the stretch ends at the next marker (or
  the project's end); deleting its start marker deletes the stretch.  The
  confirmation says so ("Delete marker 15 (Talk) and its 2 automation(s),
  the 1 stretch(es) starting there?", and how many stretches ending there
  will end at the next marker).
- Deleting a scene in use (`d d` in the scenes view): its uses become
  plain stretches with its values copied.

## Editing

### Where an edit goes

Every value change goes to the **edit target**, which the status line
names with the change: `Lead: volume +9.0 dB (Talk at M15 only)`.  The target
is chosen by the position:

- inside a stretch (its span, the innermost if nested) giving the
  parameter a value: **that stretch**, as an override when it is a scene
  use (a stretch not setting the parameter is only offered by Shift+E:
  adjusting a kick drum inside a Talk does not add it to the Talk);
- otherwise, at a position a point automation controls: **that
  automation**;
- otherwise **the base value**.

Shift+E cycles the target among those that apply here: the stretch, its
scene (`Talk scene: all uses`), the stretch below, the point automation,
the base.  The choice stays until the position leaves the stretch or,
outside any stretch, until it passes to another marker.  So Talk's level
for everybody is changed once, at any use, after one Shift+E.

### Making stretches

| Key | Action |
|-----|--------|
| Shift+A | Point automation at the current marker |
| Shift+U | Stretch: the parameter takes this value from the current marker until a marker, chosen by ear (Enter: the next one) |
| Shift+S | Apply a scene from the current marker until a marker (choose the scene, then the end as for Shift+U) |
| Shift+E | Cycle the edit target |
| Shift+X | Remove the edit target's value for this parameter (an override: back to the scene's value) |
| Shift+L | Link the parameter to others; linked already, the list of them, to change or unlink (see Linked parameters) |

Shift+A and Shift+U put back what the adjustment touched on the way (the
base value, typically), so the value dialed in goes into the new
automation or stretch only.

The marker screen lists the stretches starting there (scene or "values",
until, ramps), and those ending there, with their values below; on a
ramp's line, `i` makes it inner, `o` makes it outer, and Enter types its
duration.  The ramp of a step automation has a line of its own, where
Enter types its duration.  The markers view shows a stretch column
(`Talk -> 16`).

### Scenes

The third top view, after tracks and markers and before the devices (Left
/ Right go from one to the next): the scenes, how many values each has,
how many uses and where (M3 M15...).  Enter on a scene: its ramps and
values (Enter adjusts or types one, `d d` removes it; on a ramp, `i` and
`o` make it inner or outer, and Enter types its duration).  Adding values
to a scene: set the edit target to the scene (Shift+E at one of its uses)
and adjust, hearing it in place.

`:scene-from-marker` makes a scene of a marker's point automations, the
marker becoming a use of it; the scenes view's `a` adds an empty scene.

## Linked parameters

Groups of parameters that move together (`mixlab/links.py`, keys in
`mixlab/link_ui.py`; for the user, the manual's chapter 6).  All
members are equal: each shows the group's value g through its own
formula y = a g + b, so any member stands for the group.

- Each member keeps its own values (base, point automations, stretch and
  scene values), exactly as an unlinked parameter: evaluation and the
  engine are unchanged.  The file holds them for the first member only
  (see below).
- Every change ends with `ParameterService.refresh()`; there, the member
  whose values differ from when the group was last in step (a signature
  of its own values, kept per member so that a value clamped to its
  range never bounces back) is copied to the others through their
  formulas, and they are pushed to the engine.  Remote scripts, which
  rebuild everything at once, bring every group in step first.
- Unlinking leaves a member with its values (a copy of the group's).
  Groups never merge (a parameter in a group links only with one in
  none): merging would tie parameters not chosen and lose one group's
  values beyond recovery.
- The screen of a group (`modes/linked.py`) lists its members, and says how
  each follows the one it was opened from, although none is the main one:
  only the formula between two members means something to the user.
  Changing one's formula (`links.relate`) gives that member new values, and
  leaves the others alone.
- File: a top-level `links` list, each `{members: [{track_id, effect_id,
  instance?, param, a?, b?, own?}]}` (a, b omitted when 1 and 0).  The
  automations, stretch values and scene values of the members but the
  first are left out of the file, and given them again through their
  formulas when loading; a member a range clamped (its values are then
  not the first's converted) has its own written, marked `own`
  (`links.followers`, `links.derived`).  Deleted effects and tracks drop
  their members; a group left with one is gone.

## Turning a track off: the amplitude effect

A gain cannot say "off": -20 dB or -100 dB is arbitrary, and a scene
could not say "off" without also saying a level, so a use could not
keep the song's level and only switch the track off.  "Off" also has to
fade: a cut is a click.

Hence a built-in effect, **amplitude** ("Amplitude"), with one
parameter: a plain multiplier from 0 to 1 (default 1), shown as a
percentage.  Like any parameter it is automated by point automations,
stretches and scenes and follows their ramps: a track goes off by ramping
its amplitude from 1 down to 0, and any value in between is allowed (half
the amplitude: -6 dB).  Ramps are linear in amplitude, so they reach
silence (a ramp in dB never does, and gain stops at -60 dB).

It stays apart from the level: a scene can bring a back vocal down to 0
without touching its gain, and back to 1 finds the gain that was there.

An effect of its own, inserted where wanted, as many as wanted: at the
end of the chain to switch a mic off, before a reverb so that its tail
rings on, on the master mix for a fade-out of the whole.  Tracks do not get
one by themselves: it is offered first in the list of effects to
insert.

It is not the `m` key's mute: mute and solo remain the listening tools,
instant and never automated.

## Switching an effect off for a passage: its On

Every effect added to a chain has one more parameter, last, of MixLab's
own: **On**, 1 or 0 (`Effect.on_parameter`).  It is automated by point
automations, stretches and scenes, and linked, as any parameter; while a
ramp runs, the effect's output crossfades to its input.  The bypass
(`b`) holds everywhere, as a mute does, and is never automated.  A
track's own volume and pan, a fade, a send, an envelope send, the limiter
and a plugin with an On parameter of its own have none.

The settings of a fade and of the limiter, and how far ahead an envelope
send moves, can't be automated.

## Later

Converting point automations: `:convert-to-stretches` would find markers
whose automations put back the values in force before an earlier marker,
and offer each pair as a stretch, then the pairs with the same set of
parameters as uses of one scene, the differing values as overrides.  It
would never write over the original file, but to a new one, its export
compared with the old one's.
