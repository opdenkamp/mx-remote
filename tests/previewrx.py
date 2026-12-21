######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Receiving a OneIP unit's live preview: Remote.open_oneip_preview().

The group sockets are swapped for loopback ones on ports of their own, and the
packets go to them over UDP, so what is tested is what the event loop hands
the receiver. Each packet is a whole picture of one scan byte.
'''

import asyncio, os, socket, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature as D, MxrDeviceUid, OneIPDeviceSetting as S, OneIPPreviewState as St
from mx_remote.remote.Preview import NO_AUTH, NO_KEY
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.proto.RtpJpeg import jpeg_headers

ADDR = ('192.0.2.9', 8812)
HDR = jpeg_headers(1, 50, 320, 256)

def uid(n):
    return bytes([n]) * 16

def name(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))

def preview_cfg(subject, group):
    '''A configuration about subject, naming group as its preview's.'''
    out = bytearray(subject + bytes(24) + bytes([0xFF]) + bytes(87))
    out += struct.pack('<II', int(S.STATUS_LED), int(S.STATUS_LED)) + bytes(40)
    out += bytes(16) + bytes(24) + bytes(16)
    out += struct.pack('<IBBBBB', 0b11, 2, 1, 77, 9, 6) + bytes([0xA5] * 3)
    out += bytes(int(b) for b in group.split('.')) + b'NL_NL\0\0\0'
    return bytes(out)

def stream(on, key):
    return (bytes([239, 0, 0, 1]) + struct.pack('<H', 50024) + bytes([1, 0xEE, int(on), 7, 8]) + bytes(8)
            + bytes(16) + bytes([key]) * 8 + struct.pack('<I', 1) + bytes([0xEE]))

def privacy(subject, preview_on=None, key=1):
    '''A privacy report; preview_on None leaves the preview's entry out.'''
    streams = [stream(False, 0)] * 3 + ([] if (preview_on is None) else [stream(preview_on, key)])
    return subject + bytes([0, len(streams), 0, 0]) + b''.join(streams)

def packet(seq, scan, counter=False):
    '''A whole picture of scan; counter adds the header extension an encrypted
    preview's packets carry.'''
    ext = (b'\xBE\xDE\x00\x04' + b'\x1E' + bytes(15)) if counter else b''
    return (bytes([0x90 if counter else 0x80, 0x9A]) + struct.pack('>HI', seq, seq) + b'\x11\x22\x33\x44'
            + ext + b'\x00\x00\x00\x00' + b'\x01\x32\x28\x20' + scan)

class Cipher:
    '''Stands in for PreviewCipher: XORs the scan byte, a packet's last, with
    its key, and refuses a packet whose scan byte is 0xEE.'''
    def __init__(self, key):
        self.key = key
    def decrypt_packet(self, p):
        if p[-1] == 0xEE:
            return None
        return p[:-1] + bytes([p[-1] ^ self.key])

async def main():
    mx = mx_remote.Remote(open_connection=False)
    mx._uid = bytes(range(0x20, 0x30))
    sent = []
    mx.transmit = lambda data, to=None: (sent.append(bytes(data)), len(data))[1]
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    joined = []          # (group, local_ip, port) of every socket opened
    sockets = []
    def open_socket(group, local_ip):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(('127.0.0.1', 0))
        s.setblocking(False)
        joined.append((group, local_ip, s.getsockname()[1]))
        sockets.append(s)
        return s
    mx._previews.open_socket = open_socket

    def rx(sender, opcode, payload, protocol=0x30):
        frame = bytearray(create_mxr_frame(sender, opcode, payload))
        frame[2] = protocol
        mx.process_frame(0.0, bytes(frame), ADDR)

    def hello(sender, features, model='ONEIP'):
        rx(sender, 0x00, struct.pack('<H', 0x30) + name(model) + name('P8SN%08d' % sender[0]) + name('5.0.0')
                       + struct.pack('<I', int(features)), protocol=0x01)
        return mx.get_by_uid(MxrDeviceUid(sender))

    async def send(port, *packets):
        for p in packets:
            tx.sendto(p, ('127.0.0.1', port))
        await asyncio.sleep(0.05)

    def port():
        return joined[-1][2]

    ciphers = {}
    def auth_preview_cipher(unit):
        if ciphers is None:
            raise mx_remote.AuthNotConfigured('frame authentication is not configured')
        return ciphers.get(bytes(unit.byte_value))
    mx.auth_preview_cipher = auth_preview_cipher

    UNIT = uid(0x10)
    dev = hello(UNIT, D.ONEIP_SOURCE | D.ONEIP_SINK | D.CONFIG_INITIALISED)
    amp = hello(uid(0x11), D.CONFIG_INITIALISED, model='PROAMP8')

    # ------------------------------------------------------------ refusals
    assert await mx.open_oneip_preview(amp) is None, 'a device that is not OneIP'
    assert joined == []
    print('refused     : a device that is not OneIP')

    # ------------------------------------------------------ joining, sharing
    seen = []
    a = await mx.open_oneip_preview(dev, on_frame=seen.append)
    assert (a.state, a.group, a.joined_at) == (St.NO_GROUP, None, None) and joined == [], 'joined without a group'
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.9'))
    await asyncio.sleep(0.01)
    assert joined == [('239.7.8.9', None, port())] and a.group == '239.7.8.9', joined
    assert a.state == St.PENDING and a.joined_at is not None and a.last_datagram is None, a.state
    b = await mx.open_oneip_preview(dev)
    assert len(joined) == 1, 'a second preview of a unit opened a socket of its own'
    print('joined      : the reported group, once for every preview of the unit')

    # A source unit that has not reported its privacy is asked for it, once.
    asked = [f for f in sent if int.from_bytes(f[20:22], 'little') == 0x54]
    assert len(asked) == 1 and asked[0][24:] == UNIT + bytes([1, 0, 0, 0]), 'the privacy was not asked for on opening'

    # Until the unit reports its privacy, a packet carrying the counter of an
    # encrypted preview is not read as clear.
    await send(port(), packet(1, b'\x07', True))
    assert a.frame is None and a.last_datagram is not None, 'an encrypted packet taken before the privacy report'
    assert a.state == St.PENDING
    raised = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: raised.append(ctx))
    await send(port(), b'')
    assert raised == [] and a.state == St.PENDING, raised

    # A report without a preview entry: the preview is clear.
    rx(UNIT, 0x54, privacy(UNIT))
    assert a.state == St.WAITING, a.state
    await send(port(), packet(2, b'\x07'))
    f = a.frame
    assert (f.jpeg, f.width, f.height, f.count, f.rtp_timestamp) == (HDR + b'\x07\xFF\xD9', 320, 256, 1, 2), f
    assert b.frame is f and seen == [f] and a.state == St.RECEIVING
    print('clear       : no preview entry, or one off, is read as sent')

    rx(UNIT, 0x54, privacy(UNIT, preview_on=False))
    await send(port(), packet(3, b'\x08'))
    assert a.frame.jpeg == HDR + b'\x08\xFF\xD9' and a.frame.count == 2

    # --------------------------------------------------------- encryption
    assert a.undecryptable_reason is None
    rx(UNIT, 0x54, privacy(UNIT, preview_on=True))
    assert (a.state, a.undecryptable_reason) == (St.UNDECRYPTABLE, NO_KEY), a.state
    await send(port(), packet(4, b'\x09', True))
    assert a.frame.count == 2, 'an encrypted packet taken without a cipher'

    # Keys arriving build the cipher.
    from mx_remote.auth.engine import Changed
    class Engine:
        def take_events(self):
            return [Changed()]
    ciphers[UNIT] = Cipher(0x5A)
    mx._auth_engine = Engine()
    mx._deliver_auth_events()
    mx._auth_engine = None
    assert (a.state, a.undecryptable_reason) == (St.RECEIVING, None)
    await send(port(), packet(5, bytes([0x07 ^ 0x5A]), True))
    assert a.frame.jpeg == HDR + b'\x07\xFF\xD9' and a.frame.count == 3, a.frame
    await send(port(), packet(6, b'\xEE', True))
    assert a.frame.count == 3, 'a packet the cipher refused'

    # A rekey changes the report, which builds the cipher again.
    ciphers[UNIT] = Cipher(0x33)
    rx(UNIT, 0x54, privacy(UNIT, preview_on=True, key=2))
    await send(port(), packet(7, bytes([0x07 ^ 0x33]), True))
    assert a.frame.jpeg == HDR + b'\x07\xFF\xD9' and a.frame.count == 4, 'the cipher was not built again'

    # A client running no frame authentication says so.
    held, ciphers = ciphers, None
    mx._previews.keys_changed()
    assert (a.state, a.undecryptable_reason) == (St.UNDECRYPTABLE, NO_AUTH)
    ciphers = held
    mx._previews.keys_changed()
    assert (a.state, a.undecryptable_reason) == (St.RECEIVING, None)

    # A hello whose reboot toggle flipped drops the report: until the unit
    # reports again, nothing is read.
    hello(UNIT, D.ONEIP_SOURCE | D.ONEIP_SINK | D.CONFIG_INITIALISED | D.BOOT_BIT)
    assert dev.oneip_privacy is None and a.state == St.PENDING, a.state
    await send(port(), packet(8, bytes([0x07 ^ 0x33]), True))
    assert a.frame.count == 4 and a.state == St.PENDING, 'an encrypted packet taken while the privacy was unknown'
    rx(UNIT, 0x54, privacy(UNIT, preview_on=True, key=2))
    assert a.state == St.RECEIVING, a.state
    print('encrypted   : decrypted under the cipher, built again on new keys and a new report')

    # ------------------------------------------------------------ waiting
    async def later(delay, *packets):
        await asyncio.sleep(delay)
        await send(port(), *packets)
    t = asyncio.create_task(later(0.05, packet(8, bytes([0x0A ^ 0x33]), True)))
    f = await a.next_frame(timeout=2.0, after=a.frame.count)
    assert f is not None and f.jpeg == HDR + b'\x0A\xFF\xD9', f
    await t
    assert await a.next_frame(timeout=0.05, after=f.count) is None, 'no picture came, yet one was waited for'
    assert (await a.next_frame(timeout=0.05)) is f, 'the newest picture, when none is asked past'

    got = []
    async def consume():
        async for frame in a.frames(idle=0.2):
            got.append(frame.count)
            await asyncio.sleep(0.15)
    task = asyncio.create_task(consume())
    await asyncio.sleep(0.02)
    await send(port(), *(packet(9 + n, bytes([n ^ 0x33]), True) for n in range(3)))
    await task
    assert got[0] == f.count and got[-1] == f.count + 3 and len(got) < 5, got
    print('waiting     : the next picture, the newest to a slow reader, ending when idle')

    # ------------------------------------------------------------ following
    old = port()
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.10'))
    await asyncio.sleep(0.01)
    assert joined[-1][:2] == ('239.7.8.10', None) and a.group == '239.7.8.10' and len(joined) == 2
    count = a.frame.count
    await send(old, packet(20, bytes([0x01 ^ 0x33]), True))
    assert a.frame.count == count, 'a packet of the group left'
    assert a.state == St.WAITING and a.last_datagram is None, 'a new group starts unanswered'
    await send(port(), packet(21, bytes([0x02 ^ 0x33]), True))
    assert a.frame.count == count + 1 and a.state == St.RECEIVING

    class Conn:
        def close(self): pass
        async def start_srv(self): pass
    mx._connection = lambda: Conn()
    mx._open_announcers = lambda: None
    await mx.update_config(local_ip='192.0.2.77')
    await asyncio.sleep(0.01)
    assert joined[-1][:2] == ('239.7.8.10', '192.0.2.77'), joined[-1]

    rx(UNIT, 0x3C, preview_cfg(UNIT, '0.0.0.0'))
    await asyncio.sleep(0.01)
    assert (a.state, a.group, a.joined_at) == (St.NO_GROUP, None, None)
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.11'))
    await asyncio.sleep(0.01)
    assert joined[-1][0] == '239.7.8.11' and a.state == St.WAITING

    # A move overtaken by the next leaves no socket behind.
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.13'))
    await asyncio.sleep(0)
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.14'))
    await asyncio.sleep(0.01)
    assert a.group == '239.7.8.14' and joined[-1][0] == '239.7.8.14', joined
    overtaken = [s for (g, _, _), s in zip(joined, sockets) if g == '239.7.8.13']
    assert overtaken and all(s.fileno() == -1 for s in overtaken), 'an overtaken join kept its socket'
    print('following   : another group, another interface, and none')

    # ------------------------------------------------------------- closing
    last = port()
    waiter = asyncio.create_task(b.next_frame(timeout=5.0, after=b.frame.count))
    await asyncio.sleep(0.01)
    b.close()
    assert await asyncio.wait_for(waiter, 0.5) is None, 'a wait outlived its close'
    await send(last, packet(30, bytes([0x03 ^ 0x33]), True))
    assert a.frame.count == count + 2, 'closing one preview left the group'
    assert (b.state, b.frame, b.group) == (St.CLOSED, None, None)
    waiter = asyncio.create_task(a.next_frame(timeout=5.0, after=a.frame.count))
    await asyncio.sleep(0.01)
    a.close()
    a.close()
    assert await asyncio.wait_for(waiter, 0.5) is None, 'a wait outlived the last close'
    await send(last, packet(31, bytes([0x04 ^ 0x33]), True))
    assert MxrDeviceUid(UNIT) not in mx._previews.receivers, 'the last close kept the receiver'
    n = len(joined)
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.7.8.12'))
    await asyncio.sleep(0.01)
    assert len(joined) == n, 'a closed preview followed its unit'
    print('closing     : the last preview leaves the group')

    # A decoder that encrypts nothing never reports its privacy, though it is
    # asked: its packets, carrying no counter, are read as they come.
    DEC = uid(0x12)
    dec = hello(DEC, D.ONEIP_SINK | D.CONFIG_INITIALISED)
    rx(DEC, 0x3C, preview_cfg(DEC, '239.7.9.1'))
    asked = len([f for f in sent if int.from_bytes(f[20:22], 'little') == 0x54])
    warned = []
    class Warned(logging.Handler):
        def emit(self, record):
            warned.append(record.getMessage())
    logging.disable(logging.NOTSET)
    logging.getLogger('mx_remote').addHandler(handler := Warned(logging.WARNING))
    d = await mx.open_oneip_preview(dec)
    logging.getLogger('mx_remote').removeHandler(handler)
    logging.disable(logging.CRITICAL)
    req = [f for f in sent if int.from_bytes(f[20:22], 'little') == 0x54][asked:]
    assert len(req) == 1 and req[0][24:] == DEC + bytes([1, 0, 0, 0]), 'a decoder was not asked its privacy'
    assert warned == [], warned
    assert d.state == St.PENDING
    await send(port(), packet(41, b'\x05', True))
    assert d.frame is None and d.state == St.PENDING, 'a packet with a counter read as clear'
    first = bytearray(packet(42, b'\x05'))
    first[1] = 0x1A                      # no marker: the picture goes on
    await send(port(), bytes(first))
    assert d.state == St.PENDING, 'a clear packet ended PENDING before a clear picture'
    await send(port(), packet(42, b'\x05'))
    assert d.frame.jpeg == HDR + b'\x05\xFF\xD9' and d.state == St.RECEIVING, d.state
    # Its first report, or the drop of one, decides again.
    rx(DEC, 0x54, privacy(DEC, preview_on=True))
    assert d.state == St.UNDECRYPTABLE
    hello(DEC, D.ONEIP_SINK | D.CONFIG_INITIALISED | D.BOOT_BIT)
    assert dec.oneip_privacy is None and d.state == St.PENDING, d.state
    d.close()
    print('unreported  : a unit that never reports is read while its packets carry no counter')

    # Closed while it was still joining, a preview keeps no socket.
    opening = asyncio.create_task(mx.open_oneip_preview(dev))
    await asyncio.sleep(0)
    mx._previews.close()
    e = await opening
    await asyncio.sleep(0.01)
    assert e.state == St.CLOSED and sockets[-1].fileno() == -1, 'a join that ended after its close kept its socket'

    # A new preview after the last closed starts afresh, and Remote.close()
    # closes every one.
    asked = len([f for f in sent if int.from_bytes(f[20:22], 'little') == 0x54])
    assert dev.oneip_privacy is not None
    c = await mx.open_oneip_preview(dev)
    assert c.group == '239.7.8.12' and c.frame is None
    assert len([f for f in sent if int.from_bytes(f[20:22], 'little') == 0x54]) == asked, 'a privacy already reported was asked for'
    await mx.close()
    assert c.state == St.CLOSED
    tx.close()

    # A driver proxy client relays no media.
    keys = mx_remote.ProxyKeyPair.generate()
    px = mx_remote.Remote(open_connection=False, proxy=mx_remote.ProxyConfig(controller='192.0.2.1', uplink_uid=MxrDeviceUid(uid(0x30)), key_pair=keys, name='hass'))
    assert await px.open_oneip_preview(dev) is None, 'a preview through the driver proxy'
    print('remote      : closed with Remote.close(); refused with a driver proxy')

asyncio.run(main())

# The sockets themselves: two groups joined at once on the preview port each get
# their own group's datagrams. Loopback multicast is needed to see it.
from mx_remote.remote.Preview import open_group_socket
from mx_remote.remote.ConnectionAsync import is_posix_os
out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    # Whether loopback multicast works here at all, apart from the receiver.
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton('239.255.77.9') + socket.inet_aton('127.0.0.1'))
    probe.close()
    out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton('127.0.0.1'))
    out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
except OSError as e:
    print(f'sockets     : skipped, no loopback multicast here ({e})')
else:
    groups = [open_group_socket(g, '127.0.0.1') for g in ('239.255.77.1', '239.255.77.2', '239.255.77.1')]
    for g, data in (('239.255.77.1', b'one'), ('239.255.77.2', b'two')):
        out.sendto(data, (g, mx_remote.proto.Constants.ONEIP_PREVIEW_PORT))
    import time
    time.sleep(0.1)
    def drained(s):
        got = []
        while True:
            try:
                got.append(s.recv(64))
            except BlockingIOError:
                return got
    got = [drained(s) for s in groups]
    if is_posix_os():
        assert got == [[b'one'], [b'two'], [b'one']], got
        print('sockets     : two groups on one port keep apart; two receivers of a group both hear it')
    else:
        print(f'sockets     : {got}; whether groups keep apart here is not established')
print('ALL OK')
