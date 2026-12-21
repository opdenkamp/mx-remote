######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A live preview behind a controller's driver proxy: PREVIEW_OPEN,
PREVIEW_KEY and PREVIEW_CLOSE (driver-proxy.md, version 3), and the receiver
that asks for the key and takes the relay.

The layouts are checked against bytes written out from the spec, not built by
the code under test. The receiver runs over loopback UDP: the controller sends
from 127.0.0.2, and every key is made up. Needs mx_remote[proxy].
'''

import asyncio, os, socket, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature as D, MxrDeviceUid, OneIPPreviewState as St, ProxyConfig, ProxyKeyPair
from mx_remote.proto.Constants import ProxyPreviewStatus as PS, ONEIP_PREVIEW_PORT
from mx_remote.proto.FrameProxy import ProxyPreviewKey, preview_open_payload, preview_close_payload
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.auth.preview import PreviewCipher, stream_key
from mx_remote.remote import Preview
from mx_remote.remote.Preview import PROXY_NO_ANSWER, PROXY_REFUSED, PROXY_FULL, PROXY_UNKNOWN_UNIT
from mx_remote.remote.Proxy import ProxyConnection

h = bytes.fromhex
UNIT = h('10' * 16)
KEY_ID, GEN, IV = h('a1a2a3a4a5a6a7a8'), h('b0b1b2b3b4b5b6b7b8b9babbbcbdbebf'), h('c1c2c3c4c5c6c7c8')
SK = h('d0d1d2d3d4d5d6d7d8d9dadbdcdddedf')

# ---------------------------------------------------------------- layouts
assert preview_open_payload(UNIT, 0x1234) == h('0a03' + '10' * 16 + '1234'), 'PREVIEW_OPEN'
assert preview_open_payload(UNIT, 0) == h('0a03' + '10' * 16 + '0000'), 'PREVIEW_OPEN for the key alone'
assert preview_close_payload(UNIT) == h('0c03' + '10' * 16), 'PREVIEW_CLOSE'

ENCRYPTED = h('0b03' + '10' * 16 + '00' + '01' + 'ef010203' + 'c3a8'
              + 'a1a2a3a4a5a6a7a8' + 'b0b1b2b3b4b5b6b7b8b9babbbcbdbebf' + '00000007' + 'c1c2c3c4c5c6c7c8' + '01'
              + 'd0d1d2d3d4d5d6d7d8d9dadbdcdddedf')
k = ProxyPreviewKey.parse(ENCRYPTED)
assert k == ProxyPreviewKey(MxrDeviceUid(UNIT), PS.ENCRYPTED, True, '239.1.2.3', 50088, KEY_ID, GEN, 7, IV, 1, SK), k
assert k.payload() == ENCRYPTED
CLEAR = h('0b03' + '10' * 16 + '01' + '00' + 'ef010203' + 'c3a8')
assert ProxyPreviewKey.parse(CLEAR) == ProxyPreviewKey(MxrDeviceUid(UNIT), PS.CLEAR, False, '239.1.2.3', 50088)
assert ProxyPreviewKey.parse(CLEAR + b'\x00' * 53).stream_key == b'', 'a key taken without ENCRYPTED'
for bad, why in ((ENCRYPTED[:-1], 'a key cut short'), (CLEAR[:-1], 'cut short'),
                 (CLEAR[:1] + b'\x02' + CLEAR[2:], 'version 2'), (CLEAR[:18] + b'\x06' + CLEAR[19:], 'status 6'),
                 (b'\x0a' + CLEAR[1:], 'another sub-op')):
    assert ProxyPreviewKey.parse(bad) is None, why
print('layouts     : PREVIEW_OPEN, PREVIEW_CLOSE and PREVIEW_KEY as driver-proxy.md writes them')

# The stream key the controller hands out decrypts what the unit's own report
# and the content key would.
CONTENT = h('e0e1e2e3e4e5e6e7e8e9eaebecedeeef')
class Stream:
    key_generator, key_version, iv, full_id = GEN, 7, IV, 1
def clear_packet(seq, scan, offset=0, marker=True, timestamp=None):
    '''A picture of scan, or its part from offset; the header extension
    carries a counter, as an encrypted preview's packets do.'''
    return (bytes([0x90, 0x9A if marker else 0x1A]) + struct.pack('>HI', seq, seq if timestamp is None else timestamp)
            + b'\x11\x22\x33\x44' + b'\xBE\xDE\x00\x04' + b'\x1E' + bytes(7) + struct.pack('>Q', 0x100 + seq)
            + b'\x00' + offset.to_bytes(3, 'big') + b'\x01\x32\x28\x20' + scan)
by_report = PreviewCipher(CONTENT, Stream())
by_key = PreviewCipher.from_stream_key(stream_key(CONTENT, GEN, 7), IV, 1)
sample = clear_packet(1, bytes(range(40)))
assert by_key.decrypt_packet(sample) == by_report.decrypt_packet(sample) != sample
print('stream key  : decrypts as the content key and the report do')

# ---------------------------------------------------------------- ProxyLink
sys.argv = [sys.argv[0]]
from mx_remote.remote import Proxy
from mx_remote.remote.Proxy import ProxyLink, seal, unseal, session_keys, pair_key, controller_proof
SD = h('606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f')
SC = h('404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f')
UD, UC = h('d0' * 16), h('c0' * 16)
ND, NC = h('101112131415161718191a1b1c1d1e1f'), h('202122232425262728292a2b2c2d2e2f')
KEYS = ProxyKeyPair(SD)
PC = ProxyKeyPair(SC).public
CFG = ProxyConfig(controller='127.0.0.2', uplink_uid=MxrDeviceUid(UC), key_pair=KEYS, controller_key=PC, name='x')
KP = pair_key(KEYS, PC, UD, UC)
D2C, C2D = session_keys(KP, ND, NC, UD, UC)
def frame(uid, payload):
    return b'P8\x36\x00' + uid + struct.pack('<HH', 0x59, len(payload)) + payload
def joined(previewed):
    sent = []
    link = ProxyLink(CFG, UD, lambda d, a: (sent.append(d), len(d))[1], lambda f, a: None, lambda s, l: None,
                     lambda: None, None, previewed)
    token_bytes, Proxy.secrets.token_bytes = Proxy.secrets.token_bytes, lambda n: ND
    try:
        link.tick(0.0)
    finally:
        Proxy.secrets.token_bytes = token_bytes
    link.on_datagram(frame(UC, b'\x02' + ND + NC), '127.0.0.2', 0.0)
    lease = b'\x00\x3c'
    link.on_datagram(frame(UC, b'\x04\x00' + lease + ND + NC + controller_proof(KP, ND, NC, UD, UC, 60)), '127.0.0.2', 0.0)
    assert link.joined
    return link, sent
keys = []
link, sent = joined(keys.append)
assert link.preview_open(UNIT, 0x1234) and unseal(D2C, sent[-1])[1] == frame(UD, h('0a03' + '10' * 16 + '1234'))
assert link.preview_close(UNIT) and unseal(D2C, sent[-1])[1] == frame(UD, h('0c03' + '10' * 16))
link.on_datagram(seal(C2D, UC, 1, frame(UC, ENCRYPTED)), '127.0.0.2', 1.0)
assert keys == [k], keys
link.on_datagram(seal(C2D, UC, 2, frame(h('c2' * 16), ENCRYPTED)), '127.0.0.2', 1.0)
link.on_datagram(seal(C2D, UC, 3, frame(UC, CLEAR[:-1])), '127.0.0.2', 1.0)
assert keys == [k], 'a PREVIEW_KEY under another uid, or cut short, was taken'
unjoined = ProxyLink(CFG, UD, lambda d, a: len(d), lambda f, a: None, lambda s, l: None, lambda: None)
assert not unjoined.preview_open(UNIT, 1), 'asked without a session'
print('link        : PREVIEW_OPEN and PREVIEW_CLOSE sealed, PREVIEW_KEY from the controller handed on')

# ---------------------------------------------------------------- receiver
class Link:
    '''The ProxyLink a receiver sees: the controller's address, and the asks.'''
    address = '127.0.0.2'
    def __init__(self):
        self.opened, self.closed = [], []
        self.up = True
    def preview_open(self, unit, port):
        if self.up:
            self.opened.append((MxrDeviceUid(unit), port))
        return self.up
    def preview_close(self, unit):
        self.closed.append(MxrDeviceUid(unit))
        return True
    def transmit(self, inner):
        return len(inner)

def uid(n):
    return bytes([n]) * 16
def name(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))
def preview_cfg(subject, group):
    '''A configuration about subject, naming group as its preview's.'''
    from mx_remote import OneIPDeviceSetting as S
    out = bytearray(subject + bytes(24) + bytes([0xFF]) + bytes(87))
    out += struct.pack('<II', int(S.STATUS_LED), int(S.STATUS_LED)) + bytes(40)
    out += bytes(16) + bytes(24) + bytes(16)
    out += struct.pack('<IBBBBB', 0b11, 2, 1, 77, 9, 6) + bytes([0xA5] * 3)
    out += bytes(int(b) for b in group.split('.')) + b'NL_NL\0\0\0'
    return bytes(out)

def report(subject, on, key_version=7, group_last=1):
    '''A privacy report naming the preview's key as ENCRYPTED does, or clear.'''
    s = (bytes([239, 0, 0, group_last]) + struct.pack('<H', 50024) + bytes([1, 1, int(on), 7, 8]) + IV + GEN + KEY_ID
         + struct.pack('<I', key_version) + bytes([0xEE]))
    off = (bytes([239, 0, 0, 1]) + struct.pack('<H', 50024) + bytes([1, 0xEE, 0, 7, 8]) + bytes(8) + bytes(16)
           + bytes(8) + struct.pack('<I', 1) + bytes([0xEE]))
    return subject + bytes([0, 4, 0, 0]) + off * 3 + s

async def main():
    mx = mx_remote.Remote(open_connection=False, proxy=CFG, local_ip='127.0.0.1')
    mx._uid = UD
    fake = Link()
    conn = ProxyConnection(callbacks=mx, config=CFG, local_ip='127.0.0.1')
    conn.link = fake
    mx.conn = conn
    joined_groups = []
    def open_socket(group, local_ip, port):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(('127.0.0.1', 0))
        s.setblocking(False)
        joined_groups.append((group, local_ip, port, s.getsockname()[1]))
        return s
    mx._previews.open_socket = open_socket
    relays = []
    def open_relay(local_ip):
        relays.append(Preview.open_relay_socket(local_ip))
        return relays[-1]
    mx._previews.open_relay = open_relay
    ctrl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctrl.bind(('127.0.0.2', 0))
    other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    other.bind(('127.0.0.3', 0))

    def rx(sender, opcode, payload, protocol=0x30):
        f = bytearray(create_mxr_frame(sender, opcode, payload))
        f[2] = protocol
        mx.process_frame(0.0, bytes(f), ('127.0.0.2', 8813))
    rx(UNIT, 0x00, struct.pack('<H', 0x30) + name('ONEIP') + name('P8SN00000010') + name('5.0.0')
       + struct.pack('<I', int(D.ONEIP_SOURCE | D.ONEIP_SINK | D.CONFIG_INITIALISED)), protocol=0x01)
    dev = mx.get_by_uid(MxrDeviceUid(UNIT))
    U = MxrDeviceUid(UNIT)

    def answer(status, relayed=True, group='239.1.2.3', port=50088, key_version=7, key=SK):
        enc = (status == PS.ENCRYPTED)
        mx.on_proxy_preview_key(ProxyPreviewKey(U, status, relayed, group, port,
                                                KEY_ID if enc else b'', GEN if enc else b'',
                                                key_version if enc else 0, IV if enc else b'',
                                                1 if enc else 0, key if enc else b''))
    cipher = PreviewCipher.from_stream_key(SK, IV, 1)
    async def send(sock, to_port, *packets):
        for p in packets:
            sock.sendto(p, ('127.0.0.1', to_port))
        await asyncio.sleep(0.05)

    timing = (Preview.PROXY_ASK_INTERVAL, Preview.PROXY_ANSWER_TIMEOUT)
    Preview.PROXY_ASK_INTERVAL = 0.2
    Preview.PROXY_ANSWER_TIMEOUT = 0.1

    # -------------------------------------------------------- asking
    a = await mx.open_oneip_preview(dev)
    assert a is not None and a.state == St.PENDING and a.undecryptable_reason is None, a
    await asyncio.sleep(0.01)
    assert len(fake.opened) == 1 and fake.opened[0][0] == U and fake.opened[0][1] != 0, fake.opened
    relay = fake.opened[0][1]
    assert joined_groups == [], 'a group joined before the controller named one'
    await asyncio.sleep(0.12)
    assert a.state == St.UNDECRYPTABLE and a.undecryptable_reason == PROXY_NO_ANSWER, 'no answer is not reported'
    await asyncio.sleep(0.15)
    assert len(fake.opened) == 2 and fake.opened[1] == (U, relay), 'not asked again at the interval'
    assert a.state == St.UNDECRYPTABLE, 'asking again forgot the first ask went unanswered'
    print('asking      : PREVIEW_OPEN with the relay port at once and every interval; silence reported')

    # -------------------------------------------------------- relayed, encrypted
    answer(PS.ENCRYPTED)
    assert a.state == St.WAITING and a.group is None and a.joined_at is not None and joined_groups == [], a.state
    await send(other, relay, cipher.decrypt_packet(clear_packet(1, b'\x01' * 10)))
    assert a.frame is None and a.last_datagram is None, 'a relay datagram taken from another address'
    await send(ctrl, relay, cipher.decrypt_packet(clear_packet(2, b'\x02' * 10)))
    assert a.state == St.RECEIVING and a.frame is not None and a.frame.jpeg.endswith(b'\x02' * 10 + b'\xff\xd9'), a.frame
    # Half a picture under one key and its rest under the next make none.
    await send(ctrl, relay, cipher.decrypt_packet(clear_packet(10, b'\x0a' * 10, marker=False, timestamp=99)))
    answer(PS.ENCRYPTED, key=h('98' * 16))
    nxt = PreviewCipher.from_stream_key(h('98' * 16), IV, 1)
    await send(ctrl, relay, nxt.decrypt_packet(clear_packet(11, b'\x0b' * 10, offset=10, timestamp=99)))
    assert a.frame.count == 1, 'a picture put together across two keys'
    answer(PS.ENCRYPTED)
    print('relayed     : decrypted under the stream key, from the controller\'s address alone')

    # -------------------------------------------------------- the unit's report moves the key
    rx(UNIT, 0x54, report(UNIT, True))
    assert a.state == St.RECEIVING, 'a report of the key held dropped it'
    asks = len(fake.opened)
    rx(UNIT, 0x54, report(UNIT, True, key_version=8))
    assert a.state == St.PENDING and len(fake.opened) == asks + 1, 'another key reported was not asked for at once'
    await send(ctrl, relay, cipher.decrypt_packet(clear_packet(3, b'\x03' * 10)))
    assert a.frame.count == 1, 'a packet taken with no key held'
    answer(PS.ENCRYPTED, key_version=8, key=h('99' * 16))
    asks = len(fake.opened)
    rx(UNIT, 0x54, report(UNIT, False))
    rx(UNIT, 0x54, report(UNIT, True, key_version=8))
    assert len(fake.opened) == asks + 1 and a.state == St.PENDING, 'the key held kept for a clear report'
    answer(PS.ENCRYPTED, key_version=8, key=h('99' * 16))
    asks = len(fake.opened)
    rx(UNIT, 0x54, report(UNIT, True, key_version=8, group_last=2))
    assert len(fake.opened) == asks and a.state != St.PENDING, 'asked again for the key held'
    asks = len(fake.opened)
    rx(UNIT, 0x3C, preview_cfg(UNIT, '239.5.5.5'))
    assert len(fake.opened) == asks + 1, 'another group reported was not asked about at once'
    print('report      : another key or group reported asks at once, and drops packets until the key came')

    # -------------------------------------------------------- refusals
    for status, why in ((PS.REFUSED, PROXY_REFUSED), (PS.FULL, PROXY_FULL), (PS.UNKNOWN_UNIT, PROXY_UNKNOWN_UNIT)):
        answer(status)
        assert (a.state, a.undecryptable_reason) == (St.UNDECRYPTABLE, why), (status, a.state)
    answer(PS.NO_KEY)
    assert (a.state, a.undecryptable_reason) == (St.PENDING, None)
    await send(ctrl, relay, clear_packet(4, b'\x04' * 10))
    assert a.frame.count == 1, 'a packet taken without a key'
    print('refused     : REFUSED, FULL and UNKNOWN_UNIT undecryptable, NO_KEY pending')

    # -------------------------------------------------------- clear, in a group
    answer(PS.CLEAR, relayed=False, group='239.1.2.4', port=50090)
    await asyncio.sleep(0.02)
    assert [g[:3] for g in joined_groups] == [('239.1.2.4', '127.0.0.1', 50090)], joined_groups
    assert a.group == '239.1.2.4' and a.state == St.WAITING
    plain = clear_packet(5, b'\x05' * 10)
    await send(other, joined_groups[-1][3], plain)
    assert a.state == St.RECEIVING and a.frame.jpeg.endswith(b'\x05' * 10 + b'\xff\xd9'), 'a clear picture in the group'
    answer(PS.CLEAR, relayed=False, group='0.0.0.0')
    await asyncio.sleep(0.02)
    assert a.state == St.NO_GROUP and a.group is None and len(joined_groups) == 1, 'joined 0.0.0.0'
    answer(PS.CLEAR, relayed=False, group='239.1.2.4', port=50090)
    await asyncio.sleep(0.02)
    answer(PS.ENCRYPTED)
    assert a.group is None, 'the group kept once relayed'
    print('group       : joined where the controller names one, read in the clear')

    # -------------------------------------------------------- a new session asks again; closing
    asks = len(fake.opened)
    mx.on_proxy_joined()
    assert len(fake.opened) == asks + 1, 'not asked again on a new session'
    mx.on_proxy_preview_key(ProxyPreviewKey(MxrDeviceUid(uid(0x77)), PS.REFUSED, False, '0.0.0.0', 0))
    assert a.state != St.UNDECRYPTABLE, "another unit's answer was taken"
    b = await mx.open_oneip_preview(dev)
    assert len(fake.opened) == asks + 1, 'a second preview of a unit asked on its own'
    b.close()
    assert fake.closed == []
    a.close()
    assert fake.closed == [U] and a.state == St.CLOSED
    await asyncio.sleep(0)
    assert len(relays) == 1 and relays[0].fileno() == -1, 'the relay port left open'
    asks = len(fake.opened)
    await asyncio.sleep(0.3)
    assert len(fake.opened) == asks, 'still asking once closed'
    await send(ctrl, relay, cipher.decrypt_packet(clear_packet(6, b'\x06' * 10)))
    print('closing     : PREVIEW_CLOSE with the last, which stops asking')

    ctrl.close()
    other.close()
    Preview.PROXY_ASK_INTERVAL, Preview.PROXY_ANSWER_TIMEOUT = timing

asyncio.run(main())
print('ALL OK')
