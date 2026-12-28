// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! LV2 hosting: SWH plugins against their LADSPA twins, other plugins load
//! and run

use mixengine::effects::{self, Chain, EffectSpec, MAX_FRAMES, new_buffers};

fn noise(n: usize, c: usize) -> f32 {
    let mut x = (n as u64).wrapping_mul(6364136223846793005).wrapping_add(c as u64 * 977 + 1);
    x ^= x >> 33;
    x = x.wrapping_mul(0xff51afd7ed558ccd);
    x ^= x >> 29;
    let level = if (n / 20000) % 2 == 1 { 0.9 } else { 0.1 };
    (x as i64 as f64 / i64::MAX as f64 * level) as f32
}

fn render(specs: &[EffectSpec], ch: usize, frames: usize) -> Vec<Vec<f32>> {
    let mut chain = Chain::new(specs, ch, 48000);
    let mut out = vec![Vec::new(); 2];
    let mut bufs = new_buffers();
    let mut at = 0;
    while at < frames {
        let k = (frames - at).min(MAX_FRAMES);
        for (c, buf) in bufs.iter_mut().enumerate().take(ch) {
            for (i, x) in buf[..k].iter_mut().enumerate() {
                *x = noise(at + i, c);
            }
        }
        let och = chain.process(&mut bufs, &[(at as u64, k)]);
        for c in 0..2 {
            out[c].extend_from_slice(&bufs[c.min(och - 1)][..k]);
        }
        at += k;
    }
    out
}

fn lv2_available(uri: &str) -> bool {
    effects::describe(&format!("lv2:{uri}"), 48000).is_ok()
}

#[test]
fn swh_lv2_matches_ladspa() {
    let cases: [(&str, &str, &[f32]); 2] = [
        ("http://plugin.org.uk/swh-plugins/sc4", "sc4", &[0.0, 10.0, 200.0, -25.0, 8.0, 3.0, 6.0]),
        ("http://plugin.org.uk/swh-plugins/hardLimiter", "hardLimiter", &[-6.0, 1.0, 0.0]),
    ];
    for (uri, label, params) in cases {
        if !lv2_available(uri) {
            eprintln!("{uri} not installed, skipped");
            continue;
        }
        let lv2 = effects::describe(&format!("lv2:{uri}"), 48000).unwrap();
        let ladspa = effects::describe(&format!("ladspa:{label}"), 48000).unwrap();
        assert_eq!(lv2.len(), ladspa.len(), "{label}: parameter count");
        for ch in [1, 2] {
            let a = render(&[EffectSpec::new(&format!("lv2:{uri}"), params)], ch, 60_000);
            let b = render(&[EffectSpec::new(&format!("ladspa:{label}"), params)], ch, 60_000);
            // (the same code built twice: on arm64 the compiler fuses
            // multiply-adds its own way in each, sc4 then differing by
            // 1.4e-6 at most, -117 dB; a port or a parameter hosted
            // wrong differs far more)
            let most = a.iter().zip(&b).flat_map(|(x, y)| x.iter().zip(y))
                .map(|(x, y)| (x - y).abs()).fold(0f32, f32::max);
            assert!(most <= 1e-5, "{label} with {ch} channels: LV2 and LADSPA differ by {most}");
            assert!(a[0].iter().any(|&v| v != 0.0));
        }
    }
}

#[test]
fn other_lv2_plugins_run_or_fail_cleanly() {
    for uri in ["http://calf.sourceforge.net/plugins/Compressor",
                "http://gareus.org/oss/lv2/fil4#stereo",
                "http://gareus.org/oss/lv2/dpl#stereo",
                "http://lsp-plug.in/plugins/lv2/compressor_stereo"] {
        if !lv2_available(uri) {
            eprintln!("{uri} not installed, skipped");
            continue;
        }
        let params = effects::describe(&format!("lv2:{uri}"), 48000).unwrap();
        let chain = Chain::new(&[EffectSpec::new(&format!("lv2:{uri}"), &[])], 2, 48000);
        match chain.missing.first() {
            None => {
                let out = render(&[EffectSpec::new(&format!("lv2:{uri}"), &[])], 2, 20_000);
                assert!(out.iter().flatten().all(|v| v.is_finite()), "{uri}: non-finite output");
                eprintln!("{uri}: {} parameters, runs", params.len());
            }
            Some((_, e)) => eprintln!("{uri}: refused: {e}"),
        }
    }
    if effects::lv2::uris().is_empty() {
        eprintln!("no LV2 plugins installed: none tried");
    }
}

#[test]
fn catalog_describes_parameter_types_and_units() {
    let catalog = effects::catalog(48000);
    let find = |kind: &str| catalog.iter().find(|e| e.kind == kind);
    let param = |kind: &str, name: &str| find(kind).and_then(|e| e.params.iter()
        .find(|p| p.name == name).cloned());
    // Builtins
    let cutoff = param("lowpass", "cutoff-freq").unwrap();
    assert!(cutoff.logarithmic && cutoff.unit.as_deref() == Some("Hz"));
    assert_eq!(param("gain", "gain-db").unwrap().unit.as_deref(), Some("dB"));
    // Plugins without audio inputs are left out (an oscillator)
    assert!(catalog.iter().all(|e| e.audio_in > 0 && e.audio_out > 0));
    // LV2: choices with labels, units, logarithmic
    if let Some(room) = param("lv2:http://calf.sourceforge.net/plugins/Reverb", "Room size") {
        assert_eq!(room.kind, effects::ParamKind::Choice);
        assert_eq!(room.choices[0], (0.0, "Small".to_string()));
        let decay = param("lv2:http://calf.sourceforge.net/plugins/Reverb", "Decay time").unwrap();
        assert!(decay.logarithmic && decay.unit.as_deref() == Some("s"));
    }
    // LV2 lv2:sampleRate bounds are fractions of the rate
    if let Some(f) = param("lv2:http://plugin.org.uk/swh-plugins/buttlow_iir", "Cutoff Frequency (Hz)") {
        assert!((f.max - 21600.0).abs() < 1.0 && f.default > 1000.0, "{f:?}");
    }
    // LADSPA: toggles, and sample-rate bounds scaled
    if let Some(lpf) = param("ladspa:lpf", "Cutoff Frequency (Hz)") {
        assert!(lpf.max > 1000.0 && lpf.logarithmic, "{lpf:?}");
    }
    if let Some(e) = find("ladspa:zita-reverb") {
        assert!(e.params.len() > 5 && e.maker.contains("Fons"), "{e:?}");
    }
}

#[test]
fn plugins_using_the_worker_load_and_run() {
    // Dragonfly requires worker:schedule (its GUI sends it state through it)
    for uri in ["urn:dragonfly:room", "urn:dragonfly:plate",
                "https://github.com/michaelwillis/dragonfly-reverb"] {
        if !lv2_available(uri) {
            eprintln!("{uri} not installed, skipped");
            continue;
        }
        let kind = format!("lv2:{uri}");
        assert!(effects::catalog(48000).iter().any(|e| e.kind == kind), "{uri} not in the catalog");
        let chain = Chain::new(&[EffectSpec::new(&kind, &[])], 2, 48000);
        assert!(chain.missing.is_empty(), "{uri}: {:?}", chain.missing);
        // Noise then silence: the reverb rings on
        let mut chain = chain;
        let mut bufs = new_buffers();
        let mut tail = 0.0f64;
        for b in 0..400 {
            let at = b * MAX_FRAMES;
            for (c, buf) in bufs.iter_mut().enumerate().take(2) {
                for (i, x) in buf[..MAX_FRAMES].iter_mut().enumerate() {
                    *x = if b < 200 { noise(at + i, c) } else { 0.0 };
                }
            }
            chain.process(&mut bufs, &[(at as u64, MAX_FRAMES)]);
            assert!(bufs.iter().flatten().all(|v| v.is_finite()), "{uri}: non-finite output");
            if (200..220).contains(&b) {
                tail += bufs.iter().flatten().map(|&v| (v as f64).powi(2)).sum::<f64>();
            }
        }
        assert!(tail > 1e-3, "{uri}: no reverb tail ({tail})");
    }
}

#[test]
fn sidechain_inputs_are_not_track_channels() {
    // The mono sidechain compressor: one main input, one sidechain; on a
    // stereo track it runs once per channel and both sides come out
    let uri = "lv2:http://lsp-plug.in/plugins/lv2/sc_compressor_mono";
    if !lv2_available(&uri[4..]) {
        return;
    }
    assert_eq!(effects::output_channels(uri, 2).unwrap(), 2);
    assert_eq!(effects::output_channels(uri, 1).unwrap(), 1);
    let out = render(&[EffectSpec::new(uri, &[])], 2, 48000);
    let energy = |c: &[f32]| c[24000..].iter().map(|x| (x * x) as f64).sum::<f64>();
    assert!(energy(&out[0]) > 0.0 && energy(&out[1]) > 0.0);
    assert_ne!(out[0][30000..30100], out[1][30000..30100]);
    // The stereo one: two main inputs, two sidechain ones
    let uri = "lv2:http://lsp-plug.in/plugins/lv2/sc_compressor_stereo";
    assert_eq!(effects::output_channels(uri, 2).unwrap(), 2);
}

#[test]
fn ladspa_sidechain_inputs_are_not_track_channels() {
    // SWH's sc2: a sidechain input, then the main one, one output; on a
    // stereo track it runs once per channel and both sides come out
    for label in ["ladspa:sc2", "ladspa:http://lsp-plug.in/plugins/ladspa/sc_compressor_mono"] {
        if effects::describe(label, 48000).is_err() {
            eprintln!("{label} not installed, skipped");
            continue;
        }
        assert_eq!(effects::output_channels(label, 2).unwrap(), 2, "{label}");
        assert_eq!(effects::output_channels(label, 1).unwrap(), 1, "{label}");
        let out = render(&[EffectSpec::new(label, &[])], 2, 48000);
        let energy = |c: &[f32]| c[24000..].iter().map(|x| (x * x) as f64).sum::<f64>();
        assert!(energy(&out[0]) > 0.0 && energy(&out[1]) > 0.0, "{label}");
        assert_ne!(out[0][30000..30100], out[1][30000..30100], "{label}");
    }
    // sc3: a sidechain and two main inputs, two outputs
    if effects::describe("ladspa:sc3", 48000).is_ok() {
        assert_eq!(effects::output_channels("ladspa:sc3", 1).unwrap(), 2);
        let out = render(&[EffectSpec::new("ladspa:sc3", &[])], 2, 48000);
        assert_ne!(out[0][30000..30100], out[1][30000..30100]);
    }
}

#[test]
fn a_compressor_listens_to_its_sidechain() {
    // A steady sound compressed while its sidechain is loud, once told to
    // listen to it: LV2, LADSPA and CLAP
    let lsp = "http://lsp-plug.in/plugins";
    let kinds = [("ladspa:sc2".to_string(), ""), ("ladspa:sc3".to_string(), "Chain balance"),
                 (format!("lv2:{lsp}/lv2/sc_compressor_mono"), "Sidechain type"),
                 (format!("lv2:{lsp}/lv2/sc_compressor_stereo"), "Sidechain type"),
                 (format!("ladspa:{lsp}/ladspa/sc_compressor_mono"), "Sidechain type"),
                 ("clap:in.lsp-plug.sc_compressor_stereo".to_string(), "Sidechain type"),
                 ("lv2:http://calf.sourceforge.net/plugins/SidechainCompressor".to_string(),
                  "S/C Route")];
    for (kind, switch) in &kinds {
        let Ok(params) = effects::describe(kind, 48000) else {
            eprintln!("{kind} not installed, skipped");
            continue;
        };
        assert!(effects::sidechain_channels(kind, 48000) > 0, "{kind}");
        let values: Vec<f32> = params.iter().map(|p| match &p.name[..] {
            n if n == *switch => p.choices.iter().find(|c| c.1 == "External").map_or(
                if p.max > 1.0 { 2.0 } else { 1.0 }, |c| c.0),
            // (low enough for what it is given)
            n if n == "Threshold" || n.starts_with("Threshold level") || n.starts_with("Attack threshold") => {
                p.min + (p.max - p.min) * 0.01
            }
            n if n.starts_with("Ratio") => p.max.min(10.0),
            _ => p.default,
        }).collect();
        let mut e = effects::create(kind, 2, 48000).unwrap();
        for (i, &v) in values.iter().enumerate() {
            e.set_param(i, v);
        }
        // The level it gives: before, during and after the sidechain sounds
        let mut level = |loud: bool| {
            let mut bufs = new_buffers();
            let mut sum = 0f32;
            for b in 0..200 {
                let side: Vec<f32> = (0..MAX_FRAMES).map(|i| 0.7 * noise(b * MAX_FRAMES + i, 0)).collect();
                for (c, buf) in bufs.iter_mut().enumerate() {
                    e.set_sidechain(c, loud.then_some(&side[..]));
                    for (i, x) in buf.iter_mut().enumerate() {
                        *x = 0.01 * ((b * MAX_FRAMES + i) as f32 * 0.05).sin();
                    }
                }
                e.process(&mut bufs, 0..MAX_FRAMES);
                if b >= 150 {
                    sum += bufs[0].iter().chain(&bufs[1][..]).map(|x| x * x).sum::<f32>();
                }
            }
            sum.sqrt()
        };
        let (before, during, after) = (level(false), level(true), level(false));
        eprintln!("{kind}: {before} {during} {after}");
        assert!(before > 0.0 && during < 0.7 * before && after > 0.9 * before,
                "{kind}: {before} {during} {after}");
    }
}

#[test]
fn a_clap_sidechain_in_two_ports_gets_both_sides() {
    // LSP's stereo multiband plugins have a port for each side in CLAP: the
    // same sound as in LV2, whichever side the sidechain is loud on
    for name in ["mb_ringmod_sc_stereo", "sc_mb_limiter_stereo"] {
        let kinds = [format!("lv2:http://lsp-plug.in/plugins/lv2/{name}"),
                     format!("clap:in.lsp-plug.{name}")];
        if kinds.iter().any(|k| effects::describe(k, 48000).is_err()) {
            eprintln!("{name} not installed, skipped");
            continue;
        }
        let levels = kinds.map(|kind| {
            assert_eq!(effects::sidechain_channels(&kind, 48000), 2, "{kind}");
            let mut e = effects::create(&kind, 2, 48000).unwrap();
            for (i, p) in effects::describe(&kind, 48000).unwrap().iter().enumerate() {
                if let Some(c) = p.choices.iter().find(|c| c.1 == "External") {
                    e.set_param(i, c.0);
                }
            }
            [(0.7f32, 0.7f32), (0.7, 0.0), (0.0, 0.7)].map(|gains| {
                let mut sums = [0f32; 2];
                for b in 0..200 {
                    let sine = |g: f32| -> Vec<f32> {
                        (0..MAX_FRAMES).map(|i| g * ((b * MAX_FRAMES + i) as f32 * 0.13).sin())
                            .collect()
                    };
                    e.set_sidechain(0, Some(&sine(gains.0)));
                    e.set_sidechain(1, Some(&sine(gains.1)));
                    let mut bufs = new_buffers();
                    for buf in bufs.iter_mut() {
                        buf.copy_from_slice(&sine(0.3));
                    }
                    e.process(&mut bufs, 0..MAX_FRAMES);
                    if b >= 150 {
                        for (sum, buf) in sums.iter_mut().zip(&bufs) {
                            *sum += buf.iter().map(|x| x * x).sum::<f32>();
                        }
                    }
                }
                sums.map(f32::sqrt)
            })
        });
        for (a, b) in levels[0].iter().flatten().zip(levels[1].iter().flatten()) {
            assert!((a - b).abs() < 0.02 * a.max(1.0), "{name}: {levels:?}");
        }
    }
}
