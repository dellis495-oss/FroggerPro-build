"""export-cameras.py VENDOR_CAMERA_DIR OUT.json : one table for the Phone (4a) Pro's four cameras, read from the
vendor sensor files (com.qti.sensormodule.*.bin). The output holds vendor settings: keep it private, build it locally."""
import json, struct, sys
u = lambda b: struct.unpack('<%dI' % (len(b) // 4), b[:len(b) // 4 * 4])
class Module:
    def __init__(s, path):
        d = s.d = open(path, 'rb').read(); s.sym, size = struct.unpack_from('<2I', d, 0xb8)
        s.data = struct.unpack_from('<I', d, 0xd0)[0]; s.n = size // 16
        s.root = s.at(0, 0x2d8); s.r = u(s.root)
    def at(s, o, n): return s.d[s.data + o:s.data + o + n]
    def rec(s, i): o, n, _ = struct.unpack_from('<3I', s.d, s.sym + 16 * i - 12); return s.at(o, n)
    def regs(s, i):
        w, out = u(s.rec(i)), []
        for k in range(0, len(w), 14):
            r = w[k:k + 14]; vals = u(s.rec(r[8])); wait = u(s.rec(r[13]))[0] if r[12] else 0
            if r[11] == 4:                                   # "wait until": give the time to the write before it
                if out: out[-1][5] = max(out[-1][5], wait)
                continue
            assert r[11] in (0, 1), r[11]
            for j, v in enumerate(vals): out.append([r[6] + j * r[10], [v], r[9], r[10], 0, wait if j == len(vals) - 1 else 0])
        return out
    def driver(s, name):
        p = s.d.index(name.encode() + b'\0', 0xd8) + 32
        w = struct.unpack_from('<5I', s.d, p); return s.at(w[3], w[4])
    def power(s, i): w = u(s.rec(i)); return [list(w[k:k + 3]) for k in range(0, len(w), 3)]
# name: file, slot in the kernel, picture mode in the file, turn (degrees), frame length factor (60 fps modes run at 30)
# tele: only the 921.6 MHz modes arrive clean; the faster ones lose data on one wire group (seen 2026-12-27)
CAMS = {'wide': ('shinetech_imx896_wide', 0, 9, 90, 2), 'ultrawide': ('qtech_imx355_uw', 2, 0, 90, 1),
        'tele': ('qtech_s5kjn5_tele', 3, 1, 90, 1), 'front': ('qtech_s5kkd1_front', 1, 1, 270, 1)}
PHY = {0: 1, 1: 3, 2: 0, 3: 2}                               # slot -> receiver, from the device tree
def camera(m, slot, mode, turn, slow):
    t = u(m.rec(35))[mode * 91:mode * 91 + 91]; r = m.r
    s = u(m.rec(t[8])); one = len(s) // t[7]; s = s[:one]; vc = u(m.rec(s[1]))
    assert vc[0] == 0 and s[7] == 10 and s[2] == 0x2b, 'not a plain 10-bit stream'
    w, h, lanes, cphy = s[5], s[6], t[22], t[30]; fps = struct.unpack('<d', struct.pack('<2I', *t[18:20]))[0]
    sony = r[0x44 // 4] in (0x355, 0x896)
    c = dict(slot=slot, phy=PHY[slot], turn=turn, addr=r[0x34 // 4], id_reg=r[0x40 // 4], id=r[0x44 // 4],
             up=m.power(8), down=m.power(9), init=m.regs(r[0x23c // 4] + 2), mode=m.regs(t[34]),
             on=m.regs(r[0x1ec // 4]), off=m.regs(r[0x1f4 // 4]), w=w, h=h, stride=(w * 5 // 4 + 15) & ~15,
             pixclk=t[15], lanes=lanes, cphy=cphy, settle=t[29], lines=t[12] * slow, fps=fps / slow,
             rate=t[15] * 10 * 7 // (16 * lanes) if cphy else t[15] * 10 // lanes, gain='sony' if sony else 'samsung',
             gain_base={0x355: 1024, 0x896: 16384}.get(r[0x44 // 4], 32), vcs=len(vc),
             max_gain=min(64.0, struct.unpack('<d', struct.pack('<2I', *r[0x158 // 4:0x160 // 4]))[0]))
    if slow != 1: c['mode'].append([0x340, [c['lines']], 2, 2, 0, 0])
    try: a = m.driver('actuatorDriver')
    except ValueError: return c
    g = struct.unpack('<%dH' % (len(a) // 2), a); reg = u(m.rec(g[34])); 
    wake = m.regs(u(m.rec(g[42]))[1])                      # a DW9827 ends its start list in standby; this wakes it
    c['focus'] = dict(addr=g[14], init=m.regs(g[38]) + wake, reg=reg[2], shift=reg[8], top=(1 << g[23]) - 1)
    return c
if __name__ == '__main__':
    out = {}
    for name, (f, *a) in CAMS.items():
        out[name] = c = camera(Module(f'{sys.argv[1]}/com.qti.sensormodule.FroggerPro_{f}.bin'), *a)
        print(name, {k: v if not isinstance(v, list) or len(v) < 12 else len(v) for k, v in c.items()})
    json.dump(out, open(sys.argv[2], 'w'), separators=(',', ':'))
