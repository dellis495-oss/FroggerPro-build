#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# SPDX-FileCopyrightText: ReapinOnline <reaper@reapingonline.org>
# Build the FroggerPro slot b audio userspace as the normal user, on the phone:
# AudioReach graph services + kvh2xml + graph manager (AGM as a D-Bus service,
# ALSA "agm" plugin, tinyalsa plugins, agmplay, ryu-agm-route, ryu-voice) and hexagonrpcd
# with the audio-PD mode. Everything goes to $STAGE with prefix /usr/local;
# installing it is a separate root step (install-slotb-audio.sh).
# Input: $SRC/ar-src.tgz (pristine sources + audio uapi headers),
#        $SRC/hexagonrpc.tgz, $SRC/ryu-agm-route.c, $SRC/ryu-voice.c,
#        $SRC/hexagonrpcd-audiopd-patch.py
set -euo pipefail
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-$HOME/ar/sys-in}
W=${W:-$HOME/ar/sys}
STAGE=${STAGE:-$HOME/ar/stage}
P=/usr/local
J=$(nproc)

rm -rf "$W" "$STAGE"
mkdir -p "$W" "$STAGE"
tar -C "$W" -xzf "$SRC/ar-src.tgz"
tar -C "$W" -xzf "$SRC/hexagonrpc.tgz"

export PKG_CONFIG_PATH=$STAGE$P/lib/pkgconfig:$STAGE$P/lib/aarch64-linux-gnu/pkgconfig
# While building, staged .pc files point into $STAGE; restored to /usr/local at the end.
stage_pc() { find "$STAGE" -name '*.pc' -exec sed -i "s|^prefix=$P\$|prefix=$STAGE$P|" {} +; }
unstage_pc() { find "$STAGE" -name '*.pc' -exec sed -i "s|^prefix=$STAGE$P\$|prefix=$P|" {} +; }
CPP="-I/usr/include/android -I$STAGE$P/include"
LDF="-L/usr/lib/aarch64-linux-gnu/android -Wl,-rpath,/usr/lib/aarch64-linux-gnu/android -L$STAGE$P/lib -Wl,-rpath,$P/lib -Wl,-rpath-link,$STAGE$P/lib"

# 1. Graph services. The boot-up dynamic-module load is made non-fatal: a few
#    optional modules (testsig*) are absent on this phone.
cd "$W/audioreach-graphservices"
python3 - <<'PY'
p = "gsl/src/gsl_main.c"; t = open(p).read()
old = """		if (rc != AR_EOK && rc != AR_ENOTEXIST) {
			GSL_ERR("dynamic module load failed %d", rc);
			goto dyn_module_mgr_deinit;
		}"""
new = """		if (rc != AR_EOK && rc != AR_ENOTEXIST) {
			/* FroggerPro slot b: continue with the modules that loaded. */
			GSL_ERR("dynamic module load failed %d, continuing", rc);
			rc = AR_EOK;
		}"""
assert old in t
open(p, "w").write(t.replace(old, new))
PY
autoreconf -fi >/dev/null 2>&1
./configure --prefix=$P --with-qcom --with-syslog --with-glib --with-dummy_diag \
    --with-audio_dma_support --with-sanitized-headers="$W/audio" \
    CPPFLAGS="$CPP" LDFLAGS="$LDF" >/tmp/sys-gs-conf.log 2>&1
make -j"$J" >/tmp/sys-gs-make.log 2>&1
make install DESTDIR="$STAGE" >/tmp/sys-gs-inst.log 2>&1
# libtool .la files carry /usr/local paths; the staged copies would mislead later links
find "$STAGE" -name '*.la' -delete
stage_pc

# 2. kvh2xml headers
cd "$W/audioreach-conf/qcom"
autoreconf -fi >/dev/null 2>&1
./configure --prefix=$P >/dev/null
make >/dev/null
make install DESTDIR="$STAGE" >/dev/null
stage_pc

# 3. Graph manager: D-Bus IPC, ALSA plugin, default config paths (/etc/...).
cd "$W/audioreach-graphmgr"
python3 - <<'PY'
p = "plugins/tinyalsa/test/agmplay.c"; t = open(p).read()
a = t.index("    // Ensure the filename is within /data directory")
b = t.index("    file = fopen(filename")
open(p, "w").write(t[:a] + t[b:])
PY
VOICE_SRC=$SRC/ryu-voice.c
[[ ! -r $SCRIPT_DIR/ryu-voice.c ]] || VOICE_SRC=$SCRIPT_DIR/ryu-voice.c
cp "$SRC/ryu-agm-route.c" "$VOICE_SRC" plugins/tinyalsa/test/
python3 - <<'PY2'
# Keep back-end connections across session close: PipeWire opens and closes the
# PCM repeatedly, while the route is set once by ryu-agm-route.
p = "service/src/session_obj.c"; t = open(p).read()
old = """            if (aif_obj->state >= AIF_OPENED) {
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
            aif_free(aif_obj);"""
new = """            bool keep = aif_obj->state >= AIF_OPEN;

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
            aif_free(aif_obj);"""
assert t.count(old) == 1, "session_close pattern"
t = t.replace(old, new)
open(p, "w").write(t)
# Failed open: drop the entry from the session table (its destroy function frees
# it) instead of freeing it behind the table's back (double free on next open).
p = "ipc/DBus/agm_server/src/agm_server_wrapper_dbus.cpp"; t = open(p).read()
old = """    if (agm_session_open(session_id, (enum agm_session_mode) sess_mode, &ses_data->handle)) {
        agm_free_session(ses_data);"""
new = """    if (ses_data == NULL) {
        agm_dbus_send_error(mdata->conn, msg, DBUS_ERROR_FAILED,
                            "agm_session_open: no session data");
        return;
    }
    if (agm_session_open(session_id, (enum agm_session_mode) sess_mode, &ses_data->handle)) {
        g_hash_table_remove(mdata->sessions, GUINT_TO_POINTER(session_id));"""
assert t.count(old) == 1, "ipc open pattern"
open(p, "w").write(t.replace(old, new))
# ALSA plugin: map ALSA sample formats to AGM's enum (it passed io->format
# through unchanged, which only matches for S16_LE; S32_LE became a codec id).
p = "plugins/alsalib/src/agm_io_plugin.c"; t = open(p).read()
old = "    media_config->format = io->format;\n"
new = """    switch (io->format) {
    case SND_PCM_FORMAT_S16_LE:  media_config->format = AGM_FORMAT_PCM_S16_LE; break;
    case SND_PCM_FORMAT_S24_LE:  media_config->format = AGM_FORMAT_PCM_S24_LE; break;
    case SND_PCM_FORMAT_S24_3LE: media_config->format = AGM_FORMAT_PCM_S24_3LE; break;
    case SND_PCM_FORMAT_S32_LE:  media_config->format = AGM_FORMAT_PCM_S32_LE; break;
    default:
        AGM_LOGE("%s: unsupported format %d\\n", __func__, io->format);
        return -EINVAL;
    }
"""
assert t.count(old) == 1, "plugin format pattern"
t = t.replace(old, new)
old = "        SND_PCM_FORMAT_U8,\n"
assert t.count(old) == 1, "plugin U8 pattern"
open(p, "w").write(t.replace(old, ""))
# ATS (QACT tuning server) is not used on the phone, and its TCP command thread
# blocks in accept(), so agm_deinit() deadlocks joining it on every SIGTERM
# (AGM hangs and stops answering D-Bus until systemd kills it). Off unless
# AGM_ENABLE_ATS=1 is set in the environment.
p = "service/src/agm.c"; t = open(p).read()
old = "    bool enable_ats_thread = true;\n"
new = "    bool enable_ats_thread = getenv(\"AGM_ENABLE_ATS\") != NULL;\n"
assert t.count(old) == 1, "agm ats pattern"
t = t.replace(old, new)
old = '    enable_ats_thread = property_get_bool("persist.vendor.audio.atsthread.enable", true);\n'
assert t.count(old) == 1, "agm ats prop pattern"
t = t.replace(old, '    /* FroggerPro: AGM_ENABLE_ATS only (no Android property service) */\n')
old = '        AGM_LOGD("Deinitializing ATS...");\n        ats_deinit();\n'
assert t.count(old) == 1, "agm ats deinit pattern"
t = t.replace(old, '        if (getenv("AGM_ENABLE_ATS")) {\n            AGM_LOGD("Deinitializing ATS...");\n            ats_deinit();\n        }\n')
if "#include <stdlib.h>" not in t:
    t = "#include <stdlib.h>\n" + t
open(p, "w").write(t)
PY2
python3 - <<'PY'
p = "plugins/tinyalsa/test/Makefile.am"; t = open(p).read()
t = t.replace("bin_PROGRAMS += agmcap\n",
              "bin_PROGRAMS += ryu-agm-route\nryu_agm_route_SOURCES = ryu-agm-route.c\n"
              "ryu_agm_route_LDADD = -ltinyalsa libagmmixer.la\n\n"
              "bin_PROGRAMS += ryu-voice\nryu_voice_SOURCES = ryu-voice.c\n"
              "ryu_voice_CFLAGS = $(AM_CFLAGS) -I$(srcdir)/../../../service/inc/public\n"
              "ryu_voice_LDADD = -ltinyalsa libagmmixer.la\n\nbin_PROGRAMS += agmcap\n", 1)
# backend_conf.xml is installed by install-slotb-audio.sh (device copy), not here
t = t.replace("root_etc_SCRIPTS", "#root_etc_SCRIPTS").replace("\tchmod go-x", "#\tchmod go-x")
open(p, "w").write(t)
PY
autoreconf -fi >/dev/null 2>&1
./configure --prefix=$P --with-syslog --with-glib --with-ipc_dbus --with-use_default_acdb_path \
    --enable-alsalib CPPFLAGS="$CPP" LDFLAGS="$LDF" >/tmp/sys-gm-conf.log 2>&1
make -j"$J" >/tmp/sys-gm-make.log 2>&1
make install DESTDIR="$STAGE" >/tmp/sys-gm-inst.log 2>&1
find "$STAGE" -name '*.la' -delete
stage_pc

# 4. hexagonrpcd with -a (static audio PD) and keep-serving on unsupported methods
cd "$W/hexagonrpc"
sed -i "s|/home/ryu/ar/hexagonrpc/|$W/hexagonrpc/|" "$SRC/hexagonrpcd-audiopd-patch.py"
python3 "$SRC/hexagonrpcd-audiopd-patch.py"
python3 - <<'PY'
p = "hexagonrpcd/listener.c"; t = open(p).read()
old = """		if (ret)
			break;

		if (decoded != NULL)"""
new = """		if (ret) {
			/* FroggerPro: answer with the error and keep serving, so the
			 * DSP can fall back (e.g. to apps_std_fopen_with_env). */
			fprintf(stderr, "Replying with error 0x%x and continuing\\n", result);
			returned = NULL;
			sc = REMOTE_SCALARS_MAKE(REMOTE_SCALARS_METHOD(sc),
						 REMOTE_SCALARS_INBUFS(sc), 0);
			ret = 0;
		}

		if (decoded != NULL)"""
assert t.count(old) == 1
open(p, "w").write(t.replace(old, new))
PY
meson setup build --prefix=$P >/tmp/sys-hex-meson.log 2>&1
ninja -C build >/tmp/sys-hex-ninja.log 2>&1
DESTDIR="$STAGE" ninja -C build install >/tmp/sys-hex-inst.log 2>&1
unstage_pc

echo "staged in $STAGE:"
find "$STAGE$P/bin" "$STAGE$P/sbin" -type f 2>/dev/null | sort || true
find "$STAGE" -name 'libasound_module_*agm*.so' -o -name 'libagm*.so' | sort
