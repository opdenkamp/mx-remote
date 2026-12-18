######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Overlay sync (0x53): watching one between units, and sending one.

Frames are composed from the layout with every field distinct, so a field read
at a neighbour's offset shows. The sender's side is driven through the same
entry points the runtime uses: process_frame for what arrives, _osd_pass for
the loop that answers it.
'''

import asyncio, os, struct, sys, time, logging, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import (DeviceFeature, MxrDeviceUid, OsdCaption, OsdLogo, OsdSyncContent, OsdSyncEntry,
                       OsdSyncImage, OsdSyncSlot)
from mx_remote.proto.Constants import (OSD_SYNC_RECORDS_MAX, OsdCaptionAlign, OsdCaptionFormat, OsdSyncSize,
                                       OsdSyncState, OsdSyncWhat as W)
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.proto.FrameV2IPOsdSync import osd_crc32

ADDR = ('192.0.2.9', 8812)
OURS = bytes(range(0x20, 0x30))

class Watching(mx_remote.MxrCallbacks):
    def __init__(self):
        self.requests, self.settings, self.syncs = [], [], []
    def on_osd_sync(self, dev, sync):
        self.syncs.append((dev.remote_id, sync))
    def on_osd_sync_requested(self, dev, request):
        self.requests.append((dev, request))
    def on_osd_sync_setting(self, dev, setting):
        self.settings.append(setting)

def uid(n):
    return bytes([n]) * 16

def nm(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))

def client(**kw):
    seen = Watching()
    mx = mx_remote.Remote(open_connection=False, callbacks=seen, **kw)
    mx._uid = OURS
    sent = []
    mx.transmit = lambda data, to=None: (sent.append(bytes(data)), len(data))[1]
    return mx, seen, sent

def rx(mx, sender, opcode, payload=b'', protocol=0x2F):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = protocol
    mx.process_frame(time.time(), bytes(frame), ADDR)

def hello(mx, sender, features, protocol=0x2F):
    rx(mx, sender, 0x00, struct.pack('<H', protocol) + nm('ONEIP') + nm('P8SN%08d' % sender[0]) + nm('4.8.0')
                         + struct.pack('<I', int(features)), protocol=0x01)
    return mx.get_by_uid(MxrDeviceUid(sender))

def header(kind, seq, target):
    return bytes([2, kind]) + struct.pack('<H', seq) + target

def sync_frame(seq, target, what, records, slots=()):
    p = (header(0, seq, target) + bytes([int(what), 0xA5]) + struct.pack('<H', 0x1F90) + bytes([192, 0, 2, 7])
         + struct.pack('<H', records) + bytes([0xA5, 0xA5]))
    for i in range(4):
        p += struct.pack('<IIB3s', 0x01020300 + i, 0xC0DEF000 + i, 90 + i, b'\xa5\xa5\xa5')
    assert len(p) == 80
    return p

def request(target, seq, what, missing=b'', source=bytes(16)):
    return header(1, seq, target) + bytes([int(what), 0xA5]) + missing.ljust(16, b'\0') + source

def opcode(frame):
    return int.from_bytes(frame[20:22], 'little')

def kind(frame):
    return frame[24 + 1]

def u16(frame, at):
    return int.from_bytes(frame[24 + at:24 + at + 2], 'little')

UNIT, MGR, CTRL = uid(0x10), uid(0x40), uid(0x41)

# ------------------------------------------------------------------ watching
mx, seen, sent = client()
unit = hello(mx, UNIT, DeviceFeature.ONEIP_SINK | DeviceFeature.OSD_SYNC)
mgr = hello(mx, MGR, DeviceFeature.MANAGER)
peer = hello(mx, uid(0x11), DeviceFeature.ONEIP_SINK)

rx(mx, MGR, 0x53, sync_frame(0xA1B2, bytes(16), W.CAPTIONS | W.LOGO_SLOTS, 3))
s = mgr.osd_sync
assert (s.seq, s.target.empty, s.what, s.http_port, s.source_ip, s.records) == \
    (0xA1B2, True, W.CAPTIONS | W.LOGO_SLOTS, 0x1F90, '192.0.2.7', 3), s
assert s.slots[2] == OsdSyncSlot(0x01020302, 0xC0DEF002, 92), s.slots
rx(mx, MGR, 0x53, sync_frame(0xA1B3, bytes(16), W.CAPTIONS, 3))
assert mgr.osd_sync.slots is None, 'slots read from a sync that does not copy them'
print('sync        :', s.seq, s.what, s.slots[0])

# A sync no unit would take is not read: from a peer, of another version, short,
# or announcing more than 128 settings.
for sender, payload in ((uid(0x11), sync_frame(1, bytes(16), W.CAPTIONS, 3)),
                        (MGR, bytes([3]) + sync_frame(2, bytes(16), W.CAPTIONS, 3)[1:]),
                        (MGR, sync_frame(3, bytes(16), W.CAPTIONS, 3)[:79]),
                        (MGR, sync_frame(4, bytes(16), W.CAPTIONS, OSD_SYNC_RECORDS_MAX + 1))):
    rx(mx, sender, 0x53, payload)
assert mgr.osd_sync.seq == 0xA1B3 and peer.osd_sync is None, 'a sync no unit takes was read'
print('sync refused: from a peer, another version, short, or over 128 settings')

# A controller is management once a unit follows it, and only that one is.
from mx_remote.proto.FrameMeshOperation import MeshOperation
ctrl, other = hello(mx, CTRL, DeviceFeature.MESH_MASTER), hello(mx, uid(0x42), DeviceFeature.MESH_MASTER)
rx(mx, uid(0x42), 0x53, sync_frame(5, bytes(16), W.LOGO, 1))
assert other.osd_sync is not None, 'a controller was not taken while no unit names one'
rx(mx, UNIT, 0x3B, bytes([MeshOperation.REPORT_MEMBERSHIP.value, 0, 0, 0]) + CTRL + bytes(20), protocol=0x1D)
rx(mx, uid(0x42), 0x53, sync_frame(6, bytes(16), W.LOGO, 1))
assert other.osd_sync.seq == 5, 'a controller no unit follows was taken'
rx(mx, CTRL, 0x53, sync_frame(7, bytes(16), W.LOGO, 1))
assert ctrl.osd_sync.seq == 7
print('management  : MANAGER, the followed controller, or MESH_MASTER while none is followed')

# A request is about its sender, unless management asks for a new sync, and
# names the sync's source in its last 16 of 54 bytes.
rx(mx, UNIT, 0x53, request(UNIT, 0xA1B3, W.CAPTIONS, b'\x05', uid(0x40)))
dev, req = seen.requests[-1]
assert (dev, req.target, req.seq, req.what) == (unit, MxrDeviceUid(UNIT), 0xA1B3, W.CAPTIONS)
assert req.is_missing(0) and not req.is_missing(1) and req.is_missing(2) and req.source == MxrDeviceUid(MGR)
n = len(seen.requests)
rx(mx, UNIT, 0x53, request(UNIT, 0xA1B3, W.CAPTIONS, b'\x01', b''))
assert len(seen.requests) == n, 'a 38-byte request, naming no source, was read'
rx(mx, UNIT, 0x53, request(UNIT, 0xA1B3, W.CAPTIONS, b'\x01', MGR[:15]))
assert len(seen.requests) == n, 'a request short of its source was read'
rx(mx, uid(0x11), 0x53, request(UNIT, 0xA1B3, W.CAPTIONS, b'\x01'))
assert len(seen.requests) == n, 'a peer asked for another unit'
rx(mx, MGR, 0x53, request(UNIT, 0, W.CAPTIONS))
assert len(seen.requests) == n + 1, 'management may ask a new sync for another unit'
print('request     : about its sender, a source from 54 bytes, management for another')

# A setting is read from management only, with all the text it counts.
def setting(target, index, records, kind, body):
    return header(2, 0xA1B2, target) + struct.pack('<HHBBHH', index, records, kind, 2, 0x2010, 0x0155) + body
caption_body = (b'DejaVu Sans'.ljust(32, b'\0') + struct.pack('<HhhhBBIH', 0x0124, -0x0203, 0x0405, -2, 2, 1,
                                                              0x00A1B2C3, 7) + b'Input 3')
rx(mx, MGR, 0x53, setting(UNIT, 1, 3, 0, caption_body))
st = seen.settings[-1]
assert (st.index, st.records, st.size, st.layers, st.set) == (1, 3, OsdSyncSize.SMALL, 0x2010, 0x0155), st
assert st.value == OsdCaption(text='Input 3', font='DejaVu Sans', size=0x0124, x=-0x0203, y=0x0405, wrap=-2,
                              align=OsdCaptionAlign.RIGHT, format=OsdCaptionFormat.MARKDOWN, colour=0x00A1B2C3)
rx(mx, MGR, 0x53, setting(UNIT, 2, 3, 1, struct.pack('<bxhh', -1, 0x0302, -0x0405)))
assert seen.settings[-1].value == OsdLogo(logo=-1, x=0x0302, y=-0x0405)
rx(mx, MGR, 0x53, setting(UNIT, 0, 3, 2, struct.pack('<I', 0x00C1D2E3)))
assert seen.settings[-1].value == 0x00C1D2E3
n = len(seen.settings)
for sender, payload in ((uid(0x11), setting(UNIT, 0, 3, 2, bytes(4))), (MGR, setting(UNIT, 3, 3, 2, bytes(4))),
                        (MGR, setting(UNIT, 0, 3, 0, caption_body[:-1])), (MGR, setting(UNIT, 0, 3, 7, bytes(4)))):
    rx(mx, sender, 0x53, payload)
assert len(seen.settings) == n, 'a setting no unit takes was read'
# A caption's font and text are Latin-1, one byte per character.
latin_body = (b'S\xe9rif'.ljust(32, b'\0') + struct.pack('<HhhhBBIH', 1, 2, 3, 4, 0, 0, 5, 5) + b'Caf\xe9\x85')
rx(mx, MGR, 0x53, setting(UNIT, 1, 3, 0, latin_body))
assert (seen.settings[-1].value.font, seen.settings[-1].value.text) == ('S\u00e9rif', 'Caf\u00e9\x85'), \
    seen.settings[-1].value
print('setting     : caption, logo and background; only from management, whole, within its count')

# A report is the sender's own, 90 bytes.
report = header(3, 0xA1B3, UNIT) + bytes([2, 0xA5]) + struct.pack('<HH', 2, 1) + b'no space'.ljust(64, b'\0')
rx(mx, UNIT, 0x53, report)
r = unit.osd_sync_report
assert (r.seq, r.state, r.written, r.refused, r.reason) == (0xA1B3, OsdSyncState.FAILED, 2, 1, 'no space'), r
rx(mx, uid(0x11), 0x53, report)
assert peer.osd_sync_report is None
rx(mx, UNIT, 0x53, report[:89])
assert unit.osd_sync_report == r
print('report      :', r.state, r.reason)

# ------------------------------------------------------------------- sending
def caption(text):
    return OsdSyncEntry(value=OsdCaption(text=text), set=0x0100)

def content(n, what=W.CAPTIONS, images=None):
    return OsdSyncContent(what=what, entries=tuple(caption(f'caption {i}') for i in range(n)), images=images)

def run(coro):
    return asyncio.run(coro)

mx, seen, sent = client()
unit = hello(mx, UNIT, DeviceFeature.ONEIP_SINK | DeviceFeature.OSD_SYNC)
other = hello(mx, uid(0x12), DeviceFeature.ONEIP_SINK | DeviceFeature.OSD_SYNC)
plain = hello(mx, uid(0x13), DeviceFeature.ONEIP_SINK)

seq = run(mx.send_osd_sync(content(3)))
assert seq is not None and seq != 0
hellos = [f for f in sent if opcode(f) == 0x00]
assert hellos and DeviceFeature.OSD_SYNC in DeviceFeature(int.from_bytes(hellos[-1][24 + 50:24 + 54], 'little')), \
    'holding a sync did not announce the manager part'
s = sent[-1]
assert opcode(s) == 0x53 and s[2] == 0x2F and kind(s) == 0 and u16(s, 2) == seq
assert s[24 + 4:24 + 20] == bytes(16) and u16(s, 28) == 3 and s[24 + 20] == int(W.CAPTIONS)
print('send        : a sync to every unit, naming its settings, the manager announced')

# Settings go only to the unit that asked, only what it lacks, a few at a time.
sent.clear()
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x05', OURS))
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x05', OURS))
assert mx._osd_pass() == 2, 'a repeated request queued twice'
assert [(kind(f), f[24 + 4:24 + 20], u16(f, 20)) for f in sent] == [(2, UNIT, 0), (2, UNIT, 2)], sent
assert u16(sent[0], 22) == 3 and u16(sent[0], 2) == seq
assert mx._osd_pass() == 0
print('settings    : only what the unit lacks, to that unit')

# A request for settings of another source's sync is left to it, and one
# naming no source is no unit's.
sent.clear()
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x01', uid(0x40)))
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x02'))
assert mx._osd_pass() == 0 and sent == [], 'a request this client does not source was answered'
print('sources     : only a request naming this client as the source is answered')

# A new ask replaces what was still queued for the unit; the units take turns.
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x07', OURS))
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS, b'\x04', OURS))
sent.clear()
assert mx._osd_pass() == 1 and u16(sent[0], 20) == 2, 'what was queued before the new ask was sent'
big = run(mx.send_osd_sync(content(10)))
for u in (UNIT, uid(0x12)):
    rx(mx, u, 0x53, request(u, big, W.CAPTIONS, b'\xff\x03', OURS))
sent.clear()
mx._osd_pass()
assert [f[24 + 4] for f in sent] == [0x10, 0x12, 0x10, 0x12], 'the units did not take turns'
print('turns       : a new ask replaces the old, and units take turns')

# A request for a sync no longer held gets a new one copying what it asks of
# what is held; one asking for none of it gets none.
while mx._osd_pass():
    pass
sent.clear()
rx(mx, UNIT, 0x53, request(UNIT, seq, W.CAPTIONS | W.LOGO, b'\x01', OURS))
assert len(sent) == 1 and kind(sent[0]) == 0 and sent[0][24 + 4:24 + 20] == UNIT, sent
assert sent[0][24 + 20] == int(W.CAPTIONS) and u16(sent[0], 2) not in (0, seq, big)
# Settings still queued for a sync since replaced are not sent.
rx(mx, UNIT, 0x53, request(UNIT, big, W.CAPTIONS, b'\x01', OURS))
big = run(mx.send_osd_sync(content(10)))
assert mx._osd_pass() == 0, 'settings of a replaced sync were sent'
sent.clear()
rx(mx, UNIT, 0x53, request(UNIT, 0, W.LOGO))
assert sent == [], 'a request asking for none of what is held got a sync'
rx(mx, MGR, 0x53, request(UNIT, 0, W.CAPTIONS))
hello(mx, MGR, DeviceFeature.MANAGER)
rx(mx, MGR, 0x53, request(UNIT, 0, W.CAPTIONS))
assert len(sent) == 1 and sent[0][24 + 4:24 + 20] == UNIT, 'management asking a sync for a unit'
print('new sync    : for a sync no longer held, of what it asks of what is held')

# A resend goes to one unit taking overlay syncs, under a new number.
sent.clear()
again = run(mx.resend_osd_sync(unit))
assert again is not None and again not in (seq, big) and sent[-1][24 + 4:24 + 20] == UNIT
assert run(mx.resend_osd_sync(plain)) is None, 'a unit that takes no overlay sync'
print('resend      : to one unit, under a new number')

# Clearing drops what was queued and the manager part.
rx(mx, UNIT, 0x53, request(UNIT, again, W.CAPTIONS, b'\x01', OURS))
sent.clear()
run(mx.clear_osd_sync())
assert mx._osd_pass() == 0, 'settings were sent after clearing'
assert DeviceFeature.OSD_SYNC not in DeviceFeature(int.from_bytes(sent[-1][24 + 50:24 + 54], 'little'))
rx(mx, UNIT, 0x53, request(UNIT, 0, W.CAPTIONS))
assert run(mx.resend_osd_sync(unit)) is None and mx._osd_pass() == 0, 'answered with nothing held'
print('clear       : nothing queued is sent, and the manager part is handed back')

# The number skips zero.
mx._osd._next_seq = 0xFFFF
run(mx.send_osd_sync(content(1)))
assert u16(sent[-1], 2) == 0xFFFF and run(mx.resend_osd_sync(unit)) == 1, 'the number did not skip zero'
run(mx.clear_osd_sync())

# Content a unit would refuse is refused, and leaves what is held.
def png(width, height):
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', width, height) + bytes(20)
fine = tuple(OsdSyncImage(png=png(16, 16), percent=50) for _ in range(4))
for bad in (OsdSyncContent(what=W(0)),
            content(OSD_SYNC_RECORDS_MAX + 1),
            OsdSyncContent(what=W.CAPTIONS, entries=(OsdSyncEntry(value=OsdCaption(font='f' * 32), set=1),)),
            OsdSyncContent(what=W.CAPTIONS, entries=(OsdSyncEntry(value=OsdCaption(text='t' * 361), set=1),)),
            OsdSyncContent(what=W.LOGO, entries=(OsdSyncEntry(value=OsdLogo(logo=5), set=1),)),
            content(1, images=(OsdSyncImage(png=png(1921, 10)),) + fine[1:]),
            content(1, images=(OsdSyncImage(png=b'GIF89a'),) + fine[1:]),
            content(1, images=(OsdSyncImage(png=png(16, 16), percent=101),) + fine[1:])):
    assert run(mx.send_osd_sync(bad)) is None, bad
assert run(mx.send_osd_sync(OsdSyncContent(what=W.CAPTIONS, entries=(caption('t' * 360),)))) is not None
for bad in (OsdCaption(font='\u00e9' * 32), OsdCaption(text='\u00e9' * 361)):
    assert run(mx.send_osd_sync(OsdSyncContent(what=W.CAPTIONS, entries=(OsdSyncEntry(value=bad, set=1),)))) \
        is None, 'over its length in characters'
assert run(mx.send_osd_sync(OsdSyncContent(what=W.CAPTIONS, entries=(
    OsdSyncEntry(value=OsdCaption(font='\u00e9' * 31, text='\u00e9' * 360), set=1),)))) is not None
from mx_remote.proto.FrameV2IPOsdSync import FrameV2IPOsdSync
f = FrameV2IPOsdSync.construct_setting(mx, MxrDeviceUid(UNIT), 1, 0, 1,
                                       OsdSyncEntry(value=OsdCaption(font='S\u00e9rif', text='Caf\u00e9\u20ac'), set=1))
body = f.frame[24 + 30:]
assert body[:32] == b'S\xe9rif'.ljust(32, b'\0') and body[32 + 14:] == struct.pack('<H', 5) + b'Caf\xe9?', \
    body.hex()
print('refused     : nothing a unit refuses is sent; Latin-1 counted in characters')

# Images are described in the sync and served as described.
async def serve_and_fetch():
    images = (OsdSyncImage(png=png(16, 16), percent=40), OsdSyncImage(), OsdSyncImage(png=png(8, 4)), OsdSyncImage())
    seq = await mx.send_osd_sync(content(1, images=images))
    frame = sent[-1]
    port = u16(frame, 22)
    assert frame[24 + 20] == int(W.CAPTIONS | W.LOGO_SLOTS) and port != 0
    slot = struct.unpack_from('<IIB', frame, 24 + 32)
    assert slot == (len(images[0].png), osd_crc32(images[0].png), 40), slot
    assert struct.unpack_from('<I', frame, 24 + 44)[0] == 0, 'an empty slot'
    def get(path):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}{path}', timeout=5) as r:
                return r.status, r.read(), r.headers.get('Content-Length')
        except urllib.error.HTTPError as e:
            return e.code, b'', None
    loop = asyncio.get_running_loop()
    assert await loop.run_in_executor(None, get, '/osd-sync/slot1.png') == (200, images[0].png, str(len(images[0].png)))
    assert (await loop.run_in_executor(None, get, '/osd-sync/slot2.png'))[0] == 404, 'an empty slot was served'
    assert (await loop.run_in_executor(None, get, '/osd-sync/slot5.png'))[0] == 404
    await mx.close()
run(serve_and_fetch())
assert not mx.osd_sync_held, 'closing kept the sync'
print('images      : described in the sync, served plainly with their length, 404 otherwise')

# With an interface selected, the images are served on its address alone, and
# move with it to a new one on the same port.
def fetch(host, port):
    try:
        with urllib.request.urlopen(f'http://{host}:{port}/osd-sync/slot1.png', timeout=2) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return None
others = mx_remote.Interface.mxr_valid_addresses()
async def served_where():
    import mx_remote.remote.Remote as module
    mx, _, sent = client()
    mx._local_ip = '127.0.0.1'
    images = (OsdSyncImage(png=png(16, 16), percent=40), OsdSyncImage(), OsdSyncImage(), OsdSyncImage())
    await mx.send_osd_sync(content(1, images=images))
    port = u16(sent[-1], 22)
    loop = asyncio.get_running_loop()
    on_lo = await loop.run_in_executor(None, fetch, '127.0.0.1', port)
    on_other = await loop.run_in_executor(None, fetch, others[0], port)
    server = mx._logos._server
    await mx._logos.move_to('127.0.0.1')
    assert mx._logos._server is server, 'restarted on the address it listens on already'
    class Quiet:
        def __init__(self, *args, **kw):
            pass
        async def start_srv(self):
            pass
        def close(self):
            pass
    real, module.ConnectionAsync = module.ConnectionAsync, Quiet
    try:
        await mx.update_config(local_ip=others[0])
    finally:
        module.ConnectionAsync = real
    moved_port = mx._logos.port
    moved_lo = await loop.run_in_executor(None, fetch, '127.0.0.1', port)
    moved_other = await loop.run_in_executor(None, fetch, others[0], port)
    await mx.close()
    return port, on_lo, on_other, moved_port, moved_lo, moved_other
if others:
    port, on_lo, on_other, moved_port, moved_lo, moved_other = run(served_where())
    assert (on_lo, on_other) == (200, None), ('served beyond the selected address', on_lo, on_other)
    assert moved_port == port, 'moved to another port'
    assert (moved_lo, moved_other) == (None, 200), ('not moved with the address', moved_lo, moved_other)
    print('images      : on the selected address alone, moved with it on the same port')
else:
    print('images      : skipped, the host has no interface besides loopback')

# ----------------------------------------------------- taking a sync as a unit
from mx_remote import OsdSync
from mx_remote.proto.Constants import OSD_SETTINGS_ASKED

# The hello announces OSD_SYNC whatever is held; as a mesh device, without
# MANAGER, which marks a unit copying overlays.
unit_mx, _, unit_sent = client(osd_sync=True, mesh_device=True)
unit_mx.tx_hello()
features = DeviceFeature(int.from_bytes(unit_sent[-1][24 + 50:24 + 54], 'little'))
assert DeviceFeature.OSD_SYNC in features and DeviceFeature.MANAGER not in features, repr(features)
mx, seen, sent = client(osd_sync=True)
mx.tx_hello()
assert DeviceFeature.OSD_SYNC in DeviceFeature(int.from_bytes(sent[-1][24 + 50:24 + 54], 'little'))
plain_mx, _, plain_sent = client()
plain_mx.tx_hello()
assert DeviceFeature.OSD_SYNC not in DeviceFeature(int.from_bytes(plain_sent[-1][24 + 50:24 + 54], 'little'))

# A request for a sync of its own: seq 0, naming this client, to every unit.
sent.clear()
assert run(mx.request_osd_sync(W.CAPTIONS | W.LOGO_SLOTS)) is True
f, = sent
assert opcode(f) == 0x53 and f[2] == 0x2F, f[:4].hex()
assert f[24:] == request(OURS, 0, W.CAPTIONS | W.LOGO_SLOTS).replace(b'\xA5', b'\0', 1), f[24:].hex()

# For 10 s after, a sync naming this client is read from any device; one naming
# another unit, or arriving later, is not.
ROUTER = uid(0x40)
router = hello(mx, ROUTER, DeviceFeature.ONEIP_SINK)
rx(mx, ROUTER, 0x53, sync_frame(0x0102, OURS, W.CAPTIONS, 3))
assert [(u.byte_value, x.seq) for u, x in seen.syncs] == [(ROUTER, 0x0102)], seen.syncs
rx(mx, ROUTER, 0x53, sync_frame(0x0103, uid(0x41), W.CAPTIONS, 3))
assert len(seen.syncs) == 1, 'a sync naming another unit'
mx._osd_sync_asked -= 10
rx(mx, ROUTER, 0x53, sync_frame(0x0104, OURS, W.CAPTIONS, 3))
assert len(seen.syncs) == 1, 'a sync 10 s after the request'
fresh, fresh_seen, _ = client(osd_sync=True)
hello(fresh, ROUTER, DeviceFeature.ONEIP_SINK)
rx(fresh, ROUTER, 0x53, sync_frame(0x0102, OURS, W.CAPTIONS, 3))
assert fresh_seen.syncs == [], 'a sync this client never asked for'

# The settings it asks for, by bit, direct to their source.
sent.clear()
assert run(mx.request_osd_settings(router, 0x0102, W.CAPTIONS, [0, 9, 127])) is True
f, = sent
missing = bytearray(16)
missing[0], missing[1], missing[15] = 0x01, 0x02, 0x80
assert f[24:] == header(1, 0x0102, OURS) + bytes([int(W.CAPTIONS), 0]) + bytes(missing) + ROUTER, f[24:].hex()
sent.clear()
assert run(mx.request_osd_settings(router, 0x0102, W.CAPTIONS, [128])) is False and sent == [], 'index 128'

# A setting naming this client is read from that source, of that sync.
before = len(seen.settings)
rx(mx, ROUTER, 0x53, setting(OURS, 1, 3, 2, struct.pack('<I', 7)).replace(struct.pack('<H', 0xA1B2), struct.pack('<H', 0x0102), 1))
assert len(seen.settings) == before + 1, 'a setting this client asked for'
st = seen.settings[-1]
assert st.entry == OsdSyncEntry(value=7, set=0x0155, size=OsdSyncSize.SMALL, layers=0x2010), st.entry
for sender, seq_, target in ((ROUTER, 0x0103, OURS), (uid(0x41), 0x0102, OURS), (ROUTER, 0x0102, uid(0x41))):
    hello(mx, uid(0x41), DeviceFeature.ONEIP_SINK)
    rx(mx, sender, 0x53, header(2, seq_, target) + struct.pack('<HHBBHH', 1, 3, 2, 2, 0x2010, 0x0155)
                         + struct.pack('<I', 7))
assert len(seen.settings) == before + 1, 'a setting of another sync, source or unit'
# The last OSD_SETTINGS_ASKED syncs are read, and asking again keeps one.
for n in range(1, OSD_SETTINGS_ASKED):
    run(mx.request_osd_settings(router, 0x0200 + n, W.CAPTIONS, [0]))
assert mx.osd_settings_asked(router.remote_id, 0x0102), 'the oldest of eight'
run(mx.request_osd_settings(router, 0x0102, W.CAPTIONS, [0]))
run(mx.request_osd_settings(router, 0x0300, W.CAPTIONS, [0]))
assert mx.osd_settings_asked(router.remote_id, 0x0102), 'asked again, so no longer the oldest'
assert not mx.osd_settings_asked(router.remote_id, 0x0201), 'a ninth sync kept'
# One sync asked about again and again takes one place.
run(mx.request_osd_settings(router, 0x0400, W.CAPTIONS, [0]))
for _ in range(OSD_SETTINGS_ASKED):
    run(mx.request_osd_settings(router, 0x0401, W.CAPTIONS, [0]))
assert mx.osd_settings_asked(router.remote_id, 0x0400), 'pushed out by one sync asked about again'
print('as a unit   : OSD_SYNC announced, a sync and its settings asked for and read')

# Where a unit fetches a slot's logo.
s = OsdSync(seq=1, target=MxrDeviceUid(OURS), what=W.LOGO_SLOTS, http_port=0, source_ip='0.0.0.0', records=0,
            slots=None)
assert s.logo_url('10.8.80.5', 2) == 'http://10.8.80.5:80/osd-sync/slot2.png', s.logo_url('10.8.80.5', 2)
s = OsdSync(seq=1, target=MxrDeviceUid(OURS), what=W.LOGO_SLOTS, http_port=8080, source_ip='10.0.0.1', records=0,
            slots=None)
assert s.logo_url('10.8.80.5', 4) == 'http://10.0.0.1:8080/osd-sync/slot4.png'
assert s.logo_url('10.8.80.5', 0) is None and s.logo_url('10.8.80.5', 5) is None
print('logo url    : the source address or the sender, the port or 80, slots 1 to 4')

# A sync kept is served and answered without any unit being sent it.
mx, seen, sent = client()
unit = hello(mx, UNIT, DeviceFeature.ONEIP_SINK | DeviceFeature.OSD_SYNC)
assert run(mx.keep_osd_sync(content(3))) is True
assert [opcode(f) for f in sent] == [0x00], [hex(opcode(f)) for f in sent]
assert mx.osd_sync_held
sent.clear()
assert run(mx.keep_osd_sync(content(2))) is True and sent == [], 'kept again, announced again'
seq = run(mx.resend_osd_sync(unit))
assert seq is not None and kind(sent[-1]) == 0 and u16(sent[-1], 28) == 2
sent.clear()
assert run(mx.keep_osd_sync(content(OSD_SYNC_RECORDS_MAX + 1))) is False and sent == []
assert mx.osd_sync_held, 'refused content dropped the held sync'
print('keep        : held and served, sent to no unit until resent')

# A report goes to the source, naming this client, its reason in Latin-1 and
# cut to 63 characters.
from mx_remote import OsdSyncReport
mx, seen, sent = client(osd_sync=True)
source = hello(mx, uid(0x40), DeviceFeature.ONEIP_SINK)
assert run(mx.send_osd_report(source, OsdSyncReport(seq=0x0102, state=OsdSyncState.FAILED, written=3, refused=1,
                                                   reason='x' * 61 + '\u00e9\u20ac' + 'z'))) is True
f, = sent
p = f[24:]
assert opcode(f) == 0x53 and f[2] == 0x2F and len(p) == 90, (f[:4].hex(), len(p))
assert p[:4] == bytes([2, 3]) + struct.pack('<H', 0x0102) and p[4:20] == OURS, p[:20].hex()
assert p[20:26] == bytes([2, 0]) + struct.pack('<HH', 3, 1), p[20:26].hex()
assert p[26:89] == b'x' * 61 + b'\xe9?' and p[89:] == bytes(1), p[26:].hex()
# Read back by the source as a unit's report.
peer, _, _ = client()
peer._uid = uid(0x40)
hello(peer, OURS, DeviceFeature.ONEIP_SINK)
peer.process_frame(time.time(), f, ADDR)
assert peer.get_by_uid(MxrDeviceUid(OURS)).osd_sync_report == OsdSyncReport(
    seq=0x0102, state=OsdSyncState.FAILED, written=3, refused=1, reason='x' * 61 + '\u00e9?')
sent.clear()
run(mx.send_osd_report(source, OsdSyncReport(seq=1, state=OsdSyncState.DONE, written=0, refused=0, reason='y' * 70)))
assert sent[-1][24 + 26:24 + 90] == b'y' * 63 + b'\0', 'a reason cut to 63 characters, its NUL kept'
print('report send : 90 bytes to the source, naming this client, reason in Latin-1')

print('ALL OK')
