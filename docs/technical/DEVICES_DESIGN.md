# Devices: the fourth top view (design)

What MixLab plays to and records from was spread over several places:
the master mix's Output line, the Output lines of the tracks and buses
going to devices of their own, `:input`, `:measure-latency`, and a
negative Delay in a bus to make up for a device's own lag.  The Devices
view gathers them: every audio device of the machine, what MixLab does
with it, its details and its controls.

## The view

The fourth top view, after Scenes (Left/Right, Shift+Left/Right).  The
outputs, then the inputs, a line each, in PipeWire's order:

```
Outputs
> Audioengine 2+             Master, Phones          running
  USB-C to 3.5mm adapter     -                       suspended
Inputs
  USB-C to 3.5mm adapter     recording from it       suspended
```

- What uses it: the master mix ("Master"), the tracks and buses going
  there by their names; for an input, "recording from it" when it is
  the one chosen.  The system default device says so.
- Its state as PipeWire has it (running, idle, suspended); a device
  chosen but not plugged in stays listed, "not there" (MixLab waits for
  it).
- The list follows the devices plugged in and out as PipeWire announces
  them, with no polling.  MixLab has one PipeWire monitor, shared by
  whatever follows PipeWire (`devices.subscribe`): the devices screens,
  and the outputs waiting for their device.  It runs `pw-dump
  --monitor`, which prints all of PipeWire's objects once, then each
  object added, changed or removed as PipeWire says so.  The monitor
  keeps one copy of them up to date, gives it to each follower after
  every change, and `pw_objects` answers from it instead of starting
  `pw-dump` again.  A follower that comes while the monitor runs is
  given the copy at once.
- While a devices screen is shown, it follows the monitor.  After each
  change, it compares the devices with the last ones, and says what was
  plugged in or out.
- The monitor runs while anything follows it.  When the last follower
  stops, it ends half a second later, unless another follows meanwhile:
  going from the list to a device's details stops following and starts
  again.  A monitor that ends by itself, because PipeWire restarted, is
  started again 2 seconds later, or 10 seconds later if pw-dump could
  not be run at all.
- An output can be made an input ("As an input" in its details,
  remembered on this machine: `monitors` in devices.yaml): what it
  plays, its PipeWire monitor, is then listed among the inputs, "What X
  plays", as `:input` lists it, recorded from and measured as any input
  (its latency through the output itself, no cable).  Switched off while
  recorded from, recording goes back to the default input (refused
  during a take).  `--input <sink>.monitor` takes any output's.

## A device's details

Enter on a device: a line each, Up/Down, Enter on a line acts on it.

- What it is: its name (PipeWire's description, or the card's nick and
  profile when the description is another's, as today), its node name,
  sample rate, format, channels, the ALSA card and device, its state.
- Who uses it: the master mix, tracks and buses by name; whether it is
  the system default.
- Its lag: how late it plays (outputs) or records (inputs), beyond what
  PipeWire reports: see below.
- Actions: the master mix here; an output made an input; record from
  it (an input); measure its latency (an input, with a loopback from an
  output).
- Its controls (phase 3): volume and mute as PipeWire has them; the
  card's own ALSA controls (playback and capture volumes, switches, mic
  boost, auto gain...), each a line: Enter adjusts a volume or switches
  a switch, as a parameter is.  alsamixer is hard to use with a screen
  reader: this is the accessible way to them.

## A device's lag

Some devices play late beyond what PipeWire knows (USB speakers with a
DSP of their own, Bluetooth): a lag of its own, set by hand ("plays 25 ms
late"), remembered on this machine by device (its node name) in
`~/.config/mixlab/devices.yaml`, as the inputs' measured latencies are in
`inputs.yaml`.

The engine lines every output up on what is heard: the main output (the
master mix's device) and each output of its own (a track or bus on a
device).  With `lag_o` an output's lag and `lag_main` the main output's,
an output of its own whose content is already `early_o` late (a bus the
master mix feeds: its chain's latency before the send and its own) is
delayed by

    late + lag_main - (early_o + lag_o + feed_o)

where `late` is the mix track's latency and the limiter's, and `feed_o`
how far behind the mix its stream plays what it is given (its feed's
delay: see ENGINE_DESIGN, a device); when that
would be negative, the mix is held back by the difference (the `extra`
of Mixer::follow_latency, built for a bus the master mix feeds), so it
never is.  A negative Delay in a bus is then no longer needed for a
device's lag (it still works: its latency adds to `early_o`).

### Calibrating the lags with one microphone

An output's "Measure the lag": the microphone recorded from held a few
cm from it, Enter plays noise there and measures how late it comes back
(measure_input_offset): that output's own lag plus the microphone's.
Kept by (microphone, output) in inputs.yaml (`calibration`); every
output so measured with that microphone then gets its lag, how much
later than the quickest of them it plays (engine.calibrate): the
microphone's part, the same in each, drops out, and the engine needs
only the differences.  The microphone's offset is kept as measured
through the quickest (lag 0), so that a take moves by what was measured
through the output heard, whichever it is: the master's device lagging
less than the others, more, or in between (each output of its own then
played ahead of the main one or after it; the mix held back when one
must be ahead).  Measured anew, an output's measurement replaces its
last; one no longer there only shifts every lag by the same amount,
which changes nothing.

Its Lag line says where its lag comes from: "7.1 ms after <the quickest
output>, measured with <the microphone>", "0 ms: the quickest, measured
with ...", or "(set by hand)": devices.yaml's `measured_against` keeps
(output, input) by output, set by a calibration, dropped by a change by
hand (one put back to where it was, Escape, stays measured).  Lags
measured with different microphones are not comparable: the line shows
it, each output to be measured with the same one.  Settings from before
it was kept: a lag as a microphone's calibration gives it counts as
measured against it, written down at the first lag saved.  "Measure the
lag" shows what was measured through the output with the microphone
recorded from now ("not measured with ..." if not with it).

Not found (in a calibration as in an input's latency), the message says
the loudest the microphone heard: almost nothing (below -50 dB: not next
to it, muted), or sound but not the noise.  Each attempt's recording is
kept in `~/.cache/mixlab/failed-measurement/` with what it was measured
with (the noise is made again from its seed), the last measurement's
only, to see why.

A lag is at most what the engine delays by, which is over 1.3 s at any
rate (`mixengine.delay_max`); a lag typed in goes up to 1000 ms.
Changed while playing, the outputs jump
to their new alignment at once, without a fade (the master mix silent
for the time it is held back further): a lag is set once per device.

Engine: `set_lags(main, outs)`, in frames: the main output's lag, then
the lag of each output of its own, in their order.  MixLab gives the
lags to the engine whenever the outputs change
(`MixEngineController.lag_frames`).  The engine passes them to the mixer
(`Command::Lags`) and keeps them across rebuilds.

## Inputs

- Recording from it: the input chosen (today `:input`, for the session)
  is remembered on this machine (`inputs.yaml`), the next start taking
  it unless `--input` or MIXLAB_INPUT says otherwise; `:input` stays.
- Its measured latency is shown in its details (not in the list), and measured there.

## How MixLab reads and sets them

PipeWire through its tools, as output_devices does today: `pw-dump`
(the nodes, their properties and state, the default; followed with
`--monitor` while a devices screen is shown), `wpctl` (a node's
volume and mute), and `amixer` (an ALSA card's controls, by card
number: `api.alsa.card`).  All on Ubuntu 24.04 (pipewire-bin,
wireplumber, alsa-utils) and Fedora.  No engine change but the lags.

## Steps

1. The view and the details, read-only: done.
2. The actions: the master mix here, record from it (remembered),
   measure latency, the device's lag (engine: set_lags): done.
3. The controls: PipeWire's volume and mute, the card's ALSA controls:
   done (read on entering a device's details, after a change and every
   3 s while shown, not at every redraw; a level typed in %).
