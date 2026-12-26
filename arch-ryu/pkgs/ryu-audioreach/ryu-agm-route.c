// SPDX-License-Identifier: GPL-3.0-only
// SPDX-FileCopyrightText: ReapinOnline <reaper@reapingonline.org>
/*
 * ryu-agm-route: set up (or tear down) an AGM playback route on FroggerPro
 * slot b, the way agmplay does before pcm_open, but without playing.
 * With AGM running as a D-Bus service the routing stays in the server, so
 * PipeWire can then open the PCM through the ALSA "agm" plugin.
 *
 * Usage: ryu-agm-route [-D card] [-d device] -i INTF -dkv KV [-dppkv KV]
 *                      [-skv KV] [-ikv N] [-c ch] [-r rate] [-b bits] [-C] [-x]
 *   -C  capture route (default: playback)
 *   -x  disconnect instead of connect
 * Build: next to agmplay (plugins/tinyalsa/test), links libagmmixer.
 */
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <tinyalsa/asoundlib.h>
#include "agmmixer.h"

#ifndef BACKEND_CONF_FILE
#define BACKEND_CONF_FILE "/etc/backend_conf.xml"
#endif

static unsigned long num(const char *s)
{
    return strtoul(s, NULL, 0);
}

int main(int argc, char **argv)
{
    unsigned int card = 100, device = 100, channels = 2, rate = 48000, bits = 32;
    uint32_t dkv = 0, dppkv = 0, skv = PCM_DEEP_BUFFER, ikv = INSTANCE_1;
    char *intf = NULL;
    bool disconnect = false, capture = false;
    struct device_config dev = {0};
    struct mixer *mixer;
    uint32_t miid = 0;
    int i;

    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        const char *v = (i + 1 < argc) ? argv[i + 1] : NULL;

        if (!strcmp(a, "-x")) { disconnect = true; continue; }
        if (!strcmp(a, "-C")) { capture = true; continue; }
        if (!v) goto usage;
        if (!strcmp(a, "-D")) card = num(v);
        else if (!strcmp(a, "-d")) device = num(v);
        else if (!strcmp(a, "-i")) intf = argv[i + 1];
        else if (!strcmp(a, "-dkv")) dkv = num(v);
        else if (!strcmp(a, "-dppkv")) dppkv = num(v);
        else if (!strcmp(a, "-skv")) skv = num(v);
        else if (!strcmp(a, "-ikv")) ikv = num(v);
        else if (!strcmp(a, "-c")) channels = num(v);
        else if (!strcmp(a, "-r")) rate = num(v);
        else if (!strcmp(a, "-b")) bits = num(v);
        else goto usage;
        i++;
    }
    if (!intf || (!disconnect && !dkv))
        goto usage;

    mixer = mixer_open(card);
    if (!mixer) {
        fprintf(stderr, "Failed to open AGM mixer on card %u\n", card);
        return 1;
    }

    if (disconnect) {
        int ret = connect_agm_audio_intf_to_stream(mixer, device, intf, STREAM_PCM, false);
        mixer_close(mixer);
        return ret ? 1 : 0;
    }

    if (get_device_media_config(BACKEND_CONF_FILE, intf, &dev)) {
        fprintf(stderr, "%s not in %s\n", intf, BACKEND_CONF_FILE);
        goto err;
    }
    if (dev.format != PCM_FORMAT_INVALID)
        dev.bits = get_tinyalsa_pcm_bit_width(dev.format);

    if (capture) {
        /* agmcap's order: metadata, stream MFC to the client format, connect */
        if (set_agm_device_media_config(mixer, intf, &dev) ||
            set_agm_audio_intf_metadata(mixer, intf, dkv, CAPTURE, dev.rate, dev.bits, skv) ||
            set_agm_capture_stream_metadata(mixer, device, skv, CAPTURE, STREAM_PCM, ikv) ||
            (dppkv && set_agm_streamdevice_metadata(mixer, device, skv, CAPTURE, STREAM_PCM,
                                                    intf, dppkv))) {
            fprintf(stderr, "Failed to set up capture route %s -> PCM%u\n", intf, device);
            goto err;
        }
        if (!agm_mixer_get_miid(mixer, device, intf, STREAM_PCM, TAG_STREAM_MFC, &miid) &&
            configure_mfc(mixer, device, STREAM_PCM, rate, channels, bits, miid))
            fprintf(stderr, "MFC setup failed\n");
        if (connect_agm_audio_intf_to_stream(mixer, device, intf, STREAM_PCM, true)) {
            fprintf(stderr, "Failed to connect %s -> PCM%u\n", intf, device);
            goto err;
        }
    } else {
        if (set_agm_device_media_config(mixer, intf, &dev) ||
            set_agm_audio_intf_metadata(mixer, intf, dkv, PLAYBACK, dev.rate, dev.bits, skv) ||
            set_agm_stream_metadata(mixer, device, skv, PLAYBACK, STREAM_PCM, ikv) ||
            (dppkv && set_agm_streamdevice_metadata(mixer, device, skv, PLAYBACK, STREAM_PCM,
                                                    intf, dppkv)) ||
            connect_agm_audio_intf_to_stream(mixer, device, intf, STREAM_PCM, true)) {
            fprintf(stderr, "Failed to set up route PCM%u -> %s\n", device, intf);
            goto err;
        }

        if (!agm_mixer_get_miid(mixer, device, intf, STREAM_PCM, STREAM_PCM_CONVERTER, &miid) &&
            configure_pcm_converter(mixer, device, STREAM_PCM, channels, bits, miid))
            fprintf(stderr, "PCM converter setup failed\n");
        if (!agm_mixer_get_miid(mixer, device, intf, STREAM_PCM, PER_STREAM_PER_DEVICE_MFC, &miid) &&
            configure_mfc(mixer, device, STREAM_PCM, dev.rate, dev.ch, dev.bits, miid))
            fprintf(stderr, "MFC setup failed\n");
    }

    printf("PCM%u %s %s: %u ch %u Hz %u bit, dkv 0x%x dppkv 0x%x skv 0x%x\n",
           device, capture ? "<-" : "->", intf, dev.ch, dev.rate, dev.bits, dkv, dppkv, skv);
    mixer_close(mixer);
    return 0;

err:
    mixer_close(mixer);
    return 1;

usage:
    fprintf(stderr, "Usage: %s [-D card] [-d device] -i INTF -dkv KV [-dppkv KV] [-skv KV]"
            " [-ikv N] [-c ch] [-r rate] [-b bits] [-C] [-x]\n", argv[0]);
    return 2;
}
