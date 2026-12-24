######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Remote(interface=, announce_uid=, capture_hello_mac=) and BayBase.signal_mode.

What needs real sockets runs in a network namespace of its own, on virtual links
that reach nothing outside it. It is skipped where one cannot be made.
'''

import asyncio, os, shutil, socket, struct, subprocess, sys, logging
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask as F, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Constants import MXR_PROTOCOL_VERSION
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.remote.HelloCapture import udp_payload

ME, OTHER, UNIT, STRANGER = bytes([0x11]) * 16, bytes([0x22]) * 16, bytes([0x33]) * 16, bytes([0x44]) * 16
ADDR = ('192.0.2.9', 8812)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(uid, extra=b'', stamp=1):
    frame = bytearray(create_mxr_frame(uid, 0x00, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % uid[0])
                                       + text('5.0.0') + struct.pack('<I', 0) + extra))
    frame[2] = stamp
    return bytes(frame)

MAC = bytes([2, 0, 0x5E, 0x10, 0, 0xAB])
MAC_TEXT = '02:00:5E:10:00:AB'

def ethernet(payload, dst=('224.8.8.8', 8812), src='192.0.2.2', options=b'', fragment=0, proto=17, mac=MAC, tail=b''):
    '''payload as the Ethernet frame a unit's datagram arrives in.'''
    udp = struct.pack('>HHHH', 8812, dst[1], 8 + len(payload), 0) + payload
    size = 20 + len(options)
    ip = bytearray(struct.pack('>BBHHHBBH', 0x40 | size // 4, 0, size + len(udp), 0, fragment, 64, proto, 0)
                   + socket.inet_aton(src) + socket.inet_aton(dst[0]) + options)
    total = sum(struct.unpack(f'>{size // 2}H', ip))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    ip[10:12] = struct.pack('>H', 0xFFFF - total)
    group = socket.inet_aton(dst[0])
    to = bytes([1, 0, 0x5E, group[1] & 0x7F, group[2], group[3]]) if (group[0] == 224) else b'\xFF' * 6
    return to + mac + b'\x08\x00' + bytes(ip) + udp + tail

def client(**kwargs):
    mx = mx_remote.Remote(**kwargs)
    mx._uid = ME
    return mx

def offline():
    # ---- signal mode: bytes 51 and 52 of a bay record
    mx = client(open_connection=False)
    rx = lambda uid, opcode, payload: mx.process_frame(0.0, create_mxr_frame(uid, opcode, payload), ADDR)
    mx.process_frame(0.0, hello(UNIT), ADDR)
    def bay(mode):
        rx(UNIT, 0x02, bytes([0, 0, 0, 0, 0]) + text('In') + text('In') + b'1080p'.ljust(14, b'\0')
           + struct.pack('<HII', mode, 0, int(F.HDMI_IN)))
        return mx.get_by_uid(MxrDeviceUid(UNIT)).get_by_portnum(0)
    m = bay(0x4062).signal_mode
    assert (m.value, m.svd, m.color, m.bpp, m.non_int) == (0x4062, 98, 0, 10, False), m
    m = bay(0x3313).signal_mode
    assert (m.svd, m.color, m.bpp, m.non_int) == (19, 3, 8, True), m
    for nothing in (0, 0xA000, 0xA013):
        bay(0x4062)
        assert bay(nothing).signal_mode is None, hex(nothing)
    rx(STRANGER, 0x00, hello(STRANGER)[24:-4] + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
    rx(UNIT, 0x00, hello(UNIT)[24:-4] + struct.pack('<I', int(DeviceFeature.ONEIP_SOURCE)))
    rx(UNIT, 0x02, bytes([0, 0, 0, 0, 0]) + text('In') + text('In') + bytes(14)
       + struct.pack('<HII', 0x2013, 0, int(F.HDMI_IN | F.ONEIP_SOURCE_LOCAL)))
    rx(STRANGER, 0x44, struct.pack('<HH', (1 << 1) | 1, 1) + bytes(4) + UNIT)
    mesh = mx.get_by_uid(MxrDeviceUid(STRANGER)).get_by_portnum(1)
    assert mesh.mesh_owner is not None and mesh.signal_mode.value == 0x2013, 'a mesh bay'
    print('signal mode : as the last bay configuration has it')

    # ---- a frame under the announce uid is this client's own
    for given in (OTHER, MxrDeviceUid(OTHER)):
        mx = client(open_connection=False, announce_uid=given)
        for own in (ME, OTHER):
            mx.process_frame(0.0, hello(own), ADDR)
        assert not mx.remotes and mx.frames_received == 0, mx.remotes
        mx.process_frame(0.0, hello(UNIT), ADDR)
        assert len(mx.remotes) == 1 and mx.frames_received == 1
        assert mx.uid == MxrDeviceUid(ME)
    mx = client(open_connection=False)
    mx.process_frame(0.0, hello(OTHER), ADDR)
    assert len(mx.remotes) == 1, 'without an announce uid'
    for bad in (bytes(16), MxrDeviceUid(None), OTHER[:15]):
        try:
            client(open_connection=False, announce_uid=bad)
        except ValueError:
            continue
        raise AssertionError(f'announce uid {bad!r} taken')
    print('announce uid: its frames are this client\'s own')

    # ---- a datagram and the address it came from
    ports = [8812, 8811]
    data = hello(UNIT)
    for whole in (ethernet(data), ethernet(data, dst=('192.0.2.255', 8811)), ethernet(data, options=bytes(8)),
                  ethernet(data, tail=bytes(6)), ethernet(data, fragment=0x4000)):
        assert udp_payload(whole, ports) == (MAC_TEXT, data), whole
    good = ethernet(data)
    def patched(at, value):
        return good[:at] + value + good[at + len(value):]
    # An IP header of 16 bytes, with a port and length where UDP would then be.
    short = bytearray(ethernet(data, dst=('224.8.34.108', 8812)))
    short[14], short[34:36] = 0x44, struct.pack('>H', 20)
    for name, bad in {'nothing': b'', 'an Ethernet header alone': good[:14], 'an overlapping header': bytes(short),
                      'another port': ethernet(data, dst=('224.8.8.8', 8813)), 'TCP': ethernet(data, proto=6),
                      'a first fragment': ethernet(data, fragment=0x2000), 'a later one': ethernet(data, fragment=5),
                      'cut short': good[:-1], 'a header alone': good[:41], 'IPv6': patched(12, b'\x86\xDD'),
                      'IP version 6': patched(14, b'\x65'), 'a short IP header': patched(14, b'\x44'),
                      'a UDP length past the IP one': patched(38, struct.pack('>H', 9 + len(data))),
                      'a UDP length under its header': patched(38, b'\0\7'),
                      'an IP length without UDP': patched(16, b'\0\x1B')}.items():
        assert udp_payload(bad, ports) is None, name

    # ---- a captured hello, before and after its sender registered
    mx = client(open_connection=False, announce_uid=OTHER)
    def device(uid):
        mx.process_frame(0.0, hello(uid), ADDR)
        return mx.get_by_uid(MxrDeviceUid(uid))
    mx._on_hello_captured('A', hello(UNIT))
    assert not mx.remotes and mx.frames_received == 0, 'a capture registered its sender'
    unit = device(UNIT)
    assert unit.hello_mac == 'A' and not mx._hello_macs
    mx._on_hello_captured('B', hello(UNIT, extra=bytes(2)))
    assert unit.hello_mac == 'B', 'the latest hello, longer than this client knows'
    for name, bad in {'another opcode': create_mxr_frame(UNIT, 0x4A, bytes(54)),
                      'a short hello': create_mxr_frame(UNIT, 0x00, bytes(53)), 'a cut one': hello(UNIT)[:-1],
                      'a layout not known yet': hello(UNIT, stamp=MXR_PROTOCOL_VERSION + 1)}.items():
        mx._on_hello_captured('C', bad)
        assert unit.hello_mac == 'B', name
    for own in (ME, OTHER):
        mx._on_hello_captured('C', hello(own))
        assert not mx._hello_macs, 'its own hello'
    for waited, kept in ((9.0, 'D'), (10.0, None)):
        mx.remotes.clear()
        mx._on_hello_captured('D', hello(STRANGER))
        mac, at = mx._hello_macs[MxrDeviceUid(STRANGER)]
        mx._hello_macs[MxrDeviceUid(STRANGER)] = (mac, at - waited)
        assert device(STRANGER).hello_mac == kept, waited
    mx.remotes.clear()
    mx._hello_macs = {MxrDeviceUid(STRANGER): ('E', -1000.0)}
    mx._on_hello_captured('F', hello(UNIT))
    assert list(mx._hello_macs) == [MxrDeviceUid(UNIT)], 'an address nobody claimed stays'
    print('hello MAC   : of the last whole hello, whichever copy is first')

    # ---- what cannot start
    async def refused(kind, words, **kwargs):
        mx = client(**kwargs)
        try:
            await mx.start_async()
        except kind as e:
            assert words in str(e), e
            assert not mx.conn.is_open and mx._capture is None
            assert all(e._tx_socket is None for e in mx.conn.endpoints), 'a socket was opened'
        else:
            await mx.close()
            raise AssertionError(f'started with {kwargs}')
    asyncio.run(refused(OSError, 'no interface is named', interface='mxr-absent0', target_ip='127.0.0.1', port=18841))
    try:
        socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0).close()
    except PermissionError:
        asyncio.run(refused(PermissionError, 'CAP_NET_RAW', capture_hello_mac=True, target_ip='127.0.0.1', port=18841,
                            local_ip='127.0.0.1'))
    except AttributeError:
        asyncio.run(refused(OSError, 'Linux', capture_hello_mac=True, target_ip='127.0.0.1', port=18841,
                            local_ip='127.0.0.1'))
    print('refusals    : a name or privilege that is missing, before any socket is open')

# ---------------------------------------------------------------- on real links
def ip(*args):
    subprocess.run(['ip', *args], check=True, capture_output=True)

async def on_links():
    '''mesh0 and uplink0 are the client's; far0 and far1 are the other ends.'''
    for near, far in (('mesh0', 'far0'), ('uplink0', 'far1'), ('bare0', 'far2')):
        ip('link', 'add', near, 'type', 'veth', 'peer', 'name', far)
        for name in (near, far):
            ip('link', 'set', name, 'up')
    ip('link', 'set', 'lo', 'up')
    ip('addr', 'add', '198.51.100.1/24', 'brd', '+', 'dev', 'uplink0')
    ip('addr', 'add', '192.0.2.1/24', 'brd', '+', 'dev', 'mesh0')
    far = {}
    for name in ('far0', 'far1'):
        far[name] = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003))
        far[name].bind((name, 0x0003))
        far[name].setblocking(False)

    def heard(name):
        '''The hellos that arrived at the far end: source and destination
        address, and the uid each is from.'''
        out = set()
        while True:
            try:
                frame, (_, _, kind, _, _) = far[name].recvfrom(65535)
            except BlockingIOError:
                return out
            if (kind != 4) and ((got := udp_payload(frame, [8811, 8812])) is not None) \
                    and (got[1][20:22] == b'\0\0'):
                out.add((socket.inet_ntoa(frame[26:30]), socket.inet_ntoa(frame[30:34]), got[1][4:20]))

    async def until(what, why):
        for _ in range(100):
            if what():
                return
            await asyncio.sleep(0.02)
        raise AssertionError(why)

    # The name wins over the address of another interface, for the broadcast too.
    mx = client(interface='mesh0', local_ip='198.51.100.1', announce_interfaces=['uplink0'], announce_uid=OTHER,
                capture_hello_mac=True)
    await mx.start_async()
    assert mx.local_ip == '192.0.2.1', mx.local_ip
    near, up = set(), set()
    def both():
        near.update(heard('far0'))
        up.update(heard('far1'))
        return (len(near) >= 2) and (len(up) >= 2)
    await until(both, 'the hellos did not arrive')
    assert near == {('192.0.2.1', '224.8.8.8', ME), ('192.0.2.1', '192.0.2.255', ME)}, near
    assert up == {('198.51.100.1', '224.8.8.8', OTHER), ('198.51.100.1', '198.51.100.255', OTHER)}, up

    # A unit on the selected interface is heard, with the address it sent from.
    def unit(uid=UNIT):
        return mx.get_by_uid(MxrDeviceUid(uid))
    far['far1'].send(ethernet(hello(STRANGER), src='198.51.100.2'))
    for n, dst in enumerate((('224.8.8.8', 8812), ('192.0.2.255', 8811))):
        mac = MAC[:5] + bytes([n])
        far['far0'].send(ethernet(hello(UNIT), dst=dst, mac=mac))
        want = ':'.join(f'{x:02X}' for x in mac)
        await until(lambda: (unit() is not None) and (unit().hello_mac == want), f'no {want} from {dst}')
    assert unit(STRANGER) is None and not mx._hello_macs, 'a hello on another interface was taken'

    # The filter: a flood to another port never reaches this process.
    seen = []
    capture = mx._capture
    read, capture._sock = capture._sock, None
    try:
        for _ in range(5):
            far['far0'].send(ethernet(hello(UNIT), dst=('224.8.8.8', 8813)))
            far['far0'].send(ethernet(hello(UNIT), fragment=0x2000))
        far['far0'].send(ethernet(hello(UNIT), options=bytes(8)))
        await asyncio.sleep(0.05)
        while True:
            try:
                seen.append(read.recv(65535))
            except BlockingIOError:
                break
    finally:
        capture._sock = read
    assert seen and all(udp_payload(f, [8811, 8812]) for f in seen), len(seen)

    # Down and up again.
    ip('link', 'set', 'mesh0', 'down')
    await asyncio.sleep(0.05)
    ip('link', 'set', 'mesh0', 'up')
    async def again():
        for _ in range(100):
            far['far0'].send(ethernet(hello(UNIT)))
            await asyncio.sleep(0.02)
            if unit().hello_mac == MAC_TEXT:
                return
        raise AssertionError('capturing did not go on after the interface came back')
    await again()

    # A new address is looked up when the connection is reopened.
    ip('addr', 'del', '192.0.2.1/24', 'dev', 'mesh0')
    ip('addr', 'add', '203.0.113.1/24', 'brd', '+', 'dev', 'mesh0')
    before = mx._capture
    await mx.update_config(local_ip='198.51.100.7')
    assert mx.local_ip == '203.0.113.1' and mx.conn.local_ip == '203.0.113.1', mx.local_ip
    assert mx._capture is not before and before._sock is None, 'the capture was not reopened'
    assert {e.target_ip for e in mx.conn.endpoints} == {'224.8.8.8', '203.0.113.255'}
    # One that fails leaves the connection as it was.
    ip('addr', 'del', '203.0.113.1/24', 'dev', 'mesh0')
    try:
        await mx.update_config(local_ip='198.51.100.8')
        raise AssertionError('an interface without an address was taken')
    except OSError as e:
        assert 'has no IPv4 address' in str(e), e
    assert mx.conn.is_open and mx._capture is not None and mx.local_ip == '203.0.113.1', mx.local_ip
    capture = mx._capture
    await mx.close()
    assert capture._sock is None and mx._capture is None, 'the capture outlived the client'

    # By address, the capture takes that address's interface alone.
    mx = client(local_ip='198.51.100.1', capture_hello_mac=True)
    await mx.start_async()
    far['far0'].send(ethernet(hello(UNIT)))
    far['far1'].send(ethernet(hello(STRANGER), src='198.51.100.2'))
    await until(lambda: (unit(STRANGER) is not None) and (unit(STRANGER).hello_mac == MAC_TEXT), 'no hello by address')
    assert unit() is None and not mx._hello_macs
    await mx.close()

    mx = client(interface='bare0')
    try:
        await mx.start_async()
        raise AssertionError('an interface without an address started')
    except OSError as e:
        assert 'has no IPv4 address' in str(e), e
    from mx_remote.remote.ConnectionAsync import interface_address
    ip('addr', 'add', '127.9.9.9/8', 'dev', 'bare0')
    assert interface_address('bare0') == '127.9.9.9' and interface_address('lo') == '127.0.0.1'
    ip('addr', 'add', '192.0.2.77/24', 'dev', 'bare0')
    assert interface_address('bare0') == '192.0.2.77', 'a loopback address before another'
    # A start that fails later closes the capture again.
    mx = client(interface='uplink0', capture_hello_mac=True)
    ip('link', 'del', 'far2')
    mx._connection_was, mx._connection = mx._connection, lambda: broken(mx._connection_was())
    try:
        await mx.start_async()
        raise AssertionError('a broken connection started')
    except RuntimeError:
        assert mx._capture is None, 'the capture outlived a failed start'
    for s in far.values():
        s.close()

def broken(conn):
    async def start():
        raise RuntimeError('broken')
    conn.start_srv = start
    return conn

if sys.argv[1:] == ['links']:
    asyncio.run(on_links())
    print('links ok')
else:
    offline()
    command = ['unshare', '-rn']
    if (shutil.which('unshare') is None) or (shutil.which('ip') is None) \
            or (subprocess.run(command + ['ip', 'link', 'add', 'x0', 'type', 'veth', 'peer', 'name', 'x1'],
                               capture_output=True).returncode != 0):
        print('links       : skipped, no network namespace can be made here')
    else:
        done = subprocess.run(command + [sys.executable, '-B', os.path.join(ROOT, 'tests', 'clientopts.py'), 'links'],
                              capture_output=True, text=True, timeout=60)
        assert (done.returncode == 0) and ('links ok' in done.stdout), done.stdout + done.stderr
        print('links       : one interface by name, its hellos and their MACs, another uid elsewhere')
    print('ALL OK')
