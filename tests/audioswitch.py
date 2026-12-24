######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The switches of an audio endpoint (0x43): muting one and switching its
trigger, and the commands others send, reported to the callbacks.

Endpoint 3 can mute, 4 has a trigger, and 5 has neither. Payloads are written
out by offset; nothing leaves the process.
'''

import asyncio, os, struct, sys, time, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
ME, MANAGER, PLAIN = bytes(range(16)), bytes([0x51]) * 16, bytes([0x52]) * 16
UNIT, OLD, STRANGER = bytes([0x53]) * 16, bytes([0x54]) * 16, bytes([0x55]) * 16
TRIGGER, MUTE = 1 << 7, 1 << 8

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.seen = []
    def on_audio_mute_requested(self, dev, endpoint, muted):
        self.seen.append(('mute', dev.remote_id.byte_value, endpoint, muted))
    def on_audio_trigger_requested(self, dev, endpoint, active):
        self.seen.append(('trigger', dev.remote_id.byte_value, endpoint, active))
    def on_audio_lock_requested(self, dev, endpoint, locked):
        self.seen.append(('lock', dev.remote_id.byte_value, endpoint, locked))
    def on_audio_volume_requested(self, dev, endpoint, volume):
        self.seen.append(('volume', dev.remote_id.byte_value, endpoint, volume))
    def on_audio_input_requested(self, dev, source):
        self.seen.append(('input', dev.remote_id.byte_value, source.source_uid.byte_value, source.source_id,
                          source.target_uid.byte_value, source.target_id))

events = Events()
mx = mx_remote.Remote(open_connection=False, callbacks=events)
mx._uid = ME
sent, short = [], [0]
def transmit(data, to=None):
    sent.append((bytes(data), to))
    return len(data) - short[0]
mx.transmit = transmit

def rx(sender, payload, opcode=0x43, at=0.0):
    mx.process_frame(at, create_mxr_frame(sender, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(n, features, protocol=0x30):
    rx(n, struct.pack('<H', protocol) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0')
       + struct.pack('<I', int(features)), 0x00)
    return mx.get_by_uid(MxrDeviceUid(n))

hello(MANAGER, DeviceFeature.MANAGER); hello(PLAIN, 0)
unit, old = hello(UNIT, DeviceFeature.ONEIP_SINK), hello(OLD, DeviceFeature.ONEIP_SINK, protocol=0x2E)

# ---- commands seen: the device is the one that must act
def param(sub, target, endpoint, value):
    return struct.pack('<HH', sub, 0) + target + struct.pack('<HHI', endpoint, 0xA5A5, value)
def got(sender, payload):
    events.seen.clear()
    rx(sender, payload)
    return events.seen[:]
for sub, name in ((1, 'mute'), (2, 'trigger'), (6, 'lock')):
    for value in (0, 1, 2, 0x100, 0x80000000):
        assert got(MANAGER, param(sub, UNIT, 0x0102, value)) == [(name, UNIT, 0x0102, value != 0)], events.seen
        assert got(PLAIN, param(sub, UNIT, 0x0102, value)) == [], f'{name}: a command the unit refuses'
        assert got(PLAIN, param(sub, OLD, 0x0102, value)) == [(name, OLD, 0x0102, value != 0)], events.seen
    assert got(MANAGER, param(sub, UNIT, 3, 1)[:27]) == [], f'{name}: a frame short of its value'
    assert got(MANAGER, param(sub, STRANGER, 3, 1)) == [], f'{name}: a unit not heard'
    assert got(UNIT, param(sub, UNIT, 3, 1)) == [], f'{name}: from the unit itself, which is not management'
assert got(MANAGER, param(4, UNIT, 3, 0x01020304)) == [('volume', UNIT, 3, 0x01020304)]
assert got(PLAIN, param(4, UNIT, 3, 5)) == []
print('switches    : mute, trigger, lock and volume, from who the unit takes them')

def select(target, sink, source, sink_ep, source_ep):
    return struct.pack('<HH', 3, 0) + target + sink + source + struct.pack('<HH', sink_ep, source_ep)
route = ('input', UNIT, STRANGER, 7, OLD, 9)
assert got(PLAIN, select(UNIT, OLD, STRANGER, 9, 7)) == [], 'a route the unit refuses'
assert got(UNIT, select(UNIT, OLD, STRANGER, 9, 7)) == [], 'from the unit itself'
assert got(MANAGER, select(UNIT, OLD, STRANGER, 9, 7)) == [route], events.seen
assert got(MANAGER, select(UNIT, OLD, STRANGER, 9, 7)) == [], 'the route it was last asked for'
assert got(MANAGER, select(OLD, OLD, STRANGER, 9, 7)) == [('input', OLD, STRANGER, 7, OLD, 9)], 'kept per unit'
assert got(MANAGER, select(UNIT, OLD, STRANGER, 9, 8)) == [('input', UNIT, STRANGER, 8, OLD, 9)]
assert got(MANAGER, select(UNIT, OLD, STRANGER, 9, 7)) == [route], 'a route asked for before the last one'
assert got(PLAIN, param(3, OLD, 4, 6)) == [('input', OLD, OLD, 6, OLD, 4)], events.seen
assert got(PLAIN, param(3, OLD, 4, 0x10000)) == [], 'an endpoint no unit has'
assert got(PLAIN, param(3, OLD, 4, 5)[:27]) == []
print('route       : its two ends, when it differs from the last')

# ---- muting and triggering an endpoint
def entry(endpoint, features, status):
    return bytes([endpoint, 1]) + bytes(6) + struct.pack('<II', features, status)
def tree(status3, status4):
    entries = entry(3, 2 | MUTE, status3) + entry(4, 2 | TRIGGER, status4) + entry(5, 2, 0)
    return struct.pack('<HH', 0, 0) + UNIT + bytes(8) + struct.pack('<H', 3) + bytes(6) + entries

def refused(coro, why):
    sent.clear()
    assert asyncio.run(coro) is False and not sent, why
refused(unit.set_audio_endpoint_muted(3, True), 'a unit that reported no endpoints')
rx(UNIT, tree(0, TRIGGER), at=time.time())
assert unit.audio_endpoint_by_id(4).status.has_trigger, 'the fixture tree was not read'
changes = []
unit.register_callback(lambda dev: changes.append(dev))
refused(unit.set_audio_endpoint_muted(4, True), 'an endpoint that cannot mute')
refused(unit.set_audio_endpoint_muted(9, True), 'an endpoint it did not report')
refused(unit.set_audio_endpoint_trigger(3, True), 'an endpoint without a trigger')
assert changes == []

short[0] = 1
assert asyncio.run(unit.set_audio_endpoint_muted(3, True)) is False
assert not unit.audio_endpoint_by_id(3).status.support_mute and changes == [], 'held though it did not go out'
short[0] = 0
for send, sub, endpoint, bit in ((unit.set_audio_endpoint_muted, 1, 3, MUTE),
                                 (unit.set_audio_endpoint_trigger, 2, 4, TRIGGER)):
    for on in (True, False, True):
        sent.clear(); changes.clear()
        before = unit.audio_endpoint_by_id(endpoint).status.value
        assert asyncio.run(send(endpoint, on)) is True
        (data, to), = sent
        assert data == bytes.fromhex('50381a00') + ME + bytes.fromhex('43001c00') \
            + struct.pack('<HH', sub, 0) + UNIT + struct.pack('<HHI', endpoint, 0, int(on)), data.hex()
        assert to is unit
        now = unit.audio_endpoint_by_id(endpoint).status.value
        assert now == (bit if on else 0) and len(changes) == int(now != before), (now, len(changes))
print('commands    : 28 bytes, only to an endpoint that has the switch')

# ---- a report on its way does not undo what was sent; a later one counts
rx(UNIT, tree(0, 0), at=time.time())
assert unit.audio_endpoint_by_id(3).status.value == MUTE, 'a report already on its way undid the command'
rx(UNIT, tree(0, 0), at=time.time() + 1)
assert unit.audio_endpoint_by_id(3).status.value == 0, "the unit's later report was not taken"
print('held        : until the unit reports')

print('ALL OK')
