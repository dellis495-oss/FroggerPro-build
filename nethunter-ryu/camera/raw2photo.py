"""raw2photo.py IN.raw OUT.png [ORDER] : packed 10-bit raw (3280x2464, 4112 bytes a line) to a viewable photo.
ORDER is the sensor's colour layout (rggb, grbg, gbrg, bggr). Simple grey-world white balance; a test tool, not tuning."""
import sys, numpy as np
from PIL import Image
W, H, S = 3280, 2464, 4112
def unpack(path):
    a = np.fromfile(path, np.uint8).reshape(H, S)[:, :W * 5 // 4].reshape(H, W // 4, 5).astype(np.uint16)
    return ((a[:, :, :4] << 2) | ((a[:, :, 4:5] >> np.array([0, 2, 4, 6])) & 3)).reshape(H, W)
def photo(raw, order, black=64):
    f = np.clip(raw.astype(np.float32) - black, 0, None)
    p = {'r': [], 'g': [], 'b': []}
    for c, (y, x) in zip(order, ((0, 0), (0, 1), (1, 0), (1, 1))): p[c].append(f[y::2, x::2])
    rgb = np.stack([p['r'][0], (p['g'][0] + p['g'][1]) / 2, p['b'][0]], -1)
    rgb *= rgb[..., 1].mean() / np.maximum(rgb.mean((0, 1)), 1e-3)
    rgb = np.clip(rgb / max(np.percentile(rgb, 99.5), 1), 0, 1) ** (1 / 2.2)
    return Image.fromarray((rgb * 255).astype(np.uint8))
if __name__ == '__main__':
    raw = unpack(sys.argv[1]); order = sys.argv[3] if len(sys.argv) > 3 else 'grbg'
    print('levels: min %d, middle %d, max %d' % (raw.min(), np.median(raw), raw.max()))
    print('average by position:', [round(float(raw[y::2, x::2].mean()), 1) for y in (0, 1) for x in (0, 1)])
    print('neighbour likeness: across %.3f, down %.3f' % tuple(np.corrcoef(a.ravel(), b.ravel())[0, 1] for a, b in
          ((raw[:, :-2].astype(float), raw[:, 2:].astype(float)), (raw[:-2].astype(float), raw[2:].astype(float)))))
    photo(raw, order).save(sys.argv[2])
