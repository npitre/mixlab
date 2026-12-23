/* SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net> */
/* SPDX-License-Identifier: GPL-3.0-or-later */

/* A fake playback device for tests (tests/device.rs): an ALSA ioplug
 * plugin, played to by a private PipeWire through its ALSA driver.
 *
 * Its playback pointer moves at exactly the sample rate from the moment
 * it is started, on the monotonic clock, and frames leave the device
 * `lag` frames after the pointer passes them (as a codec or a FIFO after
 * the DMA would delay them; reported in the PCM's delay, as drivers do):
 * frame F written since the start is played at start + (F + lag) / rate
 * (as long as the writer keeps ahead; falling behind is logged as an
 * xrun).  The first frame of a burst (a
 * left sample beyond +-0.5 after at least 4800 frames within) is logged
 * as it is written, some time before it plays, with the time it plays
 * (0: not started yet), its frame since the start, and its value:
 *
 *     start <ns>
 *     spike <ns> <frame> <value>
 *     xrun <ns>
 *
 * ALSA configuration:
 *
 *     pcm_type.mixtest { lib "/path/libasound_module_pcm_mixtest.so" }
 *     pcm.mixtest { type mixtest log "/path/spikes.log" lag 0 }
 */
#include <alsa/asoundlib.h>
#include <alsa/pcm_external.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/timerfd.h>

struct mixtest {
	snd_pcm_ioplug_t io;
	FILE *log;
	int timer;
	uint64_t start_ns;	/* when started (monotonic) */
	uint64_t written;	/* frames written since started */
	uint64_t quiet;		/* frames below the threshold, in a row */
	uint64_t lag;		/* frames from the pointer to the output */
	int running;
};

static uint64_t now_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000ull + ts.tv_nsec;
}

/* Frames played since started */
static uint64_t played(struct mixtest *m)
{
	if (!m->running)
		return 0;
	return (now_ns() - m->start_ns) * m->io.rate / 1000000000ull;
}

static int mt_start(snd_pcm_ioplug_t *io)
{
	struct mixtest *m = io->private_data;
	struct itimerspec its = { 0 };
	m->start_ns = now_ns();
	m->running = 1;
	fprintf(m->log, "start %llu\n", (unsigned long long)m->start_ns);
	fflush(m->log);
	/* Readable every period, for pollers */
	its.it_value.tv_nsec = its.it_interval.tv_nsec =
		(long)((uint64_t)io->period_size * 1000000000ull / io->rate);
	timerfd_settime(m->timer, 0, &its, NULL);
	return 0;
}

static int mt_stop(snd_pcm_ioplug_t *io)
{
	struct mixtest *m = io->private_data;
	struct itimerspec its = { 0 };
	m->running = 0;
	timerfd_settime(m->timer, 0, &its, NULL);
	return 0;
}

static snd_pcm_sframes_t mt_pointer(snd_pcm_ioplug_t *io)
{
	struct mixtest *m = io->private_data;
	uint64_t p = played(m);
	if (m->running && p > m->written) {
		fprintf(m->log, "xrun %llu\n", (unsigned long long)now_ns());
		fflush(m->log);
		return -EPIPE;
	}
	/* (BOUNDARY_WA: the position since started; the boundary, near
	 * 2^62 frames, is never reached) */
	return (snd_pcm_sframes_t)p;
}

static float sample(const snd_pcm_channel_area_t *a, snd_pcm_format_t format,
		    snd_pcm_uframes_t frame)
{
	const char *p = (const char *)a->addr + (a->first + frame * a->step) / 8;
	if (format == SND_PCM_FORMAT_FLOAT_LE)
		return *(const float *)p;
	return *(const int16_t *)p / 32768.0f;
}

static snd_pcm_sframes_t mt_transfer(snd_pcm_ioplug_t *io, const snd_pcm_channel_area_t *areas,
				     snd_pcm_uframes_t offset, snd_pcm_uframes_t size)
{
	struct mixtest *m = io->private_data;
	for (snd_pcm_uframes_t i = 0; i < size; i++) {
		float x = sample(&areas[0], io->format, offset + i);
		if (x > 0.5f || x < -0.5f) {
			if (m->quiet >= 4800) {
				uint64_t f = m->written + i;
				uint64_t t = m->start_ns + (f + m->lag) * 1000000000ull / io->rate;
				/* Not started yet: played from the start */
				if (!m->running)
					t = 0;
				fprintf(m->log, "spike %llu %llu %f\n", (unsigned long long)t,
					(unsigned long long)f, x);
				fflush(m->log);
			}
			m->quiet = 0;
		} else {
			m->quiet++;
		}
	}
	m->written += size;
	return size;
}

/* What is written and not played yet: in the buffer, and the lag */
static int mt_delay(snd_pcm_ioplug_t *io, snd_pcm_sframes_t *delayp)
{
	struct mixtest *m = io->private_data;
	uint64_t p = played(m);
	*delayp = (snd_pcm_sframes_t)(m->written > p ? m->written - p : 0) + m->lag;
	return 0;
}

static int mt_prepare(snd_pcm_ioplug_t *io)
{
	struct mixtest *m = io->private_data;
	m->written = 0;
	m->running = 0;
	return 0;
}

static int mt_close(snd_pcm_ioplug_t *io)
{
	struct mixtest *m = io->private_data;
	close(m->timer);
	fclose(m->log);
	free(m);
	return 0;
}

static int mt_poll_revents(snd_pcm_ioplug_t *io, struct pollfd *pfd, unsigned int nfds,
			   unsigned short *revents)
{
	struct mixtest *m = io->private_data;
	uint64_t n;
	if (read(m->timer, &n, sizeof(n)) < 0) {
		/* nothing expired */
	}
	*revents = pfd[0].revents ? POLLOUT : 0;
	(void)nfds;
	return 0;
}

static const snd_pcm_ioplug_callback_t callbacks = {
	.start = mt_start,
	.stop = mt_stop,
	.pointer = mt_pointer,
	.transfer = mt_transfer,
	.prepare = mt_prepare,
	.close = mt_close,
	.poll_revents = mt_poll_revents,
	.delay = mt_delay,
};

SND_PCM_PLUGIN_DEFINE_FUNC(mixtest)
{
	snd_config_iterator_t i, next;
	const char *log = NULL;
	long lag = 0;
	(void)root;
	snd_config_for_each(i, next, conf) {
		snd_config_t *n = snd_config_iterator_entry(i);
		const char *id;
		if (snd_config_get_id(n, &id) < 0)
			continue;
		if (!strcmp(id, "comment") || !strcmp(id, "type") || !strcmp(id, "hint"))
			continue;
		if (!strcmp(id, "log") && snd_config_get_string(n, &log) == 0)
			continue;
		if (!strcmp(id, "lag") && snd_config_get_integer(n, &lag) == 0 && lag >= 0)
			continue;
		SNDERR("Unknown field %s", id);
		return -EINVAL;
	}
	if (!log || stream != SND_PCM_STREAM_PLAYBACK)
		return -EINVAL;
	struct mixtest *m = calloc(1, sizeof(*m));
	if (!m)
		return -ENOMEM;
	m->lag = (uint64_t)lag;
	m->log = fopen(log, "a");
	m->timer = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK | TFD_CLOEXEC);
	if (!m->log || m->timer < 0) {
		free(m);
		return -EIO;
	}
	m->io.version = SND_PCM_IOPLUG_VERSION;
	m->io.name = "MixLab test device";
	m->io.callback = &callbacks;
	m->io.private_data = m;
	m->io.poll_fd = m->timer;
	m->io.poll_events = POLLIN;
	m->io.mmap_rw = 0;
	m->io.flags = SND_PCM_IOPLUG_FLAG_MONOTONIC | SND_PCM_IOPLUG_FLAG_BOUNDARY_WA;
	int err = snd_pcm_ioplug_create(&m->io, name, stream, mode);
	if (err < 0) {
		fclose(m->log);
		close(m->timer);
		free(m);
		return err;
	}
	static const unsigned int access[] = { SND_PCM_ACCESS_MMAP_INTERLEAVED,
					       SND_PCM_ACCESS_RW_INTERLEAVED };
	static const unsigned int formats[] = { SND_PCM_FORMAT_S16_LE, SND_PCM_FORMAT_FLOAT_LE };
	snd_pcm_ioplug_set_param_list(&m->io, SND_PCM_IOPLUG_HW_ACCESS, 2, access);
	snd_pcm_ioplug_set_param_list(&m->io, SND_PCM_IOPLUG_HW_FORMAT, 2, formats);
	snd_pcm_ioplug_set_param_minmax(&m->io, SND_PCM_IOPLUG_HW_CHANNELS, 2, 2);
	snd_pcm_ioplug_set_param_minmax(&m->io, SND_PCM_IOPLUG_HW_RATE, 48000, 48000);
	snd_pcm_ioplug_set_param_minmax(&m->io, SND_PCM_IOPLUG_HW_PERIOD_BYTES, 64 * 4, 8192 * 8);
	snd_pcm_ioplug_set_param_minmax(&m->io, SND_PCM_IOPLUG_HW_PERIODS, 2, 16);
	*pcmp = m->io.pcm;
	return 0;
}

SND_PCM_PLUGIN_SYMBOL(mixtest);
