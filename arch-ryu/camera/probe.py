"""Front camera hello: ask each sensor slot who it is; with --probe, power the front sensor with Nothing's
own steps, read its ID and power it down again."""
import fcntl, glob, mmap, os, struct, sys
CTL = 0xC01856C0
def ctl(fd, op, buf=None, handle=None):
    if handle is None:
        import ctypes
        c = (ctypes.c_char * len(buf)).from_buffer(buf)
        fcntl.ioctl(fd, CTL, struct.pack('<4IQ', op, len(buf), 1, 0, ctypes.addressof(c)))
    else:
        fcntl.ioctl(fd, CTL, struct.pack('<4IQ', op, 0, 2, 0, handle))
crm = os.open('/dev/video0', os.O_RDWR)
def alloc(data):
    b = bytearray(struct.pack('<QQ16iIIIiQ', 4096, 8, *([0]*16), 0, 8 | 16 | 64, 0, 0, 0))
    ctl(crm, 0x113, b)
    handle, fd = struct.unpack_from('<Ii', b, 88)
    m = mmap.mmap(fd, 4096); m[:len(data)] = data
    return handle, fd, m
nodes = {}
for n in sorted(glob.glob('/sys/class/video4linux/v4l-subdev*/name')):
    if open(n).read().strip() == 'cam-sensor-driver':
        dev = '/dev/' + n.split('/')[4]; fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        q = bytearray(40); ctl(fd, 0x101, q); v = struct.unpack('<10I', q)
        print(dev, 'slot', v[0], 'roll', v[3], 'csiphy', v[9], flush=True); nodes[v[0]] = fd
if '--probe' not in sys.argv: sys.exit()
SLOT, ADDR, ID, FREQ = 1, 0x7a, 0x4841, 3
UP = [(8,0,0),(3,1,1),(2,1,2),(1,1,1),(8,1,3),(0,19200000,12)]
DOWN = [(0,0,1),(8,0,0),(1,0,1),(2,0,0),(3,0,1)]
i2c = struct.pack('<IBBH', ADDR, FREQ, 4, 0) + struct.pack('<4B3I2H', 2, 2, 0, 1, 0, ID, 0, SLOT, 0)
pw = b''
for kind, steps in ((2, UP), (3, DOWN)):
    for t, val, ms in steps:
        # The driver sets regulators from the device tree; the value is only used for the clock and reset.
        pw += struct.pack('<IBBH', 1, 0, kind, 0) + struct.pack('<HHII', t, 0, val if t in (0, 8) else 0, 0)
        if ms: pw += struct.pack('<hhBBH', ms, 0, 3, 9, 0)
a, b = alloc(i2c), alloc(pw)
size = 56 + 48
pkt = struct.pack('<IIQII8I', 1 << 24 | 3, size, 0, 0, 0, 0, 2, 0, 0, 0, 0, 0xffffffff, 0)
pkt += struct.pack('<iIIIII', a[0], 0, len(i2c), len(i2c), 0xA, 0) + struct.pack('<iIIIII', b[0], 0, len(pw), len(pw), 7, 0)
assert len(pkt) == size
p = alloc(pkt); os.sync()
try:
    ctl(nodes[SLOT], 0x10B, handle=p[0]); print('FRONT SENSOR ANSWERED with ID', hex(ID))
except OSError as e: print('no answer:', e)
