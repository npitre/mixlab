/* SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net> */
/* SPDX-License-Identifier: GPL-3.0-or-later */

/* PipeWire (audio output), for bindgen: see build.rs and src/output.rs */
#include <pipewire/pipewire.h>
#include <spa/param/audio/raw.h>

/* pwshim.c: what PipeWire only offers as inline functions */
const struct spa_pod *mixengine_pw_format(uint8_t *buf, uint32_t size, uint32_t rate);
int mixengine_pw_acquire_rt(struct pw_thread_loop *loop, struct pw_stream *stream,
                            int priority);
int mixengine_pw_rtkit_make_realtime(int priority);
