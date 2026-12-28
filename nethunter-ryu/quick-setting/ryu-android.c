// SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
// SPDX-License-Identifier: GPL-3.0-only
// "Restart into Android" in Phosh's quick settings. It only opens ryu-android-confirm, which asks first.
//
// It runs inside the phone's shell, so it must never take the shell down after an update of Phosh:
//  - the sizes of Phosh's own type are asked for at run time, not compiled in;
//  - it is linked with -z now, so if Phosh drops a function the module is skipped instead of crashing later.
// The few GLib and Phosh functions used are declared here; no headers for the phone are needed to build it.
typedef unsigned long GType;
typedef struct { GType type; const char *name; unsigned class_size, instance_size; } GTypeQuery;

extern void g_type_query(GType, GTypeQuery *);
extern GType g_type_from_name(const char *);
extern GType g_type_register_static_simple(GType, const char *, unsigned, void (*)(void *, void *),
                                           unsigned, void (*)(void *, void *), int);
extern void g_type_module_use(void *);
extern void *g_io_extension_point_implement(const char *, GType, const char *, int);
extern char **g_strdupv(char **);
extern void g_object_set(void *, const char *, ...);
extern unsigned long g_signal_connect_data(void *, const char *, void (*)(void), void *, void *, int);
extern int g_file_test(const char *, int);
extern int g_spawn_async(const char *, char **, char **, int, void *, void *, int *, void *);
extern void gtk_widget_set_visible(void *, int);

extern GType phosh_quick_setting_get_type(void);
extern void *phosh_status_icon_new(void);
extern void phosh_status_icon_set_icon_name(void *, const char *);
extern void phosh_status_icon_set_info(void *, const char *);
extern void phosh_status_icon_set_pixel_size(void *, int);
extern void *phosh_shell_get_default(void);
extern void phosh_shell_fold_top_panel(void *);

#define POINT "phosh-quick-setting-widget"
#define NAME "ryu-android"
#define ASK "/usr/bin/ryu-android-confirm"
#define TYPE_NAME "RyuAndroidQuickSetting"
#define EXISTS_AND_RUNS 8 /* G_FILE_TEST_IS_EXECUTABLE */

static void clicked(void *self, void *data)
{
    (void)self; (void)data;
    char *argv[] = { ASK, 0 };
    g_spawn_async(0, argv, 0, 0, 0, 0, 0, 0);
    phosh_shell_fold_top_panel(phosh_shell_get_default());
}

static void setting_init(void *self, void *klass)
{
    (void)klass;
    void *icon = phosh_status_icon_new();
    phosh_status_icon_set_pixel_size(icon, 16);
    phosh_status_icon_set_icon_name(icon, "system-reboot-symbolic");
    phosh_status_icon_set_info(icon, "Android");
    gtk_widget_set_visible(icon, 1);
    g_object_set(self, "status-icon", icon, (char *)0);
    g_signal_connect_data(self, "clicked", (void (*)(void))clicked, 0, 0, 0);
}

__attribute__((visibility("default"))) void g_io_module_load(void *module)
{
    GTypeQuery parent = { 0, 0, 0, 0 };
    GType type = g_type_from_name(TYPE_NAME);

    /* Solo phones have no Android to go to: their image has no confirm app. */
    if (!g_file_test(ASK, EXISTS_AND_RUNS))
        return;
    g_type_module_use(module);
    if (!type) {
        g_type_query(phosh_quick_setting_get_type(), &parent);
        if (!parent.type)
            return;
        type = g_type_register_static_simple(parent.type, TYPE_NAME, parent.class_size, 0,
                                             parent.instance_size, setting_init, 0);
    }
    if (type)
        g_io_extension_point_implement(POINT, type, NAME, 10);
}

__attribute__((visibility("default"))) void g_io_module_unload(void *module) { (void)module; }

__attribute__((visibility("default"))) char **g_io_phosh_plugin_ryu_android_query(void)
{
    char *points[] = { POINT, 0 };
    return g_strdupv(points);
}
