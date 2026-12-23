// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! How late each device plays, as its driver has it
//!
//! Two devices run by one PipeWire driver do not drift apart, but where
//! the second lands against the first changes at each start, by several
//! ms, and moves for some seconds after: PipeWire fills the two devices'
//! buffers to different levels, and reports the same latency for both.
//! The driver knows: Linux gives, for any PCM running, whoever has it
//! open, how long until the last frame written is played
//! (/proc/asound/cardN/pcmMp/subS/status, `delay`, what is on its way over
//! USB included).  A thread reads it some fifty times a second while
//! outputs of their own play, and tells each feed how much later than the
//! main output its device plays (Feed::set_late); the feed's reader slides
//! there.  What is left between two devices (their converters) is the
//! same at each start: their lag (see Engine::set_lags).

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::JoinHandle;
use std::time::Duration;

use crate::feed::Feed;
use crate::output::now_ns;

/// Between two looks, and the looks a difference is taken from (half a
/// second: USB devices give their delay to the ms only)
const EVERY: Duration = Duration::from_millis(20);
const LOOKS: usize = 25;

/// Looks this far from the median (ns) are left out: between the writes
/// of one cycle to the two devices, they are a cycle apart
const APART_NS: i64 = 2_000_000;

/// A difference followed once it moved by this much (ns)
const MOVED_NS: i64 = 250_000;

/// A device later than its feed's reserve is followed beyond it only once
/// it has been for this many looks (5 s): just started, it may be for a
/// moment, and going there is a gap in the mix (see Feed::read_at)
const BEYOND: usize = 250;

/// What a feed is told of a device `late` by this much (ns), `beyond` its
/// reserve for so many looks
fn told(late: i64, reserve: i64, beyond: usize) -> i64 {
    if beyond < BEYOND { late.min(reserve) } else { late }
}

/// A `key : value` line's number
fn field(text: &str, key: &str) -> Option<i64> {
    text.lines().find_map(|l| {
        let (k, v) = l.split_once(':')?;
        if k.trim() != key {
            return None;
        }
        v.split_whitespace().next()?.parse().ok()
    })
}

/// A running PCM's delay in frames (None: not running)
fn delay(status: &str) -> Option<i64> {
    let running = status.lines().any(|l| l.split_once(':')
        .is_some_and(|(k, v)| k.trim() == "state" && v.trim() == "RUNNING"));
    if running { field(status, "delay") } else { None }
}

/// A card's playback PCM
struct Pcm {
    card: PathBuf,
    /// The one running: its status file, its rate
    open: Option<(PathBuf, i64)>,
}

impl Pcm {
    fn new(card: u32) -> Self {
        Pcm { card: PathBuf::from(format!("/proc/asound/card{card}")), open: None }
    }

    /// The only playback PCM running on the card (several, an HDMI output
    /// and a headphone one: which is not known, none)
    fn find(card: &Path) -> Option<(PathBuf, i64)> {
        let dirs = |p: &Path, start: &str, end: &str| -> Vec<PathBuf> {
            std::fs::read_dir(p).into_iter().flatten().flatten()
                .filter(|e| e.file_name().to_str()
                        .is_some_and(|n| n.starts_with(start) && n.ends_with(end)))
                .map(|e| e.path()).collect()
        };
        let mut running = Vec::new();
        for sub in dirs(card, "pcm", "p").iter().flat_map(|p| dirs(p, "sub", "")) {
            let status = sub.join("status");
            if std::fs::read_to_string(&status).ok().as_deref().and_then(delay).is_some() {
                let rate = std::fs::read_to_string(sub.join("hw_params")).ok()
                    .and_then(|t| field(&t, "rate")).filter(|&r| r > 0)?;
                running.push((status, rate));
            }
        }
        if running.len() == 1 { running.pop() } else { None }
    }

    /// When the last frame written is played (ns)
    fn plays_until(&mut self) -> Option<i64> {
        if self.open.is_none() {
            self.open = Self::find(&self.card);
        }
        let (status, rate) = self.open.as_ref()?;
        let text = std::fs::read_to_string(status).ok();
        let now = now_ns() as i64;
        match text.as_deref().and_then(delay) {
            Some(d) => Some(now + d * 1_000_000_000 / rate),
            None => {
                self.open = None;
                None
            }
        }
    }
}

/// The difference the looks give: their mean, those far from the median
/// left out (None: too few)
fn settled(looks: &VecDeque<i64>) -> Option<i64> {
    if looks.len() < LOOKS {
        return None;
    }
    let mut sorted: Vec<i64> = looks.iter().copied().collect();
    sorted.sort_unstable();
    let median = sorted[sorted.len() / 2];
    let near: Vec<i64> = sorted.into_iter().filter(|x| (x - median).abs() < APART_NS).collect();
    Some(near.iter().sum::<i64>() / near.len() as i64)
}

pub struct Follower {
    quit: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl Follower {
    /// Follow the outputs of their own against the main output, by their
    /// cards (None: not one, or not known: left alone); no card for the
    /// main one (the master mix heard nowhere): against the first of them.
    /// None if there is nothing to compare.  Those not followed are no
    /// longer made up for.
    pub fn start(main: Option<u32>, outs: Vec<(Arc<Feed>, Option<u32>)>) -> Option<Follower> {
        let reference = main.or_else(|| outs.iter().find_map(|(_, c)| *c));
        let outs: Vec<(Arc<Feed>, u32)> = outs.into_iter()
            .filter_map(|(f, card)| match card {
                Some(c) if Some(c) != reference => Some((f, c)),
                _ => {
                    f.set_late(0);
                    None
                }
            })
            .collect();
        let reference = reference?;
        if outs.is_empty() {
            return None;
        }
        let quit = Arc::new(AtomicBool::new(false));
        let stop = quit.clone();
        let run = move || {
            let mut reference = Pcm::new(reference);
            let mut outs: Vec<_> = outs.into_iter()
                .map(|(f, c)| (f, Pcm::new(c), VecDeque::with_capacity(LOOKS), None::<i64>, 0usize))
                .collect();
            while !stop.load(Ordering::Relaxed) {
                std::thread::sleep(EVERY);
                let Some(until) = reference.plays_until() else {
                    outs.iter_mut().for_each(|o| o.2.clear());
                    continue;
                };
                for (feed, pcm, looks, said, beyond) in outs.iter_mut() {
                    let Some(its) = pcm.plays_until() else {
                        looks.clear();
                        continue;
                    };
                    if looks.len() == LOOKS {
                        looks.pop_front();
                    }
                    looks.push_back(its - until);
                    if let Some(late) = settled(looks) {
                        let reserve = feed.reserve_ns();
                        *beyond = if late > reserve { *beyond + 1 } else { 0 };
                        let late = told(late, reserve, *beyond);
                        if said.map_or(true, |s| (late - s).abs() > MOVED_NS) {
                            *said = Some(late);
                            feed.set_late(late);
                        }
                    }
                }
            }
        };
        let thread = std::thread::Builder::new().name("mixlab-follow".into()).spawn(run).ok()?;
        Some(Follower { quit, thread: Some(thread) })
    }
}

impl Drop for Follower {
    fn drop(&mut self) {
        self.quit.store(true, Ordering::Relaxed);
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_running_pcm_s_delay_is_read() {
        let status = "state: RUNNING\nowner_pid   : 1271\ntrigger_time: 133.337530951\n\
                      delay       : 1944\navail       : 31496\n-----\nhw_ptr      : 5\n";
        assert_eq!(delay(status), Some(1944));
        assert_eq!(delay(&status.replace("1944", "-12")), Some(-12));
        assert_eq!(delay(&status.replace("RUNNING", "PREPARED")), None);
        assert_eq!(delay("closed\n"), None);
        assert_eq!(field("channels: 2\nrate: 44100 (44100/1)\n", "rate"), Some(44100));
    }

    #[test]
    fn looks_between_the_two_writes_are_left_out() {
        let mut looks: VecDeque<i64> = (0..LOOKS as i64 - 1).map(|k| 3_000_000 + k % 2 * 1000)
            .collect();
        assert_eq!(settled(&looks), None);
        looks.push_back(24_000_000);
        let got = settled(&looks).unwrap();
        assert!((3_000_000..=3_001_000).contains(&got), "{got}");
    }

    #[test]
    fn beyond_the_reserve_only_once_it_lasts() {
        assert_eq!(told(4_000_000, 5_000_000, 0), 4_000_000);
        assert_eq!(told(-9_000_000, 5_000_000, 0), -9_000_000);
        assert_eq!(told(9_000_000, 5_000_000, BEYOND - 1), 5_000_000);
        assert_eq!(told(9_000_000, 5_000_000, BEYOND), 9_000_000);
    }

    #[test]
    fn nothing_to_compare_no_thread() {
        let feed = || Arc::new(Feed::new(64, 8, 48000));
        assert!(Follower::start(Some(1), vec![(feed(), None)]).is_none());
        assert!(Follower::start(Some(1), vec![(feed(), Some(1))]).is_none());
        assert!(Follower::start(None, vec![(feed(), Some(1))]).is_none());
        assert!(Follower::start(None, vec![]).is_none());
        // Followed before, and no longer, or the reference now: nothing
        // made up for any more
        let (a, b, c) = (feed(), feed(), feed());
        for f in [&a, &b, &c] {
            f.set_late(4_000_000);
        }
        let outs = vec![(a.clone(), Some(998)), (b.clone(), Some(999)), (c.clone(), None)];
        drop(Follower::start(None, outs).unwrap());
        assert_eq!((a.late(), b.late(), c.late()), (0, 192, 0));
        // (cards not there: nothing said)
        let f = feed();
        drop(Follower::start(Some(998), vec![(f.clone(), Some(999))]).unwrap());
        assert_eq!(f.late(), 0);
    }
}
