// SPDX-License-Identifier: GPL-3.0-only
// SPDX-FileCopyrightText: ReapinOnline <reaper@reapingonline.org>
/*
 * ryu-voice: modem voice-call audio on FroggerPro slot b through AGM, the way
 * Android's PAL voice session does it: two hostless AGM front ends
 * (PCM106 VOICEMMODE1p -> MI2S primary amps, PCM108 VOICEMMODE1c <- WCD mics),
 * VOICE_CALL_RX/TX graphs with VSID_DEFAULT, VCPM told VSID/TX channels/cal keys
 * on the stream (ZERO) control, RX MFC configured to the backend media format,
 * then both PCMs started. Runs until SIGTERM/SIGINT; SIGUSR1 = earpiece,
 * SIGUSR2 = speaker (re-routes by restarting the graphs).
 *
 * Usage: ryu-voice [-s]      (-s: start on the speaker instead of the earpiece)
 * Env:   RYU_VSID (default 0x11C05000; 0x11DC5000 for SIM2),
 *        RYU_TX_CH (default 2), RYU_VOICE_VOL (default 0 = max, 5 = min),
 *        RYU_DPP_RX, RYU_DPP_TX.
 * Build: next to agmplay (plugins/tinyalsa/test), links libagmmixer.
 */
#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <tinyalsa/asoundlib.h>
#include <agm/agm_api.h>
#include "agmmixer.h"

/* SPF apm_module_param_data_t */
struct ryu_param_hdr {
    uint32_t module_instance_id;
    uint32_t param_id;
    uint32_t param_size;
    uint32_t error_code;
};

#ifndef BACKEND_CONF_FILE
#define BACKEND_CONF_FILE "/etc/backend_conf.xml"
#endif

#define CARD                100
#define PCM_RX              106         /* VOICEMMODE1p */
#define PCM_TX              108         /* VOICEMMODE1c */
#define INTF_RX             "MI2S-LPAIF-RX-PRIMARY"
#define INTF_TX             "CODEC_DMA-LPAIF_RXTX-TX-3"
#define KV_VSID             0xB3000000
#define VSID_DEFAULT        0xB3000001
#define VOICEMMODE1         0x11C05000
#define VCPM_MIID           0x00000004  /* VCPM_MODULE_INSTANCE_ID */
#define VCPM_PID_VSID       0x080011BC  /* VCPM_PARAM_ID_VSID */
#define VCPM_PID_CAL_KEYS   0x0800116B  /* VCPM_PARAM_ID_CAL_KEYS */
#define VCPM_CKV_VOLUME     0x08001166  /* 0 = max volume, 5 = min */
#define VCPM_CKV_BWE        0x08001167
#define VCPM_CKV_VOL_BOOST  0x080011B6
#define VCPM_PID_TX_CH_INFO 0x08001310  /* VCPM_PARAM_ID_TX_CH_INFO */
#define TAG_DEV_PP_MFC      0xC0000011
#define TAG_PSPD_MFC        0xC0000019
#define DPP_RX_VOICE        0xAC000005  /* DEVICEPP_RX_VOICE_DEFAULT */
#define DPP_TX_ENDF         0xAD000008  /* DEVICEPP_TX_VOICE_FLUENCE_SMECNS (Endfire = 0xAD000009 fails AR_ENOMEMORY) */

static volatile sig_atomic_t want_quit, want_mode = -1;

static void on_sig(int s)
{
    if (s == SIGUSR1) want_mode = 0;
    else if (s == SIGUSR2) want_mode = 1;
    else want_quit = 1;
}

static uint32_t env_u32(const char *name, uint32_t def)
{
    const char *v = getenv(name);

    return (v && *v) ? (uint32_t)strtoul(v, NULL, 0) : def;
}

static int cs(const char *name, const char *val)
{
    char cmd[160];

    snprintf(cmd, sizeof(cmd), "amixer -q -c 0 cset name='%s' '%s'", name, val);
    return system(cmd);
}

/* Stream metadata with the voice graph keys: STREAMRX/TX + VSID. */
static int set_voice_stream_metadata(struct mixer *mixer, int device, bool rx)
{
    /* num_gkv, gkv[], num_ckv, ckv[], prop_id, num_values */
    uint32_t md[16], n = 0;
    struct mixer_ctl *ctl;
    char name[64];
    int ret;

    ret = set_agm_stream_metadata_type(mixer, device, "ZERO", STREAM_PCM);
    if (ret)
        return ret;
    /* kera ACDB voice GKVs: RX = STREAMRX VOICE_CALL_RX + STREAMPP_RX_DEFAULT + VSID,
     * TX = STREAMTX VOICE_CALL_TX + VSID (device/devicepp keys come from the intf) */
    md[n++] = rx ? 3 : 2;
    md[n++] = rx ? STREAMRX : STREAMTX;
    md[n++] = rx ? VOICE_CALL_RX : VOICE_CALL_TX;
    if (rx) {
        md[n++] = 0xAF000000;   /* STREAMPP_RX */
        md[n++] = 0xAF000001;   /* STREAMPP_RX_DEFAULT */
    }
    md[n++] = KV_VSID;
    md[n++] = VSID_DEFAULT;
    md[n++] = 1;
    md[n++] = VOLUME;
    md[n++] = LEVEL_0;
    md[n++] = 0;
    md[n++] = 0;
    snprintf(name, sizeof(name), "PCM%d metadata", device);
    ctl = mixer_get_ctl_by_name(mixer, name);
    if (!ctl)
        return -ENOENT;
    return mixer_ctl_set_array(ctl, md, n * sizeof(uint32_t));
}

/* Always reset PCM<dev> control to ZERO before setParam so agm_mixer_plugin.c
 * dispatches to agm_session_set_params (not agm_session_aif_set_params). */
static int set_stream_param(struct mixer *mixer, int dev, void *payload, int size)
{
    int ret = set_agm_stream_metadata_type(mixer, dev, "ZERO", STREAM_PCM);

    if (ret)
        return ret;
    return agm_mixer_set_param(mixer, dev, STREAM_PCM, payload, size);
}

static int set_vsid(struct mixer *mixer, int dev, uint32_t vsid)
{
    struct {
        struct ryu_param_hdr h;
        uint32_t vsid;
        uint32_t pad;
    } p;

    _Static_assert(sizeof(p) == 24, "VSID payload must be 24 bytes (8-byte aligned)");
    memset(&p, 0, sizeof(p));
    p.h.module_instance_id = VCPM_MIID;
    p.h.param_id = VCPM_PID_VSID;
    p.h.param_size = sizeof(uint32_t);
    p.vsid = vsid;
    return set_stream_param(mixer, dev, &p, sizeof(p));
}

static int set_tx_channel_info(struct mixer *mixer, uint32_t vsid, uint32_t num_channels)
{
    struct {
        struct ryu_param_hdr h;
        uint32_t vsid;
        uint32_t num_channels;
    } p;

    _Static_assert(sizeof(p) == 24, "TX_CH_INFO payload must be 24 bytes (8-byte aligned)");
    memset(&p, 0, sizeof(p));
    p.h.module_instance_id = VCPM_MIID;
    p.h.param_id = VCPM_PID_TX_CH_INFO;
    p.h.param_size = 2 * sizeof(uint32_t);
    p.vsid = vsid;
    p.num_channels = num_channels;
    return set_stream_param(mixer, PCM_TX, &p, sizeof(p));
}

static int set_voice_cal_keys(struct mixer *mixer, uint32_t vsid, uint32_t vol_idx)
{
    struct {
        struct ryu_param_hdr h;
        uint32_t vsid;
        uint32_t num_pairs;
        uint32_t kv[6];
    } p;

    _Static_assert(sizeof(p) == 48, "CAL_KEYS payload must be 48 bytes (8-byte aligned)");
    memset(&p, 0, sizeof(p));
    p.h.module_instance_id = VCPM_MIID;
    p.h.param_id = VCPM_PID_CAL_KEYS;
    p.h.param_size = sizeof(p) - sizeof(p.h);
    p.vsid = vsid;
    p.num_pairs = 3;
    p.kv[0] = VCPM_CKV_VOLUME;
    p.kv[1] = vol_idx;
    p.kv[2] = VCPM_CKV_VOL_BOOST;
    p.kv[3] = 0;
    p.kv[4] = VCPM_CKV_BWE;
    p.kv[5] = 0;
    return set_stream_param(mixer, PCM_RX, &p, sizeof(p));
}

struct call { struct pcm *rx, *tx; };

static int setup_intf(struct mixer *mixer, const char *intf, uint32_t dkv,
                      enum usecase_type uc, uint32_t skv, struct device_config *out)
{
    struct device_config dev = {0};

    if (get_device_media_config(BACKEND_CONF_FILE, (char *)intf, &dev))
        return -EINVAL;
    if (dev.format != PCM_FORMAT_INVALID)
        dev.bits = get_tinyalsa_pcm_bit_width(dev.format);
    if (set_agm_device_media_config(mixer, (char *)intf, &dev) ||
        set_agm_audio_intf_metadata(mixer, (char *)intf, dkv, uc, dev.rate, dev.bits, skv))
        return -EINVAL;
    if (out)
        *out = dev;
    return 0;
}

static int call_start(struct mixer *mixer, struct call *c, bool speaker)
{
    struct pcm_config cfg = {
        .channels = 1, .rate = 48000, .period_size = 960, .period_count = 4,
        .format = PCM_FORMAT_S16_LE,
    };
    struct device_config dev_rx = {0};
    /* Speaker voice RX graph (GKV 0xA2000001 / alias 272) crashes the ADSP and
     * reboots the phone during live VoLTE calls; the Handset RX graph (alias 632)
     * drives the same MI2S-LPAIF-RX-PRIMARY backend while aw882xx switches
     * Receiver vs stereo Music speaker amps cleanly. */
    uint32_t rx_dkv = speaker ? env_u32("RYU_SPEAKER_DKV", HANDSET) : HANDSET;
    /* Speaker_Mic voice TX graphs (alias 218) fail AR_ENOMEMORY on the DSP; the
     * handset-mic SMECNS graph (alias 223) works and serves both modes. */
    uint32_t tx_dkv = HANDSETMIC;
    /* device-PP and VCPM overrides; DPP 0 = none */
    uint32_t dpp_rx = env_u32("RYU_DPP_RX", DPP_RX_VOICE);
    uint32_t dpp_tx = env_u32("RYU_DPP_TX", DPP_TX_ENDF);
    uint32_t vsid = env_u32("RYU_VSID", VOICEMMODE1);
    uint32_t tx_ch = env_u32("RYU_TX_CH", 2);
    uint32_t vol_idx = env_u32("RYU_VOICE_VOL", 0);
    static const uint32_t mfc_tags[] = { TAG_PSPD_MFC, TAG_DEV_PP_MFC };

    if (speaker) {
        cs("aw_dev_0_prof", "Music"); cs("aw_dev_0_switch", "Enable");
        cs("aw_dev_1_prof", "Music"); cs("aw_dev_1_switch", "Enable");
    } else {
        cs("aw_dev_0_prof", "Receiver"); cs("aw_dev_0_switch", "Enable");
        cs("aw_dev_1_switch", "Disable");
    }

    if (setup_intf(mixer, INTF_RX, rx_dkv, PLAYBACK, VOICE_CALL_RX, &dev_rx) ||
        set_voice_stream_metadata(mixer, PCM_RX, true) ||
        (dpp_rx && set_agm_streamdevice_metadata(mixer, PCM_RX, VOICE_CALL_RX, PLAYBACK,
                                                 STREAM_PCM, INTF_RX, dpp_rx)) ||
        connect_agm_audio_intf_to_stream(mixer, PCM_RX, INTF_RX, STREAM_PCM, true)) {
        fprintf(stderr, "voice RX route failed\n");
        return -1;
    }
    if (setup_intf(mixer, INTF_TX, tx_dkv, CAPTURE, VOICE_CALL_TX, NULL) ||
        set_voice_stream_metadata(mixer, PCM_TX, false) ||
        (dpp_tx && set_agm_streamdevice_metadata(mixer, PCM_TX, VOICE_CALL_TX, CAPTURE,
                                                 STREAM_PCM, INTF_TX, dpp_tx)) ||
        connect_agm_audio_intf_to_stream(mixer, PCM_TX, INTF_TX, STREAM_PCM, true)) {
        fprintf(stderr, "voice TX route failed\n");
        return -1;
    }

    c->rx = pcm_open(CARD, PCM_RX, PCM_OUT, &cfg);
    if (!c->rx || !pcm_is_ready(c->rx)) {
        fprintf(stderr, "PCM%d open failed: %s\n", PCM_RX, c->rx ? pcm_get_error(c->rx) : "");
        return -1;
    }
    c->tx = pcm_open(CARD, PCM_TX, PCM_IN, &cfg);
    if (!c->tx || !pcm_is_ready(c->tx)) {
        fprintf(stderr, "PCM%d open failed: %s\n", PCM_TX, c->tx ? pcm_get_error(c->tx) : "");
        return -1;
    }

    /* Step A: VCPM VSID on both RX and TX sessions (over ZERO stream control). */
    if (set_vsid(mixer, PCM_RX, vsid))
        fprintf(stderr, "RX VSID set failed (continuing)\n");
    if (set_vsid(mixer, PCM_TX, vsid))
        fprintf(stderr, "TX VSID set failed (continuing)\n");

    /* Step B: VCPM TX channel count matching CODEC_DMA-LPAIF_RXTX-TX-3. */
    if (set_tx_channel_info(mixer, vsid, tx_ch))
        fprintf(stderr, "TX channel info set failed (continuing)\n");

    /* Step C: VCPM calibration keys (volume, vol boost, BWE) on RX session. */
    if (set_voice_cal_keys(mixer, vsid, vol_idx))
        fprintf(stderr, "voice cal keys set failed (continuing)\n");

    /* Step D: RX MFC on INTF_RX (after Steps A-C since agm_mixer_get_miid sets
     * PCM106 control to INTF_RX for the following configure_mfc call). */
    for (size_t i = 0; i < sizeof(mfc_tags) / sizeof(mfc_tags[0]); i++) {
        uint32_t miid = 0;

        if (!agm_mixer_get_miid(mixer, PCM_RX, (char *)INTF_RX, STREAM_PCM,
                                (int)mfc_tags[i], &miid) && miid) {
            if (configure_mfc(mixer, PCM_RX, STREAM_PCM,
                              dev_rx.rate, dev_rx.ch, dev_rx.bits, miid))
                fprintf(stderr, "RX MFC 0x%x (miid 0x%x) failed (continuing)\n",
                        mfc_tags[i], miid);
        }
    }

    /* Step E: start RX then TX hostless voice PCMs. */
    if (pcm_start(c->rx)) {
        fprintf(stderr, "PCM%d start failed: %s\n", PCM_RX, pcm_get_error(c->rx));
        return -1;
    }
    if (pcm_start(c->tx)) {
        fprintf(stderr, "PCM%d start failed: %s\n", PCM_TX, pcm_get_error(c->tx));
        return -1;
    }
    printf("voice call audio on %s\n", speaker ? "speaker" : "earpiece");
    fflush(stdout);
    return 0;
}

static void call_stop(struct mixer *mixer, struct call *c)
{
    /* pcm_stop() crashes on a PCM that never opened (tinyalsa bad_pcm) */
    if (c->tx) { if (pcm_is_ready(c->tx)) pcm_stop(c->tx); pcm_close(c->tx); c->tx = NULL; }
    if (c->rx) { if (pcm_is_ready(c->rx)) pcm_stop(c->rx); pcm_close(c->rx); c->rx = NULL; }
    connect_agm_audio_intf_to_stream(mixer, PCM_TX, INTF_TX, STREAM_PCM, false);
    connect_agm_audio_intf_to_stream(mixer, PCM_RX, INTF_RX, STREAM_PCM, false);
}

int main(int argc, char **argv)
{
    bool speaker = argc > 1 && !strcmp(argv[1], "-s");
    struct call c = {0};
    struct mixer *mixer;
    int ret = 0;

    signal(SIGTERM, on_sig);
    signal(SIGINT, on_sig);
    signal(SIGUSR1, on_sig);
    signal(SIGUSR2, on_sig);

    mixer = mixer_open(CARD);
    if (!mixer) {
        fprintf(stderr, "Failed to open AGM mixer\n");
        return 1;
    }
    if (call_start(mixer, &c, speaker)) {
        ret = 1;
        goto out;
    }
    while (!want_quit) {
        if (want_mode < 0)
            pause();
        while (!want_quit && want_mode >= 0) {
            bool next = (bool)want_mode;
            int ok = -1;

            want_mode = -1;
            if (next == speaker)
                continue;
            speaker = next;
            call_stop(mixer, &c);
            /* Let libagm_mixer_plugin and ADSP VCPM finish releasing the active
             * voice sessions before re-preparing PCM106/PCM108. */
            mixer_close(mixer);
            mixer = NULL;
            usleep(200000);
            if (want_quit)
                break;
            mixer = mixer_open(CARD);
            if (!mixer) {
                fprintf(stderr, "Failed to reopen AGM mixer\n");
                ret = 1;
                goto out;
            }
            for (int attempt = 0; attempt < 3 && !want_quit; attempt++) {
                if (attempt > 0) {
                    call_stop(mixer, &c);
                    usleep(200000);
                    if (want_quit)
                        break;
                }
                ok = call_start(mixer, &c, speaker);
                if (!ok)
                    break;
            }
            if (ok && !want_quit) {
                ret = 1;
                goto out;
            }
        }
    }
out:
    if (mixer) {
        call_stop(mixer, &c);
        mixer_close(mixer);
    }
    /* give media playback (PCM100) and PipeWire capture (PCM101) their routing back */
    system("/usr/local/bin/ryu-audio-output speaker >/dev/null 2>&1");
    system("/usr/local/bin/ryu-agm-route -D 100 -C -d 101 -i CODEC_DMA-LPAIF_RXTX-TX-3 "
           "-dkv 0xA3000004 -skv 0xB1000001 -c 2 -r 48000 -b 16 >/dev/null 2>&1");
    return ret;
}
