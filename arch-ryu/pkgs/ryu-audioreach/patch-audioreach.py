#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
"""Apply FroggerPro Linux patches to audioreach-graphservices and audioreach-graphmgr.

Usage: patch-audioreach.py <work-dir-containing-graphservices-and-graphmgr>
"""
from pathlib import Path
import sys


def replace_once(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text()
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected 1 match in {path}, found {count}")
    path.write_text(text.replace(old, new, 1))


def patch_graphservices(gs: Path) -> None:
    # Boot-up dynamic-module load is made non-fatal: a few optional modules
    # (testsig*) are absent on FroggerPro.
    replace_once(
        gs / "gsl/src/gsl_main.c",
        """\t\tif (rc != AR_EOK && rc != AR_ENOTEXIST) {
\t\t\tGSL_ERR("dynamic module load failed %d", rc);
\t\t\tgoto dyn_module_mgr_deinit;
\t\t}""",
        """\t\tif (rc != AR_EOK && rc != AR_ENOTEXIST) {
\t\t\t/* FroggerPro: continue with the modules that loaded. */
\t\t\tGSL_ERR("dynamic module load failed %d, continuing", rc);
\t\t\trc = AR_EOK;
\t\t}""",
        "gsl dynamic module load",
    )

    # Use in-tree .la paths so libtool DESTDIR relinking resolves staged libs
    # instead of looking for /usr/local/lib/libar-*.la before package install.
    replace_once(
        gs / "acdb/Makefile.am",
        "libar_acdb_la_LIBADD = -lar-osal -L$(top_builddir)/ar_osal",
        "libar_acdb_la_LIBADD = $(top_builddir)/ar_osal/libar-osal.la",
        "acdb in-tree libar-osal.la",
    )
    replace_once(
        gs / "acdb/ats/Makefile.am",
        "libar_ats_la_LIBADD = -lar-osal -L$(top_builddir)/ar_osal\n"
        "libar_ats_la_LIBADD += -lar-acdb -L$(top_builddir)/acdb",
        "libar_ats_la_LIBADD = $(top_builddir)/ar_osal/libar-osal.la\n"
        "libar_ats_la_LIBADD += $(top_builddir)/acdb/libar-acdb.la",
        "ats in-tree libar-osal/libar-acdb.la",
    )


def patch_graphmgr(gm: Path) -> None:
    # 0. The D-Bus server reads a 4-byte size into an 8-byte field it never cleared. With leftovers in the
    #    upper half the microphone refuses to start ("pcm encoder frame size config ... failed").
    replace_once(
        gm / "ipc/DBus/agm_server/src/agm_server_wrapper_dbus.cpp",
        "    struct agm_buffer_config buffer_config;\n",
        "    struct agm_buffer_config buffer_config = {};\n",
        "agm server cleared buffer config",
    )
    # 1. agmplay: remove Android /data path restriction.
    agmplay = gm / "plugins/tinyalsa/test/agmplay.c"
    t = agmplay.read_text()
    start_marker = "    // Ensure the filename is within /data directory"
    end_marker = "    file = fopen(filename"
    if t.count(start_marker) != 1 or t.count(end_marker) != 1:
        raise SystemExit(f"agmplay path check: markers not unique in {agmplay}")
    a = t.index(start_marker)
    b = t.index(end_marker)
    if b <= a:
        raise SystemExit(f"agmplay path check: invalid marker order in {agmplay}")
    agmplay.write_text(t[:a] + t[b:])

    # 2. Keep back-end connections across session close: PipeWire opens and closes
    #    the PCM repeatedly, while the route is set once by ryu-agm-route.
    replace_once(
        gm / "service/src/session_obj.c",
        """            if (aif_obj->state >= AIF_OPENED) {
                ret = device_close(aif_obj->dev_obj);
                if (ret) {
                    AGM_LOGE("Error:%d stopping device id:%d\\n",
                                   ret, aif_obj->aif_id);
                }
                aif_obj->state = AIF_CLOSED;
            }

            if (aif_obj->tag_config) {
                free(aif_obj->tag_config);
                aif_obj->tag_config = NULL;
            }
            list_remove(&aif_obj->node);
            aif_free(aif_obj);""",
        """            bool keep = aif_obj->state >= AIF_OPEN;

            if (aif_obj->state >= AIF_OPENED) {
                ret = device_close(aif_obj->dev_obj);
                if (ret) {
                    AGM_LOGE("Error:%d stopping device id:%d\\n",
                                   ret, aif_obj->aif_id);
                }
                aif_obj->state = AIF_CLOSED;
            }

            if (aif_obj->tag_config) {
                free(aif_obj->tag_config);
                aif_obj->tag_config = NULL;
            }
            if (keep) {
                /* FroggerPro: stay connected for the next open */
                aif_obj->state = AIF_OPEN;
                continue;
            }
            list_remove(&aif_obj->node);
            aif_free(aif_obj);""",
        "session_close keep connected",
    )

    # 3. Failed D-Bus session open: remove from hash table instead of freeing behind
    #    its back (prevents double-free on next open).
    replace_once(
        gm / "ipc/DBus/agm_server/src/agm_server_wrapper_dbus.cpp",
        """    if (agm_session_open(session_id, (enum agm_session_mode) sess_mode, &ses_data->handle)) {
        agm_free_session(ses_data);""",
        """    if (ses_data == NULL) {
        agm_dbus_send_error(mdata->conn, msg, DBUS_ERROR_FAILED,
                            "agm_session_open: no session data");
        return;
    }
    if (agm_session_open(session_id, (enum agm_session_mode) sess_mode, &ses_data->handle)) {
        g_hash_table_remove(mdata->sessions, GUINT_TO_POINTER(session_id));""",
        "dbus session open double-free fix",
    )

    # 4. ALSA plugin: map ALSA sample formats to AGM's enum (passing io->format
    #    through unchanged only matched S16_LE; S32_LE became a codec id).
    replace_once(
        gm / "plugins/alsalib/src/agm_io_plugin.c",
        "    media_config->format = io->format;\n",
        """    switch (io->format) {
    case SND_PCM_FORMAT_S16_LE:  media_config->format = AGM_FORMAT_PCM_S16_LE; break;
    case SND_PCM_FORMAT_S24_LE:  media_config->format = AGM_FORMAT_PCM_S24_LE; break;
    case SND_PCM_FORMAT_S24_3LE: media_config->format = AGM_FORMAT_PCM_S24_3LE; break;
    case SND_PCM_FORMAT_S32_LE:  media_config->format = AGM_FORMAT_PCM_S32_LE; break;
    default:
        AGM_LOGE("%s: unsupported format %d\\n", __func__, io->format);
        return -EINVAL;
    }
""",
        "alsalib format map",
    )
    replace_once(
        gm / "plugins/alsalib/src/agm_io_plugin.c",
        "        SND_PCM_FORMAT_U8,\n",
        "",
        "alsalib drop U8",
    )

    # 5. Disable ATS (QACT TCP tuning server) unless AGM_ENABLE_ATS is set: its
    #    accept() thread blocks agm_deinit() on SIGTERM.
    agm_c = gm / "service/src/agm.c"
    replace_once(
        agm_c,
        "    bool enable_ats_thread = true;\n",
        '    bool enable_ats_thread = getenv("AGM_ENABLE_ATS") != NULL;\n',
        "agm ats default off",
    )
    replace_once(
        agm_c,
        '    enable_ats_thread = property_get_bool("persist.vendor.audio.atsthread.enable", true);\n',
        "    /* FroggerPro: AGM_ENABLE_ATS only (no Android property service) */\n",
        "agm ats no cutils prop",
    )
    replace_once(
        agm_c,
        '        AGM_LOGD("Deinitializing ATS...");\n        ats_deinit();\n',
        """        if (getenv("AGM_ENABLE_ATS")) {
            AGM_LOGD("Deinitializing ATS...");
            ats_deinit();
        }
""",
        "agm ats deinit guard",
    )
    t = agm_c.read_text()
    if "#include <stdlib.h>" not in t:
        agm_c.write_text("#include <stdlib.h>\n" + t)

    # 6. Build ryu-agm-route and ryu-voice alongside agmplay/agmcap; do not overwrite
    #    /etc/backend_conf.xml (device config is supplied separately).
    makefile_am = gm / "plugins/tinyalsa/test/Makefile.am"
    replace_once(
        makefile_am,
        "bin_PROGRAMS += agmcap\n",
        "bin_PROGRAMS += ryu-agm-route\n"
        "ryu_agm_route_SOURCES = ryu-agm-route.c\n"
        "ryu_agm_route_LDADD = -ltinyalsa libagmmixer.la\n\n"
        "bin_PROGRAMS += ryu-voice\n"
        "ryu_voice_SOURCES = ryu-voice.c\n"
        "ryu_voice_CFLAGS = $(AM_CFLAGS) -I$(srcdir)/../../../service/inc/public\n"
        "ryu_voice_LDADD = -ltinyalsa libagmmixer.la\n\n"
        "bin_PROGRAMS += agmcap\n",
        "tinyalsa test Makefile.am add ryu tools",
    )
    t = makefile_am.read_text()
    if "root_etc_SCRIPTS" not in t:
        raise SystemExit(f"Makefile.am: root_etc_SCRIPTS missing in {makefile_am}")
    t = t.replace("root_etc_SCRIPTS", "#root_etc_SCRIPTS").replace("\tchmod go-x", "#\tchmod go-x")
    makefile_am.write_text(t)

    # 7. tinyalsa v2.0.0 lacks mixer_get_ctl_by_name_and_device (present only in
    #    Android's newer tinyalsa_new fork). Fall back to mixer_get_ctl_by_name.
    replace_once(
        gm / "service/src/device.c",
        '        ctl = mixer_get_ctl_by_name_and_device(mixer, (dev_obj->hw_ep_info.dir == AUDIO_OUTPUT) ?\n'
        '                    "Playback Channel Map" : "Capture Channel Map", dev_obj->pcm_id);',
        '        /* Fall back to lookup by control name for tinyalsa v2.0.0. */\n'
        '        ctl = mixer_get_ctl_by_name(mixer, (dev_obj->hw_ep_info.dir == AUDIO_OUTPUT) ?\n'
        '                    "Playback Channel Map" : "Capture Channel Map");',
        "device.c tinyalsa v2 mixer fallback",
    )

    # 8. Use in-tree .la paths so libtool DESTDIR relinking resolves staged libs
    #    instead of looking for /usr/local/lib/lib*.la before package install.
    replace_once(
        gm / "service/Makefile.am",
        "libagm_la_LIBADD = -ltinyalsa @OSAL_LIBS@ @GSL_LIBS@ @ATS_LIBS@ -lsndcardparser\n"
        "libagm_la_LDFLAGS = -L$(top_builddir)/snd_parser/.libs",
        "libagm_la_LIBADD = -ltinyalsa @OSAL_LIBS@ @GSL_LIBS@ @ATS_LIBS@ $(top_builddir)/snd_parser/libsndcardparser.la\n"
        "libagm_la_LDFLAGS =",
        "service in-tree libsndcardparser.la",
    )
    replace_once(
        gm / "ipc/DBus/agm_server/Makefile.am",
        "libagmserverwrapper_la_LIBADD = -lagm -L$(top_builddir)/service/.libs",
        "libagmserverwrapper_la_LIBADD = $(top_builddir)/service/libagm.la",
        "agm_server in-tree libagm.la",
    )
    replace_once(
        gm / "plugins/alsalib/Makefile.am",
        "libasound_module_pcm_agm_la_LIBADD  = -lasound -lsndcardparser -lagmclient",
        "libasound_module_pcm_agm_la_LIBADD  = -lasound $(top_builddir)/snd_parser/libsndcardparser.la $(top_builddir)/ipc/DBus/agm_client/libagmclient.la",
        "alsalib pcm in-tree .la",
    )
    replace_once(
        gm / "plugins/alsalib/Makefile.am",
        "libasound_module_ctl_agm_la_LIBADD  = -lasound -lsndcardparser -lagmclient",
        "libasound_module_ctl_agm_la_LIBADD  = -lasound $(top_builddir)/snd_parser/libsndcardparser.la $(top_builddir)/ipc/DBus/agm_client/libagmclient.la",
        "alsalib ctl in-tree .la",
    )
    replace_once(
        gm / "plugins/tinyalsa/Makefile.am",
        "libagm_pcm_plugin_la_LIBADD  = -ltinyalsa -lsndcardparser",
        "libagm_pcm_plugin_la_LIBADD  = -ltinyalsa $(top_builddir)/snd_parser/libsndcardparser.la",
        "tinyalsa pcm in-tree libsndcardparser.la",
    )
    replace_once(
        gm / "plugins/tinyalsa/Makefile.am",
        "if AGM_IPC_DBUS\n"
        "libagm_pcm_plugin_la_LDFLAGS += -L$(top_builddir)/ipc/DBus/agm_client/.libs\n"
        "libagm_pcm_plugin_la_LIBADD += -lagmclient\n"
        "endif",
        "if AGM_IPC_DBUS\n"
        "libagm_pcm_plugin_la_LIBADD += $(top_builddir)/ipc/DBus/agm_client/libagmclient.la\n"
        "endif",
        "tinyalsa pcm in-tree libagmclient.la",
    )
    replace_once(
        gm / "plugins/tinyalsa/Makefile.am",
        "libagm_mixer_plugin_la_LIBADD  = -ltinyalsa -lsndcardparser",
        "libagm_mixer_plugin_la_LIBADD  = -ltinyalsa $(top_builddir)/snd_parser/libsndcardparser.la",
        "tinyalsa mixer in-tree libsndcardparser.la",
    )
    replace_once(
        gm / "plugins/tinyalsa/Makefile.am",
        "if AGM_IPC_DBUS\n"
        "libagm_mixer_plugin_la_LIBADD += -lagmclient\n"
        "libagm_mixer_plugin_la_LDFLAGS += -L$(top_builddir)/ipc/DBus/agm_client/.libs\n"
        "endif",
        "if AGM_IPC_DBUS\n"
        "libagm_mixer_plugin_la_LIBADD += $(top_builddir)/ipc/DBus/agm_client/libagmclient.la\n"
        "endif",
        "tinyalsa mixer in-tree libagmclient.la",
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        raise SystemExit(f"usage: {argv[0]} <work-dir>")
    work = Path(argv[1])
    patch_graphservices(work / "audioreach-graphservices")
    patch_graphmgr(work / "audioreach-graphmgr")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
