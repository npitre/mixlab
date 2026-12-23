// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Checking an effect for faults: crashes, NaN or infinite output,
//! blow-ups, silence, CPU cost (mixlab-check-plugins runs every effect of
//! the catalog through this, each in a process of its own: a crashing or
//! hanging plugin takes only that process down, and the caller reports it)
//!
//! 2 s at its defaults, then 2 s with every parameter set at random within
//! its range (a new draw every 0.25 s), then 2 s at its defaults again, on
//! a stereo input of noise and tones at -12 dBFS.  A silent output is
//! reported, not counted as a failure (gates, dry/wet at zero...); a
//! blow-up only counts at the defaults (random settings can legitimately
//! be extreme).  Levels are given per phase.

use std::time::{Duration, Instant};

use super::{ParamInfo, ParamKind, MAX_FRAMES};

/// Small deterministic generator
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> f32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 40) as f32 / (1u64 << 24) as f32
    }
}

fn random_value(p: &ParamInfo, rng: &mut Rng) -> f32 {
    let r = rng.next();
    match p.kind {
        ParamKind::Toggle => if r < 0.5 { 0.0 } else { 1.0 },
        ParamKind::Choice if !p.choices.is_empty() =>
            p.choices[((r * p.choices.len() as f32) as usize).min(p.choices.len() - 1)].0,
        _ => {
            let (lo, hi) = (if p.min > f32::MIN { p.min } else { p.default - 100.0 },
                            if p.max < f32::MAX { p.max } else { p.default + 100.0 });
            let v = if p.logarithmic && lo > 0.0 && hi > 0.0 {
                (lo.ln() + r * (hi.ln() - lo.ln())).exp()
            } else {
                lo + r * (hi - lo)
            };
            if p.kind == ParamKind::Integer { v.round() } else { v }
        }
    }
}

/// Check the effect `kind` at `rate`.  `report` gets the result line,
/// "STATUS KIND: details", before the effect is freed: some plugins crash
/// in their destructor, a fault of its own that the caller tells apart by
/// the line having come first.  STATUS: OK, SILENT, BLOWUP, NAN, REFUSED
/// (the effect cannot be created) or ERROR (unknown effect).
pub fn check(kind: &str, rate: u32, report: impl FnOnce(&str)) {
    let params = match super::describe(kind, rate) {
        Ok(p) => p,
        Err(e) => return report(&format!("ERROR {kind}: {e}")),
    };
    let mut effect = match super::create(kind, 2, rate) {
        Ok(e) => e,
        Err(e) => return report(&format!("REFUSED {kind}: {e}")),
    };
    let ch_out = effect.channels_out();
    let mut bufs = super::new_buffers();
    let mut rng = Rng(0x2545F4914F6CDD1D);
    let mut noise = Rng(0x9E3779B97F4A7C15);
    let seconds = 6.0;
    let total = (seconds * rate as f64) as usize;
    let (mut peak, mut energy) = ([0f32; 3], [0f64; 3]);
    let mut bad: Option<String> = None;
    let mut cpu = Duration::ZERO;
    let mut f = 0;
    while f < total {
        let n = MAX_FRAMES.min(total - f);
        let phase = f * 3 / total; // 0: defaults, 1: random, 2: defaults
        if phase == 1 && f % (rate as usize / 4) < MAX_FRAMES {
            for (i, p) in params.iter().enumerate() {
                effect.set_param(i, random_value(p, &mut rng));
            }
        }
        if phase == 2 && (f - MAX_FRAMES) * 3 / total == 1 {
            for (i, p) in params.iter().enumerate() {
                effect.set_param(i, p.default);
            }
        }
        for i in 0..n {
            let t = (f + i) as f32 / rate as f32;
            let tone = (t * 220.0 * std::f32::consts::TAU).sin() * 0.15
                + (t * 1760.0 * std::f32::consts::TAU).sin() * 0.05;
            bufs[0][i] = tone + (noise.next() - 0.5) * 0.1;
            bufs[1][i] = tone * 0.8 + (noise.next() - 0.5) * 0.1;
        }
        let t0 = Instant::now();
        effect.process(&mut bufs, 0..n);
        cpu += t0.elapsed();
        for buf in &bufs[..ch_out] {
            for &y in &buf[..n] {
                if !y.is_finite() {
                    bad.get_or_insert_with(|| format!("non-finite output at {:.2}s (phase {phase})",
                                                       f as f32 / rate as f32));
                } else {
                    peak[phase] = peak[phase].max(y.abs());
                    energy[phase] += (y * y) as f64;
                }
            }
        }
        f += n;
    }
    let realtime = cpu.as_secs_f64() / seconds * 100.0;
    let db = |e: f64| 10.0 * (e / (total as f64 / 3.0 * ch_out as f64)).max(1e-30).log10();
    let levels = format!("rms {:.0}/{:.0}/{:.0} dB, peak {:.1}/{:.1}/{:.1}, {:.2}% CPU",
                         db(energy[0]), db(energy[1]), db(energy[2]), peak[0], peak[1], peak[2],
                         realtime);
    let status = if let Some(b) = bad {
        format!("NAN {kind}: {b}; {levels}")
    } else if peak[0].max(peak[2]) > 16.0 {
        // At its defaults, more than 24 dB above the input's full scale
        format!("BLOWUP {kind}: {levels}")
    } else if db(energy[0]) < -120.0 && db(energy[2]) < -120.0 {
        format!("SILENT {kind}: {levels}")
    } else {
        format!("OK {kind}: {levels}")
    };
    report(&status);
    drop(effect);
}
