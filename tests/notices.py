######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''What a device reports once, with no state behind it: volume steps (0x0F,
0x10), clipping (0x11), infrared captures (0x0A), the monitoring pulse (0x2B)
and a remote control link (0x20).

Every frame is an event, a repeat too, and one for a bay or from a device this
client does not know is none. Payloads are written out by offset.
'''

import os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import IrCapture, IrSignal, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
UNIT, OTHER, STRANGER = bytes([0x51]) * 16, bytes([0x52]) * 16, bytes([0x53]) * 16

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.seen = []
    def on_volume_step(self, bay, up):
        self.seen.append(('step', bay.port, up))
    def on_audio_clip(self, bay, clip):
        self.seen.append(('clip', bay.port, clip))
    def on_ir_captured(self, bay, capture):
        self.seen.append(('ir', bay.port, capture))
    def on_monitoring_pulse(self, dev):
        self.seen.append(('pulse', dev.remote_id.byte_value))
    def on_oneip_link_changed(self, dev, target):
        self.seen.append(('link', dev.remote_id.byte_value, target.byte_value))

events = Events()
mx = mx_remote.Remote(open_connection=False, callbacks=events)
mx._uid = bytes(range(16))
mx.transmit = lambda data, to=None: len(data)

def rx(sender, opcode, payload):
    mx.process_frame(0.0, create_mxr_frame(sender, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def bay(port, mode, num, name):
    return bytes([port, mode, num, 0, 0]) + text(name) + text(name) + text('') + struct.pack('<II', 0, 1)

for n in (UNIT, OTHER):
    rx(n, 0x00, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0') + struct.pack('<I', 0))
rx(UNIT, 0x02, bay(2, 0, 0, 'In') + bay(7, 1, 0, 'Out'))
assert sorted(mx.get_by_uid(MxrDeviceUid(UNIT)).bays) == [2, 7]

def expect(opcode, payload, *event, sender=UNIT):
    events.seen.clear()
    rx(sender, opcode, payload); rx(sender, opcode, payload)
    assert events.seen == [event] * 2 if event else events.seen == [], (hex(opcode), events.seen, event)

for opcode, up in ((0x0F, True), (0x10, False)):
    expect(opcode, b'\x07', 'step', 7, up)
    expect(opcode, b'\x03')
    expect(opcode, b'')
    expect(opcode, b'\x07', sender=OTHER)
print('volume      : 0x0F up and 0x10 down')

expect(0x11, b'\x07\x2A', 'clip', 7, 0x2A)
expect(0x11, b'\x07\x00', 'clip', 7, 0)
expect(0x11, b'\x07')
expect(0x11, b'\x03\x2A')
print('clipping    : 0x11')

def ir(port, count, tail):
    return struct.pack('<HHIIHHHHB', port, 0xA5A5, 0x01020304, 0x05060708, 50, 38000, count, 2, 7) + bytes([0xA5] * 3) + tail
capture = IrCapture(0x01020304, 0x05060708, IrSignal(50, 38000, 2, 7, (100, 200, 300)))
wide = struct.pack('<3H', 100, 200, 300)
expect(0x0A, ir(2, 3, wide), 'ir', 2, capture)
expect(0x0A, ir(2, 3, wide + b'\x11'), 'ir', 2, capture)
expect(0x0A, ir(0xFFFF, 3, wide), 'ir', 7, capture)
narrow = IrCapture(0x01020304, 0x05060708, IrSignal(50, 38000, 2, 7, (100, 200, 250)))
expect(0x0A, ir(2, 3, bytes([100, 200, 250])), 'ir', 2, narrow)
expect(0x0A, ir(2, 0, wide))
expect(0x0A, ir(2, 3, b'\x01\x02'))
expect(0x0A, ir(3, 3, wide))
expect(0x0A, ir(0xFFFF, 3, wide), sender=OTHER)
print('ir          : 0x0A, both timing widths')

expect(0x2B, b'', 'pulse', UNIT)
expect(0x2B, b'\x01', 'pulse', UNIT)
expect(0x2B, b'', sender=STRANGER)
expect(0x20, OTHER, 'link', UNIT, OTHER)
expect(0x20, STRANGER + b'\x01', 'link', UNIT, STRANGER)
expect(0x20, OTHER[:15])
expect(0x20, OTHER, sender=STRANGER)
print('pulse, link : 0x2B and 0x20')

print('ALL OK')
