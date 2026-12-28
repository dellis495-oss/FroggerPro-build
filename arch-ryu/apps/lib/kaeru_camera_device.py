# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""The Phone (4a) Pro's cameras on Linux, straight on the kernel's camera driver (no vendor camera software, no root).
    with Camera(table['wide']) as cam:  cam.start();  frame = cam.next();  ...;  cam.give_back(frame)
Frames are packed 10-bit raw. The table comes from export-cameras.py."""
import ctypes, fcntl, glob, mmap, os, struct, time
CTL = 0xC01856C0                       # VIDIOC_CAM_CONTROL, the same number as the fence device's call
QUERY, ACQUIRE, START, STOP, CONFIG, RELEASE = 0x101, 0x102, 0x103, 0x104, 0x105, 0x106
SESSION, END_SESSION, LINK, UNLINK, SCHED, ALLOC, FREE, LINK_CTL = 0x10C, 0x10D, 0x10E, 0x10F, 0x110, 0x113, 0x115, 0x117
RW, KMD, UMD, CMD, PIX = 1, 8, 16, 64, 128
RDI0, RAW10 = 0x3006, 3
SLOTS = 6                              # frame memories in the ring
KS = 0x8000                            # kernel command space per frame


class CameraError(Exception):
    pass


def _ctl(fd, op, buf):
    c = (ctypes.c_char * len(buf)).from_buffer(buf)
    fcntl.ioctl(fd, CTL, struct.pack('<4IQ', op, len(buf), 1, 0, ctypes.addressof(c)))
    return buf


class Frame:
    __slots__ = ('slot', 'data', 'number', 'time', 'lines', 'gain')


class Camera:
    def __init__(self, table):
        self.t = table; self.fds = {}; self.maps = {}; self.nodes = {}; self.undo = []; self.keep = {}
        self.request = 0; self.waiting = []; self.free = []; self.lens = None; self.streaming = False
        self.w, self.h, self.stride = table['w'], table['h'], table['stride']
        self.size = (self.stride * self.h + 4095) & ~4095
        self.line_time = 1 / (table['fps'] * table['lines'])
        self.lines, self.gain = min(table['lines'] - 80, round(1 / 60 / self.line_time)), 2.0
        self.light_sent = None
        try: self._open()
        except OSError as e:
            self.close()
            raise CameraError(f'The camera did not start: {e.strerror or e}') from e
        except BaseException:
            self.close(); raise

    def __enter__(self): return self
    def __exit__(self, *_): self.close()

    # ---- small helpers
    def _node(self, name, slot=None):
        found = []
        for n in glob.glob('/sys/class/video4linux/v4l-subdev*/name'):
            if open(n).read().strip() == name: found.append('/dev/' + n.split('/')[4])
        for path in sorted(found):
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            if slot is None or struct.unpack('<I', _ctl(fd, QUERY, bytearray(40))[:4])[0] == slot:
                self.nodes[fd] = path; return fd
            os.close(fd)
        raise CameraError(f'The kernel has no {name}')

    def _sync(self, op, buf):          # fence calls: id, size, result, reserved, pointer
        c = (ctypes.c_char * len(buf)).from_buffer(buf)
        a = bytearray(struct.pack('<4IQ', op, len(buf), 0, 0, ctypes.addressof(c)))
        fcntl.ioctl(self.sync_fd, CTL, a); return struct.unpack_from('<i', a, 8)[0]

    def _alloc(self, size, flags, hdls=()):
        size = (size + 4095) & ~4095
        b = bytearray(struct.pack('<QQ16iIIIiQ', size, 4096, *(list(hdls) + [0] * (16 - len(hdls))), len(hdls), flags, 0, 0, 0))
        _ctl(self.crm, ALLOC, b); h, fd = struct.unpack_from('<Ii', b, 88)
        self.fds[h] = fd; self.maps[h] = mmap.mmap(fd, size); return h, self.maps[h]

    def _drop(self, h):
        try: self.maps.pop(h).close()
        except BufferError: pass       # somebody still holds a view; Python frees it later
        os.close(self.fds.pop(h)); _ctl(self.crm, FREE, bytearray(struct.pack('<iI', h, 0)))

    def _cpu(self, h, flags): fcntl.ioctl(self.fds[h], 0x40086200, struct.pack('<Q', flags))   # DMA_BUF_IOCTL_SYNC

    def _shared(self, name, data):
        """Reused memory for things the kernel copies while the call runs."""
        room = 65536 if len(data) > 4096 else 4096
        if (name, room) not in self.keep: self.keep[name, room] = self._alloc(room, KMD | UMD | CMD)
        h, m = self.keep[name, room]; m[:len(data)] = data; return h

    def _packet(self, fd, dev, op, req, descs, ios=b'', kmd=0xffffffff, only=False):
        """descs: (handle, offset, size, length, type, meaning)"""
        body = b''.join(struct.pack('<iIIIII', *d) for d in descs)
        size = 56 + len(body) + len(ios) + (0 if body or ios else 8)
        head = struct.pack('<IIQII8I', op, size, req, 0, 0, 0, len(descs), len(body), 1 if ios else 0, len(body) + len(ios), 0, kmd, 0)
        h = self._shared('packet', head + body + ios + bytes(8))
        if only: return h
        _ctl(fd, CONFIG, bytearray(struct.pack('<iiQQ', self.session, dev, 0, h)))

    @staticmethod
    def _writes(regs):
        """One command per run of registers with the same width; waits are commands of their own."""
        b, i = b'', 0
        while i < len(regs):
            kind, run, us = regs[i][2:4], [], 0
            while i < len(regs) and regs[i][2:4] == kind and len(run) < 400 and not us:
                run.append(struct.pack('<II', regs[i][0], regs[i][1][0])); us = regs[i][5]; i += 1
            b += struct.pack('<IBBBB', len(run), 1, 5, kind[1], kind[0]) + b''.join(run)
            if us: b += struct.pack('<hhBBH', max(1, (us + 999) // 1000), 0, 3, 9, 0)  # software wait, in ms
        return b

    def _sensor(self, op, regs, req=0):
        b = self._writes(regs); assert len(b) <= 65536
        self._packet(self.sensor, self.sdev, 1 << 24 | op, req, [(self._shared('regs', b), 0, len(b), len(b), 7, 0)] if regs else [])

    def _acquire(self, fd, info=0):
        b = bytearray(struct.pack('<iiIIQ', self.session, 0, 1, 0, info)); _ctl(fd, ACQUIRE, b)
        return struct.unpack_from('<i', b, 4)[0]

    def _dev(self, fd, op, h): _ctl(fd, op, bytearray(struct.pack('<ii', self.session, h)))
    def _later(self, f): self.undo.append(f)

    # ---- start-up
    def _power(self, kind, steps):
        b = b''
        for t, val, ms in steps:
            b += struct.pack('<IBBH', 1, 0, kind, 0) + struct.pack('<HHII', t, 0, val if t in (0, 8) else 0, 0)
            if ms: b += struct.pack('<hhBBH', ms, 0, 3, 9, 0)
        return b

    def _open(self):
        t = self.t
        self.crm = os.open('/dev/video0', os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC); self.nodes[self.crm] = 'crm'
        self.sync_fd = os.open('/dev/video1', os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC); self.nodes[self.sync_fd] = 'sync'
        self.sensor = self._node('cam-sensor-driver', t['slot'])
        self.phy, self.isp = self._node(f"cam-csiphy-driver{t['phy']}"), self._node('cam-isp')
        caps = bytearray(24 + 9 * 24); c = (ctypes.c_char * len(caps)).from_buffer(caps)
        _ctl(self.isp, QUERY, bytearray(struct.pack('<IIQ', len(caps), 1, ctypes.addressof(c))))
        img, _, cdm = struct.unpack_from('<3i', caps)

        # The driver wants the ID check before it lets anyone have the sensor.
        who = struct.pack('<IBBH', t['addr'], 3, 4, 0) + struct.pack('<4B3I2H', 2, 2, 0, 1, t['id_reg'], t['id'], 0, 1, 0)
        pw = self._power(2, t['up']) + self._power(3, t['down'])
        h = self._packet(0, 0, 1 << 24 | 3, 0, [(self._shared('who', who), 0, len(who), len(who), 0xA, 0),
                                              (self._shared('power', pw), 0, len(pw), len(pw), 7, 0)], only=True)
        fcntl.ioctl(self.sensor, CTL, struct.pack('<4IQ', 0x10B, 0, 2, 0, h))
        self.session = struct.unpack_from('<i', _ctl(self.crm, SESSION, bytearray(8)))[0]
        self._later(lambda: _ctl(self.crm, END_SESSION, bytearray(struct.pack('<ii', self.session, 0))))
        self.sdev = self._acquire(self.sensor); self._later(lambda: self._dev(self.sensor, RELEASE, self.sdev))
        self._sensor(2, t['init']); self._sensor(4, t['mode'] + self._light_regs())
        self._sensor(0, t['on']); self._sensor(5, t['off'])
        if 'focus' in t: self._open_focus()

        # Two steps, as the vendor camera does it. The older one-step call crashes this kernel: it writes to
        # an output list that only the newer call allocates (vfe_bus_comp_grp in cam_ife_hw_mgr.c).
        b = _ctl(self.isp, ACQUIRE, bytearray(struct.pack('<iiIIQ', self.session, 0, 1, 0xFEFEFEFE, 0)))
        self.idev = struct.unpack_from('<i', b, 4)[0]; self._later(lambda: self._dev(self.isp, RELEASE, self.idev))
        w, h, lanes = self.w, self.h, t['lanes']; order = 0x210 if t['cphy'] else 0x3210
        port = struct.pack('<4I', 0x4001 + t['phy'], t['cphy'], lanes, order) + struct.pack('<4I4I', 0, 0, 0, 0, 0x2B, 0, 0, 0)
        port += struct.pack('<19I', 1, RAW10, 0, 0, 0, w - 1, w, 0, 0, 0, 0, h - 1, h, t['pixclk'], 0, 0, 0, 0, 1) + bytes(28)
        port += struct.pack('<10I', RDI0, RAW10, w, h, 0, 0, 0, 0, 0, 0); assert len(port) == 192
        want = struct.pack('<HHIIIII', 0x2000, 0, 0, 1, 0x2000, len(port), 0) + port; pb = ctypes.create_string_buffer(want, len(want))
        _ctl(self.isp, 0x151, bytearray(struct.pack('<IIiiIIQ', 2, 0, self.session, self.idev, 1, len(want), ctypes.addressof(pb)) + bytes(88)))
        self._later(lambda: _ctl(self.isp, 0x152, bytearray(struct.pack('<IIii', 1, 0, self.session, self.idev))))
        ci = ctypes.create_string_buffer(struct.pack('<IHBB', 0, 0, t['cphy'], 0), 8)
        self.pdev = self._acquire(self.phy, ctypes.addressof(ci)); self._later(lambda: self._dev(self.phy, RELEASE, self.pdev))
        lane = struct.pack('<HHHBBQQ', 0, order, 0, lanes, 0, t['settle'] * 200000000, t['rate'])
        self._packet(self.phy, self.pdev, 0, 0, [(self._shared('lane', lane), 0, len(lane), len(lane), 0, 0)])

        self.kh, self.km = self._alloc(KS * (SLOTS + 1), RW | KMD | UMD | CMD, [img, cdm] if img != cdm else [img])
        self.pics = [self._alloc(self.size, RW | UMD | PIX, [img]) for _ in range(SLOTS)]
        # The driver leaves two receiver registers of this unit to the camera program: pack raw lines tightly
        # (0x510 bit 15) and where in the frame the half-way signal fires (0x52C). Command 4 = write register pairs.
        self.lite = struct.pack('<5I', 4 << 24 | 2, 0x510, 1 << 15, 0x52C, (h // 2) << 16)
        self._cpu(self.kh, 3); self.km[KS * SLOTS:KS * SLOTS + len(self.lite)] = self.lite; self._cpu(self.kh, 7)
        blob = lambda kind, d: struct.pack('<I', len(d) << 8 | kind) + d; bw = 2000000000
        clock = 480000000 if t['pixclk'] > 10**9 else 400000000
        self.settings = blob(0, struct.pack('<8I', 1, 0, RDI0, 1, 0, 1, 0, 0)) + blob(1, struct.pack('<IIQQQ', 0, 1, 0, 0, clock)) \
            + blob(4, struct.pack('<Q', clock)) + blob(9, struct.pack('<II4I5Q', 0, 1, 3, 1, 4, 0, bw, bw, bw, bw, bw))
        self._later(self._drop_fences)

    def _drop_fences(self):
        for _, f, *_ in self.waiting: self._sync(1, bytearray(struct.pack('<64si', b'', f)))
        self.waiting = []

    # ---- light and focus
    def max_gain(self): return self.t.get('max_gain', 16.0)
    def _light_regs(self):
        t, g = self.t, max(1.0, min(self.max_gain(), self.gain)); base = t['gain_base']
        code = round(base * g) if t['gain'] == 'samsung' else round(base - base / g)
        lines = max(8, min(self.max_lines(), int(self.lines)))
        self.light_sent = (lines, g)                       # a long exposure needs a longer frame: fewer pictures a second
        return [[0x340, [max(t['lines'], lines + 80)], 2, 2, 0, 0], [0x202, [lines], 2, 2, 0, 0], [0x204, [code], 2, 2, 0, 0]]

    def max_lines(self): return min(self.t['lines'] * 2, 65000)

    def set_light(self, seconds, gain):
        """Takes effect a few frames later. A frame says which light it was asked for."""
        self.lines = max(8, min(self.max_lines(), round(seconds / self.line_time))); self.gain = max(1.0, min(self.max_gain(), gain))
        return self.lines * self.line_time

    def _open_focus(self):
        f = self.t['focus']; self.motor = self._node('cam-actuator-driver', self.t['slot'])
        self.adev = self._acquire(self.motor); self._later(lambda: self._dev(self.motor, RELEASE, self.adev))
        info = struct.pack('<IBBH', f['addr'], 3, 4, 0); regs = self._writes(f['init'])
        self._packet(self.motor, self.adev, 0, 0, [(self._shared('info', info), 0, len(info), len(info), 7, 0),
                                                 (self._shared('regs', regs), 0, len(regs), len(regs), 7, 0)])
        self.focus(0.5)

    def focus(self, where):
        """Move the lens: 0 to 1 over the motor's whole range. Does nothing on fixed lenses."""
        f = self.t.get('focus')
        if not f: return
        where = max(0.0, min(1.0, where)); regs = self._writes([[f['reg'], [round(where * f['top']) << f['shift']], 1, 2, 0, 0]])
        self._packet(self.motor, self.adev, 0, 0, [(self._shared('regs', regs), 0, len(regs), len(regs), 7, 0)]); self.lens = where

    # ---- frames
    def _isp_request(self, slot, first):
        f = bytearray(68); f[:5] = b'kaeru'
        if self._sync(0, f): raise CameraError('No frame signal')
        fence = struct.unpack_from('<i', f, 64)[0]; h = self.pics[slot][0]
        planes = struct.pack('<12I', self.w, self.h, self.stride, self.h, *[0] * 8) + bytes(96)
        io = struct.pack('<3i3I', h, 0, 0, 0, 0, 0) + planes + struct.pack('<6I2i', RAW10, 0, 5, 10, 0, RDI0, fence, 0)
        io += bytes(24) + struct.pack('<8I', 2, 0, 1, 0, 1, 0, 0, 0); s, l = self.settings, len(self.lite)
        self.waiting.append((slot, fence, self.request, self.light_sent))
        self._packet(self.isp, self.idev, 0xF000000 | (0 if first else 1), self.request,
                     [(self.kh, slot * KS, KS, 0, 5, 3), (self._shared('settings', s), 0, len(s), len(s), 9, 12),
                      (self.kh, KS * SLOTS, l, l, 5, 18)], io, 0)

    def _queue(self, slot):
        self.request += 1
        _ctl(self.crm, SCHED, bytearray(struct.pack('<6iq', self.session, self.link, 0, 0, 0, 0, self.request)))
        before = self.light_sent; regs = self._light_regs()
        if before != self.light_sent: self._sensor(1, regs, self.request)
        else: self._sensor(127, [], self.request)
        self._isp_request(slot, False)

    def start(self):
        try:
            self.request = 1; self._isp_request(0, True)
            l = _ctl(self.crm, LINK, bytearray(struct.pack('<iI64ii', self.session, 2, self.idev, self.sdev, *[0] * 62, 0)))
            self.link = struct.unpack_from('<i', l, 264)[0]
            self._later(lambda: _ctl(self.crm, UNLINK, bytearray(struct.pack('<ii', self.session, self.link))))
            lc = lambda op: _ctl(self.crm, LINK_CTL, bytearray(struct.pack('<4i2i2i', op, self.session, 1, 0, 0, 0, self.link, 0)))
            lc(0); self._later(lambda: lc(1))
            self._dev(self.phy, START, self.pdev); self._later(lambda: self._dev(self.phy, STOP, self.pdev))
            self._dev(self.isp, START, self.idev); self._later(lambda: self._dev(self.isp, STOP, self.idev))
            for k in range(1, SLOTS): self._queue(k)
            self._dev(self.sensor, START, self.sdev); self._later(lambda: self._dev(self.sensor, STOP, self.sdev))
            self.streaming = True
        except OSError as e: raise CameraError(f'The camera did not start: {e.strerror or e}') from e

    def next(self, wait=1.5):
        """The next good frame. Give it back when done, or the camera runs out of memory to write to."""
        bad = 0
        while True:
            if not self.waiting: raise CameraError('Every frame memory is in use')
            slot, fence, number, light = self.waiting[0]
            r = self._sync(6, bytearray(struct.pack('<iIQ', fence, 0, int(wait * 1000))))
            self.waiting.pop(0); self._sync(1, bytearray(struct.pack('<64si', b'', fence)))
            if r == 0:
                self._cpu(self.pics[slot][0], 1)
                f = Frame(); f.slot, f.data, f.number, f.time = slot, self.pics[slot][1], number, time.monotonic()
                f.lines, f.gain = light; return f
            bad += 1
            if bad > SLOTS: raise CameraError('The camera stopped sending pictures')
            self._again(slot)

    def _again(self, slot):
        try: self._queue(slot)
        except OSError as e: raise CameraError(f'The camera stopped: {e.strerror or e}') from e

    def give_back(self, frame):
        self._cpu(self.pics[frame.slot][0], 5); frame.data = None; self._again(frame.slot)

    def close(self):
        self.streaming = False; problems = []
        while self.undo:
            try: self.undo.pop()()
            except OSError as e: problems.append(e)
        for h in list(self.fds):
            try: self._drop(h)
            except OSError as e: problems.append(e)
        self.keep = {}
        for fd in self.nodes: os.close(fd)
        self.nodes = {}; self.problems = problems
