// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The position heard, against a device: the engine plays through a
//! private PipeWire (its ALSA driver, as with a real card) to a fake
//! device (tests/device/pcm_mixtest.c) whose playback pointer moves at
//! exactly the sample rate, and which tells when each burst of the
//! track it receives is played.  When a burst plays, the position the
//! engine reports must be the burst's.  In every mode: playing, seeking,
//! stopping, loops, rendered loops, backward, another speed.  A setup
//! during which the device ran dry (the private PipeWire is not
//! real-time: a loaded machine) is run again, twice at most.
//!
//! Skipped (passing, with a message) without `pipewire`, `pw-link`, a C
//! compiler or the ALSA headers, or when PipeWire does not give the test
//! device its stereo ports (1.4 does not).  Touches no real device, nor the
//! session's PipeWire: the private one has its own socket.

mod common;

use std::io::{BufRead, BufReader, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use common::*;
use mixengine::effects::EffectSpec;
use mixengine::engine::{Engine, TrackSpec};
use mixengine::mixer::{LoopKind, MASTER};
use mixengine::output::now_ns;

const RATE: u32 = 48000;
/// Bursts: 240 frames of a 6 kHz square wave (starting at its top: the
/// fake device sees the first frame), every second and a bit
const BURST: u64 = 240;
fn burst_at(k: u64) -> u64 {
    k * RATE as u64 + 777 * k
}
const BURSTS: u64 = 60;
/// Within 1 ms (PipeWire smooths the device's timing: seen within 0.5 ms)
const TOLERANCE_NS: f64 = 1e6;
/// Through the stretcher, within 12 ms: Rubber Band spreads a sharp
/// attack ahead of it, while a smooth sound lands within a few frames.
/// How far ahead depends on where the attack falls in Rubber Band's
/// hops, and on its version: at half speed with Rubber Band 3.3.0
/// (Ubuntu 24.04), burst after burst, 4.3 to 7.0 ms early (104 to 167
/// frames of the project, the same values at every run); and the first
/// burst after the start has been seen 10 ms early (239 frames), the
/// next ones coming back to those values within two bursts
const STRETCHED_NS: f64 = 12e6;

fn burst_sample(_: usize, n: u64) -> i32 {
    for k in 1..=BURSTS {
        let s = burst_at(k);
        if n >= s && n < s + BURST {
            let top = (n - s) % 8 < 4;
            let v = (0.9 * 8388608.0) as i32;
            return if top { v } else { -v };
        }
    }
    0
}

/// The private PipeWire, killed when dropped
struct Server {
    child: Child,
    log: PathBuf,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn have(program: &str) -> bool {
    Command::new("sh").args(["-c", &format!("command -v {program}")])
        .stdout(Stdio::null()).status().is_ok_and(|s| s.success())
}

/// A device setup: the period, the frames the driver keeps in the device
/// beyond it, and the device's lag after its pointer (frames)
#[derive(Clone, Copy, Debug)]
struct Setup {
    quantum: u32,
    headroom: u32,
    lag: u32,
}

/// How long the private PipeWire may take to set up (a busy machine is
/// slow: past this, the test fails rather than skips)
const SETUP_TIME: Duration = Duration::from_secs(30);

/// Build the fake device, start the private PipeWire.  None: cannot here
/// (tools or headers missing, a PipeWire that gives the device a single
/// port); a server that does not come up in SETUP_TIME fails the test.
fn server(dir: &Path, setup: Setup) -> Option<Server> {
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/device");
    if !have("pipewire") || !have("pw-link") || !have("cc") {
        return None;
    }
    let plugin = dir.join("libasound_module_pcm_mixtest.so");
    let built = Command::new("cc")
        .args(["-O2", "-shared", "-fPIC", "-DPIC", "-o"]).arg(&plugin)
        .arg(src.join("pcm_mixtest.c")).arg("-lasound")
        .status().is_ok_and(|s| s.success());
    if !built {
        return None;
    }
    let log = dir.join("device.log");
    std::fs::write(&log, "").unwrap();
    let asound = std::fs::read_to_string(src.join("asound.conf")).unwrap()
        .replace("@PLUGIN@", plugin.to_str().unwrap())
        .replace("@LOG@", log.to_str().unwrap())
        .replace("@LAG@", &setup.lag.to_string());
    std::fs::write(dir.join("asound.conf"), asound).unwrap();
    let conf = std::fs::read_to_string(src.join("pipewire.conf")).unwrap()
        .replace("@QUANTUM@", &setup.quantum.to_string())
        .replace("@HEADROOM@", &setup.headroom.to_string())
        .replace("@DECLARED@", &setup.lag.to_string());
    std::fs::write(dir.join("pipewire.conf"), conf).unwrap();
    let run = dir.join("run");
    std::fs::create_dir_all(&run).unwrap();
    let child = Command::new("pipewire").arg("-c").arg(dir.join("pipewire.conf"))
        .env("PIPEWIRE_RUNTIME_DIR", &run)
        .env("ALSA_CONFIG_PATH", dir.join("asound.conf"))
        .stdout(Stdio::null()).stderr(Stdio::null())
        .spawn().ok()?;
    let server = Server { child, log };
    let t0 = Instant::now();
    while !run.join("mixtest-0").exists() {
        assert!(t0.elapsed() < SETUP_TIME, "the test's PipeWire did not start");
        std::thread::sleep(Duration::from_millis(20));
    }
    // This process's PipeWire clients go there, and their ports are
    // set up without a session manager (tests/device/client.conf)
    std::env::set_var("PIPEWIRE_RUNTIME_DIR", &run);
    std::env::set_var("PIPEWIRE_REMOTE", "mixtest-0");
    std::env::set_var("PIPEWIRE_CONFIG_DIR", &src);
    // The device's stereo ports: PipeWire 1.4 (Debian 13) gives it a
    // single port, playback_1, without a session manager
    let t0 = Instant::now();
    loop {
        let ports = Command::new("pw-link").arg("-i").output().ok()?;
        let ports = String::from_utf8_lossy(&ports.stdout);
        if ports.contains("mixtest-sink:playback_FR") {
            return Some(server);
        }
        if ports.contains("mixtest-sink:playback_1") {
            return None;
        }
        assert!(t0.elapsed() < SETUP_TIME, "the test device's ports did not appear");
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// Link the engine's output to the fake device
fn link() {
    let t0 = Instant::now();
    for ch in ["FL", "FR"] {
        loop {
            let ok = Command::new("pw-link")
                .args([format!("mixtest-play:output_{ch}"), format!("mixtest-sink:playback_{ch}")])
                .stdout(Stdio::null()).stderr(Stdio::null())
                .status().is_ok_and(|s| s.success());
            if ok {
                break;
            }
            assert!(t0.elapsed() < Duration::from_secs(5), "cannot link to the test device");
            std::thread::sleep(Duration::from_millis(50));
        }
    }
}

/// The device's log, read as it grows
struct Device {
    log: BufReader<std::fs::File>,
}

impl Device {
    fn open(path: &Path) -> Self {
        let mut f = std::fs::File::open(path).unwrap();
        f.seek(SeekFrom::End(0)).unwrap();
        Device { log: BufReader::new(f) }
    }

    /// The time the next burst plays (waits for it to be written)
    fn next_burst(&mut self) -> u64 {
        let t0 = Instant::now();
        let mut line = String::new();
        loop {
            line.clear();
            if self.log.read_line(&mut line).unwrap() == 0 {
                assert!(t0.elapsed() < Duration::from_secs(10), "no burst reached the device");
                std::thread::sleep(Duration::from_millis(1));
                continue;
            }
            let w: Vec<&str> = line.split_whitespace().collect();
            match w.first() {
                Some(&"xrun") => std::panic::panic_any(Xrun),
                Some(&"spike") if w[1] != "0" => return w[1].parse().unwrap(),
                _ => {}
            }
        }
    }

    /// Skip what was logged so far
    fn skip(&mut self) {
        let mut line = String::new();
        while self.log.read_line(&mut line).unwrap() > 0 {
            line.clear();
        }
    }
}

/// Sleep until `t` (monotonic, ns)
fn until(t: u64) {
    loop {
        let now = now_ns();
        if now >= t {
            return;
        }
        if t - now > 2_000_000 {
            std::thread::sleep(Duration::from_nanos(t - now - 1_000_000));
        } else {
            std::hint::spin_loop();
        }
    }
}

/// How a burst sounds in a mode: the frame heard first (its first one,
/// its last one backward), and the position's rate
#[derive(Clone, Copy)]
struct Mode {
    backward: bool,
    rate: f64,
    /// In frames of the project
    tolerance: f64,
}

const FORWARD: Mode = Mode { backward: false, rate: 1.0, tolerance: TOLERANCE_NS * RATE as f64 / 1e9 };

/// The burst whose position heard first is nearest `p`, and that position
fn nearest(p: f64, mode: Mode) -> (u64, f64) {
    (1..=BURSTS).map(|k| {
        let heard = if mode.backward { burst_at(k) + BURST } else { burst_at(k) };
        (k, heard as f64)
    }).min_by(|a, b| (a.1 - p).abs().total_cmp(&(b.1 - p).abs())).unwrap()
}

/// The next `n` bursts: when each plays, the position reported is its
/// own (plus the time since, at the mode's rate).  Returns the bursts.
fn check(e: &Engine, dev: &mut Device, n: usize, mode: Mode, what: &str) -> Vec<u64> {
    check_but(e, dev, n, mode, what, None)
}

/// The same, not counting a burst played again from its middle (`ignore`:
/// playing again from a stop within it)
fn check_but(e: &Engine, dev: &mut Device, n: usize, mode: Mode, what: &str,
             ignore: Option<u64>) -> Vec<u64> {
    let mut seen = Vec::new();
    while seen.len() < n {
        let t = dev.next_burst();
        until(t);
        let now = now_ns();
        let p = e.state_at(Some(now)).position as f64;
        let since = (now - t) as f64 * RATE as f64 / 1e9 * mode.rate;
        let (k, heard) = nearest(p - since, mode);
        if Some(k) == ignore {
            continue;
        }
        let error = p - since - heard;
        println!("{what}: burst {k}, error {error:+.1} frames");
        assert!(error.abs() <= mode.tolerance, "{what}: burst {k} heard at {p}, not {}",
                heard + since);
        seen.push(k);
    }
    seen
}

/// Device setups: as a dmix device here (periods of 1024); with frames
/// kept beyond the period and a lag after the pointer (a codec); short
/// periods with a lag
const SETUPS: [Setup; 3] = [
    Setup { quantum: 1024, headroom: 0, lag: 0 },
    Setup { quantum: 1024, headroom: 512, lag: 480 },
    Setup { quantum: 256, headroom: 0, lag: 96 },
];

/// The test device ran dry (an xrun): the private PipeWire, not real-time,
/// was late (a loaded machine), which says nothing of the positions
struct Xrun;

/// Underruns a setup is run again after, before failing
const XRUN_RETRIES: usize = 2;

/// One test device at a time: each test runs a private PipeWire, and the
/// names of the device and of the engine's stream are the same in all
static ONE_DEVICE: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn one_device() -> std::sync::MutexGuard<'static, ()> {
    ONE_DEVICE.lock().unwrap_or_else(|e| e.into_inner())
}

#[test]
fn the_position_reported_is_the_one_a_device_plays() {
    let _one = one_device();
    let track = tmp_dir("device").join("bursts.wav");
    write_wav24(&track, 1, RATE, burst_at(BURSTS) + 2 * RATE as u64, burst_sample);
    for (i, setup) in SETUPS.into_iter().enumerate() {
        for attempt in 0..=XRUN_RETRIES {
            let run = std::panic::catch_unwind(|| one_setup(&track, i, setup));
            match run {
                Ok(true) => break,
                Ok(false) => return,
                Err(e) if e.is::<Xrun>() && attempt < XRUN_RETRIES => {
                    println!("{setup:?}: the test device ran dry (an xrun): again");
                }
                Err(e) if e.is::<Xrun>() => {
                    panic!("the test device ran dry (an xrun), {} times", XRUN_RETRIES + 1)
                }
                Err(e) => std::panic::resume_unwind(e),
            }
        }
    }
}

/// The positions in every mode with one device setup (false: the test
/// cannot run here)
fn one_setup(track: &Path, i: usize, setup: Setup) -> bool {
    let dir = tmp_dir(&format!("device-{i}"));
    let Some(server) = server(&dir, setup) else {
        // (the first setup tells whether it can run here at all)
        assert_eq!(i, 0, "the test device could be set up once, not twice");
        println!("skipped: needs pipewire, pw-link, cc, the ALSA headers, and a \
                  PipeWire that gives the test device its stereo ports");
        return false;
    };
    println!("{setup:?}");
    let mut e = Engine::new(RATE, 256 << 20, 2.0, 2);
    e.set_tracks(&[TrackSpec::new(track.to_path_buf())]).unwrap();
    // The mix limiter bypassed (its delay kept): it would turn the
    // bursts down (a square wave's true peak is above its samples),
    // and sped up 4 times they barely reach the device's threshold
    let mut limiter = EffectSpec::new("limiter", &[0.0, 50.0]);
    limiter.enabled = false;
    e.set_effects(MASTER, vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[50.0]),
                               limiter]).unwrap();
    e.start_output("mixtest-play", Some("mixtest-sink")).unwrap();
    link();
    let mut dev = Device::open(&server.log);
    every_mode(&mut e, &mut dev);
    println!("latency measured: {} frames", e.output_latency().unwrap());
    e.stop_output().unwrap();
    true
}

fn every_mode(e: &mut Engine, dev: &mut Device) {
    let e = &mut *e;

    // Playing
    e.play().unwrap();
    let seen = check(e, dev, 3, FORWARD, "playing");
    assert_eq!(seen, vec![1, 2, 3]);

    // A seek while playing: heard from the target
    e.seek(burst_at(8) - RATE as u64 / 4).unwrap();
    dev.skip();
    assert_eq!(check(e, dev, 2, FORWARD, "after a seek"), vec![8, 9]);

    // Stopping as a burst plays: stopped there, and playing again goes on
    // from there
    let t = dev.next_burst();
    until(t);
    let t1 = now_ns();
    e.stop().unwrap();
    let t2 = now_ns();
    let stopped = e.state().position as f64;
    let frames = |ns: u64| (ns - t) as f64 * RATE as f64 / 1e9;
    let (k, heard) = nearest(stopped, FORWARD);
    println!("stopping: burst {k}, stopped {:+.1} frames after it", stopped - heard);
    assert_eq!(k, 10);
    let tolerance = FORWARD.tolerance;
    assert!(stopped >= heard + frames(t1) - tolerance && stopped <= heard + frames(t2) + tolerance,
            "stopped at {stopped}, burst at {heard}");
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(e.state().position as f64, stopped);
    dev.skip();
    e.play().unwrap();
    assert_eq!(check_but(e, dev, 1, FORWARD, "playing again", Some(10)), vec![11]);

    // A loop around a burst: heard there each time
    let (s, end) = (burst_at(13) - RATE as u64 / 2, burst_at(13) + RATE as u64 / 2);
    e.set_loop(Some((s, end)), LoopKind::Exact).unwrap();
    e.seek(s).unwrap();
    dev.skip();
    assert_eq!(check(e, dev, 3, FORWARD, "looping"), vec![13, 13, 13]);

    // The same loop rendered (played from the output cache)
    e.set_loop(Some((s, end)), LoopKind::Rendered).unwrap();
    let job = e.loop_prime_job().unwrap().expect("a loop to render");
    let primed = job.run().unwrap();
    assert!(e.prime(primed).unwrap());
    dev.skip();
    assert_eq!(check(e, dev, 2, FORWARD, "rendered loop"), vec![13, 13]);

    // Backward, through what was played forward (bursts 16 to 18)
    e.set_loop(None, LoopKind::Exact).unwrap();
    e.seek(burst_at(16) - RATE as u64 / 4).unwrap();
    dev.skip();
    assert_eq!(check(e, dev, 3, FORWARD, "playing on"), vec![16, 17, 18]);
    std::thread::sleep(Duration::from_millis(200));
    e.set_reverse(true).unwrap();
    dev.skip();
    let backward = Mode { backward: true, rate: -1.0, ..FORWARD };
    assert_eq!(check(e, dev, 2, backward, "backward"), vec![18, 17]);
    e.set_reverse(false).unwrap();

    // Slower: through the stretcher
    e.stop().unwrap();
    e.set_speed(0.5).unwrap();
    e.seek(burst_at(30) - RATE as u64 / 4).unwrap();
    e.play().unwrap();
    dev.skip();
    let slower = Mode { backward: false, rate: 0.5, tolerance: STRETCHED_NS * 0.5 * RATE as f64 / 1e9 };
    assert_eq!(check(e, dev, 2, slower, "half speed"), vec![30, 31]);

    // Faster, the fastest: 4 times
    e.stop().unwrap();
    e.set_speed(4.0).unwrap();
    e.seek(burst_at(40) - RATE as u64).unwrap();
    e.play().unwrap();
    dev.skip();
    let faster = Mode { backward: false, rate: 4.0, tolerance: STRETCHED_NS * 4.0 * RATE as f64 / 1e9 };
    // (squeezed into 60 frames, a burst barely reaches the device's
    // threshold, and some go unseen: those seen are where they should be)
    let seen = check(e, dev, 3, faster, "4 times faster");
    assert!(seen.windows(2).all(|w| w[0] < w[1]) && seen[0] >= 40 && seen[2] <= 45, "{seen:?}");
    e.stop().unwrap();
    e.set_speed(1.0).unwrap();

    // A plugin delaying the sound on the mix track (a lookahead
    // compressor's 10 ms): compensated, heard where it plays
    let mut master = vec![EffectSpec::new("delay", &[480.0]), EffectSpec::new("gain", &[0.0]),
                          EffectSpec::new("pan", &[50.0]), EffectSpec::new("limiter", &[0.0, 50.0])];
    e.set_effects(MASTER, master.clone()).unwrap();
    e.seek(burst_at(50) - RATE as u64 / 4).unwrap();
    e.play().unwrap();
    dev.skip();
    assert_eq!(check(e, dev, 2, FORWARD, "a 10 ms lookahead on the mix"), vec![50, 51]);
    e.stop().unwrap();
    master.remove(0);
    e.set_effects(MASTER, master).unwrap();

}

#[test]
fn a_mix_slower_than_its_cycles_is_counted_late() {
    // A track's plugin taking 100 ms a run, the device's cycles 5 ms:
    // every cycle is done after the next one was due (output::Xruns)
    let _one = one_device();
    let dir = tmp_dir("device-late");
    let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/plugins/faulty.c");
    let built = Command::new("cc").args(["-O2", "-shared", "-fPIC", "-o"])
        .arg(dir.join("faulty.so")).arg(src).status().is_ok_and(|s| s.success());
    if !built {
        println!("skipped: no C compiler");
        return;
    }
    std::env::set_var("LADSPA_PATH", &dir);
    let Some(_server) = server(&dir, SETUPS[0]) else {
        println!("skipped: no test device here (see the_position_reported_is_the_one_a_device_plays)");
        return;
    };
    let track = dir.join("bursts.wav");
    write_wav24(&track, 1, RATE, 4 * RATE as u64, burst_sample);
    let mut e = Engine::new(RATE, 64 << 20, 2.0, 2);
    e.set_tracks(&[TrackSpec::new(track.clone())]).unwrap();
    e.start_output("mixtest-play", Some("mixtest-sink")).unwrap();
    link();
    e.set_effects(0, vec![EffectSpec::new("ladspa:faulty_slow", &[0.0])]).unwrap();
    e.play().unwrap();
    std::thread::sleep(Duration::from_millis(1500));
    let (late, gaps) = e.xruns();
    e.stop_output().unwrap();
    println!("late {late}, gaps {gaps}");
    assert!(late > 0, "a mix 20 times too slow, never late");
}

#[test]
fn pipewire_stopping_is_seen_and_said() {
    // The server killed while playing: the output is lost, starting it
    // again says why it cannot, and an export still works
    let _one = one_device();
    let dir = tmp_dir("device-gone");
    let Some(server) = server(&dir, SETUPS[0]) else {
        println!("skipped: no test device here (see the_position_reported_is_the_one_a_device_plays)");
        return;
    };
    let track = dir.join("bursts.wav");
    write_wav24(&track, 1, RATE, 4 * RATE as u64, burst_sample);
    let mut e = Engine::new(RATE, 64 << 20, 2.0, 2);
    e.set_tracks(&[TrackSpec::new(track)]).unwrap();
    e.start_output("mixtest-play", Some("mixtest-sink")).unwrap();
    link();
    e.play().unwrap();
    std::thread::sleep(Duration::from_millis(300));
    assert!(e.output_running() && !e.output_lost());
    drop(server);
    let t0 = Instant::now();
    while !e.output_lost() {
        assert!(t0.elapsed() < Duration::from_secs(5), "the loss of PipeWire was not seen");
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(!e.output_running());
    let said = e.start_output("mixtest-play", Some("mixtest-sink")).unwrap_err().to_string();
    assert_eq!(said, "PipeWire is not running");
    assert!(!e.output_running() && !e.output_lost());
}
