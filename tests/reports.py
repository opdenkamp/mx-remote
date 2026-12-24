######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''State a device reports, kept on its record: each change is one event and one
device callback, and a repeat is neither.

Topology (0x30), setup (0x35), installer id (0x37), the video wall window a
OneIP output shows (0x3C), a multiviewer's status (0x42) and system status
(0x46). Nothing leaves the process.
'''

import os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature, MxrDeviceUid, OneIPTiling, SystemStatus, TopologyEntry
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
ME, UNIT, MANAGER, STRANGER = bytes(range(16)), bytes([0x51]) * 16, bytes([0x52]) * 16, bytes([0x53]) * 16

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.seen = []
    def on_topology_changed(self, dev, topology):
        self.seen.append(('topology', dev.remote_id.byte_value, topology))
    def on_system_status_changed(self, dev, status):
        self.seen.append(('status', dev.remote_id.byte_value, status))
    def on_installer_id_changed(self, dev, installer_id):
        self.seen.append(('installer', dev.remote_id.byte_value, installer_id))
    def on_setup_status_changed(self, dev, completed):
        self.seen.append(('setup', dev.remote_id.byte_value, completed))
    def on_oneip_tiling_changed(self, dev, tiling):
        self.seen.append(('tiling', dev.remote_id.byte_value, tiling))

events = Events()
mx = mx_remote.Remote(open_connection=False, callbacks=events)
mx._uid = ME
mx.transmit = lambda data, to=None: len(data)

def rx(sender, opcode, payload):
    mx.process_frame(0.0, create_mxr_frame(sender, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(n, features):
    rx(n, 0x00, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0')
       + struct.pack('<I', int(features)))
    return mx.get_by_uid(MxrDeviceUid(n))

unit = hello(UNIT, DeviceFeature.ONEIP_SINK)
manager = hello(MANAGER, DeviceFeature.MANAGER)
changes = []
unit.register_callback(lambda dev: changes.append(dev))

def expect(opcode, payload, event, sender=UNIT):
    '''event is what one frame reports, None for nothing; a repeat reports
    nothing. The device callback counts along but for a configuration (0x3C),
    of which every frame fires it.'''
    counted = (opcode != 0x3C)
    events.seen.clear(); changes.clear()
    rx(sender, opcode, payload)
    want = [] if (event is None) else [(event[0], sender, event[1])]
    assert events.seen == want, (hex(opcode), events.seen, want)
    assert not counted or (len(changes) == len(want)), (hex(opcode), len(changes))
    rx(sender, opcode, payload)
    assert events.seen == want and (not counted or (len(changes) == len(want))), f'0x{opcode:02X}: a repeat was a change'

# ---- 0x30: whole 24-byte entries, or nothing of the list
def entry(uid, mask):
    return uid + struct.pack('<I', mask) + bytes([0xA5] * 4)
one = TopologyEntry(MxrDeviceUid(MANAGER), 0x04)
two = TopologyEntry(MxrDeviceUid(STRANGER), 0x80000001)
assert unit.topology is None
expect(0x30, entry(MANAGER, 0x04) + entry(STRANGER, 0x80000001), ('topology', (one, two)))
assert unit.topology == (one, two) and manager.topology is None
expect(0x30, entry(MANAGER, 0x04) + bytes(23), None)
assert unit.topology == (one, two)
expect(0x30, b'', ('topology', ()))
assert unit.topology == (), 'an empty list is a report'
print('topology    : whole lists, an empty one too')

# ---- 0x46: about its sender alone
assert unit.system_status is None
expect(0x46, MANAGER + struct.pack('<H', 3) + b'Fan\0', None)
expect(0x46, UNIT + b'\x03', None)
assert unit.system_status is None
expect(0x46, UNIT + struct.pack('<H', 3) + b'Fan\0', ('status', SystemStatus(3, 'Fan')))
assert unit.system_status == SystemStatus(3, 'Fan')
expect(0x46, UNIT + struct.pack('<H', 4) + b'Fan\0', ('status', SystemStatus(4, 'Fan')))
expect(0x46, UNIT + struct.pack('<H', 4), ('status', SystemStatus(4, '')))
hello(UNIT, DeviceFeature.ONEIP_SINK | DeviceFeature.STATUS_CRASHED)
assert unit.status_message.endswith('- Crashed Recently'), unit.status_message
rx(UNIT, 0x46, UNIT + struct.pack('<H', 4) + b'Fan\0')
assert unit.status_message.endswith('- Fan'), unit.status_message
hello(UNIT, DeviceFeature.ONEIP_SINK)
print('status      : a code and a text')

# ---- 0x37 and 0x35: about their sender, unknown until sent
assert (unit.installer_id, unit.setup_done) == (None, None)
expect(0x37, b'\x34', None)
expect(0x35, b'', None)
assert (unit.installer_id, unit.setup_done) == (None, None)
expect(0x37, b'\0\0', ('installer', 0))
expect(0x37, b'\x34\x12\xA5', ('installer', 0x1234))
expect(0x35, b'\0', ('setup', False))
expect(0x35, b'\x02', ('setup', True))
expect(0x37, b'\x34', None)       # too short for a value: the known one stays
expect(0x35, b'', None)
assert (unit.installer_id, unit.setup_done) == (0x1234, True)
assert (manager.installer_id, manager.setup_done) == (None, None)
assert DeviceFeature.SETUP_COMPLETED not in unit.features, 'the announced feature moved'
print('setup       : the installer id and the setup status')

# ---- 0x3C: the window an output reports itself, marked by a uid
def config(subject, mark, *window, size=88):
    return (subject + bytes(48) + mark + struct.pack('<4H', *window) + bytes(16))[:size]
ZERO = bytes(16)
assert unit.oneip_tiling is None
expect(0x3C, config(UNIT, ZERO, 64, 0, 640, 360), None)
expect(0x3C, config(UNIT, UNIT, 64, 0, 640, 360, size=87), None)
assert unit.oneip_tiling is None
window = OneIPTiling(64, 8, 640, 360)
expect(0x3C, config(UNIT, UNIT, 64, 8, 640, 360), ('tiling', window))
assert not window.whole_picture and OneIPTiling(0, 0, 0, 9).whole_picture and OneIPTiling(0, 0, 9, 0).whole_picture
events.seen.clear()
rx(MANAGER, 0x3C, config(UNIT, UNIT, 128, 0, 640, 360))
rx(MANAGER, 0x40, UNIT + struct.pack('<4H', 128, 0, 640, 360))
assert events.seen == [] and unit.oneip_tiling == window, "a write moved the output's own report"
expect(0x3C, config(UNIT, ZERO, 0, 0, 0, 0), None)
assert unit.oneip_tiling == window, 'a frame carrying no window cleared it'
expect(0x3C, config(UNIT, UNIT, 0, 0, 0, 0), ('tiling', OneIPTiling(0, 0, 0, 0)))
print("tiling      : the output's own report alone")

# ---- 0x42: a status of 192 bytes or more, about its sender
def status(subject, source, size):
    '''A multiviewer status with only its remote-control source, at 186, set.'''
    return (MANAGER + bytes(8) + subject + bytes(146) + bytes([source]) + bytes(16))[:size]
S = mx_remote.MultiviewerSource
hello(UNIT, DeviceFeature.ONEIP_SINK | DeviceFeature.MULTIVIEWER)
assert unit.is_oneip_multiviewer, 'the fixture is no multiviewer'
viewer = unit.multiviewer
before = viewer.remote_control
for payload in (status(UNIT, 1, 187), status(UNIT, 1, 191), status(MANAGER, 1, 192)):
    rx(UNIT, 0x42, payload)
    assert viewer.remote_control == before, len(payload)
for source, size in ((1, 192), (2, 200)):
    rx(UNIT, 0x42, status(UNIT, source, size))
    assert viewer.remote_control == S.from_wire(source) != before, (size, viewer.remote_control)
print('multiviewer : whole statuses, about their sender alone')

# ---- a device that has not announced itself
events.seen.clear()
rx(STRANGER, 0x30, entry(UNIT, 1)); rx(STRANGER, 0x37, b'\x01\0'); rx(STRANGER, 0x35, b'\x01')
rx(STRANGER, 0x46, STRANGER + bytes(3)); rx(STRANGER, 0x3C, config(STRANGER, STRANGER, 0, 0, 0, 0))
assert events.seen == []
print('stranger    : ignored')

print('ALL OK')
