/* SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net> */
/* SPDX-License-Identifier: GPL-3.0-or-later */

/* LADSPA effects with known faults, for testing the plugin check
 * (mixengine::effects::check, mixlab-check-plugins):
 *
 *   faulty_ok             the input times its "gain" control
 *   faulty_nan            NaN output
 *   faulty_blowup         the input times 1000
 *   faulty_silent         silence
 *   faulty_refuse         cannot be instantiated
 *   faulty_crash          crashes (SIGSEGV) when run
 *   faulty_hang           never returns from run
 *   faulty_cleanup_crash  works, then crashes when freed
 *   faulty_cleanup_hang   works, then never returns when freed
 *   faulty_chatter        works, and prints on stdout meanwhile (a result
 *                         line too, a fake one, when freed)
 *   faulty_slow           the input as it is; each run taking 100 ms with
 *                         its control at 0 (at once otherwise: a check,
 *                         drawing it at random, finds it OK)
 *
 * Self-contained (no ladspa.h needed):
 *   cc -shared -fPIC -o faulty.so faulty.c
 */
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

typedef void *Handle;

typedef struct {
    int hint;
    float lower;
    float upper;
} RangeHint;

typedef struct Descriptor {
    unsigned long unique_id;
    const char *label;
    int properties;
    const char *name;
    const char *maker;
    const char *copyright;
    unsigned long port_count;
    const int *port_descriptors;
    const char *const *port_names;
    const RangeHint *port_range_hints;
    void *implementation_data;
    Handle (*instantiate)(const struct Descriptor *, unsigned long);
    void (*connect_port)(Handle, unsigned long, float *);
    void (*activate)(Handle);
    void (*run)(Handle, unsigned long);
    void (*run_adding)(Handle, unsigned long);
    void (*set_run_adding_gain)(Handle, float);
    void (*deactivate)(Handle);
    void (*cleanup)(Handle);
} Descriptor;

enum { INPUT = 1, OUTPUT = 2, CONTROL = 4, AUDIO = 8 };
enum { BOUNDED_BELOW = 0x1, BOUNDED_ABOVE = 0x2, DEFAULT_1 = 0x240 };

enum Fault { OK, NAN_OUT, BLOWUP, SILENT, REFUSE, CRASH, HANG, CLEANUP_CRASH, CLEANUP_HANG,
             CHATTER, SLOW, COUNT };

static const char *labels[COUNT] = {
    "faulty_ok", "faulty_nan", "faulty_blowup", "faulty_silent", "faulty_refuse",
    "faulty_crash", "faulty_hang", "faulty_cleanup_crash", "faulty_cleanup_hang",
    "faulty_chatter", "faulty_slow",
};

typedef struct {
    enum Fault fault;
    float *in, *out, *gain;
} Plugin;

static const int ports[3] = { INPUT | AUDIO, OUTPUT | AUDIO, INPUT | CONTROL };
static const char *const port_names[3] = { "Input", "Output", "Gain" };
static const RangeHint hints[3] = {
    { 0, 0, 0 }, { 0, 0, 0 }, { BOUNDED_BELOW | BOUNDED_ABOVE | DEFAULT_1, 0, 1 },
};

static Handle instantiate(const Descriptor *d, unsigned long rate)
{
    (void)rate;
    enum Fault fault = (enum Fault)(long)d->implementation_data;
    if (fault == REFUSE)
        return NULL;
    Plugin *p = calloc(1, sizeof *p);
    p->fault = fault;
    if (fault == CHATTER)
        printf("faulty_chatter: hello from instantiate\n");
    return p;
}

static void connect_port(Handle h, unsigned long port, float *data)
{
    Plugin *p = h;
    if (port == 0)
        p->in = data;
    else if (port == 1)
        p->out = data;
    else
        p->gain = data;
}

static void run(Handle h, unsigned long n)
{
    Plugin *p = h;
    switch (p->fault) {
    case CRASH:
        raise(SIGSEGV);
        break;
    case HANG:
        for (;;)
            sleep(1);
    case CHATTER:
        printf("faulty_chatter: OK faulty_chatter: not a result\n");
        break;
    case SLOW:
        if (*p->gain == 0)
            usleep(100000);
        for (unsigned long i = 0; i < n; i++)
            p->out[i] = p->in[i];
        return;
    default:
        break;
    }
    for (unsigned long i = 0; i < n; i++) {
        float x = p->in[i] * *p->gain;
        p->out[i] = p->fault == NAN_OUT ? NAN
                  : p->fault == BLOWUP ? p->in[i] * 1000
                  : p->fault == SILENT ? 0 : x;
    }
}

static void cleanup(Handle h)
{
    Plugin *p = h;
    if (p->fault == CLEANUP_CRASH)
        raise(SIGSEGV);
    if (p->fault == CLEANUP_HANG)
        for (;;)
            sleep(1);
    if (p->fault == CHATTER) {
        /* (what a host must not take for its result) */
        printf("\nOK ladspa:faulty_chatter: fake, printed by the plugin\n");
        fflush(stdout);
    }
    free(p);
}

static Descriptor descriptors[COUNT];

/* Filled when the library is loaded: no caller sees one half filled */
__attribute__((constructor)) static void fill(void)
{
    for (unsigned long index = 0; index < COUNT; index++) {
        Descriptor *d = &descriptors[index];
        d->unique_id = 4900 + index;
        d->label = labels[index];
        d->name = labels[index];
        d->maker = "MixLab tests";
        d->copyright = "None";
        d->port_count = 3;
        d->port_descriptors = ports;
        d->port_names = port_names;
        d->port_range_hints = hints;
        d->implementation_data = (void *)(long)index;
        d->instantiate = instantiate;
        d->connect_port = connect_port;
        d->run = run;
        d->cleanup = cleanup;
    }
}

const Descriptor *ladspa_descriptor(unsigned long index)
{
    return index < COUNT ? &descriptors[index] : NULL;
}
