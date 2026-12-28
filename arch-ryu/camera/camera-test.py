"""camera-test.py cameras.json CAMERA OUT.raw [FRAMES] [--focus F] [--ms MS] [--gain G]: run one camera, save the last frame."""
import json, sys, time
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'apps', 'lib'))
from kaeru_camera_device import Camera, CameraError
a = sys.argv[1:]
def opt(n, d):
    if n in a: i = a.index(n); v = float(a[i + 1]); del a[i:i + 2]; return v
    return d
focus, ms, gain = opt('--focus', None), opt('--ms', 16), opt('--gain', 2)
t = json.load(open(a[0]))[a[1]]; n = int(a[3]) if len(a) > 3 else 20; t0 = time.monotonic()
with Camera(t) as c:
    print('open %.2f s, %dx%d' % (time.monotonic() - t0, c.w, c.h), flush=True)
    c.set_light(ms / 1000, gain); focus is not None and c.focus(focus); c.start(); times = []
    for k in range(n):
        f = c.next(); times.append(f.time)
        if k == n - 1: open(a[2], 'wb').write(f.data[:c.stride * c.h])
        c.give_back(f)
    print('first picture %.2f s, then %.1f a second' % (times[0] - t0, (n - 1) / (times[-1] - times[0])), flush=True)
print('closed, problems:', c.problems)
