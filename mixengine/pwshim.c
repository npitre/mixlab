/* PipeWire helpers the bindings cannot reach (inline functions in the
 * headers), and RealtimeKit asked directly: see src/output.rs */
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <sys/resource.h>
#include <unistd.h>
#include <systemd/sd-bus.h>
#include <pipewire/pipewire.h>
#include <spa/support/thread.h>
#include <spa/param/audio/format-utils.h>
#include <spa/pod/builder.h>

/* The stream's format: planar 32-bit float, stereo, at `rate`, built in
 * buf (size bytes); NULL if it does not fit */
const struct spa_pod *mixengine_pw_format(uint8_t *buf, uint32_t size, uint32_t rate)
{
	struct spa_pod_builder b = SPA_POD_BUILDER_INIT(buf, size);
	struct spa_audio_info_raw info = {
		.format = SPA_AUDIO_FORMAT_F32P,
		.rate = rate,
		.channels = 2,
		.position = { SPA_AUDIO_CHANNEL_FL, SPA_AUDIO_CHANNEL_FR },
	};
	return spa_format_audio_raw_build(&b, SPA_PARAM_EnumFormat, &info);
}

/* The calling thread made real-time at `priority`, as PipeWire does for its
 * own threads (through RealtimeKit when the process may not do it itself),
 * by the thread utilities of the stream's context (those module-rt gives
 * it: pw_thread_utils_acquire_rt, the global ones, does nothing since
 * PipeWire 1.0): negative errno if refused.  Through RealtimeKit, the
 * request is only sent: the thread is real-time a little later, if
 * granted. */
int mixengine_pw_acquire_rt(struct pw_thread_loop *loop, struct pw_stream *stream,
			    int priority)
{
	struct pw_context *context;
	struct spa_thread_utils *utils;

	pw_thread_loop_lock(loop);
	context = pw_core_get_context(pw_stream_get_core(stream));
	utils = context ? pw_context_get_object(context, SPA_TYPE_INTERFACE_ThreadUtils) : NULL;
	pw_thread_loop_unlock(loop);
	if (utils == NULL)
		return -ENOTSUP;
	return spa_thread_utils_acquire_rt(utils, (struct spa_thread *)pthread_self(), priority);
}

/* The calling thread made real-time at `priority` by RealtimeKit, asked
 * directly: for threads PipeWire did not create (its module-rt only acts
 * on its own, -ESRCH for the others).  RealtimeKit wants the process's
 * RLIMIT_RTTIME set, as PipeWire sets it for its own threads (at most
 * RealtimeKit's limit, 200 ms by default).  0 once granted, else a
 * negative errno. */
int mixengine_pw_rtkit_make_realtime(int priority)
{
	sd_bus *bus = NULL;
	sd_bus_error error = SD_BUS_ERROR_NULL;
	struct rlimit rl;
	int r;

	if (getrlimit(RLIMIT_RTTIME, &rl) == 0 && (rl.rlim_max == RLIM_INFINITY || rl.rlim_max > 200000)) {
		rl.rlim_cur = rl.rlim_max = 200000;
		setrlimit(RLIMIT_RTTIME, &rl);
	}
	r = sd_bus_open_system(&bus);
	if (r < 0)
		return r;
	r = sd_bus_call_method(bus, "org.freedesktop.RealtimeKit1", "/org/freedesktop/RealtimeKit1",
			       "org.freedesktop.RealtimeKit1", "MakeThreadRealtimeWithPID",
			       &error, NULL, "ttu", (uint64_t)getpid(), (uint64_t)gettid(),
			       (uint32_t)priority);
	sd_bus_error_free(&error);
	sd_bus_flush_close_unref(bus);
	return r < 0 ? r : 0;
}
