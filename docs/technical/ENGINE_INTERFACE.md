# The engine's Python interface

What `mixlab/engine.py` calls: the module `mixengine`, built from
`mixengine/src/python.rs`.  How the engine works is in
[ENGINE_DESIGN.md](ENGINE_DESIGN.md).

The module holds the class `Engine`, the class `State`, the function
`delay_max(rate)` (the longest latency compensated at that rate, in frames,
which is also the most an output's lag is made up for) and these constants:

- `MASTER`: the mix track's index.
- `EFFECT_ON`: an effect's on/off, as a parameter's index.
- `SOLO_NOTHING`: a solo on a track the engine does not have.
- `INTERFACE`: the number of this interface, raised with every change MixLab
  must know of (a method, an argument, a result or a meaning added or
  changed), together with `ENGINE_INTERFACE` in `mixlab/engine.py`.  MixLab
  refuses a module whose number is not its own, an engine not rebuilt after
  an update ("run make"), which could otherwise fail without a word.

Times are in seconds.  Tracks and effects are addressed by index:

- Track i is the i-th track given to `set_tracks`.  MixLab gives only the
  tracks that play something, and keeps the correspondence (`engine_index`
  in `mixlab/engine.py`).
- Bus b is the node that comes b places after the last track.
- Effect j is the track's effect j in the project.  An effect that cannot be
  loaded (plugin not installed, unknown id) keeps its place in the chain and
  passes the audio through, so the indices are always the project's;
  `set_tracks` and `set_effects` say which (and why).

## Setting up

```python
eng = Engine(sample_rate=48000, cache_mb=1024, readahead=2.0, workers=0, reverse_mb=256)
eng.sample_rate                       # (a property)
eng.set_tracks(paths, effects=None, mutes=None, offsets=None, outputs=None,
               buses=None, live=None, windows=None, ends=None)
eng.reload_files()                    # the next set_tracks opens the files again (changed on the disk)
eng.set_mix_threads(helpers=None)     # mixing threads besides the real-time one, from the next set_tracks
eng.length()                          # project length in seconds
```

`set_tracks` returns, per track, {path, channels, seconds, file_rate,
file_seconds, missing}.  Its arguments are given per track:

- `offsets`: in frames (see [STREAMING_DESIGN.md](STREAMING_DESIGN.md),
  Offsets and windows).
- `outputs`: a bus, or None.
- `buses`: as `set_buses`, in the same rebuild.
- `live`: monitoring the input.
- `windows`: (start, end), the frames where the track is heard at all, None
  for all of it.  Outside it is silence, its file not read.
- `ends`: the frame its length ends at, None for its file's end.

## Routing

See [ROUTING_DESIGN.md](ROUTING_DESIGN.md), and
[DEVICES_DESIGN.md](DEVICES_DESIGN.md) for the lags and the cards.

```python
eng.set_buses([{"effects": [...], "mute": False, "output": None}, ...])  # rebuilds; per bus: effects missing
eng.set_output(node, output)          # where a track or bus (tracks + index) goes
    # None (the mix track), a bus, ("device", node), ("stem", name) or "nowhere"
    # a send in the mix track's effects feeds a bus computed after it
eng.set_mute(t, True)
eng.set_solo(node_or_None)            # only that track's or bus's output to the mix track
eng.set_probe(node_or_None, fx=0)     # what a chain (MASTER: the mix track's) has just before its
    # effect fx (its effect count: its output) heard instead of the mix, through the limiter
eng.probed()                          # (node, fx) or None
eng.outsides()                        # the outputs of their own: [(node, times dry, frames dropped)]
eng.set_lags(main, outs)              # the devices' own lags (frames): the main output's, then each
    # output of its own's in their order; every output lined up on what is heard
eng.set_cards(main, outs)             # the outputs' sound cards (ALSA's numbers: main's or None;
    # {device: card}): where each device plays is followed
eng.outputs_late()                    # per output of its own: (device, s later than the main output
    # as its driver has it, s made up for)
```

A bus's "stem" is a name: the export writes the bus beside its file, and
`export()` then has "stems": [{path, clipped, channels, loudness,
true_peak, sample_peak}].

## Output

```python
eng.start_output(name="mixlab", target=None, linked=True)
    # target: a PipeWire node name, "" its default, None silent
    # linked=False: a stream linked to nothing, the devices of their own playing
eng.revive_outputs()                  # device outputs that never ran started again: their devices
eng.restart_outputs([node, ...])      # these devices' outputs started again (plugged in again)
eng.stop_output(); eng.output_running()
eng.output_latency()                  # seconds from a cycle's start until heard; None without output
eng.set_stream_frames(frames)         # the cycle the streams started from now on ask PipeWire for
```

## Transport

```python
eng.play(); eng.stop(); eng.seek(seconds)
eng.seek_pending()                    # the last seek yet to land
eng.set_loop(start, end, rendered=False, faded=False); eng.clear_loop()
eng.loop_needs_prime(); eng.prime_loop()      # render a rendered loop; True if it rendered
eng.set_reverse(True); eng.set_speed(0.5)     # speed 0.25 to 4, pitch kept
eng.set_pins([(start, end), ...])             # ranges to keep cached (MixLab does not use it)
eng.state()       # State: position, playing, reverse, looping, ended, exhausted
```

`state()` is consistent with every call made before it.  Until the real-time
thread has applied the commands sent (it counts them), it reports what they
asked for, and the target of a seek until the playhead is there.  Then it
reports what the real-time thread does, including by itself: stopping at the
end of the project, running out of cached output when playing backward,
going forward when the mix changes.  MixLab keeps no copy of the transport
state.

## Effects and automation

```python
eng.set_effects(t, [{"kind": "gain", "params": [5.0]},
                    {"kind": "ladspa:sc4", "params": [...], "enabled": True,
                     "envelopes": [None, [(0.0, -12.0), (242.0, -6.0)], ...]}])  # [(index, why)] not loaded
eng.set_param(t, fx, p, value, envelope=None)   # value, and envelope [(seconds, value)] or None
eng.set_enabled(t, fx, False)
eng.param_value(t, fx, p, seconds)    # None if no such parameter
eng.master_missing()                  # the mix track's effects not loaded: [(index, why)]
eng.track_loudness(t, effects, start, end)    # LUFS of one track alone; None for silence
```

An effect's on/off (1 on; 0 off, its input through, as late as its latency;
in between, crossfading) is "on" and "on_envelope" in its dict, and
p = `mixengine.EFFECT_ON` in `set_param` and `param_value`.  Off, it runs
unheard, so that it does not give out what it held once back on.

An envelope send ([ENVELOPE_SEND_DESIGN.md](ENVELOPE_SEND_DESIGN.md)) has the
kind "envelope-send".  An effect that one moves has a number in its dict,
"id", its own whatever happens to the chain around it.  An envelope send has
one too, with "moves", what it moves: (id of the effect, its parameter,
factor, by ratio, min, max, together) for each.

- The movement is added to the parameter's value, multiplied by the factor,
  and kept from min to max.  A value set outside them is not moved.
- By ratio (a frequency), it is in octaves.
- Several movements of one parameter add up.  Those with the same "together",
  if not 0, count as one, the largest of them at each frame: the pieces of
  one track.  An envelope send that follows the wave always adds up.
- An id that no effect has moves nothing.  The indices follow by themselves
  when a chain changes.
- One which would move what feeds it is refused (RuntimeError), as a bus
  feeding itself.

A "send" with "sidechain", the id of an effect, in place of "bus" sends to
the sidechain input of that effect.  All that is said above of the id and of
loops goes for it too.

```python
eng.envelope_send(t, fx)              # (highest level heard since the last call, 0 to 1;
    # how much it moves by now), or None if it moves nothing there is
eng.move_stopped()                    # (node, effect) whose latency changed as it was moved,
    # and which is not moved any more, since the last call; or None
```

## Meters and counters

```python
eng.track_peaks(); eng.master_peaks(); eng.mix_peaks()   # linear, since the last call
eng.limiter_reduction_db()            # largest reduction since the last call (<= 0)
eng.clips(); eng.nonfinite(); eng.pauses()
eng.nonfinite_at()                    # (node, effect) of the last non-finite samples, or None
eng.xruns()                           # the main output's (cycles done late, gaps between cycles)
eng.errors()                          # decoding errors since the last call
eng.cache_stats()                     # (pages decoded, rows evicted, cache size in seconds)
eng.helped(); eng.rt_refused()        # tracks' blocks mixed by the helpers; their real-time refusals
eng.take_cycle_time()                 # longest output cycle since the last call (seconds)
eng.set_profiling(on)                 # time the real-time thread's work (off by default)
eng.profile()                         # {part: seconds} since last asked
```

The parts `profile()` gives:

- "callback": all of it.
- "commands", "latency" (following the latencies), "render".
- Within "render": "tracks" (its own share and waiting for the mixing
  threads'), "gave", "buses", "sum", "master".
- "track-work": all threads' time on tracks; "track-work-rt": the real-time
  thread's.
- "frames": the frames mixed.

## Export

```python
eng.export(path, start=None, end=None, progress=None, format="flac", bits=24,
           level=5, dither=False, mp3="320", opus=160, rate=None)
    # format "flac", "wav", "mp3" or "opus"; mp3 "V0".."V9" too; opus: kbit/s
    # rate: the file's, 8000 to 384000 Hz (None: the engine's; see ExportJob::at_rate)
    # None if cancelled, else {clipped, channels, loudness, true_peak, sample_peak, stems}
```

## Recording

See [RECORDING_DESIGN.md](RECORDING_DESIGN.md).

```python
eng.start_input(target, apart=False)  # a PipeWire node ("" the default), or None: a synthetic input
    # (push_input); apart: on its own clock, not in the outputs' group (see Clocks there)
eng.stop_input()
eng.record(path, mono=True)           # a take, FLAC or WAV by its name, placed where it is played
eng.stop_recording()                  # {path, start, frames, pauses, error}, or None if nothing was recorded
eng.recording_ended()                 # a take that ended by itself (with its "error" if a write failed), or None
eng.take_start()                      # where the take begins, seconds; None before it has
eng.input_levels()                    # (peak left, peak right, clipped, lost, recorded); None without an input
eng.input_latency()                   # seconds, as PipeWire reports it; None without a capture stream
eng.live_delay()                      # seconds the live tracks play behind the input
eng.set_input_offset(frames)          # added to where takes are placed (measured latency)
eng.push_input(left, right, first_ns) # frames for the synthetic input (tests)
```

## Catalog

Static methods (see [EFFECTS_DESIGN.md](EFFECTS_DESIGN.md)):

```python
Engine.effect_catalog(sample_rate=48000); Engine.describe_effect(kind, sample_rate=48000)
Engine.sidechain_channels(kind, sample_rate=48000)  # of its sidechain input, 0 without one
Engine.ladspa_plugins(); Engine.lv2_plugins()   # LADSPA labels, LV2 URIs found
Engine.clap_plugins()                           # CLAP plugin ids found
Engine.check_effect(kind, report, sample_rate=48000)  # report("STATUS KIND: details"), see Plugin checks
Engine.mp3_encoder()                            # LAME's version (MP3 export), None without it
Engine.opus_encoder()                           # libopusenc's version (Opus export), None without it
Engine.opus_decoder()                           # whether Opus files can be read (libopusfile)
Engine.effect_value_text(kind, index, value)    # a value as the plugin writes it (texts), else None
Engine.effect_text_value(kind, index, text)     # a text as the plugin reads it, else None
```
