######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''An audio endpoint's status word, and locking its audio source (0x43 sub 6).

The tree is composed from the module's declaration: endpoint 0 an output,
endpoint 1 a V2IP input that can lock its source. Each entry's status word
follows its features and every other byte is poisoned, so a status read at the
features' offset, or features read at the status', shows.

The lock is asserted in both directions: every refusal sits next to a lock that
goes out, to an endpoint that reports it can lock.
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import AudioFeatures, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame, process_mxr_frame

ADDR = ('192.0.2.9', 8812)
mx = mx_remote.Remote(open_connection=False)
mx._uid = bytes(range(0x20, 0x30))

# The module's MXR_AUDIO_FEATURE_AUDIO_LOCK, written out so a wrong constant in
# the library cannot agree with itself here.
LOCK = 1 << 15

def uid(n):
    return bytes([n]) * 16

def name(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))

def rx(sender, opcode, payload=b'', protocol=0x2B):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = protocol
    mx.process_frame(0.0, bytes(frame), ADDR)

def hello(n):
    rx(uid(n), 0x00, struct.pack('<H', 0x2B) + name('ONEIP') + name('P8SN12345678')
                   + name('5.0.0') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
    return mx.get_by_uid(MxrDeviceUid(uid(n)))

def lockable_tree(status0, status1, reporter=uid(0x10)):
    p = bytearray([0xA5] * 68)
    p[0:2] = struct.pack('<H', 0)              # the FEATURES sub-opcode
    p[4:20] = reporter                         # a unit reports only its own
    p[28:30] = struct.pack('<H', 2)            # entries
    p[36], p[37] = 0, 1                        # endpoint 0
    p[44:48] = struct.pack('<I', AudioFeatures.FEATURE_OUTPUT)
    p[48:52] = struct.pack('<I', status0)
    p[52], p[53] = 1, 1                        # endpoint 1
    p[60:64] = struct.pack('<I', AudioFeatures.FEATURE_INPUT | AudioFeatures.FEATURE_ONEIP_RX | LOCK)
    p[64:68] = struct.pack('<I', status1)
    return bytes(p)

# ------------------------------------------------------------------- reading

dev = hello(0x10)
calls = []
dev.register_callback(lambda d: calls.append(d))
muted = AudioFeatures.FEATURE_MUTE
rx(uid(0x10), 0x43, lockable_tree(muted, 0))
ep0, ep1 = dev.audio_endpoint_by_id(0), dev.audio_endpoint_by_id(1)
assert ep0.status == AudioFeatures(muted), ep0.status
assert ep1.status == AudioFeatures(0), ep1.status
assert ep1.features.support_audio_lock and not ep0.features.support_audio_lock
assert ep1.audio_locked is False
assert len(calls) == 1, f'{len(calls)} callbacks for a new tree'
rx(uid(0x10), 0x43, lockable_tree(muted, 0))
assert len(calls) == 1, 'an unchanged report was reported as a change'
rx(uid(0x10), 0x43, lockable_tree(muted, LOCK))
assert len(calls) == 2, 'locking the source was not reported'
assert dev.audio_endpoint_by_id(1).audio_locked is True
print('status      : read behind the features; a changed status is a change')

# An entry of a type this library has no name for is skipped, and the report
# around it is still taken.
def with_entry(tree, entry_type):
    p = bytearray(tree) + bytes([0xFF, entry_type]) + bytes([0xA5] * 14)
    p[28:30] = struct.pack('<H', 3)
    return bytes(p)
skipping = hello(0x18)
rx(uid(0x18), 0x43, with_entry(lockable_tree(0, 0, reporter=uid(0x18)), 4))
assert skipping.audio_endpoint_by_id(1) is not None, 'an entry of an unknown type dropped the report'
print('entries     : one of an unknown type is skipped')

# A lock another controller sends is decoded, and caches nothing: the device
# answers it by re-sending its tree.
body = struct.pack('<H', 6) + bytes(2) + uid(0x10) + struct.pack('<HHI', 5, 0, 1)
f = process_mxr_frame(mx, 0.0, create_mxr_frame(uid(0x11), 0x43, body), ADDR)
assert (f._frame.param.endpoint, f._frame.param.locked) == (5, True), str(f)
rx(uid(0x10), 0x43, body)
print('lock read   :', f._frame.param)

# ------------------------------------------- whose report, whose command
# A features or links report names its sender at 4, as a unit reports only its
# own; one naming another unit, or too short for what it counts, is dropped.
other = hello(0x13)
rx(uid(0x13), 0x43, lockable_tree(0, 0, reporter=uid(0x10)))
assert other.audio_endpoint_by_id(0) is None, 'a report naming another unit was taken'
rx(uid(0x13), 0x43, lockable_tree(0, 0, reporter=uid(0x13))[:67])
assert other.audio_endpoint_by_id(0) is None, 'a report short of its entries was taken'
rx(uid(0x13), 0x43, lockable_tree(0, 0, reporter=uid(0x13)))
assert other.audio_endpoint_by_id(1) is not None

# A links report carries its block behind the command header, at 20, and is
# taken only whole.
def links(reporter, count, *recs):
    return (struct.pack('<H', 5) + bytes(2) + reporter + struct.pack('<H', count) + bytes(2)
            + b''.join(struct.pack('<BB', ep, far) + bytes(2) + dev_uid for ep, far, dev_uid in recs))
rx(uid(0x13), 0x43, links(uid(0x13), 2, (1, 0, uid(0x10))))
assert other.audio_endpoint_by_id(1).link(mx) is None, 'a links report short of its count was taken'
rx(uid(0x13), 0x43, links(uid(0x13), 1, (1, 0, uid(0x10))))
assert other.audio_endpoint_by_id(1).link(mx) is dev.audio_endpoint_by_id(0), 'the block at 20 was not read'
late = hello(0x14)
rx(uid(0x14), 0x43, lockable_tree(0, 0, reporter=uid(0x14)) + links(uid(0x14), 2, (1, 0, uid(0x10)))[20:])
assert late.audio_endpoint_by_id(1) is None, 'a features report short of the links it counts was taken'
print('reports     : only about their sender, only whole, links at 20')

# A command names the unit that must act at 4. A unit on current firmware takes
# it only from management; released firmware, below 0x2F, from anyone.
MANAGER = uid(0x30)
rx(MANAGER, 0x00, struct.pack('<H', 0x2F) + name('MXR Python') + name('P9SN00000000')
                 + name('8.0.0') + struct.pack('<I', int(DeviceFeature.MANAGER)))
rx(uid(0x15), 0x00, struct.pack('<H', 0x2F) + name('ONEIP') + name('P8SN12345679')
                    + name('5.0.0') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
def select(target):
    return struct.pack('<H', 3) + bytes(2) + target + target + uid(0x13) + struct.pack('<HH', 0, 1)
def acted_on(sender, body):
    return process_mxr_frame(mx, 0.0, create_mxr_frame(sender, 0x43, body), ADDR).acted_on
assert acted_on(MANAGER, select(uid(0x15))), 'management selecting an input was not taken'
assert not acted_on(uid(0x13), select(uid(0x15))), "a peer's command for a current unit was taken"
assert acted_on(uid(0x15), select(uid(0x15))), 'a unit about itself'
assert acted_on(uid(0x13), select(uid(0x10))), "a released unit did not take a peer's command"
print('commands    : taken for the unit they name, from management; on released firmware from anyone')

# Mute, trigger and volume cache nothing: the unit reports its endpoints again
# once it has acted.
for sub in (1, 2, 4):
    before = [ep.status for ep in (dev.audio_endpoint_by_id(0), dev.audio_endpoint_by_id(1))]
    rx(MANAGER, 0x43, struct.pack('<H', sub) + bytes(2) + uid(0x10) + struct.pack('<HHI', 1, 0, 1))
    assert [ep.status for ep in (dev.audio_endpoint_by_id(0), dev.audio_endpoint_by_id(1))] == before, sub
print('commands    : mute, trigger and volume cache nothing')

# ------------------------------------------------ the 4.4.2 audio module layout
# Released firmware up to 4.4.2 lays out 0x43 differently under the same stamp:
# 24-byte features entries with no links, and an 8-byte SELECT_INPUT naming two
# of the unit's own endpoints.
def legacy_tree(reporter):
    p = bytearray([0xA5] * (36 + 2 * 24))
    p[0:2] = struct.pack('<H', 0)
    p[4:20] = reporter
    p[28:30] = struct.pack('<H', 2)
    for i, (ep, feat) in enumerate(((3, AudioFeatures.FEATURE_OUTPUT), (4, AudioFeatures.FEATURE_INPUT))):
        at = 36 + 24 * i
        p[at], p[at + 1] = ep, 1
        p[at + 8:at + 12] = struct.pack('<I', feat)
        p[at + 12:at + 16] = struct.pack('<I', 0)
    return bytes(p)
rx(uid(0x16), 0x00, struct.pack('<H', 0x1E) + name('ONEIP') + name('P8SN12345680')
                    + name('4.4.2') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
old = mx.get_by_uid(MxrDeviceUid(uid(0x16)))
assert old.audio_legacy, 'a unit below 0x27 that has not reported was taken to speak the current layout'
rx(uid(0x16), 0x43, legacy_tree(uid(0x16)))
assert old.audio_endpoint_by_id(3) is not None and old.audio_endpoint_by_id(4) is not None, \
    'a 4.4.2 features report was not read at its 24-byte entries'
assert old.audio_endpoint_by_id(3).features.is_output and old.audio_legacy
assert not dev.audio_legacy, 'a unit that reported the current layout'
# The layout a unit's report shows is remembered, whatever its protocol says.
rx(uid(0x17), 0x00, struct.pack('<H', 0x28) + name('ONEIP') + name('P8SN12345681')
                    + name('4.4.2') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
odd = mx.get_by_uid(MxrDeviceUid(uid(0x17)))
assert not odd.audio_legacy
rx(uid(0x17), 0x43, legacy_tree(uid(0x17)))
assert odd.audio_legacy, 'the layout of a unit\'s own report was not remembered'

body = struct.pack('<H', 3) + bytes(2) + uid(0x16) + struct.pack('<HHI', 3, 0, 4)
sel = process_mxr_frame(mx, 0.0, create_mxr_frame(uid(0x16), 0x43, body), ADDR)._frame.select_input
assert (sel.target_uid, sel.target_id, sel.source_uid, sel.source_id) == \
    (MxrDeviceUid(uid(0x16)), 3, MxrDeviceUid(uid(0x16)), 4), str(sel)

from mx_remote.proto.FrameV2IPAudio import FrameV2IPAudio
ep3, ep4 = old.audio_endpoint_by_id(3), old.audio_endpoint_by_id(4)
built = FrameV2IPAudio.construct_select_input(mxr=mx, sink=old.remote_id, sink_ep=ep3, source=old.remote_id,
                                              source_ep=ep4, legacy=True)
assert built.payload == body, built.payload.hex()
assert FrameV2IPAudio.construct_select_input(mxr=mx, sink=old.remote_id, sink_ep=ep3, source=dev.remote_id,
                                             source_ep=ep4, legacy=True) is None, \
    'a route from another unit to a 4.4.2 unit was built'
assert FrameV2IPAudio.construct_volume(mxr=mx, target=old.remote_id, endpoint_id=3, volume=50) is None, \
    'the volume command, which a 4.4.2 unit reads as selecting an output'
print('4.4.2       : 24-byte entries, an 8-byte selection of its own endpoints, no volume')

# --------------------------------------------------------------------- writing

sent = []
mx.transmit = lambda data, to=None: (sent.append(data), len(data))[1]

def call(coro):
    return asyncio.new_event_loop().run_until_complete(coro)

def refused(coro, why):
    n = len(sent)
    assert call(coro) is False, why
    assert len(sent) == n, f'{why}: refused, but transmitted anyway'

unreported = hello(0x12)
refused(dev.set_audio_endpoint_locked(0, True), 'an endpoint that cannot lock')
refused(dev.set_audio_endpoint_locked(7, True), 'an endpoint the device did not report')
refused(unreported.set_audio_endpoint_locked(1, True), 'a device that reported no endpoints')

assert call(dev.set_audio_endpoint_locked(1, True)) is True
p = sent[-1][24:]
assert int.from_bytes(sent[-1][20:22], 'little') == 0x43
assert len(p) == 28, len(p)
assert p[:2] == bytes([6, 0]), 'the LOCK sub-opcode'
assert p[4:20] == uid(0x10)
assert p[20:28] == bytes([1, 0, 0, 0, 1, 0, 0, 0]), p[20:28].hex()
assert call(dev.set_audio_endpoint_locked(1, False)) is True
assert sent[-1][24 + 24:] == bytes(4), 'unlock'
print('lock write  : sub-opcode 6, only to an endpoint that can lock')

print('ALL OK')
