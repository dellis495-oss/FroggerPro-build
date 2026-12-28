import struct,sys
d=open(sys.argv[1],'rb').read(); base=0x19414 if len(sys.argv)<3 else int(sys.argv[2],0)
secs=[struct.unpack_from('<3I',d,o) for o in range(0xa8,0xd8,12)]
# header triples (kind, off, size) start at 0x9c+... : find them
h=struct.unpack_from('<13I',d,0xa4); print('hdr',[hex(x) for x in h])
trip={h[i]:(h[i+1],h[i+2]) for i in range(1-1,12,3)}; print(trip)
so,ss=struct.unpack_from('<2I',d,0xb8); 
do=struct.unpack_from('<I',d,0xd0)[0]; D=d[do:]; print('sym',hex(so),hex(ss),'data',hex(do))
print('SENSOR ROOT'); r=D[:0x2d8]
for i in range(0,0x2d8,16): print('%03x'%i,' '.join('%08x'%x for x in struct.unpack_from('<%dI'%(min(16,0x2d8-i)//4),r,i)))
print('MODULE',[hex(x) for x in struct.unpack_from('<5I',D,0x2d8)])
for n in range(0,40):
    i,o,s,t=struct.unpack_from('<4I',d,so-4+16*n) if 0 else (n,*struct.unpack_from('<3I',d,so+0x10*n-0x0c))
    b=D[o:o+s]
    if 0<s<=0x700: print('rec',n,hex(o),hex(s),t, b[:0x240].hex(' ',4) if s>32 else (b, b.hex()))
