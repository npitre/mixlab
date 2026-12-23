// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Single-producer single-consumer queue between the control side and the
//! real-time thread (lock-free, fixed capacity, no allocation when used).
//! Values are moved through: commands to the real-time thread, replaced
//! chains and envelopes back from it, to be freed outside it.

use std::cell::UnsafeCell;
use std::mem::MaybeUninit;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Ring<T> {
    buf: Box<[UnsafeCell<MaybeUninit<T>>]>,
    head: AtomicUsize,
    tail: AtomicUsize,
}

unsafe impl<T: Send> Sync for Ring<T> {}

pub struct Producer<T> {
    ring: Arc<Ring<T>>,
}

pub struct Consumer<T> {
    ring: Arc<Ring<T>>,
}

pub fn channel<T: Send>(capacity: usize) -> (Producer<T>, Consumer<T>) {
    let ring = Arc::new(Ring {
        buf: (0..capacity + 1).map(|_| UnsafeCell::new(MaybeUninit::uninit())).collect(),
        head: AtomicUsize::new(0),
        tail: AtomicUsize::new(0),
    });
    (Producer { ring: ring.clone() }, Consumer { ring })
}

impl<T: Send> Producer<T> {
    /// Gives the value back if the queue is full
    pub fn try_push(&mut self, v: T) -> Result<(), T> {
        let r = &self.ring;
        let tail = r.tail.load(Ordering::Relaxed);
        let next = (tail + 1) % r.buf.len();
        if next == r.head.load(Ordering::Acquire) {
            return Err(v);
        }
        unsafe { (*r.buf[tail].get()).write(v) };
        r.tail.store(next, Ordering::Release);
        Ok(())
    }

    /// False if the queue is full (the value is dropped)
    pub fn push(&mut self, v: T) -> bool {
        self.try_push(v).is_ok()
    }
}

impl<T: Send> Consumer<T> {
    pub fn pop(&mut self) -> Option<T> {
        let r = &self.ring;
        let head = r.head.load(Ordering::Relaxed);
        if head == r.tail.load(Ordering::Acquire) {
            return None;
        }
        let v = unsafe { (*r.buf[head].get()).assume_init_read() };
        r.head.store((head + 1) % r.buf.len(), Ordering::Release);
        Some(v)
    }
}

impl<T> Drop for Ring<T> {
    fn drop(&mut self) {
        // Drop the values still queued
        let (mut head, tail) = (*self.head.get_mut(), *self.tail.get_mut());
        while head != tail {
            unsafe { (*self.buf[head].get()).assume_init_drop() };
            head = (head + 1) % self.buf.len();
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn fifo_across_threads() {
        let (mut p, mut c) = super::channel::<u64>(16);
        let h = std::thread::spawn(move || {
            let mut next = 0;
            while next < 100_000 {
                if let Some(v) = c.pop() {
                    assert_eq!(v, next);
                    next += 1;
                }
            }
        });
        let mut i = 0;
        while i < 100_000 {
            if p.push(i) {
                i += 1;
            }
        }
        h.join().unwrap();
    }

    #[test]
    fn owned_values_are_moved_and_dropped() {
        use std::sync::Arc;
        let marker = Arc::new(());
        let (mut p, mut c) = super::channel::<Arc<()>>(4);
        assert!(p.push(marker.clone()));
        assert!(p.push(marker.clone()));
        assert_eq!(Arc::strong_count(&marker), 3);
        drop(c.pop());
        assert_eq!(Arc::strong_count(&marker), 2);
        drop((p, c));
        assert_eq!(Arc::strong_count(&marker), 1);
    }
}
