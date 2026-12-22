######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''This client's report of how its own streams are encrypted (0x54), byte for
byte, and when it goes out.

The bytes asserted are the ones the Rust crate pins for its announce. Every
uid, group and key here is made up, and nothing leaves the process: the client
writes to a fake connection, and frames reach it through process_frame().
'''

import os, struct, sys, logging
from dataclasses import replace
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature as D, MxrDeviceUid, OneIPPrivacy, OneIPPrivacyStream, MXR_PROTOCOL_VERSION
from mx_remote.proto.Constants import MXR_OPCODE_VERSIONS
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.remote import PrivacyAnnounce as PrivacyModule

ADDR = ('192.0.2.9', 8812)
HDR = 24

def uid(n):
    return bytes([n]) * 16

ME, PEER, STRANGER = uid(0x10), uid(0x20), uid(0x30)

class Clock:
    def __init__(self):
        self.now = 1000.0
    def time(self):
        return self.now

clock = Clock()
PrivacyModule.time = clock

class Conn:
    is_dual = False
    def __init__(self):
        self.sent = []
        self.fail = False
    def transmit(self, data, endpoints=None):
        self.sent.append(bytes(data))
        return 0 if self.fail else len(data)
    def close(self):
        pass

def text(s, n):
    b = s.encode('latin-1')
    return b + bytes(n - len(b))

def client(me=ME):
    mx = mx_remote.Remote(open_connection=False)
    mx._uid = me
    conn = Conn()
    mx.conn = conn
    return mx, conn

def rx(mx, sender, opcode, payload=b''):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = MXR_OPCODE_VERSIONS.get(opcode, 1)
    mx.process_frame(0.0, bytes(frame), ADDR)

def hello(mx, sender):
    rx(mx, sender, 0x00, struct.pack('<H', MXR_PROTOCOL_VERSION) + text('Unit', 16) + text('P8SN%08d' % sender[0], 16)
       + text('5.0.0', 16) + struct.pack('<I', int(D(0))))

def take(conn):
    out, conn.sent = conn.sent, []
    return [f for f in out if f[20:22] == bytes([0x54, 0x00])]

def tick(mx, conn, at):
    clock.now = at
    mx._privacy_tick(at)
    return take(conn)

def stream(n, **kw):
    s = OneIPPrivacyStream(group=f'239.1.2.{n}', port=0x1234, version=5, on=True, full_id=3, short_id=4,
                           iv=bytes([n]) * 8, key_generator=bytes([0xA0]) * 16, key_id=bytes([0xB0]) * 8,
                           key_version=0x01020304)
    return replace(s, **kw)

REPORT = OneIPPrivacy(video=stream(1), audio=stream(2), anc=stream(3))

def entry(n):
    return (bytes([0xEF, 1, 2, n, 0x34, 0x12, 5, 0, 1, 3, 4]) + bytes([n]) * 8 + bytes([0xA0]) * 16
            + bytes([0xB0]) * 8 + bytes([4, 3, 2, 1, 0]))

VECTOR = ME + bytes([0, 3, 0, 0]) + entry(1) + entry(2) + entry(3)

def request(target):
    return target + bytes([1, 0, 0, 0])

# ---------------------------------------------- byte for byte
mx, conn = client()
clock.now = 1000.0
assert mx.announce_oneip_privacy(REPORT)
sent = take(conn)
assert len(sent) == 1, sent
frame = sent[0]
assert frame[2] == 0x30, f'stamped {frame[2]:#x}'
assert len(frame) == HDR + 164 and frame[HDR:] == VECTOR, frame[HDR:].hex()
assert mx.oneip_privacy == REPORT
print('vector      : 164 bytes, stamped 0x30, as the Rust crate pins them')

# ---------------------------------------------- another client reads it back
reader, _ = client(PEER)
hello(reader, ME)
reader.process_frame(0.0, frame, ADDR)
assert reader.get_by_uid(MxrDeviceUid(ME)).oneip_privacy == REPORT, 'another client read another report'
print('read back   : another client decodes the same report')

# ---------------------------------------------- repeats
assert tick(mx, conn, 1020.0) == [], 'repeated at +20 s'
assert len(tick(mx, conn, 1031.0)) == 1, 'not repeated at +31 s'
assert tick(mx, conn, 1050.0) == [], 'repeated at +50 s'
assert len(tick(mx, conn, 1062.0)) == 1, 'not repeated at +62 s'
print('repeats     : every 30 s from the last send')

# ---------------------------------------------- the probe loop runs it
clock.now = 2000.0
mx._probe_once()
assert len(take(conn)) == 1, 'the probe loop did not repeat the report'
print('probe       : the probe loop repeats the report')

# ---------------------------------------------- None ends it, in the clear, once
clock.now = 3000.0
assert mx.announce_oneip_privacy(None)
sent = take(conn)
assert len(sent) == 1
closing = sent[0][HDR:]
for n in range(3):
    e = closing[20 + 48 * n:20 + 48 * (n + 1)]
    assert e[0:4] == bytes([0xEF, 1, 2, n + 1]) and e[6] == 6 and e[8] == 0, e.hex()
    assert e == entry(n + 1)[:6] + bytes([6]) + entry(n + 1)[7:8] + bytes([0]) + entry(n + 1)[9:], 'more than on and version changed'
assert mx.oneip_privacy is None
assert tick(mx, conn, 3200.0) == [], 'repeated after None'
assert mx.announce_oneip_privacy(None) and take(conn) == [], 'None again sent something'
wrap, wconn = client()
assert wrap.announce_oneip_privacy(replace(REPORT, video=stream(1, version=255)))
take(wconn)
assert wrap.announce_oneip_privacy(None)
assert take(wconn)[0][HDR + 20 + 6] == 0, 'the version did not wrap at 255'
print('none        : one report in the clear with versions stepped, then nothing')

# ---------------------------------------------- asked
mx, conn = client()
hello(mx, PEER)
take(conn)
rx(mx, PEER, 0x54, request(ME))
assert take(conn) == [], 'answered before any report'
clock.now = 4000.0
assert mx.announce_oneip_privacy(REPORT)
take(conn)
for target, answers in ((ME, 1), (bytes(16), 1), (STRANGER, 0)):
    clock.now += 1
    rx(mx, PEER, 0x54, request(target))
    assert len(take(conn)) == answers, f'asked for {target.hex()}'
rx(mx, PEER, 0x54, ME + bytes([0, 3, 0, 0]))
assert take(conn) == [], 'a report was taken as a request'
rx(mx, PEER, 0x54, ME + bytes([1, 0, 0]))
assert take(conn) == [], 'a request shorter than its header was answered'
rx(mx, STRANGER, 0x54, request(ME))
assert take(conn) == [], 'answered a device whose hello it has not had'
clock.now = 4010.0
rx(mx, PEER, 0x54, request(ME))
take(conn)
assert tick(mx, conn, 4035.0) == [], 'an answer did not restart the 30 s'
assert len(tick(mx, conn, 4040.0)) == 1
print('asked       : by this uid or every source, from a known device, restarting the 30 s')

# ---------------------------------------------- refused
mx, conn = client()
for name in ('video', 'audio', 'anc'):
    for ids in ((0, 4), (15, 4), (3, 0), (3, 15), (3, 3)):
        bad = replace(REPORT, **{name: stream(1, full_id=ids[0], short_id=ids[1])})
        try:
            mx.announce_oneip_privacy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'{name} with ids {ids} was taken')
assert take(conn) == [] and mx.oneip_privacy is None, 'a refused report was sent or kept'
assert mx.announce_oneip_privacy(replace(REPORT, anc=stream(3, on=False, full_id=0, short_id=0)))
assert len(take(conn)) == 1, 'a clear stream with ids 0/0 was refused'
kept = mx.oneip_privacy
for bad in (replace(REPORT, preview=stream(4)), replace(REPORT, video=stream(1, iv=bytes(7)))):
    try:
        mx.announce_oneip_privacy(bad)
    except ValueError:
        pass
    else:
        raise AssertionError('an invalid report was taken')
assert mx.oneip_privacy == kept and take(conn) == [], 'a refusal replaced the report'
mx._proxy = object()
try:
    mx.announce_oneip_privacy(REPORT)
except ValueError:
    pass
else:
    raise AssertionError('a driver proxy client announced')
print('refused     : ids outside 1-14 or equal on an encrypted stream, a preview, behind a proxy')

# ---------------------------------------------- not sent
mx, conn = client()
mx.conn = None
clock.now = 5000.0
assert not mx.announce_oneip_privacy(REPORT), 'an unconnected send reported success'
assert mx.oneip_privacy == REPORT, 'an unsent report was dropped'
mx.conn = conn
assert len(tick(mx, conn, 5001.0)) == 1, 'not sent on the next tick'
assert tick(mx, conn, 5002.0) == [], 'sent twice'
clock.now = 5003.0
assert mx.announce_oneip_privacy(REPORT)
take(conn)
conn.fail = True
second = replace(REPORT, video=stream(1, version=6))
assert not mx.announce_oneip_privacy(second)
conn.fail = False
assert take(conn) != []
retried = tick(mx, conn, 5004.0)
assert len(retried) == 1 and retried[0][HDR + 20 + 6] == 6, 'the replacement was not retried right after a sent report'
assert tick(mx, conn, 5005.0) == [], 'retried twice'
conn.fail = True
assert not mx.announce_oneip_privacy(None)
conn.fail = False
take(conn)
assert tick(mx, conn, 5006.0) == [], 'the closing report was retried'
print('unsent      : kept and sent once on the next tick; the closing report is not retried')

print('ALL OK')
