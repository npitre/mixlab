// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Python module `mixengine` (built with --features python)
//!
//! Times are in seconds, gains in dB, pans 0-100 (0 left, 50 centre).

use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::atomic::Ordering;

use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;

use crate::effects::{self, EffectSpec};
use crate::engine::{self, Engine, TrackSpec};
use crate::envelope::Envelope;
use crate::error::Error;
use crate::mixer::{LoopKind, Status};

fn err(e: Error) -> PyErr {
    PyRuntimeError::new_err(e.0)
}

/// The transport at one moment (Engine.state())
#[pyclass(name = "State", frozen, get_all)]
struct PyState {
    /// Playhead in seconds (the target of a seek still under way)
    position: f64,
    playing: bool,
    /// Playing backward
    reverse: bool,
    looping: bool,
    /// Playback stopped at the end of the project
    ended: bool,
    /// Playing backward stopped: nothing cached before the playhead (or
    /// the start reached)
    exhausted: bool,
}

#[pymethods]
impl PyState {
    fn __repr__(&self) -> String {
        format!("State(position={:.3}, playing={}, reverse={}, looping={}, ended={}, \
                 exhausted={})", self.position, self.playing, self.reverse, self.looping,
                self.ended, self.exhausted)
    }
}

#[pyclass(name = "Engine")]
struct PyEngine {
    engine: Mutex<Engine>,
    rate: u32,
}

impl PyEngine {
    /// The engine; a panic in an earlier call (a bug) does not make it
    /// unusable for good
    fn lock(&self) -> std::sync::MutexGuard<'_, Engine> {
        self.engine.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn with<T>(&self, f: impl FnOnce(&mut Engine) -> crate::error::Result<T>) -> PyResult<T> {
        let mut e = self.lock();
        f(&mut e).map_err(err)
    }

    fn status(&self) -> Option<std::sync::Arc<Status>> {
        self.lock().status()
    }

    fn frames(&self, seconds: f64) -> u64 {
        engine::frames(seconds, self.rate)
    }

    fn envelope(&self, points: Option<Vec<(f64, f32)>>) -> Option<Envelope> {
        points.and_then(|p| Envelope::from_seconds(&p, self.rate))
    }

    /// An effect from a dict: kind, params, enabled (default true),
    /// envelopes (per parameter: None or [(seconds, value), ...])
    fn effect(&self, d: &Bound<'_, pyo3::types::PyDict>) -> PyResult<EffectSpec> {
        let kind: String = d.get_item("kind")?
            .ok_or_else(|| PyRuntimeError::new_err("effect without kind"))?.extract()?;
        let params: Vec<f32> = match d.get_item("params")? {
            Some(p) => p.extract()?,
            None => Vec::new(),
        };
        let enabled: bool = match d.get_item("enabled")? {
            Some(e) => e.extract()?,
            None => true,
        };
        let envelopes: Vec<Option<Vec<(f64, f32)>>> = match d.get_item("envelopes")? {
            Some(e) => e.extract()?,
            None => Vec::new(),
        };
        let bus: Option<usize> = match d.get_item("bus")? {
            Some(b) => b.extract()?,
            None => None,
        };
        let on: f32 = match d.get_item("on")? {
            Some(v) => v.extract()?,
            None => 1.0,
        };
        let on_envelope: Option<Vec<(f64, f32)>> = match d.get_item("on_envelope")? {
            Some(e) => e.extract()?,
            None => None,
        };
        // An envelope send's targets: (effect id, parameter, factor, by
        // ratio, min, max, together), see effects::MoveSpec
        let id: u64 = match d.get_item("id")? { Some(v) => v.extract()?, None => 0 };
        let moves: Vec<(u64, usize, f32, bool, f32, f32, u64)> = match d.get_item("moves")? {
            Some(m) => m.extract()?,
            None => Vec::new(),
        };
        // A send's sidechain input: the id of its effect
        let sidechain: Option<u64> = match d.get_item("sidechain")? {
            Some(v) => v.extract()?,
            None => None,
        };
        Ok(EffectSpec {
            id,
            moves: moves.into_iter()
                .map(|(effect, param, factor, log, min, max, together)| {
                    effects::MoveSpec { effect, param, factor, log, min, max, together }
                })
                .chain(sidechain.into_iter().flat_map(effects::MoveSpec::sidechain))
                .collect(),
            kind,
            params,
            enabled,
            envelopes: envelopes.into_iter().map(|p| self.envelope(p)).collect(),
            bus,
            on,
            on_envelope: self.envelope(on_envelope),
            // (the engine's to say)
            moved: false, reading: Default::default(),
        })
    }

    fn take_dict(&self, py: Python<'_>, t: crate::record::Take) -> PyResult<Py<PyAny>> {
        let d = pyo3::types::PyDict::new(py);
        d.set_item("path", t.path)?;
        d.set_item("start", (t.start as i64 + t.shift) as f64 / self.rate as f64)?;
        d.set_item("frames", t.frames)?;
        // (each pause: where, seconds; how long, seconds)
        let rate = self.rate as f64;
        let pauses: Vec<(f64, f64)> = t.pauses.iter()
            .map(|&(at, n)| (at as f64 / rate, n as f64 / rate)).collect();
        d.set_item("pauses", pauses)?;
        // (why it ended early, if it did: a write failed)
        d.set_item("error", t.error)?;
        Ok(d.into_any().unbind())
    }

    /// Buses from dicts: "effects", "mute", "output" (see set_buses)
    fn bus_specs(&self, buses: &[Bound<'_, pyo3::types::PyDict>]) -> PyResult<Vec<engine::BusSpec>> {
        let mut specs = Vec::new();
        for d in buses {
            let effects = match d.get_item("effects")? {
                Some(fx) => self.effects(&fx.extract::<Vec<Bound<'_, pyo3::types::PyDict>>>()?)?,
                None => Vec::new(),
            };
            let mute = match d.get_item("mute")? { Some(m) => m.extract()?, None => false };
            let output = match d.get_item("output")? {
                Some(o) => output_of(&o)?,
                None => engine::Output::Master,
            };
            specs.push(engine::BusSpec { effects, mute, output });
        }
        Ok(specs)
    }

    fn effects(&self, list: &[Bound<'_, pyo3::types::PyDict>]) -> PyResult<Vec<EffectSpec>> {
        list.iter().map(|d| self.effect(d)).collect()
    }
}

/// An output as Python gives it: None (the master mix), a bus's index,
/// ("device", node: "" the system default), ("stem", name) or "nowhere"
fn output_of(o: &Bound<'_, PyAny>) -> PyResult<engine::Output> {
    if o.is_none() {
        return Ok(engine::Output::Master);
    }
    if let Ok(b) = o.extract::<usize>() {
        return Ok(engine::Output::Bus(b));
    }
    if o.extract::<String>().is_ok_and(|s| s == "nowhere") {
        return Ok(engine::Output::Nowhere);
    }
    match o.extract::<(String, String)>() {
        Ok((kind, name)) if kind == "device" => Ok(engine::Output::Device(name)),
        Ok((kind, name)) if kind == "stem" => Ok(engine::Output::Stem(name)),
        _ => Err(pyo3::exceptions::PyValueError::new_err(
            "an output is None, a bus's index, (\"device\", node), (\"stem\", name) or \
             \"nowhere\"")),
    }
}

/// {name, default, min, max (None when unbounded), kind ("continuous",
/// "toggle", "integer", "choice"), logarithmic, unit (or None), choices:
/// [(value, label), ...], texts (the plugin writes and reads its values:
/// effect_value_text, effect_text_value)}
fn param_dict(py: Python<'_>, p: &effects::ParamInfo) -> PyResult<Py<PyAny>> {
    let d = pyo3::types::PyDict::new(py);
    d.set_item("name", &p.name)?;
    d.set_item("default", p.default)?;
    d.set_item("min", (p.min > f32::MIN).then_some(p.min))?;
    d.set_item("max", (p.max < f32::MAX).then_some(p.max))?;
    d.set_item("kind", match p.kind {
        effects::ParamKind::Continuous => "continuous",
        effects::ParamKind::Toggle => "toggle",
        effects::ParamKind::Integer => "integer",
        effects::ParamKind::Choice => "choice",
    })?;
    d.set_item("logarithmic", p.logarithmic)?;
    d.set_item("unit", &p.unit)?;
    d.set_item("choices", p.choices.clone())?;
    d.set_item("texts", p.texts)?;
    Ok(d.into_any().unbind())
}

#[pymethods]
impl PyEngine {
    #[new]
    /// reverse_mb: output cache for playing backward
    #[pyo3(signature = (sample_rate=48000, cache_mb=1024, readahead=2.0, workers=0, reverse_mb=256))]
    fn new(sample_rate: u32, cache_mb: usize, readahead: f64, workers: usize, reverse_mb: usize)
           -> PyResult<Self> {
        // (a rate of 0 made filters of NaN and a resampler of no frames)
        if !(8000..=384000).contains(&sample_rate) {
            return Err(pyo3::exceptions::PyValueError::new_err(format!(
                "sample rate {sample_rate} Hz: 8000 to 384000")));
        }
        let mut engine = Engine::new(sample_rate, cache_mb << 20, readahead, workers);
        engine.set_out_cache(reverse_mb << 20);
        Ok(PyEngine {
            engine: Mutex::new(engine),
            rate: sample_rate,
        })
    }

    #[getter]
    fn sample_rate(&self) -> u32 {
        self.rate
    }

    /// Replace the tracks (rebuilds everything; keeps position, loop and
    /// play state).  effects: per track, a list of effect dicts (see
    /// set_effects); mutes: per track; offsets: per track, frames the
    /// file is shifted by (positive: it starts that late; negative: its
    /// start is dropped); outputs: per track, where it goes (see
    /// set_output); buses: the buses as well, as
    /// set_buses takes them (one rebuild; None: those the engine has);
    /// live: per track, whether it is live (monitoring: what the input
    /// gets instead of a file, its path unused; see TrackSpec::live);
    /// windows, ends: per track, where it is heard at all, and where its
    /// length ends (see TrackSpec::window, TrackSpec::ends).
    /// Returns one dict per track: path, channels, seconds, file_rate,
    /// missing (see set_effects).
    #[pyo3(signature = (paths, effects=None, mutes=None, offsets=None, outputs=None, buses=None,
                        live=None, windows=None, ends=None))]
    #[allow(clippy::too_many_arguments)]
    fn set_tracks(&self, py: Python<'_>, paths: Vec<PathBuf>,
                  effects: Option<Vec<Vec<Bound<'_, pyo3::types::PyDict>>>>,
                  mutes: Option<Vec<bool>>, offsets: Option<Vec<i64>>,
                  outputs: Option<Vec<Bound<'_, PyAny>>>,
                  buses: Option<Vec<Bound<'_, pyo3::types::PyDict>>>,
                  live: Option<Vec<bool>>, windows: Option<Vec<Option<(u64, u64)>>>,
                  ends: Option<Vec<Option<u64>>>)
                  -> PyResult<Vec<Py<PyAny>>> {
        let mut specs = Vec::new();
        for (i, p) in paths.iter().enumerate() {
            let mut spec = TrackSpec::new(p.clone());
            spec.live = live.as_ref().and_then(|l| l.get(i).copied()).unwrap_or(false);
            if let Some(fx) = effects.as_ref().and_then(|e| e.get(i)) {
                spec.effects = self.effects(fx)?;
            }
            spec.mute = mutes.as_ref().and_then(|m| m.get(i).copied()).unwrap_or(false);
            spec.offset = offsets.as_ref().and_then(|o| o.get(i).copied()).unwrap_or(0);
            spec.window = windows.as_ref().and_then(|w| w.get(i).copied()).flatten();
            spec.ends = ends.as_ref().and_then(|e| e.get(i).copied()).flatten();
            if let Some(o) = outputs.as_ref().and_then(|o| o.get(i)) {
                spec.output = output_of(o)?;
            }
            specs.push(spec);
        }
        let buses = match buses {
            Some(b) => Some(self.bus_specs(&b)?),
            None => None,
        };
        let tracks = py.detach(|| self.with(|e| match buses {
            Some(b) => e.set_tracks_and_buses(&specs, b),
            None => e.set_tracks(&specs),
        }))?;
        tracks.iter().map(|t| {
            let d = pyo3::types::PyDict::new(py);
            d.set_item("path", t.spec.path.clone())?;
            d.set_item("channels", t.channels)?;
            d.set_item("seconds", t.frames as f64 / self.rate as f64)?;
            d.set_item("file_rate", t.file_rate)?;
            d.set_item("file_seconds", t.file_frames as f64 / t.file_rate as f64)?;
            d.set_item("missing", t.missing.clone())?;
            Ok(d.into_any().unbind())
        }).collect()
    }

    /// Replace the buses: tracks without a file, what goes to them summed
    /// (stereo), then their effects (see docs/technical/ROUTING_DESIGN.md).  Each a
    /// dict: "effects" (as set_effects takes them), "mute", "output"
    /// (where it goes, see set_output).  To the effect, parameter and
    /// mute calls, bus b is track number (number of tracks + b).
    /// Rebuilds everything when there are tracks, as set_tracks.  Refused
    /// (RuntimeError) if a bus would feed itself, or a device or a stem
    /// would have two sources.  Returns per bus its
    /// effects that could not be loaded.
    fn set_buses(&self, py: Python<'_>, buses: Vec<Bound<'_, pyo3::types::PyDict>>)
                 -> PyResult<Vec<Vec<(usize, String)>>> {
        let specs = self.bus_specs(&buses)?;
        let buses = py.detach(|| self.with(|e| e.set_buses(specs)))?;
        Ok(buses.into_iter().map(|b| b.missing).collect())
    }

    /// The devices gone to (see set_output), each one's
    /// node and its feed's counts: (node, times it ran dry, frames
    /// dropped)
    fn outsides(&self) -> Vec<(String, u64, u64)> {
        use std::sync::atomic::Ordering;
        self.lock().outsides().iter()
            .map(|(n, f)| (n.clone(), f.dry.load(Ordering::Relaxed),
                           f.dropped.load(Ordering::Relaxed)))
            .collect()
    }

    /// Start again the device streams that did not run since the last
    /// call (a device named, not there then, perhaps plugged in since:
    /// see Engine::revive_outputs); their devices.  MixLab calls it when
    /// PipeWire announces a device waited for.
    fn revive_outputs(&self) -> Vec<String> {
        self.lock().revive_outputs()
    }

    /// Start again the device streams playing to these devices, whether
    /// they ran or not (see Engine::restart_outputs): devices plugged in
    /// again.  The devices started again.
    fn restart_outputs(&self, names: Vec<String>) -> Vec<String> {
        self.lock().restart_outputs(&names)
    }

    /// Take an input to record from (see docs/technical/RECORDING_DESIGN.md): a
    /// PipeWire node (a source, or "<sink>.monitor"; "" the default), or
    /// None for a synthetic one (push_input).  apart: on its own clock,
    /// not the outputs' (see Engine::start_input_apart)
    #[pyo3(signature = (target=None, apart=false))]
    fn start_input(&self, target: Option<&str>, apart: bool) -> PyResult<()> {
        self.with(|e| if apart { e.start_input_apart(target) } else { e.start_input(target) })
    }

    fn stop_input(&self) {
        self.lock().stop_input();
    }

    /// Record a take of the input (24 bits; mono: its first channel),
    /// placed where it is played: a FLAC file, or WAV if the name says
    /// .wav
    #[pyo3(signature = (path, mono=true))]
    fn record(&self, path: PathBuf, mono: bool) -> PyResult<()> {
        self.with(|e| e.record(&path, mono))
    }

    /// End the take: {"path", "start" (seconds), "frames", "pauses" (the
    /// playback's pauses it went on through: (where, how long), seconds)},
    /// None if nothing was recorded
    fn stop_recording(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let take = self.with(|e| e.stop_recording())?;
        take.map(|t| self.take_dict(py, t)).transpose()
    }

    /// A take that ended by itself (the playback stopped or jumped, or a
    /// write failed: its "error"), as
    /// stop_recording gives it; None if none
    fn recording_ended(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        let ended = self.lock().recording_ended();
        match ended {
            None => Ok(None),
            Some(r) => r.map_err(err)?.map(|t| self.take_dict(py, t)).transpose(),
        }
    }

    /// Where the take being recorded begins, seconds (the project
    /// position of its first frame); None before it has begun, or without
    /// a take
    fn take_start(&self) -> Option<f64> {
        use std::sync::atomic::Ordering;
        let st = self.lock().input_status()?;
        match st.take_start.load(Ordering::Relaxed) {
            0 => None,
            p => Some((p - 1) as f64 / self.rate as f64),
        }
    }

    /// The input's peaks since last asked (left, right), frames clipped,
    /// frames lost, frames recorded in the take; None without an input
    fn input_levels(&self) -> Option<(f32, f32, u64, u64, u64)> {
        use std::sync::atomic::Ordering;
        let st = self.lock().input_status()?;
        let peak = |i: usize| f32::from_bits(st.peaks[i].swap(0, Ordering::Relaxed));
        Some((peak(0), peak(1), st.clips.load(Ordering::Relaxed), st.lost.load(Ordering::Relaxed),
              st.recorded.load(Ordering::Relaxed)))
    }

    /// Frames the synthetic input gets (see start_input(None)), the first
    /// one entering it at `first_ns` (time.monotonic_ns())
    fn push_input(&self, left: Vec<f32>, right: Vec<f32>, first_ns: u64) -> PyResult<()> {
        self.with(|e| e.push_input(&left, &right, first_ns))
    }

    /// Frames added to where a take is placed (see Engine::set_input_offset)
    fn set_input_offset(&self, frames: i64) {
        self.lock().set_input_offset(frames);
    }

    /// Per bus, its effects that could not be loaded (see set_effects)
    fn bus_missing(&self) -> Vec<Vec<(usize, String)>> {
        self.lock().buses().into_iter().map(|b| b.missing).collect()
    }

    /// Where a track or bus (number of tracks + its index) goes: None
    /// the master mix, a bus's index, ("device", node) a device of its
    /// own (a PipeWire node; "": the system default), ("stem", name) a
    /// stem (a file of its own when exporting).  A device or a stem has
    /// one source at most (a bus gathers them).  Refused (RuntimeError)
    /// if a bus would feed itself or a device or a stem have two sources.
    fn set_output(&self, py: Python<'_>, node: usize, output: Bound<'_, PyAny>) -> PyResult<()> {
        let output = output_of(&output)?;
        py.detach(|| self.with(|e| e.set_output(node, output)))
    }

    /// Project length in seconds
    fn length(&self) -> f64 {
        self.lock().frames() as f64 / self.rate as f64
    }

    /// Start the output: a PipeWire stream playing to `target` (a node
    /// name; "": PipeWire's default), or silent (None: the mix runs at
    /// the same pace, heard at once, no PipeWire stream at all: no
    /// device of its own plays either).  linked=False: a PipeWire stream
    /// linked to nothing, the master mix heard nowhere while the devices
    /// of their own play, in time (target ignored).
    #[pyo3(signature = (name="mixlab", target=None, linked=true))]
    fn start_output(&self, name: &str, target: Option<&str>, linked: bool) -> PyResult<()> {
        if !linked {
            return self.with(|e| e.start_unlinked_output(name));
        }
        self.with(|e| e.start_output(name, target))
    }

    fn stop_output(&self) -> PyResult<()> {
        self.with(|e| e.stop_output())
    }

    fn output_running(&self) -> bool {
        self.lock().output_running()
    }

    /// Whether the output started was taken down since, by PipeWire
    /// stopping (not by stop_output): nothing moves any more
    fn output_lost(&self) -> bool {
        self.lock().output_lost()
    }

    /// Seconds from the start of an audio cycle until its first frame
    /// is heard, as PipeWire last measured it (None: no output)
    fn output_latency(&self) -> Option<f64> {
        self.lock().output_latency().map(|f| f as f64 / self.rate as f64)
    }

    /// The input's latency as PipeWire reports it (seconds), None without
    /// a capture stream
    fn input_latency(&self) -> Option<f64> {
        self.lock().input_latency().map(|f| f as f64 / self.rate as f64)
    }

    /// How far behind the input the live tracks play it (seconds; see
    /// Engine::live_delay)
    fn live_delay(&self) -> f64 {
        self.lock().live_delay() as f64 / self.rate as f64
    }

    /// The cycle the streams ask PipeWire for (frames), for those started
    /// from now on (see Engine::set_stream_frames)
    fn set_stream_frames(&self, frames: u32) {
        self.lock().set_stream_frames(frames)
    }

    fn play(&self) -> PyResult<()> {
        self.with(|e| e.play())
    }

    fn stop(&self) -> PyResult<()> {
        self.with(|e| e.stop())
    }

    /// Whether the last seek has yet to land (the old position playing
    /// on meanwhile)
    fn seek_pending(&self) -> bool {
        self.lock().seek_pending()
    }

    fn seek(&self, seconds: f64) -> PyResult<()> {
        let f = self.frames(seconds);
        self.with(|e| e.seek(f))
    }

    /// Loop [start, end).  rendered: the loop plays from a rendering of
    /// it, in both directions, every pass as when playing through; it is
    /// silent until prime_loop() rendered it, and again after any change
    /// to the mix until rendered again (see loop_needs_prime)
    /// faded (not rendered): the mixer plays it, its wrap faded out and in
    /// as a seek (no click; changes to the mix are heard at once)
    #[pyo3(signature = (start, end, rendered=false, faded=false))]
    fn set_loop(&self, start: f64, end: f64, rendered: bool, faded: bool) -> PyResult<()> {
        let r = (self.frames(start), self.frames(end));
        let kind = match (rendered, faded) {
            (true, _) => LoopKind::Rendered,
            (false, true) => LoopKind::Faded,
            (false, false) => LoopKind::Exact,
        };
        self.with(|e| e.set_loop(Some(r), kind))
    }

    fn clear_loop(&self) -> PyResult<()> {
        self.with(|e| e.set_loop(None, LoopKind::Exact))
    }

    /// Time ranges [(start, end), ...] to keep cached
    fn set_pins(&self, pins: Vec<(f64, f64)>) -> PyResult<()> {
        let pins = pins.into_iter().map(|(a, b)| (self.frames(a), self.frames(b))).collect();
        self.with(|e| e.set_pins(pins))
    }

    /// Replace a track's effects: a list of dicts with "kind" ("gain",
    /// "pan", "lowpass", "highpass", "clip", "ladspa:LABEL", "lv2:URI"),
    /// "params", optional "enabled" and "envelopes" (per parameter, None
    /// or a list of (seconds, value) points).  Effects that cannot be
    /// loaded keep their place and pass the audio through: returns them,
    /// [(index, why), ...].
    fn set_effects(&self, py: Python<'_>, track: usize,
                   effects: Vec<Bound<'_, pyo3::types::PyDict>>)
                   -> PyResult<Vec<(usize, String)>> {
        let specs = self.effects(&effects)?;
        // Plugins load meanwhile (some take a while): without the GIL
        py.detach(|| self.with(|e| e.set_effects(track, specs)))
    }

    /// The loudness (LUFS) of one track alone over [start, end) seconds
    /// with these effects (as set_effects takes them), rendered as an
    /// export does; None for silence.  Runs without the GIL or the engine.
    fn track_loudness(&self, py: Python<'_>, track: usize,
                      effects: Vec<Bound<'_, pyo3::types::PyDict>>, start: f64, end: f64)
                      -> PyResult<Option<f64>> {
        let specs = self.effects(&effects)?;
        let job = self.with(|e| e.track_job(track, specs, (self.frames(start), self.frames(end))))?;
        py.detach(|| job.loudness()).map_err(err)
    }

    /// The mix track's effects that could not be loaded: [(index, why)]
    fn master_missing(&self) -> PyResult<Vec<(usize, String)>> {
        self.with(|e| Ok(e.master_missing()))
    }

    /// Set a parameter: its value, and the envelope it follows
    /// ([(seconds, value), ...]) or None to keep to the value
    #[pyo3(signature = (track, effect, param, value, envelope=None))]
    fn set_param(&self, py: Python<'_>, track: usize, effect: usize, param: usize, value: f32,
                 envelope: Option<Vec<(f64, f32)>>) -> PyResult<()> {
        let env = self.envelope(envelope);
        // A pan change may rebuild the chain (plugins reloaded)
        py.detach(|| self.with(|e| {
            e.set_param(track, effect, param, value)?;
            e.set_envelope(track, effect, param, env)
        }))
    }

    /// A parameter's value at a time (its envelope's, else its value);
    /// None if there is no such parameter
    fn param_value(&self, track: usize, effect: usize, param: usize, seconds: f64) -> Option<f32> {
        let f = self.frames(seconds);
        self.lock().param_value(track, effect, param, f)
    }

    fn set_enabled(&self, py: Python<'_>, track: usize, effect: usize, enabled: bool)
                   -> PyResult<()> {
        py.detach(|| self.with(|e| e.set_enabled(track, effect, enabled)))
    }

    /// Parameters of an effect kind: [{name, default, min, max, kind,
    /// logarithmic, unit, choices}, ...] (see param_dict)
    #[staticmethod]
    #[pyo3(signature = (kind, sample_rate=48000))]
    fn describe_effect(py: Python<'_>, kind: &str, sample_rate: u32) -> PyResult<Vec<Py<PyAny>>> {
        let params = effects::describe(kind, sample_rate).map_err(err)?;
        params.iter().map(|p| param_dict(py, p)).collect()
    }

    /// The channels of an effect's sidechain input: 0 if it has none
    #[staticmethod]
    #[pyo3(signature = (kind, sample_rate=48000))]
    fn sidechain_channels(kind: &str, sample_rate: u32) -> usize {
        effects::sidechain_channels(kind, sample_rate)
    }

    /// Check the effect `kind` for faults (see effects::check): report
    /// gets the result line, "STATUS KIND: details", before the effect is
    /// freed (a plugin crashing in its destructor is told apart that way).
    /// For a process of its own: a faulty plugin can crash or hang it.
    #[staticmethod]
    #[pyo3(signature = (kind, report, sample_rate=48000))]
    fn check_effect(py: Python<'_>, kind: &str, report: Py<PyAny>, sample_rate: u32)
        -> PyResult<()> {
        let mut result = Ok(());
        py.detach(|| effects::check::check(kind, sample_rate, |line| {
            result = Python::attach(|py| report.call1(py, (line,)).map(|_| ()));
        }));
        result
    }

    /// Every effect that can be used: [{kind, name, maker, category,
    /// audio_in, audio_out, sidechain, params: [...]}, ...] (builtins, then LADSPA,
    /// LV2 and CLAP plugins with audio ports and features this host
    /// supports).  Takes a few seconds for hundreds of plugins (runs
    /// without the GIL).
    #[staticmethod]
    #[pyo3(signature = (sample_rate=48000))]
    fn effect_catalog(py: Python<'_>, sample_rate: u32) -> PyResult<Vec<Py<PyAny>>> {
        let catalog = py.detach(|| effects::catalog(sample_rate));
        catalog.iter().map(|e| {
            let d = pyo3::types::PyDict::new(py);
            d.set_item("kind", &e.kind)?;
            d.set_item("name", &e.name)?;
            d.set_item("maker", &e.maker)?;
            d.set_item("category", &e.category)?;
            d.set_item("audio_in", e.audio_in)?;
            d.set_item("audio_out", e.audio_out)?;
            d.set_item("sidechain", e.sidechain)?;
            let params: PyResult<Vec<Py<PyAny>>> = e.params.iter().map(|p| param_dict(py, p))
                .collect();
            d.set_item("params", params?)?;
            Ok(d.into_any().unbind())
        }).collect()
    }

    /// LAME's version if MP3 export can be used (libmp3lame installed),
    /// else None
    #[staticmethod]
    fn mp3_encoder() -> Option<String> {
        crate::encode::mp3_encoder()
    }

    /// libopusenc's version if Opus export can be used (libopusenc
    /// installed), else None
    #[staticmethod]
    fn opus_encoder() -> Option<String> {
        crate::encode::opus_encoder()
    }

    /// Whether Opus files can be read (libopusfile installed)
    #[staticmethod]
    fn opus_decoder() -> bool {
        crate::source::opus_decoder()
    }

    /// Labels of the LADSPA plugins found
    #[staticmethod]
    fn ladspa_plugins() -> Vec<String> {
        effects::ladspa::labels()
    }

    /// URIs of the LV2 plugins found
    #[staticmethod]
    fn lv2_plugins() -> Vec<String> {
        effects::lv2::uris()
    }

    /// A parameter's value as the plugin writes it ("1.00 kHz"), for the
    /// parameters whose texts is true; None otherwise
    #[staticmethod]
    fn effect_value_text(kind: &str, index: usize, value: f64) -> Option<String> {
        effects::value_text(kind, index, value)
    }

    /// The value of a text as the plugin reads it, for the parameters
    /// whose texts is true; None if it cannot
    #[staticmethod]
    fn effect_text_value(kind: &str, index: usize, text: &str) -> Option<f64> {
        effects::text_value(kind, index, text)
    }

    /// Ids of the CLAP plugins found
    #[staticmethod]
    fn clap_plugins() -> Vec<String> {
        effects::clap::ids()
    }

    /// What an envelope send does (a track's, a bus's: number of tracks +
    /// its index): the highest level heard since last read (a peak, 0-1),
    /// how much it moves by now; None if it moves nothing there is
    fn envelope_send(&self, track: usize, effect: usize) -> Option<(f32, f32)> {
        self.lock().envelope_send(track, effect)
    }

    /// The effect (track, index) that envelope sends stopped moving since
    /// last read, if any: its latency changed with it
    fn move_stopped(&self) -> Option<(usize, usize)> {
        self.lock().move_stopped()
    }

    /// Mute a track or bus (number of tracks + its index)
    fn set_mute(&self, track: usize, mute: bool) -> PyResult<()> {
        self.with(|e| e.set_mute(track, mute))
    }

    /// Solo a track or bus (number of tracks + its index), None for no
    /// solo: every feed into the mix track is gated, and what the soloed
    /// one gives out goes to it directly (heard even when muted);
    /// SOLO_NOTHING: soloed, but nothing that is there (silence)
    fn set_solo(&self, node: Option<usize>) -> PyResult<()> {
        self.with(|e| e.set_solo(node))
    }

    /// The track or bus soloed (see set_solo)
    fn soloed(&self) -> Option<usize> {
        self.lock().solo()
    }

    /// Probe a node's chain (number of tracks + its index; MASTER: the mix
    /// track's) just before its effect `fx` (its effect count: its
    /// output), None to stop: what is there is heard instead of the mix
    /// (see Engine::set_probe)
    #[pyo3(signature = (node, fx=0))]
    fn set_probe(&self, node: Option<usize>, fx: usize) -> PyResult<()> {
        self.with(|e| e.set_probe(node.map(|n| (n, fx))))
    }

    /// The devices' own lags in frames: the main output's, then each output
    /// of its own's in their order (see Engine::set_lags)
    fn set_lags(&self, main: usize, outs: Vec<usize>) {
        self.lock().set_lags(main, outs)
    }

    /// The sound cards the outputs play on: the main one's (None: none),
    /// then by device those of the outputs of their own (see
    /// Engine::set_cards)
    fn set_cards(&self, py: Python<'_>, main: Option<u32>,
                 outs: std::collections::HashMap<String, u32>) {
        py.detach(|| self.lock().set_cards(main, outs))
    }

    /// Per output of its own: its device, how much later than the main
    /// output it plays beyond its lag, as its driver has it, and how much
    /// of that is made up for (seconds)
    fn outputs_late(&self) -> Vec<(String, f64, f64)> {
        let s = |f: i64| f as f64 / self.rate as f64;
        self.lock().outputs_late().into_iter().map(|(n, a, b)| (n, s(a), s(b))).collect()
    }

    /// The point probed, (node, fx), or None (see set_probe)
    fn probed(&self) -> Option<(usize, usize)> {
        self.lock().probe()
    }

    /// The transport now, consistent with every call made so far: what
    /// was asked until the audio thread gets to it, then what it does
    /// (including by itself: stopping at the end, going forward again)
    fn state(&self) -> PyState {
        let s = {
            let mut e = self.lock();
            e.flush_commands();
            e.state()
        };
        PyState { position: s.position as f64 / self.rate as f64, playing: s.playing,
                  reverse: s.reverse, looping: s.looping, ended: s.ended,
                  exhausted: s.exhausted }
    }

    /// Non-finite samples (NaN...) plugins produced so far, replaced with
    /// silence: a plugin misbehaves
    fn nonfinite(&self) -> u64 {
        self.status().map_or(0, |s| s.nonfinite.load(Ordering::Relaxed))
    }

    /// Where the last of them came from: (node, effect index), the node a
    /// track's index, the number of tracks + a bus's, or MASTER; None
    /// before any
    fn nonfinite_at(&self) -> Option<(usize, usize)> {
        self.status().and_then(|s| {
            crate::mixer::unpack_nonfinite_at(s.nonfinite_at.load(Ordering::Relaxed))
        })
    }

    /// Whether the loop is to be rendered (again): not rendered since it
    /// was set, or the mix changed since
    fn loop_needs_prime(&self) -> bool {
        self.lock().loop_needs_prime()
    }

    /// Render the loop into the output cache (as export does, from a few
    /// seconds before), if needed (loop_needs_prime): a rendered loop then
    /// plays, and any loop plays backward entirely.  Runs without holding
    /// the GIL or the engine.  Returns whether it rendered.
    fn prime_loop(&self, py: Python<'_>) -> PyResult<bool> {
        let mut rendered = false;
        // (again if the mix changed meanwhile)
        for _ in 0..3 {
            let Some(job) = self.with(|e| e.loop_prime_job())? else { break };
            let primed = py.detach(|| job.run()).map_err(err)?;
            rendered = true;
            if self.with(|e| e.prime(primed))? {
                break;
            }
        }
        Ok(rendered)
    }

    /// Play backward (True) through the output cache, or forward again
    fn set_reverse(&self, reverse: bool) -> PyResult<()> {
        self.with(|e| e.set_reverse(reverse))
    }

    /// Playback speed, the pitch kept (0.25 to 4); the mix and the export
    /// are not affected
    fn set_speed(&self, speed: f64) -> PyResult<()> {
        self.with(|e| e.set_speed(speed))
    }

    /// Longest time an output cycle took since the last call (seconds)
    fn take_cycle_time(&self) -> f64 {
        self.status().map_or(0.0, |s| s.cycle_ns.swap(0, Ordering::Relaxed) as f64 / 1e9)
    }

    /// Threads mixing the tracks besides the real-time one (None: the
    /// machine's cores but one; 0: the real-time one alone); applies to
    /// the next set_tracks
    #[pyo3(signature = (helpers=None))]
    fn set_mix_threads(&self, helpers: Option<usize>) {
        self.lock().set_mix_threads(helpers);
    }

    /// The next set_tracks opens the files again (changed on the disk by
    /// another program); those open are otherwise kept as they are
    fn reload_files(&self) {
        self.lock().reload_files();
    }

    /// Tracks' blocks processed by the other mixing threads so far
    fn helped(&self) -> u64 {
        self.status().map_or(0, |s| s.helped.load(Ordering::Relaxed))
    }

    /// Times the other mixing threads were refused the real-time priority
    /// so far (they ask again later; meanwhile the real-time one mixes
    /// alone)
    fn rt_refused(&self) -> u64 {
        self.status().map_or(0, |s| s.rt_refused.load(Ordering::Relaxed))
    }

    /// The main output's underruns since it started: (cycles done too
    /// late, gaps between cycles), see output::Xruns
    fn xruns(&self) -> (u64, u64) {
        self.lock().xruns()
    }

    /// Starvation pauses so far
    fn pauses(&self) -> u64 {
        self.status().map_or(0, |s| s.pauses.load(Ordering::Relaxed))
    }

    /// Peak of each track since the last call (linear)
    fn track_peaks(&self) -> Vec<f32> {
        self.status().map_or(Vec::new(), |s| s.track_peaks.iter().map(Status::take).collect())
    }

    /// Peak of the master (left, right) since the last call (linear)
    fn master_peaks(&self) -> (f32, f32) {
        self.status().map_or((0.0, 0.0), |s| {
            (Status::take(&s.master_peaks[0]), Status::take(&s.master_peaks[1]))
        })
    }

    /// Peak of the mix before the limiter (left, right) since the last
    /// call (linear; may exceed 1)
    fn mix_peaks(&self) -> (f32, f32) {
        self.status().map_or((0.0, 0.0), |s| {
            (Status::take(&s.mix_peaks[0]), Status::take(&s.mix_peaks[1]))
        })
    }

    /// Largest limiter gain reduction since the last call, in dB (<= 0)
    fn limiter_reduction_db(&self) -> f32 {
        self.status().map_or(0.0, |s| {
            let r = Status::take(&s.reduction).clamp(0.0, 0.999999);
            20.0 * (1.0 - r).log10()
        })
    }

    /// Frames clipped so far (by the limiter's safety clip, or at full
    /// scale at the output: see Status::clips); starts again with new
    /// tracks
    fn clips(&self) -> u64 {
        self.status().map_or(0, |s| s.clips.load(Ordering::Relaxed))
    }

    /// Decoding errors since the last call
    fn errors(&self) -> Vec<String> {
        self.lock().take_errors()
    }

    /// Time the real-time thread's work, or stop: see profile
    fn set_profiling(&self, on: bool) {
        self.lock().set_profiling(on);
    }

    /// Where the real-time thread's time went since last asked, while
    /// profiling: {part: seconds}, "frames" the frames mixed.  "callback"
    /// is all of it; "commands", "render" parts of it.  In "render":
    /// "tracks" (having them rendered, its own share and waiting for the
    /// mixing threads'), "gave" (their levels, sends and delay lines),
    /// "buses", "sum", "master".  "track-work": the time all threads spent
    /// rendering tracks, "track-work-rt" the real-time thread's share
    fn profile(&self) -> std::collections::HashMap<&'static str, f64> {
        self.lock().profile().into_iter().collect()
    }

    /// (pages decoded, rows evicted, cache size in seconds)
    fn cache_stats(&self) -> (u64, u64, f64) {
        let (d, e, rows) = self.lock().cache_stats();
        (d, e, rows as f64 * crate::cache::PAGE as f64 / self.rate as f64)
    }

    /// Export the mix (or [start, end) seconds of it) to a file: format
    /// "flac" (bits 16 or 24, level 0 to 8), "wav" (bits 16 or 24) or
    /// "mp3" (mp3: a bit rate, "320", or a variable one, "V0" to "V9";
    /// needs LAME: Engine.mp3_encoder()) or "opus" (opus: kbit/s, 32 to
    /// 510, variable around it; needs libopusenc: Engine.opus_encoder());
    /// dither: a triangular dither
    /// before rounding to integers (FLAC, WAV).
    /// progress(fraction) is called regularly; returning False cancels.
    /// Returns None if cancelled, else what was written: {clipped (frames),
    /// channels (1 when all that is heard is mono, else 2), loudness (LUFS), true_peak (dBTP), sample_peak (dBFS)}, the dB values
    /// None for silence.
    /// Runs without holding the GIL or the engine: playback and other
    /// calls go on meanwhile.
    #[pyo3(signature = (path, start=None, end=None, progress=None, format="flac", bits=24,
                        level=5, dither=false, mp3="320", opus=160, rate=None))]
    #[allow(clippy::too_many_arguments)]
    fn export(&self, py: Python<'_>, path: PathBuf, start: Option<f64>, end: Option<f64>,
              progress: Option<Py<PyAny>>, format: &str, bits: u32, level: u32, dither: bool,
              mp3: &str, opus: u32, rate: Option<u32>) -> PyResult<Option<Py<PyAny>>> {
        use crate::encode::{Encoding, ExportFormat, Mp3Mode};
        let encoding = match format {
            "flac" => Encoding::Flac { bits, level },
            "wav" => Encoding::Wav { bits },
            "mp3" => Encoding::Mp3(Mp3Mode::parse(mp3).map_err(err)?),
            "opus" => Encoding::Opus { kbps: opus },
            _ => return Err(err(crate::error::Error(
                format!("export format {format:?}: flac, wav, mp3 or opus")))),
        };
        let format = ExportFormat { encoding, dither };
        format.check().map_err(err)?;
        let range = match (start, end) {
            (None, None) => None,
            (s, e) => Some((self.frames(s.unwrap_or(0.0)),
                            e.map_or(self.lock().frames(), |e| self.frames(e)))),
        };
        // (rate: the file's, if not the engine's: see ExportJob::at_rate)
        if rate.is_some_and(|r| !(8000..=384000).contains(&r)) {
            return Err(err(crate::error::Error(format!(
                "export rate {}: 8000 to 384000 Hz", rate.unwrap_or(0)))));
        }
        let mut job = self.with(|e| e.file_job(range))?;
        if let Some(r) = rate {
            job = job.at_rate(r);
        }
        let mut cb_error: Option<PyErr> = None;
        let result = py.detach(|| {
            job.run_as(&path, &format, &mut |fraction| match &progress {
                None => true,
                Some(cb) => Python::attach(|py| match cb.call1(py, (fraction,)) {
                    Ok(v) => v.is_truthy(py).unwrap_or(true) || v.is_none(py),
                    Err(e) => {
                        cb_error = Some(e);
                        false
                    }
                }),
            })
        });
        if let Some(e) = cb_error {
            return Err(e);
        }
        let Some(report) = result.map_err(err)? else { return Ok(None) };
        let d = pyo3::types::PyDict::new(py);
        d.set_item("clipped", report.clipped)?;
        d.set_item("channels", report.channels)?;
        d.set_item("loudness", report.loudness.integrated)?;
        d.set_item("true_peak", report.loudness.true_peak)?;
        d.set_item("sample_peak", report.loudness.sample_peak)?;
        let stems = pyo3::types::PyList::empty(py);
        for (path, clipped, loudness, channels) in &report.stems {
            let s = pyo3::types::PyDict::new(py);
            s.set_item("path", path.clone())?;
            s.set_item("clipped", *clipped)?;
            s.set_item("channels", *channels)?;
            s.set_item("loudness", loudness.integrated)?;
            s.set_item("true_peak", loudness.true_peak)?;
            s.set_item("sample_peak", loudness.sample_peak)?;
            stems.append(s)?;
        }
        d.set_item("stems", stems)?;
        Ok(Some(d.into_any().unbind()))
    }
}

// What MixLab may expect of this module: raised with each change across
// the Python boundary that the other side must know of (a method, an
// argument, a result, a meaning, added or changed); mixlab/engine.py's
// ENGINE_INTERFACE is raised with it, and MixLab refuses a build whose
// number is not its own ("run make").
const INTERFACE: u32 = 36;

/// The longest latency the mix compensates at `rate` (frames): what an
/// output's lag is made up for at most (effects::delay_max)
#[pyfunction]
fn delay_max(rate: u32) -> usize {
    crate::effects::delay_max(rate)
}

#[pymodule]
fn mixengine(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyEngine>()?;
    m.add_function(wrap_pyfunction!(delay_max, m)?)?;
    m.add_class::<PyState>()?;
    // The mix track, as a track index (see mixer::MASTER)
    m.add("MASTER", crate::mixer::MASTER)?;
    m.add("EFFECT_ON", crate::effects::EFFECT_ON)?;
    // A solo on a track the engine does not have (see mixer::SOLO_NOTHING)
    m.add("SOLO_NOTHING", crate::mixer::SOLO_NOTHING)?;
    m.add("INTERFACE", INTERFACE)?;
    Ok(())
}
