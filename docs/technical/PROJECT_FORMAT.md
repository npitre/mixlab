# The project file format

A MixLab project is one plain text file, usually named `<name>.mixlab`.
It is a YAML document, so it can be read, compared with `diff`, kept
under version control and edited by hand. This document describes what
the file holds, for anyone who writes a tool around it or edits it
directly.

The file holds what makes the mix: the tracks and their effects, the
routing, the markers, the automations, the scenes and the export
settings. It does not hold any audio. Tracks refer to their audio files
by path.

Some things are not saved, because they are states of listening rather
than of the mix: solo, the probe, the playback speed and repeat. The
selection on screen is not saved either.

## Contents

- [An example](#an-example)
- [General rules](#general-rules)
- [The top level](#the-top-level)
- [The project section](#the-project-section)
- [Tracks](#tracks)
- [Effects](#effects)
- [Naming a parameter](#naming-a-parameter)
- [Markers and their automations](#markers-and-their-automations)
- [Scenes and stretches](#scenes-and-stretches)
- [Linked parameters](#linked-parameters)
- [Saving, backups and the recovery file](#saving-backups-and-the-recovery-file)
- [Older files](#older-files)
- [Version history](#version-history)

## An example

MixLab saved this file. It has five tracks besides the master mix:

- a lead vocal with a send to a reverb bus;
- a cleaner copy of the same vocal, its pan linked to the lead's;
- a recorded guitar take, played on a pair of speakers of its own;
- the reverb bus;
- a monitor track for a microphone, written to a stem of its own.

The markers hold a step automation and an envelope automation, a
"Talk" scene is used from marker 2 to marker 3, and the export starts at
marker 1. The test `tests/test_project_format.py` loads this example and
checks that MixLab saves it back exactly as it is shown here.

<!-- example: begin -->
```yaml
format: mixlab-project
version: 2
project:
  name: My Show
  sample_rate: 48000
  format: s24_le
  current_position: 12.5
  automation_defaults:
    ramp: 0.2
    point_side: before
    entry:
      side: outer
    exit:
      side: inner
  export:
    format: flac
    bits: 24
    dither: true
    flac_level: 5
    mp3: '320'
    opus: 160
    start: 1
    file: my-show-final
tracks:
- track_id: 0
  description: Master
  effects:
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: 0.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 50.0
  - effect_id: limiter
    name: Limiter
    enabled: true
    parameters:
    - ceiling-db: -1.0
    - release-ms: 50.0
- track_id: 1
  description: Vocal Lead
  file: audio/vocal.flac
  mute: false
  effects:
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: 0.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 40.0
  - effect_id: highpass
    name: Highpass filter
    enabled: true
    parameters:
    - cutoff-freq: 100.0
  - effect_id: send
    name: Send to Reverb
    enabled: true
    parameters:
    - level-db: -12.0
    bus: 4
- track_id: 2
  description: Vocal Lead clean
  file: separated/vocal.voice.flac
  mute: false
  effects:
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: 0.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 40.0
- track_id: 3
  description: Guitar take
  file: takes/guitar-1.flac
  mute: false
  offset: 61.25
  takes:
  - file: takes/guitar-1.flac
    offset: 61.25
  device: alsa_output.usb-Audioengine-00.analog-stereo
  device_label: Audioengine 2+
  effects:
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: -2.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 50.0
- track_id: 4
  description: Reverb
  bus: true
  mute: false
  effects:
  - effect_id: ladspa:plate
    name: Plate reverb
    enabled: true
    parameters:
    - Reverb time: 4.0
    - Damping: 0.5
    - Dry/wet mix: 1.0
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: 0.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 50.0
- track_id: 5
  description: Mic monitor
  input: alsa_input.usb-Focusrite_Scarlett_2i2-00.analog-stereo
  monitor: 'off'
  mute: true
  stem: mic
  effects:
  - effect_id: gain
    name: Volume/Gain
    enabled: true
    parameters:
    - gain-db: 0.0
  - effect_id: pan
    name: Pan
    enabled: true
    parameters:
    - right-%: 50.0
scenes:
- name: Talk
  automations:
  - track_id: 1
    effects:
    - effect_id: gain
      params:
        gain-db: 2.0
markers:
- number: 0
  name: Start
  time: 0.0
  key: 0
- number: 1
  name: Song 1
  time: 12.5
  key: 1
  automations:
  - track_id: 1
    type: step
    effects:
    - effect_id: gain
      params:
        gain-db: -3.0
- number: 2
  name: Talk
  time: 190.0
  stretches:
  - until: 3
    scene: Talk
    exit:
      ramp: 1.0
- number: 3
  name: Song 2
  time: 245.0
  automations:
  - track_id: 1
    type: envelope
    effects:
    - effect_id: gain
      params:
        gain-db: -1.5
  - track_id: [3, 4]
    type: step
    ramp_period: 2.0
    side: after
    effects:
    - effect_id: gain
      params:
        gain-db: -6.0
links:
- members:
  - track_id: 1
    effect_id: pan
    param: right-%
  - track_id: 2
    effect_id: pan
    param: right-%
```
<!-- example: end -->

## General rules

- **YAML.** The file is read with a safe YAML loader, so YAML tags that
  make objects are refused. MixLab writes it in UTF-8, always with the
  keys in the same order, which is the order of the example.
- **Times** are in seconds, as floating point numbers.
- **Unknown keys are ignored.** MixLab does not keep them: the next save
  writes the file without them. A tool that needs to store something of
  its own in the file should keep it elsewhere.
- **Most invalid values fall back to their defaults.** An optional value
  of the wrong type, or outside its range, is treated as missing, so most
  mistakes made by hand don't stop the project from loading. Some things
  do stop it, with an error:
  - a file that is not a mapping, a wrong `format`, or a `version` newer
    than MixLab knows;
  - a missing required key: a marker's `number`, `name` or `time`, an
    effect's `effect_id` or `name`, or a file track's `file`;
  - a value that should be a number and isn't, such as a marker's time
    or an automation's value;
  - a `sample_rate` that is not a whole number from 8000 to 384000;
  - a track whose audio file is missing or cannot be read. The log then
    names the files.
- **Defaults are left out when saving** for most optional keys. The
  sections below say which.

## The top level

| Key | What it holds |
|-----|---------------|
| `format` | Always `mixlab-project`. A file with anything else is refused. |
| `version` | The format's version, an integer. The current version is 2. A file without one is read as version 1, and a file with a higher version is refused. |
| `project` | The project's settings: see [The project section](#the-project-section). |
| `tracks` | The tracks, the master mix first: see [Tracks](#tracks). |
| `scenes` | Optional. The scenes: see [Scenes and stretches](#scenes-and-stretches). |
| `markers` | The markers, with the automations and stretches that start at each: see [Markers and their automations](#markers-and-their-automations). |
| `links` | Optional. The groups of linked parameters: see [Linked parameters](#linked-parameters). |

## The project section

| Key | What it holds | Default |
|-----|---------------|---------|
| `name` | The project's name, which `:project-name` changes. A project still called `Untitled` takes its file's name when MixLab saves it. | `Untitled` |
| `sample_rate` | The rate in Hz at which the mix runs and plays. Exports use it unless `export` gives a rate of their own. Track files at other rates are resampled. MixLab sets it from the first file added to a new project. `:sample-rate` and the master mix's Sample rate line change it. It is a whole number from 8000 to 384000. | 44100 |
| `format` | Kept for older versions of MixLab and otherwise unused. MixLab writes back what it read. The export's format is set in `export`. | `s24_le` |
| `current_position` | Where playback was when the project was saved. Loading the project goes back there. | 0 |
| `automation_defaults` | The defaults for automations and stretches, described below. | |
| `export` | The export screen's settings, described below. This key is left out while they are all at their defaults. | |

### automation_defaults

| Key | What it holds | Default |
|-----|---------------|---------|
| `ramp` | The ramp in seconds for step automations and for stretches that don't give one. | 0.2 |
| `point_side` | Where a step automation's ramp lies: `after` means it starts at its marker, and `before` means it arrives at its marker. In a version 1 file, steps ramp after their marker. | `before` |
| `entry` | The default entry ramp of stretches: a mapping with `side` and `ramp`, both optional. The side is `outer` or `inner`. | side `outer` |
| `exit` | The default exit ramp of stretches, in the same form. | side `inner` |

The [stretches](#scenes-and-stretches) section explains what the
sides of an entry or exit ramp mean.

### export

The export screen keeps its settings here, so that the next export of
the project starts from them.

| Key | What it holds | Default |
|-----|---------------|---------|
| `format` | `flac`, `wav`, `mp3` or `opus`. | `flac` |
| `bits` | The sample width for FLAC and WAV: 16 or 24. WAV also accepts 32, which means 32-bit float. | 24 |
| `dither` | Whether a 16-bit export is dithered. | true |
| `flac_level` | The FLAC compression level, from 0 to 8. | 5 |
| `mp3` | A constant MP3 bit rate in kbit/s, from 32 to 320, or a variable one from `V0` to `V9`. It is written as a string. | `'320'` |
| `opus` | The Opus bit rate in kbit/s, from 32 to 510. | 160 |
| `start` | The number of the marker where the export starts. Without it, the export starts at the beginning. | |
| `end` | The number of the marker where the export ends. Without it, the export goes to the end. | |
| `start_time`, `end_time` | Instead of `start` or `end`, a time in seconds. | |
| `file` | The exported file's name without its extension, relative to the project's folder. Without it, the export takes the project file's name. | |
| `sample_rate` | The file's sample rate, from 8000 to 384000 Hz. Without it, the export takes the master mix's rate. MP3 holds no more than 48 kHz, so a higher rate gives 44.1 kHz for the multiples of 11025 and 48 kHz for the others. Opus is always written at 48 kHz. | |

## Tracks

`tracks` is a list. Its first entry is always the master mix, and the
other tracks follow in the order they are shown.

There are four kinds of track, told apart by their keys:

- **The master mix** has `track_id` 0 and none of `file`, `bus` or
  `input`. The sum of everything that goes to it runs through its
  effects, and the result is what plays and what the export writes. A
  file without a master mix entry gets one with its defaults.
- **A file track** has a `file`: the audio it plays.
- **A bus** has `bus: true` and no file. What is sent or routed to it is
  summed, and the sum runs through its effects.
- **A monitor track** has an `input` and no file. It plays what an input
  device receives, through its effects, while it is switched on.

### Keys of every track

| Key | What it holds |
|-----|---------------|
| `track_id` | The track's number. It stays the same when the track is renamed or moved, and automations, sends, outputs and links refer to the track by it. The master mix is 0, and the other tracks start at 1. If two tracks give the same number, the first one keeps it and the other gets a new one, as does a track without a number. |
| `description` | The name shown for the track. MixLab always shows the master mix as "Master", whatever this says. |
| `mute` | Whether the track is muted. The master mix has none. |
| `effects` | The track's effects, in the order the sound goes through them: see [Effects](#effects). |

### File tracks

| Key | What it holds | Default |
|-----|---------------|---------|
| `file` | The audio file's path. A relative path starts from the folder of the project file. A save writes the path of a file inside the project's folder relative to it, so that the folder can be moved whole. An absolute path to a file elsewhere stays as it is. A save to another folder rewrites the relative paths so that they still lead to the same files. | |
| `offset` | Where the file starts in the project, in seconds. A positive offset starts it that much later, with silence before. A negative offset leaves out the file's first seconds. It is left out when 0. | 0 |
| `takes` | The takes recorded for this track: a list of mappings, each with a `file`, an `offset`, and `recorded`: when it was recorded, a text such as `2026-12-27T21:14:03-05:00`. A take recorded before MixLab 1.4 has no `recorded`: the date of its file is used. A recorded track lists the take it was made from. A track made of pieces lists those of its pieces taken out. When a passage is played from another file (`:comp`), a file listed here plays at the offset given here, the time it was recorded. It is left out when empty. | |

### Buses

A bus has `bus: true` and `mute`. It has no `file` nor `offset`, and
has `takes` only if it is made of pieces.

`folded: true` keeps the tracks that go to it out of the tracks view:
they are listed only in a screen opened from the bus's own (its Sources
line). It is left out when false.

`pieced: true` makes it a track made of pieces (see
[PIECES_DESIGN.md](PIECES_DESIGN.md)): the file tracks going to it are
its pieces. It is always folded, and `folded` is not written for it.
Its pieces are listed in a screen opened from its Pieces line.

### Monitor tracks

| Key | What it holds |
|-----|---------------|
| `input` | The PipeWire node name of the input device. |
| `monitor` | `'on'` or `'off'`: whether the track was switched on when the project was saved. |

A monitor track saved on is switched on again when the project is
opened, but muted, whatever `mute` says, so that opening a project never
plays an input back by itself. Undo then unmutes it, unless it was saved
muted. One saved off is loaded as saved.

### Where a track goes

By default a track goes to the master mix, and no key says so. Each of
the keys below sends it somewhere else instead. Only one of them is
written. If a file gives several, `device` is taken first, then `stem`,
then `output`.

| Key | Where the track goes |
|-----|----------------------|
| `output: N` | To the bus whose `track_id` is N. An output that names no bus, or that would make a loop, goes back to the master mix when the file is loaded. |
| `output: nowhere` | Nowhere: it is not heard. This is for a bus that the master mix sends to, until it is given a device, and for a bus made for its envelope only. |
| `device` | To an output device of its own, given by its PipeWire node name: a headphone mix, for example. An empty string means the system's default device. `device_label` holds the name shown for it, and is optional. |
| `stem` | To a file of its own when the project is exported, instead of into the mix. The value is the file's name, which goes beside the export's file. It cannot contain a slash or a backslash, nor be `.` or `..`. |

The master mix always goes to a device. Its `device` is written only
when it is not the system's default, and it has no `output` or `stem`.

## Effects

Each effect in a track's `effects` list is a mapping:

| Key | What it holds | Default |
|-----|---------------|---------|
| `effect_id` | Which effect this is: a built-in effect, or a plugin (see below). | |
| `name` | The name shown for the effect. | |
| `enabled` | Whether the effect runs. A disabled effect lets the sound through unchanged. | true |
| `parameters` | The parameters' values: a list of one-key mappings, `- name: value`. | |
| `bus` | For a send only: the `track_id` of the bus it sends to. | |
| `sidechain` | For a send only: the effect whose sidechain input it goes to, in place of `bus` (see [Sends](#sends)). | |
| `target` | For an envelope send only: the parameter it moves (see [Envelope sends](#envelope-sends)). | |
| `not_moved` | For an envelope send only: of the parameters linked to its target, a list of those it does not move. | |

### Effect ids

- **Built-in effects** have a plain name: `gain`, `pan`, `mono`,
  `amplitude`, `lowpass`, `highpass`, `clip`, `truepeak-limiter`,
  `time-delay`, `oscillator`, `fade-in`, `fade-out`, `send` and `envelope-send`. `limiter` is the
  master mix's limiter, and only the master mix has one.  A fade's
  parameters are `starts-at` (a fade-in) or `ends-at` (a fade-out), in
  seconds of the project, `length-ms`, and `curve`: 0 linear, 1 equal
  power, 2 S-curve, 3 logarithmic, 4 parabolic.  Automations of a fade's
  parameters have no effect.
- **LADSPA plugins** are `ladspa:LABEL`, for example `ladspa:plate`.
- **LV2 plugins** are `lv2:URI`.
- **CLAP plugins** are `clap:ID`.

When a plugin is not installed, the project still loads. The effect
stays in its place, keeps its values and lets the sound through
unchanged. MixLab's log names the missing plugin.

### Parameters

Parameter names are the effect's own: `cutoff-freq` for the built-in
lowpass filter, or `Reverb time` for the plate reverb plugin. Every value
is written as a number, including switches (0 or 1) and choices (the
value of the choice).

MixLab matches the parameters with the effect's own by their names, so
their order in the file does not matter. A missing parameter takes its
default. A parameter that the effect does not know is kept and saved
again, but not used, and the log says so. When more than half of the
names are unknown, MixLab leaves the list as it is and gives the effect
the values by position.

Every effect added to a chain (not a track's own volume and pan, a fade, a
send, an envelope send or the limiter) has one more parameter, last, of MixLab's own: `On`,
1 when it is on, 0 when it is off (what it gets goes through, as
bypassed), in between while a ramp crossfades.  It is written only when it
is not 1, and is 1 when missing.  Its automation is written as any
parameter's, by its name.  In the file the name is written with quotes,
`'On'`, there and in automations, because YAML reads it as the value true
without them.  MixLab takes that value as the name `On` too.
`enabled: false` (the bypass) turns the effect off everywhere, whatever
`On` says.  A plugin with an `On` parameter of its own has none of
MixLab's.

### The volume and pan of a track

Every track has a volume (`gain`, with a `gain-db` parameter) and a pan
(`pan`, with a `right-%` parameter from 0 to 100, where 50 is the
centre). MixLab adds them when a file lacks them. When the list has
several of them, one `gain` and one `pan` play this role: the first of
each on a file track, a monitor track or a track made of pieces, and the
last of each on the master mix and the other buses. The rest are
ordinary effects.

- On a file track, a monitor track or a track made of pieces (`pieced:
  true`), the volume comes first in the chain, and MixLab moves it there
  when loading. The pan comes after it, wherever it is in the list.
  Effects may go between them: for example, a mono plugin on a mono
  track goes before the pan makes the sound stereo.
- On the master mix and on the other buses, the effects added to the
  chain come first, followed by the volume and then the pan. The master
  mix ends with its `limiter`, which has `ceiling-db` (a true peak
  level, -1 by default) and `release-ms` (50 by default).

### Sends

A send (`send`) copies the sound at its place in the chain to a bus, at
its `level-db`. The rest of the chain carries on unchanged. A send
before the volume works as a pre-fader send, and a send after it as a
post-fader send. Its `bus` key names the bus by `track_id`.

A send can go to the sidechain input of an effect instead: it then has
`sidechain` in place of `bus`, which names the effect by its `track_id` and
its `effect_id`, with `instance` when the track has several effects of that
kind.

A send that names no bus and no effect, that names a track that is not a
bus or an effect without a sidechain input, or that would make a loop, goes nowhere after loading. A send in the master mix
may only go to a bus that nothing else goes or sends to, and that sends
nothing and moves nothing itself. If that bus has no device, its output becomes `nowhere`
when the file is loaded. The [routing design](ROUTING_DESIGN.md) gives the
full rules.

### Envelope sends

An envelope send (`envelope-send`) moves a parameter of another track, of a
bus, of the master mix, or of an effect after it in its own chain, with the
loudness of the sound at its place in the chain. Its `target` names that parameter as automations do:

```yaml
target:
  track_id: 12
  effect_id: gain
  param: gain-db
```

`instance` is added when the track has several effects of that kind. Each
entry of `not_moved` has the same keys. The `depth` parameter is in the
unit of the parameter moved, or in octaves for a frequency.

A target that does not exist, that cannot be moved, or that would make a
loop, is dropped when the file is loaded. A target that comes before the
envelope send in its own chain is kept, but not moved. The [envelope send
design](ENVELOPE_SEND_DESIGN.md) says what each parameter does.

## Naming a parameter

Automations, scenes, stretches and links all name a parameter the same
way:

- **`track_id`**: the track.
- **`effect_id`**: the effect on that track.
- **`instance`**: needed only when the track has several effects with
  the same `effect_id`. All of them are then numbered from 0 in chain
  order. For example, a track with `gain`, `lowpass`, `lowpass` and
  `pan` has the first `lowpass` as instance 0 and the second as instance
  1, while `gain` and `pan` have no instance number.
- **The parameter's name**, as it appears in the effect's `parameters`.

A reference to a track, effect or parameter that doesn't exist is
skipped when loading, and the next save leaves it out.

## Markers and their automations

`markers` is a list of mappings:

| Key | What it holds |
|-----|---------------|
| `number` | The marker's number. Marker 0 is the start of the project. The others are numbered from 1 in time order. |
| `name` | The marker's name. |
| `time` | Where the marker is, in seconds. |
| `key` | Optional. A digit from 0 to 9: pressing it jumps to the marker. |
| `automations` | Optional. The automations that take effect at this marker, described below. |
| `stretches` | Optional. The stretches that start at this marker: see [Scenes and stretches](#scenes-and-stretches). |

MixLab numbers the markers again when it loads a file. Marker 0 stays
first, and the others are numbered by time, so markers added by hand may
come in any order and with any numbers. A marker named by default after
its number, such as `Marker 7` for marker 7, is renamed to follow its new
number. A file without a marker 0 gets one named "Start" at time 0. Each
key goes to one marker only: if several markers give the same key, the
first one keeps it. A file that gives no key at all puts 0 on marker 0.

Within a file, stretches and the export settings refer to markers by the
numbers that file gives them. MixLab writes the markers in time order,
so the numbers in a file it saved are already in order.

### Automations

An automation says that from its marker on, a parameter takes a value.
A marker's `automations` is a list of entries, each for one track or for
several tracks that get the same values:

```yaml
automations:
- track_id: 1            # or a list: [3, 4]
  type: step             # optional
  ramp_period: 0.5       # optional
  side: before           # optional
  effects:
  - effect_id: lowpass
    instance: 0          # only when needed
    type: envelope       # optional, overrides the track level
    params:
      cutoff-freq: 800.0
      resonance:         # the long form, overriding both levels above
        value: 2.5
        type: step
        ramp_period: 1.0
        side: after
```

`type`, `ramp_period` and `side` can each be given at three levels: for
the whole entry, for one effect, or for one parameter. A parameter uses
its own setting first, then its effect's, then its entry's. When none of
them gives one, the parameter falls back to the defaults:

- the type falls back to `step`;
- the ramp falls back to `automation_defaults.ramp`;
- the side falls back to `automation_defaults.point_side`.

A parameter that overrides nothing is written as `name: value`. A
parameter that overrides something uses the long form, with `value` and
the settings it overrides. When saving, MixLab writes each setting at
the highest level that all the parameters below it share. The side is an
exception: it is written for the whole entry or for single parameters,
never for an effect. A ramp or a side is written when it was chosen for
the automation, even if it equals the default, and left out when the
automation follows the default. The type is always written, and must be one of these two:

- **`step`**: the parameter moves from the value in effect to the new
  value over `ramp_period` seconds. A ramp of 0 makes the change at
  once. With `side: after`, the ramp starts at the marker. With
  `side: before`, it arrives at the marker. `ramp_period` and `side`
  apply only to steps.
- **`envelope`**: a point at the marker. The parameter moves in a
  straight line from the previous point to this one, so a series of
  envelope automations draws a curve. The first one has no point before
  it: the parameter keeps its base value until that marker, then takes
  the point's value at once.

An automation takes over where its ramp starts. If an earlier ramp is
still under way at that moment, it stops where it is, and the new ramp
starts from the value it reached.

The same parameter written for several tracks with the same value and
settings is written once, with `track_id` as a list.

## Scenes and stretches

The [automation design](AUTOMATION_DESIGN.md) explains the ideas behind
scenes and stretches. In short:

- A **stretch** gives parameters values from one marker until another.
  Outside it, the parameters are what they would be without it.
- A **scene** is a named set of values. A stretch can use a scene, and
  it can override some of the scene's values or add others.

### Scenes

`scenes` is a list of mappings:

| Key | What it holds |
|-----|---------------|
| `name` | The scene's name, unique among the scenes. A second scene with the same name is ignored. |
| `entry`, `exit` | Optional. The scene's usual ramps, in the form of `automation_defaults.entry`. |
| `automations` | The scene's values, in the form of a marker's automations. `type`, `ramp_period` and `side` mean nothing here. |

### Stretches

Stretches are written under the marker where they start, in that
marker's `stretches` list:

| Key | What it holds |
|-----|---------------|
| `until` | The number of the marker where the stretch ends, or `end` for the end of the project, which is the default. |
| `scene` | Optional. The name of the scene the stretch uses. |
| `entry`, `exit` | Optional. The stretch's own ramps, each with `side` and `ramp`, both optional. |
| `automations` | Optional. The stretch's own values, in the form of a marker's automations. They override the scene's values for the same parameters, or add to them. |

A ramp's side places it relative to the stretch:

- **`outer`** puts the ramp outside the stretch. An outer entry ramp
  ends at the start marker, and an outer exit ramp starts at the end
  marker. The stretch's values then hold fully from one marker to the
  other.
- **`inner`** puts the ramp inside the stretch. An inner entry ramp
  starts at the start marker, and an inner exit ramp ends at the end
  marker.

Each part of a ramp comes from the first place that gives it: the
stretch, then its scene, then `automation_defaults`.

A stretch is dropped when loading if its end marker doesn't exist, if
it doesn't end after it starts, or if it has neither a scene nor values
of its own.

## Linked parameters

`links` is a list of groups of parameters that move together, such as
the pans of two copies of a voice. Each group is a mapping with
`members`, a list of two or more parameters:

| Key | What it holds | Default |
|-----|---------------|---------|
| `track_id`, `effect_id`, `instance` | The parameter's track and effect: see [Naming a parameter](#naming-a-parameter). | |
| `param` | The parameter's name. | |
| `a`, `b` | The member's value is `a × g + b`, where `g` is the group's value. The default makes it equal to the group's value. `b` alone gives an offset, and a negative `a` gives a mirror. A group with an `a` of 0 is ignored. | 1 and 0 |
| `own` | true when the member's own values are written, as described below. | false |

A group's automations, stretch values and scene values are written for
its first member only. When loading, MixLab gives the other members the
same values through their formulas. It does the same with base values:
each member's base value is still written in its effect's `parameters`,
but the other members' base values are worked out again from the first
member's. A member can't always
follow the formula: when its range clamps a value, it no longer equals
`a × g + b`. Such a member has its own values written, and is marked
`own: true`.

## Saving, backups and the recovery file

MixLab writes the new file beside the old one first, and moves it into
place only once it is safely on disk. A failed save therefore never
leaves a half-written project. If the project file is a symbolic link,
the file it points to is replaced, and the link stays.

The previous file is kept as a backup named `<name>.~N~`, where N goes
up by one at each save. These backups are complete project files in the
same format.

Unsaved changes go to a separate recovery file, which is described in
[INTERFACE_DETAILS](INTERFACE_DETAILS.md#crash-recovery). It is not a
project file.

## Older files

MixLab reads every older form of the file, and writes the current form
at the next save.

- **Version 1** has no scenes, stretches or `automation_defaults`. Its
  step ramps start at their marker, as `point_side: after` does. Its
  default ramp is `project.default_automation_step_ramp`.
- **Projects from the ecasound version of MixLab** use ecasound effect
  ids, such as `-eadb` or `-el:sc4`. They are translated to the current
  ids when loading. Values written inside such an id, as in `-eadb:3`,
  are ignored, and the `parameters` list is used instead.
- **Earlier forms of a few keys** are still read:
  - a track's `name` instead of `description`;
  - a parameter written as `{name: cutoff-freq, value: 1000}`;
  - an automation entry naming its track by `track` (the track's name)
    instead of `track_id`.
- **Keys that are no longer used** are ignored: a track's `solo`, and
  the `automation` list that tracks once had.

## Version history

- **Version 2**: scenes and stretches, `automation_defaults`, and the
  `side` of step ramps. Buses, sends, monitor tracks, outputs, stems,
  takes, links and the export settings came later within version 2. Each
  was added as optional keys that older versions of MixLab ignore, so
  the version number did not change. MixLab 1.1 added pieces (`pieced`),
  `folded`, the fades and `On`. MixLab 1.0 opens such a file but does
  not know the fades: every piece plays whole, and a save there drops
  `pieced`, `folded` and the takes of a track made of pieces. It does not
  know `On` either: an effect turned off that way plays.
- **Version 1**: the `format` signature and the `version` number; tracks
  with stable `track_id` numbers and a `description`; built-in volume and
  pan; effect instance numbers; markers with their automations.
