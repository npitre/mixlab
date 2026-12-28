// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Cache of the mixed output, for playing backward
//!
//! Forward playback writes every clean block of the mix (no fade) here,
//! before the master limiter; playing backward reads it in reverse and
//! never mixes anything.  A rendered loop (see mixer.rs) is stored here
//! and read in both directions.  Only the mixer (the real-time
//! thread) uses it: no locks, no atomics, all memory allocated up front.
//!
//! The cache holds stereo pages of OPAGE frames.  Each page keeps the
//! range of frames it holds; a write next to or across that range extends
//! it, a write elsewhere in the page replaces it (the newest wins).  When
//! every slot is in use, a new page replaces the one least recently
//! written or read.  Any change to the mix (`flush`) invalidates every
//! page at once by bumping a generation number.  See
//! docs/technical/ENGINE_DESIGN.md, "Playing backward".

/// Frames per page
pub const OPAGE: usize = 4096;
const NONE: u32 = u32::MAX;

pub struct OutCache {
    /// slots × [left OPAGE, right OPAGE]
    data: Vec<f32>,
    slots: Vec<Slot>,
    /// Page number -> slot (NONE if not cached); without an end, the page
    /// number modulo its length, more than the slots: two pages in the same
    /// place are never both recent, and a slot says which page it has
    index: Vec<u32>,
    endless: bool,
    generation: u64,
    tick: u64,
}

#[derive(Clone, Copy)]
struct Slot {
    page: u64,
    generation: u64,
    /// Frames [lo, hi) of the page are valid
    lo: usize,
    hi: usize,
    used: u64,
}

impl OutCache {
    /// A cache of about `bytes` for a project of `frames` frames (0: one
    /// without an end, see Mixer::sounds)
    pub fn new(bytes: usize, frames: u64) -> Self {
        let slots = (bytes / (OPAGE * 2 * 4)).max(2);
        let endless = frames == 0;
        let pages = if endless { 2 * slots } else { (frames / OPAGE as u64 + 1) as usize };
        OutCache {
            // Zeroed allocation: the system maps the pages lazily
            data: vec![0.0; slots * OPAGE * 2],
            slots: vec![Slot { page: u64::MAX, generation: 0, lo: 0, hi: 0, used: 0 }; slots],
            index: vec![NONE; pages],
            endless,
            generation: 1,
            tick: 0,
        }
    }

    /// Forget everything (the mix changed)
    pub fn flush(&mut self) {
        self.generation += 1;
    }

    /// Where a page is in the index (past its end: nowhere)
    fn at(&self, page: u64) -> usize {
        if self.endless { (page % self.index.len() as u64) as usize } else { page as usize }
    }

    fn slot_of(&self, page: u64) -> Option<usize> {
        let s = *self.index.get(self.at(page))?;
        if s == NONE {
            return None;
        }
        let slot = &self.slots[s as usize];
        (slot.page == page && slot.generation == self.generation).then_some(s as usize)
    }

    /// A slot for a page: a free or stale one, else the least recently used
    fn allocate(&mut self, page: u64) -> usize {
        let generation = self.generation;
        let s = self.slots.iter().position(|s| s.generation != generation)
            .unwrap_or_else(|| {
                (0..self.slots.len()).min_by_key(|&i| self.slots[i].used).unwrap()
            });
        let (old, new) = (self.at(self.slots[s].page), self.at(page));
        if let Some(i) = self.index.get_mut(old) {
            if *i == s as u32 {
                *i = NONE;
            }
        }
        self.index[new] = s as u32;
        self.slots[s] = Slot { page, generation, lo: 0, hi: 0, used: 0 };
        s
    }

    /// Store frames [pos, pos + l.len()) of the mix
    pub fn write(&mut self, pos: u64, l: &[f32], r: &[f32]) {
        self.tick += 1;
        let mut done = 0;
        while done < l.len() {
            let f = pos + done as u64;
            let page = f / OPAGE as u64;
            if self.at(page) >= self.index.len() {
                return;
            }
            let off = (f % OPAGE as u64) as usize;
            let n = (l.len() - done).min(OPAGE - off);
            let s = match self.slot_of(page) {
                Some(s) => s,
                None => self.allocate(page),
            };
            let base = s * OPAGE * 2;
            self.data[base + off..base + off + n].copy_from_slice(&l[done..done + n]);
            self.data[base + OPAGE + off..base + OPAGE + off + n]
                .copy_from_slice(&r[done..done + n]);
            let slot = &mut self.slots[s];
            if slot.hi > slot.lo && off <= slot.hi && off + n >= slot.lo {
                slot.lo = slot.lo.min(off);
                slot.hi = slot.hi.max(off + n);
            } else {
                slot.lo = off;
                slot.hi = off + n;
            }
            slot.used = self.tick;
            done += n;
        }
    }

    /// How many frames right before `end` are cached, without a gap (at
    /// most `max`)
    pub fn available_before(&self, end: u64, max: usize) -> usize {
        let mut got = 0;
        let mut f = end;
        while got < max && f > 0 {
            let page = (f - 1) / OPAGE as u64;
            let off = ((f - 1) % OPAGE as u64) as usize + 1; // frames of the page up to f
            let Some(s) = self.slot_of(page) else { break };
            let slot = &self.slots[s];
            if off > slot.hi || off <= slot.lo {
                break;
            }
            let n = off - slot.lo;
            got += n;
            if slot.lo > 0 {
                break;
            }
            f -= n as u64;
        }
        got.min(max)
    }

    /// How many frames from `start` on are cached, without a gap (at most
    /// `max`)
    pub fn available_after(&self, start: u64, max: usize) -> usize {
        let mut got = 0;
        let mut f = start;
        while got < max {
            let page = f / OPAGE as u64;
            let off = (f % OPAGE as u64) as usize;
            let Some(s) = self.slot_of(page) else { break };
            let slot = &self.slots[s];
            if off < slot.lo || off >= slot.hi {
                break;
            }
            let n = slot.hi - off;
            got += n;
            if slot.hi < OPAGE {
                break;
            }
            f += n as u64;
        }
        got.min(max)
    }

    /// Read frames [start, start + n) forward.  The frames must be
    /// available (`available_after`).
    pub fn read_forward(&mut self, start: u64, l: &mut [f32], r: &mut [f32]) {
        self.tick += 1;
        let mut f = start;
        let mut i = 0;
        while i < l.len() {
            let page = f / OPAGE as u64;
            let off = (f % OPAGE as u64) as usize;
            let n = (l.len() - i).min(OPAGE - off);
            let s = self.slot_of(page).expect("read_forward: frames not cached");
            self.slots[s].used = self.tick;
            let base = s * OPAGE * 2;
            l[i..i + n].copy_from_slice(&self.data[base + off..base + off + n]);
            r[i..i + n].copy_from_slice(&self.data[base + OPAGE + off..base + OPAGE + off + n]);
            i += n;
            f += n as u64;
        }
    }

    /// Read frames [end - n, end) backward: l[0] is frame end - 1.  The
    /// frames must be available (`available_before`).
    pub fn read_backward(&mut self, end: u64, l: &mut [f32], r: &mut [f32]) {
        self.tick += 1;
        let mut f = end;
        let mut i = 0;
        while i < l.len() {
            let page = (f - 1) / OPAGE as u64;
            let off = ((f - 1) % OPAGE as u64) as usize + 1;
            let n = (l.len() - i).min(off);
            let s = self.slot_of(page).expect("read_backward: frames not cached");
            self.slots[s].used = self.tick;
            let base = s * OPAGE * 2;
            for k in 0..n {
                l[i + k] = self.data[base + off - 1 - k];
                r[i + k] = self.data[base + OPAGE + off - 1 - k];
            }
            i += n;
            f -= n as u64;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ramp(pos: u64, n: usize) -> (Vec<f32>, Vec<f32>) {
        ((0..n).map(|i| (pos + i as u64) as f32).collect(),
         (0..n).map(|i| -((pos + i as u64) as f32)).collect())
    }

    fn write(c: &mut OutCache, pos: u64, n: usize) {
        let (l, r) = ramp(pos, n);
        c.write(pos, &l, &r);
    }

    #[test]
    fn reads_back_what_was_written_across_pages() {
        let mut c = OutCache::new(1 << 20, 100_000);
        write(&mut c, 1000, 3 * OPAGE);
        let end = 1000 + 3 * OPAGE as u64;
        assert_eq!(c.available_before(end, usize::MAX), 3 * OPAGE);
        assert_eq!(c.available_before(end - 10, usize::MAX), 3 * OPAGE - 10);
        assert_eq!(c.available_before(end, 500), 500);
        assert_eq!(c.available_before(end + 1, 10), 0);
        assert_eq!(c.available_before(1000, 10), 0);
        let (mut l, mut r) = (vec![0.0; 2 * OPAGE], vec![0.0; 2 * OPAGE]);
        c.read_backward(end - 7, &mut l, &mut r);
        for i in 0..l.len() {
            let f = (end - 8 - i as u64) as f32;
            assert_eq!((l[i], r[i]), (f, -f), "frame {i}");
        }
        // Forward
        assert_eq!(c.available_after(1000, usize::MAX), 3 * OPAGE);
        assert_eq!(c.available_after(1010, usize::MAX), 3 * OPAGE - 10);
        assert_eq!(c.available_after(1000, 500), 500);
        assert_eq!(c.available_after(999, 10), 0);
        assert_eq!(c.available_after(end, 10), 0);
        c.read_forward(1007, &mut l, &mut r);
        for i in 0..l.len() {
            let f = (1007 + i as u64) as f32;
            assert_eq!((l[i], r[i]), (f, -f), "frame {i}");
        }
    }

    #[test]
    fn without_an_end_it_has_the_latest_frames_however_far() {
        // 8 slots: far beyond them, and after a jump, what was last written
        let mut c = OutCache::new(8 * OPAGE * 8, 0);
        for start in [0u64, 1 << 33, 5 * OPAGE as u64] {
            let len = 100 * OPAGE;
            for k in 0..len / 256 {
                write(&mut c, start + (k * 256) as u64, 256);
            }
            let end = start + len as u64;
            assert_eq!(c.available_before(end, usize::MAX), 8 * OPAGE);
            let (mut l, mut r) = (vec![0.0; 8 * OPAGE], vec![0.0; 8 * OPAGE]);
            c.read_backward(end, &mut l, &mut r);
            assert!((0..l.len()).all(|i| l[i] == (end - 1 - i as u64) as f32 && r[i] == -l[i]));
        }
    }

    #[test]
    fn writes_extend_or_replace_a_page_range() {
        let mut c = OutCache::new(1 << 20, 100_000);
        write(&mut c, 100, 200);
        write(&mut c, 300, 100); // adjacent: extends
        assert_eq!(c.available_before(400, usize::MAX), 300);
        write(&mut c, 2000, 100); // elsewhere in the page: replaces
        assert_eq!(c.available_before(400, usize::MAX), 0);
        assert_eq!(c.available_before(2100, usize::MAX), 100);
        write(&mut c, 1950, 100); // overlapping: extends
        assert_eq!(c.available_before(2100, usize::MAX), 150);
    }

    #[test]
    fn flush_forgets_everything() {
        let mut c = OutCache::new(1 << 20, 100_000);
        write(&mut c, 0, 10_000);
        c.flush();
        assert_eq!(c.available_before(10_000, usize::MAX), 0);
        write(&mut c, 0, 10_000);
        assert_eq!(c.available_before(10_000, usize::MAX), 10_000);
    }

    #[test]
    fn least_recently_used_pages_go_first() {
        // 4 slots
        let mut c = OutCache::new(4 * OPAGE * 8, 100 * OPAGE as u64);
        let p = OPAGE as u64;
        for page in 0..4 {
            write(&mut c, page * p, OPAGE);
        }
        // Reading page 0 makes page 1 the oldest
        let (mut l, mut r) = (vec![0.0; 10], vec![0.0; 10]);
        c.read_backward(p, &mut l, &mut r);
        write(&mut c, 10 * p, OPAGE);
        assert_eq!(c.available_before(p, usize::MAX), OPAGE);
        assert_eq!(c.available_before(2 * p, usize::MAX), 0);
        assert_eq!(c.available_before(4 * p, usize::MAX), 2 * OPAGE);
        // Rewriting a cached page evicts nothing
        write(&mut c, 3 * p, OPAGE);
        assert_eq!(c.available_before(p, usize::MAX), OPAGE);
        assert_eq!(c.available_before(11 * p, usize::MAX), OPAGE);
    }

    #[test]
    fn past_the_end_is_ignored() {
        let mut c = OutCache::new(1 << 20, 5000);
        write(&mut c, 4000, 5000);
        assert_eq!(c.available_before(4096 + 4096, usize::MAX), 4096 + 4096 - 4000);
    }
}
