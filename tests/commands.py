######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Commands whose bytes are written out here: a video wall window (0x49), the
request for signal status (0x31), the monitoring pulse (0x2B) and a route by
stream addresses (0x24), and the count of frames received.

Each refusal sits next to a command that goes out. Nothing leaves the process.
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask, DeviceFeature, MxrDeviceUid, OneIPAudioFormat, VideoWallWindow
from mx_remote.proto.Constants import MXR_PROTOCOL_VERSION, Endpoints
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
ME, WALL, SINK, LISTER = bytes(range(16)), bytes([0x51]) * 16, bytes([0x52]) * 16, bytes([0x53]) * 16

mx = mx_remote.Remote(open_connection=False)
mx._uid = ME
sent, short = [], [0]
def transmit(data, to=None):
    sent.append((bytes(data), to))
    return len(data) - short[0]
mx.transmit = transmit

def rx(sender, opcode, payload, stamp=1, path=None):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = stamp
    mx.process_frame(0.0, bytes(frame), ADDR, path)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(n, features, protocol=0x30):
    rx(n, 0x00, struct.pack('<H', protocol) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0')
       + struct.pack('<I', int(features)))
    return mx.get_by_uid(MxrDeviceUid(n))

wall = hello(WALL, DeviceFeature.ONEIP_SINK | DeviceFeature.VIDEO_WALL)
sink, lister = hello(SINK, DeviceFeature.ONEIP_SINK), hello(LISTER, DeviceFeature.ONEIP_SINK)

def goes(command, opcode, stamp, payload, to):
    '''command sends this frame, and reports one cut short as not sent.'''
    for cut in (1, 0):
        short[0] = cut
        sent.clear()
        assert asyncio.run(command()) is (cut == 0), f'0x{opcode:02X}: {cut} bytes short'
    (data, device), = sent
    assert data == bytes([0x50, 0x38, stamp, 0]) + ME + struct.pack('<HH', opcode, len(payload)) + payload, data.hex()
    assert device is to, device

def refused(command, why):
    sent.clear()
    assert asyncio.run(command()) is False and not sent, why

# ---- 0x49: 32 bytes, stamped 0x28
W = VideoWallWindow
def frame(op, *fields):
    return WALL + struct.pack('<6H', *fields) + bytes([op, 0, 0, 0])
goes(lambda: wall.set_oneip_video_wall(W(64, 8, 640, 360, 1920, 1080)), 0x49, 0x28,
     frame(0, 64, 8, 640, 360, 1920, 1080), wall)
goes(lambda: wall.set_oneip_video_wall(W(64, 8, 640, 360, 1920, 1080), store=True), 0x49, 0x28,
     frame(1, 64, 8, 640, 360, 1920, 1080), wall)
goes(lambda: wall.revert_oneip_video_wall(), 0x49, 0x28, frame(2, 0, 0, 0, 0, 0, 0), wall)
refused(lambda: sink.set_oneip_video_wall(W(64, 8, 640, 360)), 'an output without a video wall')
refused(lambda: sink.revert_oneip_video_wall(), 'an output without a video wall')
for taken in (W(1280, 720, 640, 360, 1920, 1080), W(0, 0, 64, 64), W(1, 1, 0, 0), W(1, 1, 0, 9, 4, 4), W(1, 1, 9, 0, 4, 4),
              W(1920, 0, 1920, 1080, 0, 1080), W(1920, 1080, 1920, 1080, 1920, 0)):
    goes(lambda: wall.set_oneip_video_wall(taken), 0x49, 0x28,
         frame(0, taken.pos_x, taken.pos_y, taken.width, taken.height, taken.raster_width, taken.raster_height), wall)
for bad in (W(63, 0, 640, 360), W(64, 0, 642, 360), W(64, 0, 60, 360), W(64, 0, 640, 63), W(-64, 0, 640, 360),
            W(0x10000, 0, 640, 360), W(1344, 720, 640, 360, 1920, 1080), W(1280, 721, 640, 360, 1920, 1080),
            W(0xFFC0, 0, 640, 360, 0xFFFF, 1080)):
    refused(lambda: wall.set_oneip_video_wall(bad), bad)
print('video wall  : only a window the output can show')

# ---- 0x31 and 0x2B
goes(lambda: sink.request_signal_status(), 0x31, 0x06, SINK, sink)
goes(lambda: mx.request_all_signal_status(), 0x31, 0x06, b'', None)
goes(lambda: mx.send_monitoring_pulse(), 0x2B, 0x01, b'', None)
print('requests    : signal status of one and of all, and the pulse')

# ---- 0x24: 48 bytes, the standard port and format for what is left out
def bay(port, mode, num, name, features):
    return bytes([port, mode, num, 0, 0]) + text(name) + text(name) + text('') + struct.pack('<II', 0, int(features))
F = BayFeaturesMask
rx(SINK, 0x02, bay(0, 0, 0, 'In', F.HDMI_IN) + bay(127, 1, 0, 'Out', F.HDMI_OUT | F.ONEIP_SINK_LOCAL))
out = sink.get_by_portnum(127)
def stream(ip, port):
    return bytes(ip) + struct.pack('<HH', port, 0)
V, A, N = '239.1.2.3', '239.1.2.4', '239.1.2.5'
v, a, n = (239, 1, 2, 3), (239, 1, 2, 4), (239, 1, 2, 5)
default = struct.pack('<IBBBB', 48000, 2, 0, 0, 0)
goes(lambda: out.select_source_addresses(V, A, N), 0x24, 0x07,
     SINK + stream(v, 50020) + stream(a, 50022) + stream(n, 50021) + default, sink)
goes(lambda: out.select_source_addresses(V + ':1', A + ':2', N + ':65535', OneIPAudioFormat(96000, 8)), 0x24, 0x07,
     SINK + stream(v, 1) + stream(a, 2) + stream(n, 0xFFFF) + struct.pack('<IBBBB', 96000, 8, 0, 0, 0), sink)
goes(lambda: out.select_source_addresses(None, A, None, OneIPAudioFormat(0, 0)), 0x24, 0x07,
     SINK + bytes(8) + stream(a, 50022) + bytes(8) + default, sink)
for address in ('239.1.2', 'camera', '0.0.0.0', V + ':0', V + ':65536', V + ':x'):
    refused(lambda: out.select_source_addresses(address, A, N), address)
refused(lambda: sink.get_by_portnum(0).select_source_addresses(V, A, N), 'an input')

# A mesh bay is routed on the unit it stands for, once that unit is known.
def listed(owner):
    '''LISTER's bay mapping page: its own output on port 127, owner's on 128.'''
    rx(LISTER, 0x44, struct.pack('<HH', 2 << 1, 127) + bytes([0xA5] * 4) + LISTER + owner)
listed(bytes([0x66]) * 16)
mesh = lister.get_by_portnum(128)
refused(lambda: mesh.select_source_addresses(V, A, N), 'a mesh bay whose unit is not known')
listed(SINK)
assert mesh.mesh_owner is out, 'the fixture mesh bay does not stand for the output'
goes(lambda: mesh.select_source_addresses(V, A, N), 0x24, 0x07,
     SINK + stream(v, 50020) + stream(a, 50022) + stream(n, 50021) + default, sink)
print('addresses   : three streams and a format, at the unit that shows them')

# ---- frames received
def counted(send):
    before = mx.frames_received
    send()
    return mx.frames_received - before
assert mx_remote.Remote(open_connection=False).frames_received == 0
assert counted(lambda: rx(SINK, 0x4A, b'')) == 1
assert counted(lambda: rx(bytes([0x77]) * 16, 0x4A, b'')) == 1, 'a stranger'
assert counted(lambda: rx(SINK, 0xEE, b'')) == 1, 'an opcode without a name'
assert counted(lambda: rx(ME, 0x4A, b'')) == 0, 'its own'
assert counted(lambda: rx(SINK, 0x4A, b'', stamp=MXR_PROTOCOL_VERSION + 1)) == 0, 'stamped newer than it reads'
def both():
    for path in (Endpoints.MULTICAST, Endpoints.BROADCAST):
        rx(SINK, 0x2B, b'\x07', path=path)
assert counted(both) == 1, 'one frame, by both endpoints'
print('received    : counted once, strangers and unknown opcodes too')

print('ALL OK')
