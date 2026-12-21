######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''RFC 2435 RTP/JPEG reassembly of a OneIP unit's live preview.

The tables and the whole header are the oneip-controller's vectors, whose
tables equal libjpeg's standard tables at each quality: they are checked
against something other than this module.
'''

import os, struct, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mx_remote.proto.RtpJpeg import RtpJpegAssembler, SCAN_MAX, jpeg_headers, quant_tables

h = bytes.fromhex

TABLES = {
    50: ('100b0c0e0c0a100e0d0e1211101318281a181616183123251d283a333d3c3933383740485c4e404457453738506d51575f626768673e4d71797064785c656763',
         '1112121815182f1a1a2f634238426363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363'),
    80: ('06040506050406060506070706080a100a0a09090a140e0f0c1017141818171416161a1d251f1a1b231c1616202c20232627292a29191f2d302d283025282928',
         '0707070a080a130a0a13281a161a2828282828282828282828282828282828282828282828282828282828282828282828282828282828282828282828282828'),
    49: ('100b0c0e0c0a100e0d0e1211101318291b181616183224261e293b343e3d3a34393841495e50414559463839526f53596164696a693f4f737b72667a5e676965',
         '111212181518301b1b30654339436565656565656565656565656565656565656565656565656565656565656565656565656565656565656565656565656565'),
    20: ('281c1e231e19282321232d2b28303c64413c37373c7b585d4964918099968f808c8aa0b4e6c3a0aadaad8a8cc8ffcbdaeef5ffffff9bc1fffffffaffe6fdfff8',
         '2b2d2d3c353c76414176f8a58ca5f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8f8'),
    5: ('a06e788c7864a08c828cb4aaa0bef0fffff0dcdcf0ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
        'aab4b4f0d2f0ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'),
}
for q, (luma, chroma) in TABLES.items():
    assert quant_tables(q) == (h(luma), h(chroma)), f'the tables at Q {q}'
for q in range(100, 128):
    assert quant_tables(q) == quant_tables(99), f'Q {q} scales as 99'
l99, c99 = quant_tables(99)
assert (l99[0:2], l99[63]) == (b'\x01\x01', 2) and min(l99 + c99) == 1, 'Q 99 holds every value at 1 or more'
assert quant_tables(1) == (bytes([255] * 64), bytes([255] * 64)), 'Q 1 holds every value at 255'
print('tables      : appendix A at Q 5/20/49/50/80, 99..127 and 1')

HDR = h('ffd8ffdb004300100b0c0e0c0a100e0d0e1211101318281a181616183123251d283a333d3c3933383740485c4e404457453738506d51575f626768673e4d71797064785c656763ffdb0043011112121815182f1a1a2f634238426363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363636363ffc00011080100014003002200011101021101ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f0100030101010101010101010000000000000102030405060708090a0bffc400b51100020102040403040705040400010277000102031104052131061241510761711322328108144291a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738393a434445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9faffda000c03000001110211003f00')
assert len(HDR) == 605
assert jpeg_headers(1, 50, 320, 256) == HDR, 'the type 1 header'
t0 = jpeg_headers(0, 50, 320, 256)
assert t0[:151] == HDR[:151] and t0[151] == 0x21 and t0[152:] == HDR[152:], 'the type 0 header samples 2x1'
print('headers     : appendix B, type 1 and type 0')

T = 0x01020304

def P(seq, ts, offset, marker, scan, shape=b'\x01\x32\x28\x20'):
    return (bytes([0x80, 0x9A if marker else 0x1A]) + struct.pack('>HI', seq, ts) + h('11223344')
            + b'\x00' + offset.to_bytes(3, 'big') + shape + scan)

def jpeg(scan):
    return HDR + scan + b'\xFF\xD9'

def outcome(a, *packets):
    out = [a.push(p) for p in packets]
    assert all(f is None for f in out[:-1]), 'a picture before its marker'
    return out[-1]

# 1. A whole picture across a seq wrap, and one whose scan ends its own EOI.
a = RtpJpegAssembler()
f = outcome(a, P(0xFFFE, T, 0, 0, h('a1a2')), P(0xFFFF, T, 2, 0, h('a3')), P(0, T, 3, 1, h('a4ff00')))
assert f.jpeg == jpeg(h('a1a2a3a4ff00')) and (f.width, f.height, f.rtp_timestamp) == (320, 256, T), f
assert outcome(a, P(1, T + 1, 0, 1, h('b1ffd9'))).jpeg == HDR + h('b1ffd9'), 'a second EOI'
print('whole       : across a seq wrap; an EOI the scan carries is kept')

# 2. Drops, and the pictures after them, on one assembler.
a = RtpJpegAssembler()
assert outcome(a, P(10, T, 0, 0, h('a1a2')), P(12, T, 3, 1, h('a4'))) is None, 'a lost packet'
assert outcome(a, P(13, T + 1, 0, 0, h('b1')), P(14, T + 1, 2, 1, h('b3'))) is None, 'a hole in the offsets'
assert outcome(a, P(16, T + 2, 1, 1, h('c2'))) is None, 'a lost first packet'
assert outcome(a, P(17, T + 3, 0, 0, h('d1')), P(18, T + 4, 0, 1, h('e1'))).jpeg == jpeg(h('e1')), 'the next timestamp'
assert outcome(a, P(19, T + 4, 1, 1, h('e2'))) is None, 'a packet of a picture given out'
assert outcome(a, P(20, T + 5, 0, 0, h('f1')), P(21, T + 5, 1, 1, h('f2'))).jpeg == jpeg(h('f1f2'))
print('drops       : loss, holes, a lost start; the next picture recovers')

# 3. A seq gap counts even where the offsets meet; 5. the next picture's
# packet does not finish this one; 6. nor does one on another Q.
assert outcome(RtpJpegAssembler(), P(1, T, 0, 0, h('a1')), P(3, T, 1, 1, h('a2'))) is None, 'a seq gap'
assert outcome(RtpJpegAssembler(), P(1, T, 0, 0, h('a1')), P(2, T + 1, 1, 1, h('b2'))) is None, 'another timestamp'
assert outcome(RtpJpegAssembler(), P(1, T, 0, 0, h('a1')), P(2, T, 1, 1, h('a2'), b'\x01\x33\x28\x20')) is None, 'another Q'

# 4. The scan cap.
for n, whole in ((SCAN_MAX, True), (SCAN_MAX + 1, False)):
    f = outcome(RtpJpegAssembler(), P(1, T, 0, 0, b'\xA1' * (n - 1)), P(2, T, n - 1, 1, b'\xA2'))
    assert (f is not None) == whole, f'a scan of {n} bytes'
print('limits      : a seq gap, another timestamp or Q, and a scan over 1 MiB')

# 7. What the unit never sends.
pair = (P(1, T, 0, 0, h('a1')), P(2, T, 1, 1, h('a2')))
assert outcome(RtpJpegAssembler(), *pair).jpeg == jpeg(h('a1a2'))
def edited(at, fn):
    out = []
    for p in pair:
        p = bytearray(p)
        p[at] = fn(p[at])
        out.append(bytes(p))
    return out
for at, fn, why in ((0, lambda b: 0x40, 'RTP version 1'), (1, lambda b: (b & 0x80) | 0x60, 'payload type 96'),
                    (16, lambda b: 2, 'type 2'), (16, lambda b: 65, 'type 65'), (17, lambda b: 0, 'Q 0'),
                    (17, lambda b: 128, 'Q 128'), (18, lambda b: 0, 'no width'), (19, lambda b: 0, 'no height')):
    assert outcome(RtpJpegAssembler(), *edited(at, fn)) is None, why
for short in (b'', h('80'), h('809a0001'), P(1, T, 0, 1, b'')[:19]):
    assert RtpJpegAssembler().push(short) is None, f'a packet cut short: {short.hex()}'
print('refused     : other versions, payload types, types, Q 0 and 128+, no size')

# 8. CSRC, header extension and padding are stepped over.
p = bytearray(P(1, T, 0, 1, h('a1')))
p[0] = 0xB1
p = bytes(p[:12]) + h('09090909') + h('bede0001') + h('07070707') + bytes(p[12:]) + h('000003')
assert outcome(RtpJpegAssembler(), p).jpeg == jpeg(h('a1')), 'CSRC, extension and padding'
print('rtp         : CSRC, extension and padding stepped over')

# 9. A picture laid out as a live unit sends it: 1440-byte packets, each a 20-byte
# one-byte-header extension holding the IV counter under id 1, then the JPEG
# header and 1400 bytes of scan; type 1, Q 75, 40x22 blocks. A capture of .215's
# mesh showed that layout, and its controller served the same output decrypted
# as 320x176 with a luma table opening 08 06 06 07, Q 75. The scan bytes here are
# made up: the live ones are a picture of a screen.
def live(seq, ts, offset, marker, scan, counter):
    ext = h('bede0004') + b'\x1E' + bytes(7) + counter.to_bytes(8, 'big')
    return (bytes([0x90, 0x9A if marker else 0x1A]) + struct.pack('>HI', seq, ts) + h('11223344') + ext
            + b'\x00' + offset.to_bytes(3, 'big') + h('014b2816') + scan)
scans = bytes((n * 37 + 11) & 0xFF for n in range(9141 - 7 * 40))
parts = [scans[o:o + 1400] for o in range(0, len(scans), 1400)]
LIVE = [live(0x2B47 + n, 726112890, n * 1400, n == len(parts) - 1, part, 0x5FD78A8 + n * 88) for n, part in enumerate(parts)]
assert len(LIVE) == 7 and all(len(p) == 1440 for p in LIVE[:-1]), [len(p) for p in LIVE]
a = RtpJpegAssembler()
out = [a.push(p) for p in LIVE]
assert all(f is None for f in out[:-1]) and out[-1] is not None, 'the picture did not come whole'
f = out[-1]
assert (f.width, f.height, f.rtp_timestamp) == (320, 176, 726112890), f
assert quant_tables(75)[0][:4] == h('08060607')
assert f.jpeg == jpeg_headers(1, 75, 320, 176) + scans + b'\xFF\xD9'
print('live        : a live unit\'s layout, its header extension stepped over, 320x176 at Q 75')

print('ALL OK')
