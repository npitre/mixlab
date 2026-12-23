# Recommended Plugins for Vocals

The plugins below are suggestions, a few among many excellent ones:
MixLab works with almost any LADSPA, LV2 or CLAP plugin installed on
your computer, so use the ones you know and like.

Reverbs, compressors, equalizers and a limiter that are worth using on
voices, with what their authors and users say about them.  MixLab shows
no plugin windows: a plugin is set through its parameters only, so what
a plugin does only in its window (presets, file loading, meters) is
noted where it matters.  Each plugin is given with its MixLab effect id.

An example from a live show, on each vocal
track: a high-pass filter, SC4, then Zita-Rev1 with its mix switched
between songs and talks.

## Installing them

On Fedora, the plugins below, plus Calf's (a de-esser among them):

```bash
sudo dnf install ladspa-rev-plugins ladspa-swh-plugins lsp-plugins-lv2 \
    lv2-x42-plugins lv2-dragonfly-reverb lv2-calf-plugins
```

On Debian or Raspberry Pi OS:

```bash
sudo apt install rev-plugins swh-plugins lsp-plugins-lv2 \
    x42-plugins dragonfly-reverb-lv2 calf-plugins
```

CLAP plugins: LSP's (the same plugins as their LV2 versions) and Zam's
(compressors, gates, equalizers, a maximizer, a reverb...).  On Fedora:

```bash
sudo dnf install lsp-plugins-clap clap-zam-plugins
```

On Debian or Raspberry Pi OS (zam-plugins has the CLAP, LV2 and LADSPA
versions together):

```bash
sudo apt install lsp-plugins-clap zam-plugins
```

Other distributions package them under similar names.  Then run
`mixlab-check-plugins` (or `tools/check-plugins.sh` if MixLab is not
installed).  It tries every installed plugin, so that MixLab does not
offer the broken ones; this takes under a minute on a machine of 16
threads.
Run it again after installing other plugins.

## Reverb

### Zita-Rev1: `ladspa:zita-reverb`

By Fons Adriaensen, a reworked version of the reverb he wrote for the
Aeolus organ.  In his words, "its character is more 'hall' than 'plate',
but it can be used on a wide variety of instruments or voices".  The
early reflections differ for the left and right inputs, but it is not a
room simulator.  zthmusic calls it "just unmatched when it comes to
reverbs that I have tried".

Parameters: pre-delay (0.02 to 0.1 s, on the wet signal), reverb time
(RT60, 1 to 8 s) at low and mid frequencies with the crossover between
them, high-frequency damping (the frequency where the reverb time is
half the mid value), two parametric EQ sections on the wet signal, and
the dry/wet mix.

The EQ and the mix are smoothed and can be automated freely.  The
others are not: changing them while playing "may (but usually don't)"
cause clicks.

`lv2:https://chrisarndt.de/plugins/dfzitarev1` is an LV2 port of the
same reverb by Christopher Arndt, with an output level added (Fedora
package: lv2-dfzitarev1).  Its dry/wet mix goes from -1 (fully wet) to
+1 (fully dry); its defaults are an even mix (0) at -20 dB.

### Dragonfly Hall, Room and Plate

By Michael Willis, built on algorithms from Freeverb3:

- Hall (`lv2:https://github.com/michaelwillis/dragonfly-reverb`):
  "primarily intended for use as a concert hall reverb".  Moorer's early
  reflection model and a modified Zita feedback-delay network.
- Room (`lv2:urn:dragonfly:room`): Moorer's early reflections and Jon
  Dattorro's Progenitor reverb; its presets are mostly rooms.
- Plate (`lv2:urn:dragonfly:plate`): stereo in and out, with three
  plate algorithms (Algorithm parameter): Simple (a thin plate derived
  from CCRMA's NRev, sparse tail), Nested (a thick plate, dense tail, no
  early reflections) and Tank (Dattorro's plate).

Users on KVR rate them 5 out of 5: "Out performs commercial reverb
plugins costing over 100€.  You could put the Lexicon logo on these and
no-one would bat an eye"; "Many free VST-plugins for reverberation
sound too synthetic.  This one does not."

Hall and Room have separate levels for the dry signal, the early
reflections and the late reverb (Plate: dry and wet).  The presets are
in the plugins' window only: in MixLab, set the parameters by hand.  The
manuals explain each one (size, decay, diffusion, damping, modulation).

## Compressor

### SC4: `ladspa:sc4` (stereo), `ladspa:sc4m` (mono)

By Steve Harris (SWH plugins).  Its envelope follower blends RMS and
peak detection: "RMS is generally better for subtle, musical compression
and peak is better for heavier, fast compression and percussion".  Soft
knee, makeup gain; the stereo version compresses both channels together
from the louder one.  zthmusic's LADSPA compressor of choice: "It has
everything you need".  `ladspa:sc4` takes two channels and makes a mono
track stereo; `ladspa:sc4m` keeps it mono.

Vocal settings in a live show: RMS (0), attack 2 ms, release 60 ms,
threshold -35 dB, ratio 12, knee 1 dB, makeup 18 dB: heavy compression.

### LSP Compressor: `lv2:http://lsp-plug.in/plugins/lv2/compressor_mono` (and `_stereo`)

By Vladimir Sadovnikov (Linux Studio Plugins).  Much more control than
SC4:

- downward, upward and boosting compression;
- a high-pass filter on the detection signal, so that low-frequency
  rumble and plosives do not drive the compression;
- peak, RMS, low-pass or moving-average detection, lookahead, hold;
- feed-forward or feed-back detection;
- dry and wet levels for parallel compression;
- a release threshold, relative to the attack threshold: where the
  release starts.

A quarter of its parameters only control its window's graphs
(visibility, pause, clear) and do nothing to the sound.  Lookahead
delays the track (see Latency below).

## Equalizer

### x42-eq: `lv2:http://gareus.org/oss/lv2/fil4#mono` (and `#stereo`)

By Robin Gareus, a development of Fons Adriaensen's parametric
equalizer, the one zthmusic says is "everything you reasonably need from
a parametric equalizer".  Four parametric bands, low and high shelves,
high-pass and low-pass filters.  "Designed to match equivalent analog
gain with zero latency and no phase-shift when approaching the Nyquist
frequency."  "All switches and controls are internally smoothed": safe
to automate.

### LSP Parametric Equalizer: `lv2:http://lsp-plug.in/plugins/lv2/para_equalizer_x8_mono` (and `_stereo`)

By Vladimir Sadovnikov (Linux Studio Plugins), in the same package as
the LSP Compressor.  Eight bands (x16 and x32 versions have more), each
off or one of a dozen kinds: bell, high and low shelves, high-pass and
low-pass, notch, resonance and others.  Each band also has:

- its frequency, gain and quality factor (Q);
- a filter mode, RLC, BWC, LRX or APO, which changes the curve's shape
  (APO's are designed directly rather than modelled on analog
  circuits);
- a slope, x1 to x4, for the steep filters: down to -48 dB per octave,
  -96 with LRX;
- solo and mute, to listen to one band alone or without it.

The equalizer mode applies to all bands.  IIR, the default, "does not
add noticeable latency".  The linear-phase modes (FIR, FFT and SPM) keep
the phase intact but "add noticeable latency": MixLab compensates it
(see Latency below).

Its gains are factors (1 for 0 dB), which MixLab shows, steps (by
0.5 dB) and takes in dB, as for every Linux Studio Plugins gain.  About
a fifth of its parameters only control its window (graph colours, zoom,
spectrum analysis, band inspection) and do nothing to the sound.

Settings in a live show: a kick drum +4 dB at 60 Hz (bell, Q 1); drum
overheads +8 dB above 7 kHz (high shelf, APO, Q 0.7); a bass guitar
+4 dB above 700 Hz (high shelf); on the mix track, +2.7 dB below 156 Hz
and -2.6 dB around 450 Hz.

## Limiter

### x42-limiter: `lv2:http://gareus.org/oss/lv2/dpl#mono` (and `#stereo`)

By Robin Gareus, based on Fons Adriaensen's DPL-1: a look-ahead peak
limiter that lets no sample above the threshold through.  A true-peak
mode catches the peaks between samples.  Short release times can be
used even on strong low frequencies: the hold time is then extended
automatically so the limiter does not distort them.  Latency 1.3 ms (64
samples at 48 kHz).  MixLab's master output already has a limiter (a
true-peak one, at -1 dBTP by default), and the same limiter can be added
to any track (the builtin Track limiter); this one is an alternative, with
its own settings.

## Pitch correction

### x42-Autotune: `lv2:http://gareus.org/oss/lv2/fat1`

By Robin Gareus, "an auto-tuner based on Fons Adriaensen's zita-at1":
it moves the voice to the nearest note among those switched on, the
twelve notes C to B (all on by default).  "It works by resampling and
looping the signal and does not include formant correction", and "it
should be used to correct small errors only and not to really
transpose a song".  Its plugin window is not needed: the notes are
parameters, on or off.

- Correction: "how much of the estimated pitch error gets corrected".
  "Full correction may remove expression or vibrato."
- Filter: "the amount of smoothing on the pitch correction while the
  current note does not change".
- Bias: "some preference for the current note", which lets it go off
  tune more before it changes note.
- Offset: up to two semitones up or down, added to the correction;
  "with the Correction control set to zero the result is a constant
  pitch change".
- Mode: Auto (the default) uses the notes switched on unless MIDI notes
  come in; MixLab sends none.

Settings in a live show: the corrector on each singer's track with
Correction at 0, switched on with the song's scale for a few seconds at
a time where a note goes off (see the lesson
[Fixing a few seconds](howto/19-fixing.md)); in one passage, gentler,
Correction 0.5 and Filter 0.4.  A second one, renamed "Pitch shift",
kept at Correction 0 and moved by its Offset only: +0.25 semitones for
a song where a singer was a little flat.

## Latency

A plugin that delays its track (a lookahead compressor or limiter: 1.3 ms
for x42-limiter; the LSP equalizer in a linear-phase mode) is compensated on any track: the track stays in time
with the others, which matters when another microphone picks up the same
voice.

## Sources

- Fons Adriaensen, [REV1 quick guide](https://kokkinizita.linuxaudio.org/linuxaudio/zita-rev1-doc/quickguide.html)
- Michael Willis, [Dragonfly Reverb manuals](https://michaelwillis.github.io/dragonfly-reverb/manuals.html)
  and [source](https://github.com/michaelwillis/dragonfly-reverb)
- [Dragonfly Reverb reviews on KVR](https://www.kvraudio.com/product/dragonfly-reverb-by-dragonfly-reverb/reviews)
- Steve Harris, [SC4 source and documentation](https://github.com/swh/ladspa/blob/master/sc4_1882.xml)
- [LSP Compressor manual](https://lsp-plug.in/?page=manuals&section=compressor_mono)
- [LSP Parametric Equalizer manual](https://lsp-plug.in/?page=manuals&section=para_equalizer_x8_mono)
- Robin Gareus, [x42-eq](https://x42-plugins.com/x42/x42-eq),
  [x42-limiter](https://x42-plugins.com/x42/x42-limiter) and
  [x42-autotune](https://x42-plugins.com/x42/x42-autotune)
- zthmusic, [LADSPA plugins for mixing](https://linuxaudio.github.io/libremusicproduction/html/articles/ladspa-plugins-mixing-my-favorite-basic-plugins-zthmusic.html)
  and [LV2 plugins for mixing](https://linuxaudio.github.io/libremusicproduction/html/articles/lv2-plugins-mixing-my-favorite-basic-plugins-zthmusic.html)
  (2013-2014)
