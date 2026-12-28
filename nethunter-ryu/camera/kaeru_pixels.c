/* SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
 * SPDX-License-Identifier: GPL-3.0-only
 * Turns packed 10-bit raw into pictures. No library calls, so it builds with any C compiler:
 *   cc -O3 -shared -fPIC -o libkaeru-pixels.so kaeru_pixels.c
 * Work is split by rows, so the caller can run several rows ranges at once. */
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef int32_t i32; typedef uint32_t u32; typedef uint64_t u64;

struct look {
    i32 w, h, stride;                /* the raw frame */
    i32 x0, y0, cw, ch;              /* the part to show, all even */
    i32 black, red_x, red_y;         /* black level, where the red pixel sits in each 2x2 group */
    i32 wb_r, wb_b;                  /* 1024 = 1.0 */
    i32 shade;                       /* extra gain in the corners, 1024 = +1.0 */
    i32 m[9];                        /* colour matrix, 1024 = 1.0 */
    u8 curve[1024];                  /* 10-bit light to 8-bit screen */
};
struct measure { u64 r, g, b, n, clipped; int64_t sharp; u64 sharp_n; u32 hist[64]; };

static inline i32 clampi(i32 v, i32 lo, i32 hi) { return v < lo ? lo : v > hi ? hi : v; }
static inline i32 absi(i32 v) { return v < 0 ? -v : v; }
static void unpack(const u8 *restrict row, u16 *restrict out, i32 w) {
    for (i32 i = 0; i < w / 4; i++) {
        const u8 *p = row + i * 5; u16 *o = out + i * 4;
        o[0] = p[0] << 2 | (p[4] & 3); o[1] = p[1] << 2 | (p[4] >> 2 & 3); o[2] = p[2] << 2 | (p[4] >> 4 & 3); o[3] = p[3] << 2 | p[4] >> 6;
    }
}
static inline i32 lens(const struct look *k, i32 x, i32 y) {   /* corner gain, 1024 = 1.0 */
    i32 dx = x - k->w / 2, dy = y - k->h / 2, far = (k->w / 2 * (k->w / 2) + k->h / 2 * (k->h / 2)) >> 10;
    return 1024 + (i32)((int64_t)((dx * dx + dy * dy) / far) * k->shade >> 10);
}
static inline void paint(const struct look *k, i32 r, i32 g, i32 b, u8 *o) {
    r = clampi(r, 0, 1023); g = clampi(g, 0, 1023); b = clampi(b, 0, 1023);
    const i32 *m = k->m;
    o[0] = k->curve[clampi((m[0] * r + m[1] * g + m[2] * b) >> 10, 0, 1023)];
    o[1] = k->curve[clampi((m[3] * r + m[4] * g + m[5] * b) >> 10, 0, 1023)];
    o[2] = k->curve[clampi((m[6] * r + m[7] * g + m[8] * b) >> 10, 0, 1023)];
}

/* Small RGBA picture for the screen, rows from..to of oh. Also measures light, colour and sharpness. */
void kaeru_preview(const struct look *k, const u8 *raw, u8 *out, i32 ow, i32 oh, i32 from, i32 to,
                   i32 fx, i32 fy, i32 fr, struct measure *me) {
    u16 a[8192], c[8192]; i32 bl = k->black, top = 1023 - bl;
    for (i32 y = from; y < to; y++) {
        i32 sy = k->y0 + (i32)((int64_t)y * k->ch / oh & ~1);
        unpack(raw + (i32)k->stride * sy, a, k->w); unpack(raw + (i32)k->stride * (sy + 1), c, k->w);
        const u16 *rr = k->red_y ? c : a, *bb = k->red_y ? a : c; i32 rx = k->red_x, gx = 1 - rx;
        for (i32 x = 0; x < ow; x++) {
            i32 s = k->x0 + (i32)((int64_t)x * k->cw / ow & ~1), e = k->x0 + (i32)((int64_t)(x + 1) * k->cw / ow & ~1), n = 0, r = 0, g = 0, b = 0;
            if (e <= s) e = s + 2;
            for (i32 q = s; q < e; q += 2, n++) { r += rr[q + rx]; g += rr[q + gx] + bb[q + rx]; b += bb[q + gx]; }
            r = r / n - bl; g = g / (2 * n) - bl; b = b / n - bl;
            i32 l = lens(k, s, sy), big = r > g ? r : g; if (b > big) big = b;
            big = clampi(big, 0, 1023); me->hist[big >> 4]++;
            if (big > top - 24) me->clipped++;
            else if (big > 6) { me->r += clampi(r, 0, 1023); me->g += clampi(g, 0, 1023); me->b += clampi(b, 0, 1023); me->n++; }
            u8 *o = out + ((u64)y * ow + x) * 4;
            paint(k, (r * l >> 10) * k->wb_r >> 10, g * l >> 10, (b * l >> 10) * k->wb_b >> 10, o); o[3] = 255;
        }
        /* Sharpness near the focus point: the same edge seen by two rows. Their noise differs, so it cancels out. */
        if (absi(sy - fy) < fr)
            for (i32 x = clampi(fx - fr, 8, k->w - 8) & ~1, end = clampi(fx + fr, 8, k->w - 16); x < end; x += 4) {
                i32 d = 0, e = 0, v = rr[x + gx];
                for (i32 q = 0; q < 6; q += 2) { d += rr[x + gx + q - 6] - rr[x + gx + q]; e += bb[x + rx + q - 6] - bb[x + rx + q]; }
                me->sharp += d * e; me->sharp_n += v > bl ? v - bl : 0;
            }
    }
}

/* Average several frames into one, group by group, leaving out whatever moved. Output is 12-bit in 16. rows even. */
void kaeru_merge(const struct look *k, const u8 *const *raws, i32 count, i32 noise, u16 *out, i32 from, i32 to) {
    u16 a[8192], b[8192];
    for (i32 y = from; y < to; y++) {
        u16 *o = out + (u64)y * k->w; u16 used[1024];
        unpack(raws[0] + (i32)k->stride * y, a, k->w);
        for (i32 x = 0; x < k->w; x++) o[x] = a[x];
        for (i32 i = 0; i < k->w / 8; i++) used[i] = 1;
        for (i32 f = 1; f < count; f++) {
            unpack(raws[f] + (i32)k->stride * y, b, k->w);
            for (i32 i = 0; i < k->w / 8; i++) {
                i32 d = 0, s = 0, big = 0;
                for (i32 x = i * 8; x < i * 8 + 8; x++) { i32 e = b[x] - a[x]; s += e; d += absi(e); big += a[x]; }
                i32 level = big / 8 - k->black; if (level < 0) level = 0;
                if (absi(s) <= noise * 3 + level / 4 && d <= noise * 12 + level) { for (i32 x = i * 8; x < i * 8 + 8; x++) o[x] += b[x]; used[i]++; }
            }
        }
        for (i32 i = 0; i < k->w / 8; i++) for (i32 x = i * 8; x < i * 8 + 8; x++) o[x] = o[x] * 4 / used[i];
    }
}

/* First photo step: half-size colour differences (red-green, blue-green) from 12-bit raw, white-balanced and evened out. */
void kaeru_colour(const struct look *k, const u16 *raw, int16_t *rg, int16_t *bg, i32 from, i32 to) {
    i32 hw = k->w / 2, bl = k->black * 4;
    for (i32 y = from; y < to; y++) {
        const u16 *t = raw + (u64)(2 * y) * k->w, *u = t + k->w, *rr = k->red_y ? u : t, *bb = k->red_y ? t : u;
        for (i32 x = 0; x < hw; x++) {
            i32 g = ((rr[2 * x + 1 - k->red_x] + bb[2 * x + k->red_x]) >> 1) - bl;
            i32 r = (rr[2 * x + k->red_x] - bl) * k->wb_r >> 10, b = (bb[2 * x + 1 - k->red_x] - bl) * k->wb_b >> 10;
            i32 full = 4092 - bl; if (g > full - 80) { if (r > g) r = g; if (b > g) b = g; }    /* no pink highlights */
            rg[(u64)y * hw + x] = clampi(r - g, -8000, 8000); bg[(u64)y * hw + x] = clampi(b - g, -8000, 8000);
        }
    }
}
/* Box blur of a colour plane, one direction per call: across works on rows from..to, down on columns from..to. */
void kaeru_blur(const int16_t *in, int16_t *out, i32 w, i32 h, i32 rad, i32 down, i32 from, i32 to) {
    i32 n = 2 * rad + 1, scale = 65536 / n;
    if (!down) for (i32 y = from; y < to; y++) {
        const int16_t *p = in + (u64)y * w; int16_t *o = out + (u64)y * w; i32 s = 0;
        for (i32 i = -rad; i <= rad; i++) s += p[clampi(i, 0, w - 1)];
        for (i32 x = 0; x < w; x++) { o[x] = (int64_t)s * scale >> 16; s += p[clampi(x + rad + 1, 0, w - 1)] - p[clampi(x - rad, 0, w - 1)]; }
    } else for (i32 c = from; c < to; c += 64) {
        i32 s[64], m = to - c < 64 ? to - c : 64;
        for (i32 j = 0; j < m; j++) s[j] = 0;
        for (i32 i = -rad; i <= rad; i++) { const int16_t *p = in + (u64)clampi(i, 0, h - 1) * w + c; for (i32 j = 0; j < m; j++) s[j] += p[j]; }
        for (i32 y = 0; y < h; y++) {
            const int16_t *p = in + (u64)clampi(y + rad + 1, 0, h - 1) * w + c, *q = in + (u64)clampi(y - rad, 0, h - 1) * w + c; int16_t *o = out + (u64)y * w + c;
            for (i32 j = 0; j < m; j++) { o[j] = (int64_t)s[j] * scale >> 16; s[j] += p[j] - q[j]; }
        }
    }
}
/* Second photo step: full-size green, then colour on top, turned upright. out is RGB, tight rows.
 * turn: 0, 90, 180 or 270 clockwise. sharp: 0 to 1024. */
void kaeru_photo(const struct look *k, const u16 *raw, const int16_t *rg, const int16_t *bg, u8 *out,
                 i32 turn, i32 mirror, i32 sharp, i32 from, i32 to) {
    i32 w = k->w, hw = w / 2, hh = k->h / 2, bl = k->black * 4, cw = k->cw, ch = k->ch;
    i32 line[3][8192];
    i32 have[3] = {-9, -9, -9};
    for (i32 y = from; y < to; y++) {
        for (i32 z = y - 1; z <= y + 1; z++) {                 /* greens of three rows, for sharpening */
            i32 slot = ((z % 3) + 3) % 3; if (have[slot] == z) continue; have[slot] = z;
            i32 sy = clampi(k->y0 + z, 2, k->h - 3); const u16 *p = raw + (u64)sy * w;
            i32 on_red = (sy & 1) == k->red_y, col = on_red ? k->red_x : 1 - k->red_x, wb = on_red ? k->wb_r : k->wb_b;
            i32 *g = line[slot] + 1;
            for (i32 x = -1; x <= cw; x++) {
                i32 sx = clampi(k->x0 + x, 2, w - 3), v = p[sx] - bl;
                if ((sx & 1) == col) {                         /* no green here: follow the smoother direction */
                    i32 l = p[sx - 1], r = p[sx + 1], u = p[sx - w], d = p[sx + w], c2 = 2 * p[sx];
                    i32 eh = c2 - p[sx - 2] - p[sx + 2], ev = c2 - p[sx - 2 * w] - p[sx + 2 * w];
                    i32 gh = absi(l - r) + (absi(eh) * wb >> 10), gv = absi(u - d) + (absi(ev) * wb >> 10);
                    i32 h2 = ((l + r) >> 1) + clampi(eh * wb >> 12, -absi(l - r) - 40, absi(l - r) + 40), v2 = ((u + d) >> 1) + clampi(ev * wb >> 12, -absi(u - d) - 40, absi(u - d) + 40);
                    v = (gh * 2 < gv ? h2 : gv * 2 < gh ? v2 : (h2 + v2) >> 1) - bl;
                }
                g[x] = v;
            }
        }
        const i32 *up = line[((y - 1) % 3 + 3) % 3] + 1, *g = line[y % 3] + 1, *dn = line[(y + 1) % 3] + 1;
        i32 sy = k->y0 + y, qy = clampi(sy - 1, 0, k->h - 1) >> 1, q2 = clampi(qy + 1, 0, hh - 1), wy = (sy & 1) ? 1 : 3;
        const int16_t *r1 = rg + (u64)qy * hw, *r2 = rg + (u64)q2 * hw, *b1 = bg + (u64)qy * hw, *b2 = bg + (u64)q2 * hw;
        for (i32 x = 0; x < cw; x++) {
            i32 sx = k->x0 + x, qx = clampi(sx - 1, 0, w - 1) >> 1, qz = clampi(qx + 1, 0, hw - 1), wx = (sx & 1) ? 1 : 3;
            #define MIX(p, q) ((((p)[qx] * (4 - wx) + (p)[qz] * wx) * (4 - wy) + ((q)[qx] * (4 - wx) + (q)[qz] * wx) * wy) / 16)
            i32 v = g[x], soft = (up[x] + dn[x] + g[x - 1] + g[x + 1]) >> 2, e = v - soft, dead = 6 + (v >> 6);
            e = e > dead ? e - dead : e < -dead ? e + dead : 0; v += clampi(e * sharp >> 10, -160, 160);
            i32 l = lens(k, sx, sy), r = v + MIX(r1, r2), b = v + MIX(b1, b2), full = 4092 - bl;
            if (v > full) v = full;
            r = (int64_t)r * l >> 12; b = (int64_t)b * l >> 12; i32 gg = (int64_t)v * l >> 12;
            i32 ox, oy, ow; i32 xx = x, yy = y;
            if (turn == 90) { ox = ch - 1 - yy; oy = xx; ow = ch; } else if (turn == 270) { ox = yy; oy = cw - 1 - xx; ow = ch; }
            else if (turn == 180) { ox = cw - 1 - xx; oy = ch - 1 - yy; ow = cw; } else { ox = xx; oy = yy; ow = cw; }
            if (mirror) ox = ow - 1 - ox;
            paint(k, r, gg, b, out + ((u64)oy * ow + ox) * 3);
        }
    }
}
