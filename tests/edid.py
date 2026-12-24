######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''EDIDs asked of a unit, and the ones units report (0x07).

The request's bytes are the ones the Rust crate pins. The EDIDs are made up,
and nothing leaves the process: what the client sends is kept in a list.
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
ME, UNIT, OTHER, STRANGER = bytes(range(16)), bytes([0x51]) * 16, bytes([0x52]) * 16, bytes([0x53]) * 16
FIRST, SECOND = bytes([0x11]) * 256, bytes([0x22]) * 256

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.received, self.requested = [], []
    def on_edid_received(self, dev, output, edid):
        self.received.append((dev.remote_id.byte_value, output, edid))
    def on_edid_requested(self, dev, target, output):
        self.requested.append((dev.remote_id.byte_value, target.byte_value, output))

events = Events()
mx = mx_remote.Remote(open_connection=False, callbacks=events)
mx._uid = ME
sent, short = [], [0]
def transmit(data, to=None):
    sent.append((bytes(data), to))
    return len(data) - short[0]
mx.transmit = transmit

def rx(sender, payload, opcode=0x07):
    mx.process_frame(0.0, create_mxr_frame(sender, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(n):
    rx(n, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0') + struct.pack('<I', 0), 0x00)
    return mx.get_by_uid(MxrDeviceUid(n))

unit, other = hello(UNIT), hello(OTHER)
sent.clear()

# ---- asking: 17 bytes, stamped 0x01
for output in (True, False):
    assert asyncio.run(unit.request_edid(output)) is True
    data, to = sent.pop()
    assert data == bytes.fromhex('50380100') + ME + bytes.fromhex('07001100') + UNIT + bytes([output]), data.hex()
    assert to is unit and not sent
short[0] = 1
assert asyncio.run(unit.request_edid(True)) is False, 'a request that did not go out was reported as sent'
short[0] = 0
sent.clear()
print('request     : 17 bytes for an output and an input')

# ---- what a unit reports
changes = []
unit.register_callback(lambda dev: changes.append(dev))
assert unit.edid(True) is None and unit.edid(False) is None
rx(UNIT, bytes([1]) + FIRST)
assert (unit.edid(True), unit.edid(False), other.edid(True)) == (FIRST, None, None)
assert events.received == [(UNIT, True, FIRST)] and len(changes) == 1
rx(UNIT, bytes([1]) + FIRST)
assert events.received == [(UNIT, True, FIRST)] * 2 and len(changes) == 1, 'an unchanged EDID'
events.received.clear()
rx(UNIT, bytes([0]) + FIRST + bytes([2]) + SECOND)
assert (unit.edid(True), unit.edid(False)) == (SECOND, FIRST)
assert events.received == [(UNIT, False, FIRST), (UNIT, True, SECOND)], events.received
assert events.requested == []
print('reports     : kept per direction, each one an event')

# ---- requests seen, whoever they are for
events.received.clear()
for target, flag in ((UNIT, 1), (ME, 0), (STRANGER, 2)):
    rx(OTHER, target + bytes([flag]))
assert events.requested == [(OTHER, UNIT, True), (OTHER, ME, False), (OTHER, STRANGER, True)], events.requested
assert events.received == [] and sent == [], 'a request was answered'
rx(OTHER, UNIT)
assert len(events.requested) == 3, 'a request without its flag'
print('requests    : reported with their sender and target, and not answered')

# ---- a device that has not announced itself
rx(STRANGER, bytes([1]) + FIRST)
rx(STRANGER, UNIT + bytes([1]))
assert events.received == [] and len(events.requested) == 3
print('stranger    : ignored')

print('ALL OK')
