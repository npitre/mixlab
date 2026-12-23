// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Parameter envelopes: points joined by straight lines
//!
//! As ecasound's -klg: before the first point the value is the first
//! point's, after the last the last point's.  Points at the same time make
//! a step.  Envelopes are immutable; changing one means swapping in a new
//! one.

#[derive(Clone, Debug, PartialEq)]
pub struct Envelope {
    /// (frame, value), sorted by frame
    points: Vec<(u64, f32)>,
}

impl Envelope {
    /// From (frame, value) points (sorted here, stable for equal frames);
    /// non-finite values are left out (a NaN or an infinity would make
    /// the values between NaN, which effects cannot use)
    pub fn new(mut points: Vec<(u64, f32)>) -> Option<Self> {
        points.retain(|p| p.1.is_finite());
        if points.is_empty() {
            return None;
        }
        points.sort_by_key(|p| p.0);
        Some(Envelope { points })
    }

    /// From (seconds, value) points
    pub fn from_seconds(points: &[(f64, f32)], rate: u32) -> Option<Self> {
        Self::new(points.iter()
            .map(|&(t, v)| ((t.max(0.0) * rate as f64).round() as u64, v))
            .collect())
    }

    pub fn points(&self) -> &[(u64, f32)] {
        &self.points
    }

    /// The same envelope at another rate: each point's frame scaled from
    /// `from` to `to` frames per second, rounded (points at the same frame
    /// stay so: a step stays a step)
    pub fn rescaled(&self, from: u32, to: u32) -> Envelope {
        let scale = |f: u64| ((f as u128 * to as u128 + from as u128 / 2) / from as u128) as u64;
        Envelope { points: self.points.iter().map(|&(f, v)| (scale(f), v)).collect() }
    }

    /// Index of the segment containing frame f: the last point at or
    /// before f (None before the first point)
    fn segment(&self, f: u64) -> Option<usize> {
        let i = self.points.partition_point(|p| p.0 <= f);
        if i == 0 { None } else { Some(i - 1) }
    }

    /// Value at frame f
    pub fn value(&self, f: u64) -> f32 {
        match self.segment(f) {
            None => self.points[0].1,
            Some(i) if i + 1 == self.points.len() => self.points[i].1,
            Some(i) => {
                let (p0, v0) = self.points[i];
                let (p1, v1) = self.points[i + 1];
                // As ecasound's generic linear envelope
                (((f - p0) as f64 * v1 as f64 + (p1 - f) as f64 * v0 as f64)
                    / (p1 - p0) as f64) as f32
            }
        }
    }

    /// Values for frames start.. into out (as value() for each, but the
    /// segment found once for all its frames)
    pub fn fill(&self, start: u64, out: &mut [f32]) {
        let mut f = start;
        let mut k = 0;
        while k < out.len() {
            let seg = self.segment(f);
            let next = seg.map_or(0, |i| i + 1);
            let n = match self.points.get(next) {
                Some(p) => ((p.0 - f) as usize).min(out.len() - k),
                None => out.len() - k,
            };
            let run = &mut out[k..k + n];
            match seg {
                None => run.fill(self.points[0].1),
                Some(i) if i + 1 == self.points.len() => run.fill(self.points[i].1),
                Some(i) => {
                    let (p0, v0) = self.points[i];
                    let (p1, v1) = self.points[i + 1];
                    if v0 == v1 {
                        run.fill(v0);
                    } else {
                        // value()'s formula, its integer distances counted
                        // in f64 (exact below 2^53 frames)
                        let (v0, v1) = (v0 as f64, v1 as f64);
                        let d = (p1 - p0) as f64;
                        let a0 = (f - p0) as f64;
                        let b0 = (p1 - f) as f64;
                        for (j, o) in run.iter_mut().enumerate() {
                            let j = j as f64;
                            *o = (((a0 + j) * v1 + (b0 - j) * v0) / d) as f32;
                        }
                    }
                }
            }
            f += n as u64;
            k += n;
        }
    }

    /// The first point strictly after frame f
    pub fn next_point(&self, f: u64) -> Option<u64> {
        let i = self.points.partition_point(|p| p.0 <= f);
        self.points.get(i).map(|p| p.0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linear_between_points_constant_outside() {
        let e = Envelope::new(vec![(100, 0.0), (200, 10.0), (300, 10.0), (300, -5.0)]).unwrap();
        assert_eq!(e.value(0), 0.0);
        assert_eq!(e.value(100), 0.0);
        assert_eq!(e.value(150), 5.0);
        assert_eq!(e.value(199), 9.9);
        assert_eq!(e.value(250), 10.0);
        // A step: the second point at the same frame wins from there on
        assert_eq!(e.value(299), 10.0);
        assert_eq!(e.value(300), -5.0);
        assert_eq!(e.value(1000), -5.0);
        assert_eq!(e.next_point(150), Some(200));
        assert_eq!(e.next_point(300), None);
        let mut out = vec![0f32; 300];
        e.fill(50, &mut out);
        for (k, v) in out.iter().enumerate() {
            assert_eq!(*v, e.value(50 + k as u64));
        }
    }

    #[test]
    fn fill_is_value_at_every_frame() {
        // Ramps, flats, steps, odd lengths; blocks starting anywhere
        let e = Envelope::new(vec![(7, -3.3), (500, 12.7), (501, 12.7), (900, 0.1),
                                   (900, 4.0), (1777, -60.0), (5000, -60.0), (5003, 1.0)])
            .unwrap();
        let mut out = vec![0f32; 997];
        for start in [0u64, 3, 7, 450, 899, 900, 1500, 4999, 6000] {
            e.fill(start, &mut out);
            for (k, v) in out.iter().enumerate() {
                assert_eq!(v.to_bits(), e.value(start + k as u64).to_bits(), "frame {}", start + k as u64);
            }
        }
    }

    #[test]
    fn from_seconds() {
        let e = Envelope::from_seconds(&[(1.0, 1.0), (0.5, 0.0)], 48000).unwrap();
        assert_eq!(e.points(), &[(24000, 0.0), (48000, 1.0)]);
        assert!(Envelope::from_seconds(&[], 48000).is_none());
    }
}
