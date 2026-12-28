// SPDX-License-Identifier: GPL-3.0-only
// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
/*
 * Loaded into GNOME Calls (LD_PRELOAD in calls-daemon.service). The FroggerPro modem crashes,
 * and takes the phone down, when a call is answered before the voice graphs are running. The
 * ringtone needs the same speaker, so the graphs cannot simply start with the ring. When the
 * user answers: stop the ring, have ryu-call-audio bring the voice path up, then answer.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <gio/gio.h>

#define AUDIO "org.mobian_project.CallAudio"
#define AUDIO_PATH "/org/mobian_project/CallAudio"
#define PRESENT "org.froggerpro.CallsAnswer"    /* tells ryu-call-audio this is loaded */
#define EXPORT __attribute__((visibility("default")))

typedef void (*op_fn)(void *obj, GCancellable *c, GAsyncReadyCallback cb, gpointer data);

static void *ring;      /* the LfbEvent that is ringing */

struct answer {
    void *call;
    GCancellable *cancellable;
    GAsyncReadyCallback cb;
    gpointer data;
};

/* GNOME Calls loads its modem plugin, and libmm-glib with it, privately, where RTLD_NEXT does
 * not look. The library is already in memory then, so ask it directly. */
static void *next(const char *name)
{
    static const char *const libs[] = { "libmm-glib.so.0", "libfeedback-0.0.so.0" };
    void *fn = dlsym(RTLD_NEXT, name);

    for (size_t i = 0; !fn && i < G_N_ELEMENTS(libs); i++) {
        void *lib = dlopen(libs[i], RTLD_LAZY | RTLD_NOLOAD);

        if (lib)
            fn = dlsym(lib, name);
    }
    if (!fn)
        g_error("ryu-calls-answer: %s is missing", name);
    return fn;
}

__attribute__((constructor)) static void loaded(void)
{
    unsetenv("LD_PRELOAD");
}

EXPORT void lfb_event_trigger_feedback_async(void *event, GCancellable *c,
                                             GAsyncReadyCallback cb, gpointer data)
{
    const char *(*get_event)(void *) = next("lfb_event_get_event");

    if (!g_strcmp0(get_event(event), "phone-incoming-call"))
        g_set_object((GObject **)&ring, event);
    ((op_fn)next("lfb_event_trigger_feedback_async"))(event, c, cb, data);
}

static void prepared(GObject *src, GAsyncResult *res, gpointer user)
{
    struct answer *a = user;
    g_autoptr(GError) err = NULL;
    g_autoptr(GVariant) ret = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, &err);
    gboolean ok = FALSE;

    if (ret)
        g_variant_get(ret, "(b)", &ok);
    if (!ok) {
        /* Answering now would crash the phone. A cancelled request fails the normal way. */
        g_warning("ryu-calls-answer: call sound is not ready, not answering: %s",
                  err ? err->message : "refused");
        g_clear_object(&a->cancellable);
        a->cancellable = g_cancellable_new();
        g_cancellable_cancel(a->cancellable);
    }
    ((op_fn)next("mm_call_accept"))(a->call, a->cancellable, a->cb, a->data);
    g_clear_object(&a->cancellable);
    g_object_unref(a->call);
    g_free(a);
}

EXPORT void mm_call_accept(void *call, GCancellable *c, GAsyncReadyCallback cb, gpointer data)
{
    g_autoptr(GDBusConnection) bus = g_bus_get_sync(G_BUS_TYPE_SESSION, NULL, NULL);
    struct answer *a;

    if (!bus) {
        g_warning("ryu-calls-answer: no session bus");
        ((op_fn)next("mm_call_accept"))(call, c, cb, data);
        return;
    }
    if (ring) {
        /* Not waiting for it: a stuck feedbackd would freeze the call screen. */
        ((op_fn)next("lfb_event_end_feedback_async"))(ring, NULL, NULL, NULL);
        g_clear_object((GObject **)&ring);
    }
    a = g_new0(struct answer, 1);
    a->call = g_object_ref(call);
    a->cancellable = c ? g_object_ref(c) : NULL;
    a->cb = cb;
    a->data = data;
    g_dbus_connection_call(bus, AUDIO, AUDIO_PATH, AUDIO, "PrepareAnswer", NULL,
                           G_VARIANT_TYPE("(b)"), G_DBUS_CALL_FLAGS_NONE, 8000, NULL,
                           prepared, a);
}

/* GNOME Calls sets up its ringer once, at start: a good moment to say we are here. */
EXPORT gboolean lfb_init(const char *app_id, GError **error)
{
    gboolean (*init)(const char *, GError **) = next("lfb_init");

    g_bus_own_name(G_BUS_TYPE_SESSION, PRESENT, G_BUS_NAME_OWNER_FLAGS_NONE,
                   NULL, NULL, NULL, NULL, NULL);
    return init(app_id, error);
}
