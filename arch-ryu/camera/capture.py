"""Front camera raw picture test for the Phone (4a) Pro's own camera driver (no vendor camera software).
capture.py REGS.json STAGE [OUT.raw] [--lines N] [--gain G]
Stage 1: power the sensor, load its settings, reserve the receiver and the raw writer, give everything back.
Stage 2: also link and start the receiver and writer, with the sensor silent, then stop.
Stage 3: also stream a few frames, save the last one, then stop.
Every stage undoes what it did, also after an error. REGS.json comes from the vendor sensor file (not shipped)."""
import ctypes, fcntl, glob, json, mmap, os, struct, sys, time
CTL = 0xC01856C0                       # VIDIOC_CAM_CONTROL, the same number as the fence device's call
QUERY, ACQUIRE, START, STOP, CONFIG, RELEASE = 0x101, 0x102, 0x103, 0x104, 0x105, 0x106
SESSION, END_SESSION, LINK, UNLINK, SCHED, ALLOC, LINK_CTL = 0x10C, 0x10D, 0x10E, 0x10F, 0x110, 0x113, 0x117
RW, KMD, UMD, CMD, PIX = 1, 8, 16, 64, 128
RDI0, PHY3, RAW10 = 0x3006, 0x4004, 3
W, H, STRIDE, PIXCLK = 3280, 2464, 4112, 511000000
FRAME = (STRIDE * H + 4095) & ~4095
FRAMES, SPARE = 6, 6                   # spare room after the last frame, in case the writer runs on
args = sys.argv[1:]
def opt(name, default):
    if name in args:
        i = args.index(name); v = int(args[i + 1], 0); del args[i:i + 2]; return v
    return default
LINES, GAIN = opt('--lines', 4600), opt('--gain', 0x80)
regs, stage = json.load(open(args[0])), int(args[1])
out = args[2] if len(args) > 2 else 'front.raw'

def say(*a): print(f'{time.monotonic():.3f}', *a, flush=True)
def ctl(fd, op, buf):
    c = (ctypes.c_char * len(buf)).from_buffer(buf)
    fcntl.ioctl(fd, CTL, struct.pack('<4IQ', op, len(buf), 1, 0, ctypes.addressof(c)))
    return buf
def sync(op, buf):                     # fence calls: id, size, result, reserved, pointer
    c = (ctypes.c_char * len(buf)).from_buffer(buf)
    a = bytearray(struct.pack('<4IQ', op, len(buf), 0, 0, ctypes.addressof(c)))
    fcntl.ioctl(sync_fd, CTL, a); return struct.unpack_from('<i', a, 8)[0]
crm, sync_fd = os.open('/dev/video0', os.O_RDWR | os.O_NONBLOCK), os.open('/dev/video1', os.O_RDWR | os.O_NONBLOCK)
fds = {}
def alloc(size, flags, hdls=()):
    size = (size + 4095) & ~4095
    b = bytearray(struct.pack('<QQ16iIIIiQ', size, 4096, *(list(hdls) + [0] * (16 - len(hdls))), len(hdls), flags, 0, 0, 0))
    ctl(crm, ALLOC, b); h, fd = struct.unpack_from('<Ii', b, 88)
    fds[h] = fd; return h, mmap.mmap(fd, size)
def mem(h, flags): fcntl.ioctl(fds[h], 0x40086200, struct.pack('<Q', flags))   # DMA_BUF_IOCTL_SYNC
keep = []
def packet(fd, dev, op, req, descs, ios=b'', kmd=0xffffffff):
    """descs: (handle, offset, size, length, type, meaning)"""
    body = b''.join(struct.pack('<iIIIII', *d) for d in descs)
    size = 56 + len(body) + len(ios) + (0 if body or ios else 8)
    head = struct.pack('<IIQII8I', op, size, req, 0, 0, 0, len(descs), len(body), 1 if ios else 0,
                       len(body) + len(ios), 0, kmd, 0)
    h, m = alloc(size, KMD | UMD | CMD); m[:56 + len(body) + len(ios)] = head + body + ios; keep.append(m)
    ctl(fd, CONFIG, bytearray(struct.pack('<iiQQ', session, dev, 0, h)))
def cmd(data):
    h, m = alloc(len(data), KMD | UMD | CMD); m[:len(data)] = data; keep.append(m); return h
def i2c(op, writes, req=0):
    """One command per run of registers with the same width, waits as their own command."""
    b, i = b'', 0
    while i < len(writes):
        a, v, at, dt, _, _ = writes[i]; run = []
        while i < len(writes) and (writes[i][2], writes[i][3]) == (at, dt):
            assert len(writes[i][1]) == 1 and writes[i][4] == 0
            run.append((writes[i][0], writes[i][1][0])); i += 1
            if writes[i - 1][5]: break
        b += struct.pack('<IBBBB', len(run), 1, 5, dt, at) + b''.join(struct.pack('<II', *r) for r in run)
        us = writes[i - 1][5]
        if us: b += struct.pack('<hhBBH', max(1, (us + 999) // 1000), 0, 3, 9, 0)  # software wait, in ms
    packet(sensor, sdev, 1 << 24 | op, req, [(cmd(b), 0, len(b), len(b), 7, 0)])
def handle(fd, info=0):
    b = bytearray(struct.pack('<iiIIQ', session, 0, 1, 0, info)); ctl(fd, ACQUIRE, b); return struct.unpack_from('<i', b, 4)[0]
def dev(fd, op, h): ctl(fd, op, bytearray(struct.pack('<ii', session, h)))

nodes = {}
for n in glob.glob('/sys/class/video4linux/v4l-subdev*/name'):
    nodes.setdefault(open(n).read().strip(), []).append('/dev/' + n.split('/')[4])
def node(name, i=0): return os.open(sorted(nodes[name])[i], os.O_RDWR | os.O_NONBLOCK)
sensor = None
for i in range(len(nodes['cam-sensor-driver'])):
    fd = node('cam-sensor-driver', i)
    if struct.unpack('<10I', ctl(fd, QUERY, bytearray(40)))[0] == 1: sensor = fd
    else: os.close(fd)
phy, isp = node('cam-csiphy-driver3'), node('cam-isp')

undo = []                              # (words, function), run last first
def step(words, back=None): say('OK  ', words); back and undo.append(back)
rc = 1
try:
    caps = bytearray(24 + 9 * 24)
    c = (ctypes.c_char * len(caps)).from_buffer(caps)
    ctl(isp, QUERY, bytearray(struct.pack('<IIQ', len(caps), 1, ctypes.addressof(c))))
    img, _, cdm, _, ndev = struct.unpack_from('<5i', caps)
    say('memory handles', hex(img), hex(cdm), 'units', [struct.unpack_from('<4I', caps, 24 + 24 * k) for k in range(ndev)])
    # The driver wants the ID check before it lets anyone have the sensor (same steps as probe.py).
    who = struct.pack('<IBBH', 0x7a, 3, 4, 0) + struct.pack('<4B3I2H', 2, 2, 0, 1, 0, 0x4841, 0, 1, 0)
    pw = b''
    for kind, steps in ((2, [(8,0,0),(3,1,1),(2,1,2),(1,1,1),(8,1,3),(0,19200000,12)]), (3, [(0,0,1),(8,0,0),(1,0,1),(2,0,0),(3,0,1)])):
        for t, val, ms in steps:
            pw += struct.pack('<IBBH', 1, 0, kind, 0) + struct.pack('<HHII', t, 0, val if t in (0, 8) else 0, 0)
            if ms: pw += struct.pack('<hhBBH', ms, 0, 3, 9, 0)
    h, m = alloc(4096, KMD | UMD | CMD)
    m[:104] = struct.pack('<IIQII8I', 1 << 24 | 3, 104, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0xffffffff, 0) \
        + struct.pack('<iIIIII', cmd(who), 0, len(who), len(who), 0xA, 0) + struct.pack('<iIIIII', cmd(pw), 0, len(pw), len(pw), 7, 0)
    fcntl.ioctl(sensor, CTL, struct.pack('<4IQ', 0x10B, 0, 2, 0, h)); step('sensor answered with its ID')
    b = ctl(crm, SESSION, bytearray(8)); session = struct.unpack_from('<i', b)[0]
    step('session', ('session', lambda: ctl(crm, END_SESSION, bytearray(struct.pack('<ii', session, 0)))))

    sdev = handle(sensor); step('sensor powered', ('sensor release', lambda: dev(sensor, RELEASE, sdev)))
    t = time.monotonic(); i2c(2, regs['init']); say('OK   first settings,', len(regs['init']), 'registers,', round(time.monotonic() - t, 3), 's')
    light = [[0x202, [LINES], 2, 2, 0, 0], [0x204, [GAIN], 2, 2, 0, 0]]
    i2c(4, regs['mode1'] + light); step('picture mode %dx%d' % (W, H))
    i2c(0, regs['on']); i2c(5, regs['off']); step('start and stop commands stored')

    # Two steps, as the vendor camera does it. The older one-step call crashes this kernel: it writes to
    # an output list that only the newer call allocates (vfe_bus_comp_grp in cam_ife_hw_mgr.c).
    b = ctl(isp, ACQUIRE, bytearray(struct.pack('<iiIIQ', session, 0, 1, 0xFEFEFEFE, 0))); idev = struct.unpack_from('<i', b, 4)[0]
    step('capture device', ('capture device release', lambda: dev(isp, RELEASE, idev)))
    port = struct.pack('<4I', PHY3, 0, 4, 0x3210) + struct.pack('<4I4I', 0, 0, 0, 0, 0x2B, 0, 0, 0)
    port += struct.pack('<19I', 1, RAW10, 0, 0, 0, W - 1, W, 0, 0, 0, 0, H - 1, H, PIXCLK, 0, 0, 0, 0, 1) + bytes(28)
    port += struct.pack('<10I', RDI0, RAW10, W, H, 0, 0, 0, 0, 0, 0)
    assert len(port) == 192
    want = struct.pack('<HHIIIII', 0x2000, 0, 0, 1, 0x2000, len(port), 0) + port
    pb = ctypes.create_string_buffer(want, len(want))
    b = bytearray(struct.pack('<IIiiIIQ', 2, 0, session, idev, 1, len(want), ctypes.addressof(pb)) + bytes(88))
    ctl(isp, 0x151, b)
    step('raw writer reserved, unit %#x' % struct.unpack_from('<I', b, 32)[0],
         ('raw writer release', lambda: ctl(isp, 0x152, bytearray(struct.pack('<IIii', 1, 0, session, idev)))))

    ci = ctypes.create_string_buffer(struct.pack('<IHBB', 0, 0, 0, 0), 8)
    pdev = handle(phy, ctypes.addressof(ci)); step('receiver reserved', ('receiver release', lambda: dev(phy, RELEASE, pdev)))
    lane = struct.pack('<HHHBBQQ', 0, 0x3210, 0, 4, 0, 33 * 200000000, PIXCLK * 10 // 4)
    packet(phy, pdev, 0, 0, [(cmd(lane), 0, len(lane), len(lane), 0, 0)]); step('receiver lanes set')

    KS = 0x8000
    kh, km = alloc(KS * (FRAMES + 1), RW | KMD | UMD | CMD, [img, cdm] if img != cdm else [img])
    ph, pm = alloc(FRAME * (FRAMES + SPARE), RW | UMD | PIX, [img]); step('picture memory %d MB' % (len(pm) >> 20))
    mark = b'\xa5' * FRAME
    mem(ph, 3)
    for k in range(FRAMES + SPARE): pm[k * FRAME:(k + 1) * FRAME] = mark
    mem(ph, 7)
    # The driver leaves two receiver registers of this unit to the camera program: pack raw lines tightly
    # (0x510 bit 15) and where in the frame the half-way signal fires (0x52C). Command 4 = write register pairs.
    lite = struct.pack('<5I', 4 << 24 | 2, 0x510, 1 << 15, 0x52C, (H // 2) << 16)
    mem(kh, 3); km[KS * FRAMES:KS * FRAMES + len(lite)] = lite; mem(kh, 7)
    fences = []
    def blob(t, d): return struct.pack('<I', len(d) << 8 | t) + d
    bw = 2000000000
    settings = blob(0, struct.pack('<8I', 1, 0, RDI0, 1, 0, 1, 0, 0)) + blob(1, struct.pack('<IIQQQ', 0, 1, 0, 0, 400000000)) \
        + blob(4, struct.pack('<Q', 400000000)) + blob(9, struct.pack('<II4I5Q', 0, 1, 3, 1, 4, 0, bw, bw, bw, bw, bw))
    def frame(k):                      # request k+1 writes frame k
        f = bytearray(68); f[:5] = b'front'; r = sync(0, f); fences.append(struct.unpack_from('<i', f, 64)[0])
        assert r == 0 and fences[-1] > 0
        planes = struct.pack('<12I', W, H, STRIDE, H, *[0] * 8) + bytes(96)
        io = struct.pack('<3i3I', ph, 0, 0, k * FRAME, 0, 0) + planes + struct.pack('<6I2i', RAW10, 0, 5, 10, 0, RDI0, fences[-1], 0)
        io += bytes(24) + struct.pack('<8I', 2, 0, 1, 0, 1, 0, 0, 0)
        packet(isp, idev, 0xF000000 | (0 if k == 0 else 1), k + 1,
               [(kh, k * KS, KS, 0, 5, 3), (cmd(settings), 0, len(settings), len(settings), 9, 12),
                (kh, KS * FRAMES, len(lite), len(lite), 5, 18)], io, 0)
    if stage >= 2:
        undo.append(('fences', lambda: [sync(1, bytearray(struct.pack('<64si', b'', f))) for f in fences]))
        frame(0); step('first request accepted')
        l = bytearray(struct.pack('<iI64ii', session, 2, idev, sdev, *[0] * 62, 0)); ctl(crm, LINK, l); link = struct.unpack_from('<i', l, 264)[0]
        step('linked', ('unlink', lambda: ctl(crm, UNLINK, bytearray(struct.pack('<ii', session, link)))))
        def lc(op): ctl(crm, LINK_CTL, bytearray(struct.pack('<4i2i2i', op, session, 1, 0, 0, 0, link, 0)))
        lc(0); step('link on', ('link off', lambda: lc(1)))
        dev(phy, START, pdev); step('receiver started', ('receiver stop', lambda: dev(phy, STOP, pdev)))
        dev(isp, START, idev); step('raw writer started', ('raw writer stop', lambda: dev(isp, STOP, idev)))
        time.sleep(0.2)
    if stage >= 3:
        for k in range(1, FRAMES):
            ctl(crm, SCHED, bytearray(struct.pack('<6iq', session, link, 0, 0, 0, 0, k + 1)))
            packet(sensor, sdev, 1 << 24 | 127, k + 1, []); frame(k)
        step('%d frames queued' % FRAMES)
        dev(sensor, START, sdev); step('SENSOR STREAMING', ('sensor stop', lambda: dev(sensor, STOP, sdev)))
        got = []
        for k, f in enumerate(fences):
            r = sync(6, bytearray(struct.pack('<iIQ', f, 0, 1500 if k == 0 else 500))); got.append(r); say('frame', k, 'done' if r == 0 else 'result %d' % r)
        undo.pop()[1](); say('back sensor stop'); time.sleep(0.1); mem(ph, 1)
        for k in range(FRAMES + SPARE):
            s = pm[k * FRAME:(k + 1) * FRAME]
            say('memory', k, 'untouched' if s == mark else 'WRITTEN, still marked %.2f%%' % (100 * s.count(0xA5) / FRAME))
        good = [k for k, r in enumerate(got) if r == 0]
        if good:
            open(out, 'wb').write(pm[good[-1] * FRAME:][:STRIDE * H]); say('saved frame', good[-1], 'to', out); rc = 0
    else: rc = 0
except OSError as e: say('STOPPED:', e)
finally:
    for words, f in reversed(undo):
        try: f(); say('back', words)
        except OSError as e: say('PROBLEM undoing', words, e); rc = 2
say('finished, code', rc); sys.exit(rc)
