/* SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net> */
/* SPDX-License-Identifier: GPL-3.0-or-later */

/* PipeWire helpers the bindings cannot reach (inline functions in the
 * headers), and RealtimeKit asked directly: see src/output.rs */
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <sys/resource.h>
#include <unistd.h>
#include <dbus/dbus.h>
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
	DBusConnection *bus;
	DBusMessage *msg, *reply = NULL;
	struct rlimit rl;
	dbus_uint64_t pid = getpid(), tid = gettid();
	dbus_uint32_t prio = priority;
	int r = -ENOMEM;

	if (getrlimit(RLIMIT_RTTIME, &rl) == 0 && (rl.rlim_max == RLIM_INFINITY || rl.rlim_max > 200000)) {
		rl.rlim_cur = rl.rlim_max = 200000;
		setrlimit(RLIMIT_RTTIME, &rl);
	}
	/* (several mixing threads may ask at once; each has its own
	 * connection, not the one PipeWire may share) */
	if (!dbus_threads_init_default())
		return -ENOMEM;
	bus = dbus_bus_get_private(DBUS_BUS_SYSTEM, NULL);
	if (bus == NULL)
		return -ECONNREFUSED;
	/* (libdbus would end the process if the bus went away) */
	dbus_connection_set_exit_on_disconnect(bus, FALSE);
	msg = dbus_message_new_method_call("org.freedesktop.RealtimeKit1",
					   "/org/freedesktop/RealtimeKit1",
					   "org.freedesktop.RealtimeKit1",
					   "MakeThreadRealtimeWithPID");
	if (msg != NULL && dbus_message_append_args(msg, DBUS_TYPE_UINT64, &pid,
						    DBUS_TYPE_UINT64, &tid,
						    DBUS_TYPE_UINT32, &prio, DBUS_TYPE_INVALID)) {
		/* (NULL too when RealtimeKit answers with an error) */
		reply = dbus_connection_send_with_reply_and_block(bus, msg,
								  DBUS_TIMEOUT_USE_DEFAULT, NULL);
		r = reply != NULL ? 0 : -EPERM;
	}
	if (reply != NULL)
		dbus_message_unref(reply);
	if (msg != NULL)
		dbus_message_unref(msg);
	dbus_connection_close(bus);
	dbus_connection_unref(bus);
	return r;
}
