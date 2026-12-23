# Devices: the fourth top view

The Devices view shows every audio device of the machine: what MixLab
does with it, its details and its controls.  The code is in
`mixlab/devices.py` (what PipeWire and ALSA say, the lags' and inputs'
users) and `mixlab/modes/devices.py` (the screens); the measurements are
in `mixlab/engine.py`.

## The view

It comes after Scenes (Left/Right, Shift+Left/Right).  The outputs, then
the inputs, a line each, in PipeWire's order:

```
Devices (3)
  Device                     Used by                 State
Outputs
> Audioengine 2+ (default)   Master, Phones          running
  USB-C to 3.5mm adapter     -                       suspended
Inputs
  USB-C to 3.5mm adapter     recording from it       suspended
```

- **What uses it:** the master mix ("Master"), and the tracks and buses
  going there, by their names; for an input, "recording from it" when it
  is the one chosen.  The system's default device has "(default)" after
  its name.
- **Its state** as PipeWire has it: running, idle or suspended.
- **A device not plugged in:** an output that the project uses stays
  listed as "not there".  A track or a bus going to it waits for it, and
  is not played elsewhere meanwhile.  A project whose master mix goes to
  a device that is not there plays to the system's default instead, and
  the log says so.  An input that is not plugged in is not listed.
- **An output can be made an input** ("As an input" in its details): what
  it plays, its PipeWire monitor, is then listed among the inputs, "What
  X plays", as `:input` lists it.  It is recorded from and measured as
  any input, its latency through the output itself, without a cable.
  This is remembered on this machine (`monitors` in devices.yaml).
  Switched off while it is the input chosen, recording goes back to the
  default input.  `--input <sink>.monitor` takes any output's.

### Following the devices

The list follows the devices plugged in and out as PipeWire announces
them, with no polling.  MixLab has one PipeWire monitor, shared by
whatever follows PipeWire (`devices.subscribe`): the devices screens,
and the engine's controller while a track or a bus plays to a device of
its own.

- The monitor runs `pw-dump --monitor`, which prints all of PipeWire's
  objects once, then each object added, changed or removed as PipeWire
  says so.  It keeps one copy of them up to date, gives it to each
  follower after every change, and `pw_objects` answers from it instead
  of starting `pw-dump` again.  A follower that comes while the monitor
  runs is given the copy at once.
- While a devices screen is shown, it follows the monitor.  After each
  change, it compares the devices with the last ones, and says what was
  plugged in or out.  If the device whose details are shown is
  unplugged, the list comes back, and the status line says why.
- The monitor runs while anything follows it.  When the last follower
  stops, it ends half a second later, unless another follows meanwhile:
  going from the list to a device's details stops following and starts
  again.  A monitor that ends by itself, because PipeWire restarted, is
  started again 2 seconds later, or 10 seconds later if pw-dump could
  not be run at all.

### When PipeWire is not running

Only playing and recording need PipeWire: a project loads, is edited and
is exported without it.  Loading one then says "no sound: PipeWire is not
running" on the status line, and `:log` has it too.  Every play or take
tries to start the output again, so starting PipeWire is enough: MixLab
need not be restarted.  The same goes when PipeWire's library cannot
start, its configuration files missing: the message then says that.

PipeWire may also stop while MixLab runs.  The engine then sees its
stream closed (`output_lost`): the playback stops where it is, the status
line says so, and a take under way ends there and is kept.  The next play
connects again, to the device wanted, with the input of a monitor track
that is on.

## A device's details

Enter on a device opens its details, a line each.  Enter on a line acts
on it.

- **What it is:** its name (PipeWire's description, or the card's short
  name and profile when the description is another device's), its node
  name, whether it is an output or an input, its state, the format it
  plays in now, the formats it accepts, its ALSA card, and whether it is
  the system's default.
- **Who uses it:** the master mix, tracks and buses by name.
- **On an output:** play the master mix there; its lag, how late it plays
  beyond what PipeWire reports, typed or measured with a microphone (see
  below); make it an input.
- **On an input:** record from it; its latency, and measuring it.
  Measuring also makes it the input recorded from.  The noise is played
  by an output of the same card if there is one, else by the master
  mix's device, looped back into the input.
- **Its controls:** volume and mute as PipeWire has them, and the card's
  own ALSA controls (volumes, switches, mic boost, auto gain...), a line
  each: Enter adjusts a volume or switches a switch, as a parameter is.
  An output shows the playback controls and an input the capture ones;
  both show those that have no direction.  Levels are in percent, up to
  150% for PipeWire's.  The controls are read when the details open,
  after a change, and every 3 seconds while they are shown.  alsamixer is
  hard to use with a screen reader: this is the accessible way to them.

A measurement stops the playback.  During a take, none of this can be
changed.

## A device's lag

Some devices play late beyond what PipeWire knows: USB speakers with a
DSP of their own, Bluetooth.  Such a device has a lag of its own, typed on
its Lag line or measured with a microphone.  It is remembered on this
machine by device (its node name) in `~/.config/mixlab/devices.yaml`, as
the inputs' measured latencies are in `inputs.yaml`.

The engine lines every output up on what is heard: the main output (the
master mix's device) and each output of its own (a track or bus on a
device).  With `lag_o` an output's lag and `lag_main` the main output's,
an output of its own whose content is already `early_o` late (a bus the
master mix feeds: its chain's latency before the send and its own) is
delayed by

    late + lag_main - (early_o + lag_o + feed_o)

where `late` is the mix track's latency and the limiter's, and `feed_o`
is how far behind the mix its stream plays what it is given (its feed's
delay, without what it slides by to follow its device: see [ENGINE_DESIGN.md](ENGINE_DESIGN.md), Signal flow).  When that
would be negative, the mix is held back by the difference (the `extra`
of `Mixer::follow_latency`), so that it is not.  A device's lag therefore
needs no negative Delay in its bus.  One still works: its latency adds to
`early_o`.

`set_lags(main, outs)` gives the engine the lags, in frames: the main
output's, then that of each output of its own, in their order.  MixLab
does it whenever the outputs change
(`MixEngineController.lag_frames`).  The engine passes them to the mixer
(`Command::Lags`) and keeps them when the mixer is made anew.

A lag is at most what the engine delays by, which is over 1.3 s at any
rate (`mixengine.delay_max`); a lag typed in goes up to 1000 ms.  Changed
while playing, the outputs jump to their new alignment at once, without
a fade.  If the time the mix is held back changes, the master mix is
silent for the whole of the new time.  A lag is set once per device, so
this does not matter.

### Following where the devices land

A lag is what stays the same at each start.  Something else does not:
PipeWire fills the buffers of two devices to different levels, and
reports the same latency for both.  With two USB devices on a Raspberry
Pi 5, the second one landed up to 4 ms before or after the first, a
different place at each start, and moved for 5 to 10 s before staying
there.

The driver knows how late each device plays: Linux gives it in
`/proc/asound/cardN/pcmMp/subS/status` (`delay`, which includes what is on
its way over USB), whichever program has the device open.  While outputs of
their own play, a thread of the engine (`follow.rs`) reads it 50 times a
second for each device, and compares each with the main output's, over
half a second.  The looks that fall between the two writes of a cycle are
left out.  When the difference has moved by more than 0.25 ms, the
output's feed is told (`Feed::set_late`), and its reader slides to its new
place by 3 frames in a thousand (3 ms in a second), interpolating, with
no jump and no click.  Only the output of its own moves, not the master
mix.  The feed keeps 5 ms in reserve for a device that plays later.  A
device later than that for 5 s has the feed's delay grow once, by enough
for the 20 ms followed at most.  This holds the master mix back, which is
silent for a moment (about 30 ms).

MixLab gives the engine the devices' cards (`set_cards`), again when a
device comes back, as its number may change.  An output that is not a
sound card's (Bluetooth) is left alone, and so is one whose card has
several outputs running, since which is which is not known.  `:dump` says
what is made up for.

Measured with two microphones, at each start, whichever output is the
main one: once settled, the two devices stayed 1.4 to 1.8 ms apart with an
input open (at cycles of 1024 and of 128 frames), and 0.95 ms without one.
The difference between those two is probably PipeWire's resampler: it runs
for a device following another's clock, and not for the one that leads,
which is an input when there is one.  It is not made up for.

### Calibrating the lags with one microphone

An output's "Measure the lag" needs the microphone recorded from, held a
few centimetres from the output.  Enter plays noise there and measures
how late it comes back (`measure_input_offset`): the output's own lag
plus the microphone's.  The result is kept by microphone and output in
`inputs.yaml` (`calibration`), in frames at 48 kHz whatever the project's
rate (`OFFSET_RATE`), as an input's latency is: both are times, converted
to the rate of the project they are used in.

When the project plays to other outputs as well, they are all measured
at once (`measure_together`): one engine plays a noise of its own on
each, and each noise is looked for in the same recordings (`find_noise`,
which whitens what was recorded, so that a quiet output is found under a
loud one).  Measured one after the other, each from a start of its own,
two outputs came out up to 4 ms off their real difference on a Raspberry
Pi 5, and in the wrong order with one of two microphones.  Each noise is
to be found at the same place for ten seconds in a row, rather than five:
just started, an output may still jump by 6 ms.
Heard together, two microphones agreed within 0.1 ms.  An output measured
before, but not heard this time, keeps its difference with those measured
both times (`calibrate_together`).

The engine measuring follows how late each device plays, as one playing a
project does (see the section above), so what is measured is what stays
from one start to the next.

Every output measured with that microphone then gets its lag: how much
later it plays than the quickest of them (`engine.calibrate`).  The
microphone's part is the same in each, so it drops out, and the engine
needs only the differences.

The microphone's offset is kept as measured through the quickest output,
whose lag is 0.  When a take is placed, the lag of the output that the
performer hears is counted too, so that the take moves by what was
measured through that output, whichever it is.  An output measured again
replaces its last measurement.  An output that is no longer there keeps
its measurement: if it was the quickest, every other lag is larger by
the same amount, which changes nothing.

The Lag line says where a lag comes from: "7.1 ms after <the quickest
output>, measured with <the microphone>", "0 ms: the quickest, measured
with ...", or "(set by hand)".  `measured_against` in devices.yaml keeps
this, by output.  A calibration sets it, and a change by hand removes it,
unless Escape puts the lag back where it was.  Settings made before 1.0
may not have it: a lag equal to what a microphone's calibration gives is
then taken as measured with it, and this is written down when a lag is
next saved.

Lags measured with different microphones cannot be compared, so all the
outputs are to be measured with the same one.  The "Measure the lag" line
shows what was measured through the output with the microphone recorded
from now, or "not measured with" and its name.

When a measurement finds nothing, as for an input's latency, the message
says why, and names the output that played the noise:

- the microphone heard almost nothing (below -50 dB): it is not next to
  the output, or it is muted;
- it heard sound, but not the noise;
- the noise came back, but later or sooner each second: the clocks of
  the two devices had not settled, and measuring again may do.

When an attempt fails, the last second it recorded is kept in
`~/.cache/mixlab/failed-measurement/`, with what it was measured with
(the noise can be made again from its seed).  Only the last failed
measurement is kept.

## Inputs

The input chosen, here or with `:input`, is remembered on this machine
(`inputs.yaml`) and used at the next start.  `--input` or MIXLAB_INPUT
replaces it for one session.  Its latency is measured in its details or
with `:measure-latency`, and shown there, not in the list.

## How MixLab reads and sets them

MixLab uses the tools of PipeWire and ALSA, which Ubuntu 24.04
(pipewire-bin, wireplumber, alsa-utils) and Fedora have:

- `pw-dump` for the nodes, their properties and state, and the default
  devices, with `--monitor` while anything follows them;
- `wpctl` for a node's volume and mute;
- `amixer` for an ALSA card's controls, by card number
  (`api.alsa.card`).

The engine itself is given only the lags and the sound cards' numbers,
and reads from the cards' drivers how late each device plays.
