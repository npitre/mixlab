// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Real-time output: a PipeWire playback stream, or a silent output
//!
//! The PipeWire stream runs the mixer in PipeWire's real-time thread
//! (RT_PROCESS), in planar 32-bit float stereo at the project's rate
//! (PipeWire converts if the device runs at another one).  Each cycle
//! tells how long until the first frame given is played by the device
//! (`pw_time`): the delay to the device (`delay`: the fill the ALSA
//! driver keeps the device's buffer at, following its playback pointer,
//! plus any latency declared for the device), plus what PipeWire's
//! converter holds (`buffered`).  That gives the position heard
//! (heard.rs), checked against a device in tests/device.rs.  (The driver
//! clock's own `delay` is that same fill, measured: adding it counts the
//! buffer twice.)
//!
//! The silent output ("none") runs the mixer at the same pace from a
//! thread of its own, heard at once: for tests and silent runs, without
//! any audio server.

use std::ffi::{CStr, CString, c_char, c_void};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU32, AtomicU64, Ordering};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use crate::bail;
use crate::engine::Slot;
use crate::error::{Error, Result};
use crate::ffi::pw;
use crate::mixer::Cycle;

/// The monotonic clock, in nanoseconds (PipeWire's time base)
pub fn now_ns() -> u64 {
    #[repr(C)]
    struct Timespec {
        sec: i64,
        nsec: i64,
    }
    extern "C" {
        fn clock_gettime(clock: i32, ts: *mut Timespec) -> i32;
    }
    const CLOCK_MONOTONIC: i32 = 1;
    let mut ts = Timespec { sec: 0, nsec: 0 };
    unsafe { clock_gettime(CLOCK_MONOTONIC, &mut ts) };
    ts.sec as u64 * 1_000_000_000 + ts.nsec as u64
}

/// Make the calling thread real-time at `priority`, as PipeWire does for
/// its own threads (through RealtimeKit if need be): whether it could.
/// Slow (a D-Bus call): never from the real-time thread.
///
/// Through the PipeWire context of an output playing (what its module-rt
/// gives it: RealtimeKit, or the process's own rights), the last one
/// started.  Its module-rt only acts on PipeWire's own threads (since
/// PipeWire 1.6 at least: -ESRCH for the others): RealtimeKit is then
/// asked directly.  Through RealtimeKit the request may be answered
/// later: this waits (up to 1 s) for the thread to be real-time.
pub fn acquire_rt(priority: i32) -> bool {
    let res = {
        let outputs = OUTPUTS.lock().unwrap_or_else(|e| e.into_inner());
        outputs.last().map_or(-1, |&(thread_loop, stream)| unsafe {
            pw::mixengine_pw_acquire_rt(thread_loop as *mut pw::pw_thread_loop,
                                        stream as *mut pw::pw_stream, priority)
        })
    };
    if res < 0 && unsafe { pw::mixengine_pw_rtkit_make_realtime(priority) } < 0 {
        return false;
    }
    let t0 = Instant::now();
    loop {
        if crate::parallel::rt_priority().is_some_and(|p| p >= priority) {
            return true;
        }
        if t0.elapsed() > Duration::from_secs(1) {
            return false;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// The PipeWire outputs playing (thread loop, stream), whose context a
/// thread is made real-time through.  Held while one is added or removed
/// (before its context is destroyed), and while a thread is made
/// real-time through one.
static OUTPUTS: std::sync::Mutex<Vec<(usize, usize)>> = std::sync::Mutex::new(Vec::new());

pub enum Output {
    PipeWire(PwOutput),
    Silent(SilentOutput),
}

/// The cycle the streams ask PipeWire for (frames: node.latency), for
/// those started from now on (see Engine::set_stream_frames)
static STREAM_FRAMES: AtomicU32 = AtomicU32::new(1024);

pub fn set_stream_frames(frames: u32) {
    STREAM_FRAMES.store(frames.clamp(32, 8192), Ordering::Relaxed);
}

/// The PipeWire group of the engine's streams: scheduled by one driver,
/// so that a feed's device follows the main output's clock (PipeWire
/// resamples it)
fn group() -> String {
    format!("mixlab-{}", std::process::id())
}

impl Output {
    /// Start the output.  `target`: None for the silent output; else the
    /// PipeWire node to play to (its node.name; empty: the default one).
    pub fn start(name: &str, slot: Arc<Slot>, target: Option<&str>, rate: u32) -> Result<Self> {
        Ok(match target {
            Some(t) => Output::PipeWire(PwOutput::start(name, Source::Mix(slot), t, rate, true)?),
            None => Output::Silent(SilentOutput::start(slot, rate)),
        })
    }

    /// Start the output as a PipeWire stream linked to no device: nothing
    /// heard, but run by PipeWire as the other streams of the engine (its
    /// group: one driver), so that the outputs of their own still play,
    /// in time.  Run by its group's driver, or by PipeWire's default one
    /// when alone (node.always-process).
    pub fn start_unlinked(name: &str, slot: Arc<Slot>, rate: u32) -> Result<Self> {
        Ok(Output::PipeWire(PwOutput::start(name, Source::Mix(slot), "", rate, false)?))
    }

    /// Start an output playing a feed (see feed.rs) to a PipeWire node
    pub fn start_feed(name: &str, feed: Arc<crate::feed::Feed>, target: &str, rate: u32)
                      -> Result<Self> {
        Ok(Output::PipeWire(PwOutput::start(name, Source::Feed(feed), target, rate, true)?))
    }

    /// Start a capture stream from a PipeWire node (a source; empty: the
    /// default one), what it gets given to an input (see record.rs)
    /// what it gets also written to `live`, for the live tracks (see
    /// engine::TrackSpec::live), marked with its cycles' times.  `apart`:
    /// not in the group (see Engine::start_input_apart)
    pub fn start_capture(name: &str, input: crate::record::Input, target: &str, rate: u32,
                         live: Arc<crate::feed::Feed>, apart: bool) -> Result<Self> {
        let source = Source::Capture(std::cell::UnsafeCell::new(input), live);
        Ok(Output::PipeWire(PwOutput::start_in(name, source, target, rate, true, !apart)?))
    }

    /// Frames from the start of a cycle until its first frame is heard,
    /// as last measured
    pub fn latency(&self) -> u32 {
        match self {
            Output::PipeWire(o) => o.data.latency.load(Ordering::Relaxed),
            Output::Silent(_) => 0,
        }
    }

    /// Underruns since it started: (late, gaps), see Xruns (none for the
    /// silent output)
    pub fn xruns(&self) -> (u64, u64) {
        match self {
            Output::PipeWire(o) => o.data.xruns.counts(),
            Output::Silent(_) => (0, 0),
        }
    }

    /// Whether its stream is gone: PipeWire stopped (or started again)
    /// since.  Nothing calls the mixer any more.
    pub fn lost(&self) -> bool {
        match self {
            Output::PipeWire(o) => {
                let state = o.data.state.load(Ordering::SeqCst);
                state == pw::PW_STREAM_STATE_ERROR || state == pw::PW_STREAM_STATE_UNCONNECTED
            }
            Output::Silent(_) => false,
        }
    }

    /// Stop it.  An error: PipeWire's thread may still run the callback
    /// (the slot stays active: its mixers are then kept, not freed).
    pub fn stop(self) -> Result<()> {
        match self {
            Output::PipeWire(o) => o.stop(),
            Output::Silent(o) => {
                o.stop();
                Ok(())
            }
        }
    }
}

/// What a stream plays: the mix (its callback runs the mixer), or a feed;
/// or what it captures goes to: an input (only its callback uses it),
/// and the live tracks' feed
enum Source {
    Mix(Arc<Slot>),
    Feed(Arc<crate::feed::Feed>),
    Capture(std::cell::UnsafeCell<crate::record::Input>, Arc<crate::feed::Feed>),
}

/// What the stream's callbacks use
struct StreamData {
    source: Source,
    rate: u32,
    stream: *mut pw::pw_stream,
    /// pw_stream_state, as last changed, and the error message if any
    state: AtomicI32,
    error: std::sync::Mutex<String>,
    latency: AtomicU32,
    /// Its processing panicked once: silent from then on (see on_process)
    failed: AtomicBool,
    /// Underruns (see Xruns), and the last cycle's start and length (ns)
    /// they are told from
    xruns: Xruns,
    last_ns: AtomicU64,
    last_period_ns: AtomicU64,
}

/// What a stream saw of underruns since it started, from its callback
/// alone (PipeWire's stream interface tells no xrun count, in 1.0 as
/// since).  Two signs, each sure:
#[derive(Default)]
pub struct Xruns {
    /// Cycles its callback ended after the next one was due: the mix
    /// took longer than the time it plays for, too late for the device
    pub late: AtomicU64,
    /// Cycles that began more than 1.5 cycles after the one before:
    /// cycles were skipped (a device's underrun, a machine too busy to
    /// run the graph in time), whoever is to blame.  A pause of 2 s or
    /// more is the stream stopped and started again, not counted.
    pub gaps: AtomicU64,
}

/// Longest pause between two cycles counted as a gap (see Xruns::gaps)
const GAP_MAX_NS: u64 = 2_000_000_000;

impl Xruns {
    /// (late, gaps) so far
    pub fn counts(&self) -> (u64, u64) {
        (self.late.load(Ordering::Relaxed), self.gaps.load(Ordering::Relaxed))
    }
}

pub struct PwOutput {
    thread_loop: *mut pw::pw_thread_loop,
    stream: *mut pw::pw_stream,
    // Used by PipeWire until the stream is destroyed
    data: Box<StreamData>,
    _events: Box<pw::pw_stream_events>,
}

// The pointers are only used under the thread loop's lock, or by
// PipeWire's threads
unsafe impl Send for PwOutput {}

/// What connecting gives when no PipeWire listens (Linux's errno)
const EHOSTDOWN: i32 = 112;

static PW_INIT: std::sync::Once = std::sync::Once::new();

unsafe extern "C" fn on_state_changed(data: *mut c_void, _old: pw::pw_stream_state,
                                      state: pw::pw_stream_state, error: *const c_char) {
    let d = unsafe { &*(data as *const StreamData) };
    if !error.is_null() {
        let msg = unsafe { CStr::from_ptr(error) }.to_string_lossy().into_owned();
        *d.error.lock().unwrap_or_else(|e| e.into_inner()) = msg;
    }
    d.state.store(state, Ordering::SeqCst);
}

/// The real-time callback: one buffer of the mix
unsafe extern "C" fn on_process(data: *mut c_void) {
    let d = unsafe { &*(data as *const StreamData) };
    unsafe {
        let b = pw::pw_stream_dequeue_buffer(d.stream);
        if b.is_null() {
            return;
        }
        let buf = (*b).buffer;
        let datas = (*buf).datas;
        if (*buf).n_datas < 2 || (*datas).data.is_null() || (*datas.add(1)).data.is_null() {
            pw::pw_stream_queue_buffer(d.stream, b);
            return;
        }
        let max = ((*datas).maxsize.min((*datas.add(1)).maxsize) / 4) as usize;
        let n = match (&d.source, (*b).requested as usize) {
            // (captured: what the buffer holds)
            (Source::Capture(..), _) => (((*(*datas).chunk).size / 4) as usize).min(max),
            (_, 0) => max,
            (_, r) => r.min(max),
        };
        let l = std::slice::from_raw_parts_mut((*datas).data as *mut f32, n);
        let r = std::slice::from_raw_parts_mut((*datas.add(1)).data as *mut f32, n);
        // When the first frame of this buffer reaches the device's output
        let mut t: pw::pw_time = std::mem::zeroed();
        let cycle = if pw::pw_stream_get_time_n(d.stream, &mut t, std::mem::size_of::<pw::pw_time>()) == 0
            && t.now > 0 && t.rate.denom > 0 {
            // (in the graph's time base; a negative delay, from a user's
            // offset, counts as none)
            let delay = t.delay.max(0) as f64 * t.rate.num as f64 / t.rate.denom as f64;
            let latency = (delay * d.rate as f64).round() as u32 + t.buffered as u32;
            d.latency.store(latency, Ordering::Relaxed);
            Some(Cycle { start_ns: t.now as u64, latency })
        } else {
            None
        };
        // Underruns (see Xruns): a gap since the last cycle
        let period_ns = n as u64 * 1_000_000_000 / d.rate.max(1) as u64;
        if let Some(c) = cycle {
            let (last, last_period) = (d.last_ns.swap(c.start_ns, Ordering::Relaxed),
                                       d.last_period_ns.swap(period_ns, Ordering::Relaxed));
            let since = c.start_ns.saturating_sub(last);
            if last > 0 && last_period > 0 && since > last_period * 3 / 2 && since < GAP_MAX_NS {
                d.xruns.gaps.fetch_add(1, Ordering::Relaxed);
            }
        }
        // A panic in what this does (a bug) must not unwind into
        // PipeWire's C code: undefined behaviour with Rust 1.75, an abort
        // of MixLab from 1.81, a take's last second lost with it.  Caught:
        // silence, and from then on silence (the mixer may have been left
        // half way); Rust's panic hook has said it on stderr, which MixLab
        // keeps in its log.
        let capture = matches!(d.source, Source::Capture(..));
        let processed = !d.failed.load(Ordering::Relaxed)
            && std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| match &d.source {
                Source::Mix(slot) => slot.process(l, r, cycle),
                Source::Feed(feed) => feed.read_at(l, r, cycle.map(|c| c.start_ns)),
                Source::Capture(input, live) => {
                    if let Some(c) = cycle {
                        live.mark(c.start_ns);
                    }
                    live.write(l, r);
                    // When its first frame entered the input: the cycle's
                    // time less the latency from the device
                    let first_ns = match cycle {
                        Some(c) => c.start_ns.saturating_sub(c.latency as u64 * 1_000_000_000
                                                             / d.rate as u64),
                        None => now_ns(),
                    };
                    // Safety: only this callback uses it
                    (*input.get()).capture(l, r, first_ns);
                }
            })).is_ok();
        if !processed {
            d.failed.store(true, Ordering::Relaxed);
            if !capture {
                l.fill(0.0);
                r.fill(0.0);
            }
        }
        // ... and done after the next cycle was due
        if let Some(c) = cycle {
            if period_ns > 0 && now_ns() > c.start_ns + period_ns {
                d.xruns.late.fetch_add(1, Ordering::Relaxed);
            }
        }
        if capture {
            pw::pw_stream_queue_buffer(d.stream, b);
            return;
        }
        for i in 0..2 {
            let c = (*datas.add(i)).chunk;
            (*c).offset = 0;
            (*c).stride = 4;
            (*c).size = (n * 4) as u32;
        }
        (*b).size = n as u64;
        pw::pw_stream_queue_buffer(d.stream, b);
    }
}

impl PwOutput {
    /// `linked`: connected to `target` (else to nothing: see
    /// Output::start_unlinked)
    fn start(name: &str, source: Source, target: &str, rate: u32, linked: bool)
             -> Result<Self> {
        Self::start_in(name, source, target, rate, linked, true)
    }

    /// `grouped`: in the engine's group (see group)
    fn start_in(name: &str, source: Source, target: &str, rate: u32, linked: bool,
                grouped: bool) -> Result<Self> {
        PW_INIT.call_once(|| unsafe { pw::pw_init(std::ptr::null_mut(), std::ptr::null_mut()) });
        let cname = CString::new(name).map_err(|_| Error("bad output name".into()))?;
        let ctarget = CString::new(target).map_err(|_| Error("bad output target".into()))?;
        let frames = STREAM_FRAMES.load(Ordering::Relaxed);
        let latency = CString::new(format!("{frames}/{rate}")).unwrap();
        let rate_s = CString::new(format!("1/{rate}")).unwrap();
        let slot = match &source {
            Source::Mix(slot) => Some(slot.clone()),
            Source::Feed(_) | Source::Capture(..) => None,
        };
        let mut data = Box::new(StreamData {
            source,
            rate,
            stream: std::ptr::null_mut(),
            state: AtomicI32::new(pw::PW_STREAM_STATE_UNCONNECTED),
            error: std::sync::Mutex::new(String::new()),
            latency: AtomicU32::new(0),
            failed: AtomicBool::new(false),
            xruns: Xruns::default(),
            last_ns: AtomicU64::new(0),
            last_period_ns: AtomicU64::new(0),
        });
        let mut events: Box<pw::pw_stream_events> = Box::new(unsafe { std::mem::zeroed() });
        events.version = pw::PW_VERSION_STREAM_EVENTS;
        events.state_changed = Some(on_state_changed);
        events.process = Some(on_process);
        unsafe {
            let thread_loop = pw::pw_thread_loop_new(cname.as_ptr(), std::ptr::null());
            if thread_loop.is_null() {
                bail!("PipeWire: cannot create a thread loop");
            }
            let c = |s: &str| CString::new(s).unwrap();
            let (k1, v1) = (c("media.type"), c("Audio"));
            let capture = matches!(data.source, Source::Capture(..));
            let (k2, v2) = (c("media.category"), c(if capture { "Capture" } else { "Playback" }));
            let (k3, v3) = (c("media.role"), c("Music"));
            let (k4, v4) = (c("node.name"), cname.clone());
            let (k5, v5) = (c("application.name"), c("MixLab"));
            let k6 = c("node.latency");
            let k7 = c("node.rate");
            let k8 = c("target.object");
            let props = pw::pw_properties_new(k1.as_ptr(), v1.as_ptr(), k2.as_ptr(), v2.as_ptr(),
                                              k3.as_ptr(), v3.as_ptr(), k4.as_ptr(), v4.as_ptr(),
                                              k5.as_ptr(), v5.as_ptr(), k6.as_ptr(), latency.as_ptr(),
                                              k7.as_ptr(), rate_s.as_ptr(),
                                              std::ptr::null::<c_char>());
            // (a sink's monitor, "<sink>.monitor": what plays there captured)
            let monitored = capture.then(|| target.strip_suffix(".monitor")).flatten();
            if let Some(sink) = monitored {
                let (k, v) = (c("stream.capture.sink"), c("true"));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
                let sink = c(sink);
                pw::pw_properties_set(props, k8.as_ptr(), sink.as_ptr());
            } else if !target.is_empty() {
                pw::pw_properties_set(props, k8.as_ptr(), ctarget.as_ptr());
            }
            // (a node named stays the target: linked to the default sink
            // or source, WirePlumber 0.5 marks a stream "follow the
            // default" in its metadata, which then overrides target.object:
            // the stream would move with the default, and one with
            // node.dont-fallback be destroyed.  node.dont-move makes it
            // ignore that metadata)
            if !target.is_empty() {
                let (k, v) = (c("node.dont-move"), c("true"));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            }
            // (its own volume, full: WirePlumber otherwise gives a stream the
            // one it remembers for its media.role, that of the last music
            // player turned down, or silenced, and mixer applets do not
            // show it)
            let (k, v) = (c("state.restore-props"), c("false"));
            pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            if grouped {
                let (k, v) = (c("node.group"), c(&group()));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            }
            // (two devices play: the cycle's length stays.  Another program
            // asking for shorter ones, a screen reader's speech, had the
            // device following the other's clock 5 ms off at once, 10 ms a
            // few seconds later, unseen in the latencies reported.  With
            // one device nothing is to line up: what others ask is given)
            if matches!(data.source, Source::Feed(_)) {
                let (k, v) = (c("node.lock-quantum"), c("true"));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            }
            if !linked {
                let (k, v) = (c("node.always-process"), c("true"));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            }
            // (a device of its own named: that device or none, never the
            // default instead, not there or gone: a cue mix must not end
            // up on the speakers; PipeWire links it when started only, see
            // Engine::revive_outputs)
            if matches!(data.source, Source::Feed(_)) && !target.is_empty() {
                let (k, v) = (c("node.dont-fallback"), c("true"));
                pw::pw_properties_set(props, k.as_ptr(), v.as_ptr());
            }
            pw::pw_thread_loop_lock(thread_loop);
            let stream = pw::pw_stream_new_simple(pw::pw_thread_loop_get_loop(thread_loop),
                                                  cname.as_ptr(), props, &*events,
                                                  &mut *data as *mut StreamData as *mut c_void);
            if stream.is_null() {
                pw::pw_thread_loop_unlock(thread_loop);
                pw::pw_thread_loop_destroy(thread_loop);
                // (its library did not start: see engine.py, UNUSABLE_PIPEWIRE)
                bail!("PipeWire cannot be used (its configuration files are missing?)");
            }
            data.stream = stream;
            let mut buf = [0u8; 1024];
            let format = pw::mixengine_pw_format(buf.as_mut_ptr(), buf.len() as u32, rate);
            let mut params = [format];
            if let Some(slot) = &slot {
                slot.active.store(true, Ordering::SeqCst);
            }
            let autoconnect = if linked { pw::PW_STREAM_FLAG_AUTOCONNECT } else { 0 };
            let flags = autoconnect | pw::PW_STREAM_FLAG_MAP_BUFFERS
                | pw::PW_STREAM_FLAG_RT_PROCESS;
            let direction = if matches!(data.source, Source::Capture(..)) {
                pw::SPA_DIRECTION_INPUT
            } else {
                pw::SPA_DIRECTION_OUTPUT
            };
            let res = pw::pw_stream_connect(stream, direction, u32::MAX /* PW_ID_ANY */,
                                            flags, params.as_mut_ptr(), 1);
            if res < 0 || pw::pw_thread_loop_start(thread_loop) < 0 {
                pw::pw_stream_destroy(stream);
                pw::pw_thread_loop_unlock(thread_loop);
                pw::pw_thread_loop_destroy(thread_loop);
                if let Some(slot) = &slot {
                    slot.active.store(false, Ordering::SeqCst);
                }
                // (no server to connect to: MixLab tells this one apart, see
                // engine.py, NO_PIPEWIRE)
                if res == -EHOSTDOWN {
                    bail!("PipeWire is not running");
                }
                bail!("PipeWire: cannot connect the stream ({res})");
            }
            pw::pw_thread_loop_unlock(thread_loop);
            if slot.is_some() {
                OUTPUTS.lock().unwrap_or_else(|e| e.into_inner())
                    .push((thread_loop as usize, stream as usize));
            }
            let out = PwOutput { thread_loop, stream, data, _events: events };
            // Wait for it to be linked (or refused)
            let t0 = Instant::now();
            loop {
                let state = out.data.state.load(Ordering::SeqCst);
                if state == pw::PW_STREAM_STATE_ERROR {
                    let msg = out.data.error.lock().unwrap_or_else(|e| e.into_inner()).clone();
                    let _ = out.stop();
                    bail!("PipeWire: {msg}");
                }
                if state == pw::PW_STREAM_STATE_STREAMING || state == pw::PW_STREAM_STATE_PAUSED
                    || t0.elapsed() > Duration::from_secs(3) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Ok(out)
        }
    }

    fn stop(self) -> Result<()> {
        // (no thread made real-time through it from now on.  The callback
        // may be mixing meanwhile: it never waits for a thread being made
        // real-time, see parallel.rs)
        OUTPUTS.lock().unwrap_or_else(|e| e.into_inner())
            .retain(|&(l, _)| l != self.thread_loop as usize);
        unsafe {
            pw::pw_thread_loop_lock(self.thread_loop);
            pw::pw_stream_disconnect(self.stream);
            pw::pw_stream_destroy(self.stream);
            pw::pw_thread_loop_unlock(self.thread_loop);
            pw::pw_thread_loop_stop(self.thread_loop);
            pw::pw_thread_loop_destroy(self.thread_loop);
        }
        // The callback no longer runs
        if let Source::Mix(slot) = &self.data.source {
            slot.active.store(false, Ordering::SeqCst);
        }
        Ok(())
    }
}

/// The silent output: the mixer run at the pace of a device, heard at once
pub struct SilentOutput {
    stop: Arc<AtomicBool>,
    thread: JoinHandle<()>,
    slot: Arc<Slot>,
}

/// Frames per cycle of the silent output
const SILENT_PERIOD: usize = 1024;

/// Later than this, the silent output does not catch up (the machine was
/// suspended): its clock starts anew from there
const SILENT_LATE_NS: u64 = 1_000_000_000;

impl SilentOutput {
    fn start(slot: Arc<Slot>, rate: u32) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        slot.active.store(true, Ordering::SeqCst);
        let thread = {
            let (stop, slot) = (stop.clone(), slot.clone());
            std::thread::spawn(move || {
                let (mut l, mut r) = (vec![0f32; SILENT_PERIOD], vec![0f32; SILENT_PERIOD]);
                // Its clock is as steady as a device's: a cycle's time is
                // when it was due, not when this thread woke (later, by
                // more or less on a busy machine: a take placed by such
                // times would seem to jump, and end).  Late, it catches up.
                let due = |first: u64, k: u64| {
                    first + (k as f64 * SILENT_PERIOD as f64 * 1e9 / rate as f64) as u64
                };
                let (mut first, mut k) = (now_ns(), 0);
                while !stop.load(Ordering::SeqCst) {
                    slot.process(&mut l, &mut r,
                                 Some(Cycle { start_ns: due(first, k), latency: 0 }));
                    k += 1;
                    let (next, now) = (due(first, k), now_ns());
                    if next > now {
                        std::thread::sleep(Duration::from_nanos(next - now));
                    } else if now - next > SILENT_LATE_NS {
                        (first, k) = (now, 0);
                    }
                }
            })
        };
        SilentOutput { stop, thread, slot }
    }

    fn stop(self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = self.thread.join();
        self.slot.active.store(false, Ordering::SeqCst);
    }
}
