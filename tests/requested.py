######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''What one device asks of another, reported to the callbacks.

Each request is sent by a device that is management and by one that is not, for
another unit, for this client and for every device, and each time the one short
or odd length a unit drops sits next to the frame it takes. Payloads are
written out by offset; nothing leaves the process.
'''

import os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import (DeviceFeature, EdidProfile, IrSignal, IrTransmitRequest, MultiviewerOpcode, MxrDeviceUid,
                       RCAction, RCKey, UnitCommandFlag, UnitCommandKind, UnitNetConfig, VideoWallOperation,
                       VideoWallWindow)
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
ME, MANAGER, PLAIN = bytes(range(16)), bytes([0x51]) * 16, bytes([0x52]) * 16
UNIT, OLD, STRANGER = bytes([0x53]) * 16, bytes([0x54]) * 16, bytes([0x55]) * 16

class Events(mx_remote.MxrCallbacks):
    '''Every request callback, as (name, sender, arguments).'''
    def __init__(self):
        self.seen = []
    def __getattribute__(self, name):
        if name.endswith(('_requested', '_request')) or (name == 'on_multiviewer_command'):
            assert hasattr(mx_remote.MxrCallbacks, name), name
            return lambda dev, *args: self.seen.append((name, dev.remote_id.byte_value, *args))
        return super().__getattribute__(name)

events = Events()
mx = mx_remote.Remote(open_connection=False, callbacks=events)
mx._uid = ME
sent = []
def transmit(data, to=None):
    sent.append(bytes(data))
    return len(data)
mx.transmit = transmit
U = MxrDeviceUid

def rx(sender, opcode, payload, stamp=1):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = stamp
    mx.process_frame(0.0, bytes(frame), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(n, features, protocol=0x30):
    rx(n, 0x00, struct.pack('<H', protocol) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0')
       + struct.pack('<I', int(features)))

hello(MANAGER, DeviceFeature.MANAGER)
hello(PLAIN, 0); hello(UNIT, 0)
hello(OLD, 0, protocol=0x2E)

def got(sender, opcode, payload):
    '''What one frame reports, without the sender, which must be the frame's.'''
    events.seen.clear(); sent.clear()
    rx(sender, opcode, payload)
    assert all(e[1] == sender for e in events.seen), events.seen
    assert not sent or (opcode == 0x01), f'0x{opcode:02X} was answered'
    return [(e[0], *e[2:]) for e in events.seen]

# ---- requests reported whoever sends them, for any device
def any_sender(opcode, payload, *event):
    for sender in (MANAGER, PLAIN):
        assert got(sender, opcode, payload) == [event], (hex(opcode), events.seen)
    assert got(STRANGER, opcode, payload) == [], f'0x{opcode:02X} from a device not heard'

def dropped(opcode, *payloads):
    for payload in payloads:
        assert got(MANAGER, opcode, payload) == [], (hex(opcode), len(payload), events.seen)

route = text('P8SN00000009') + struct.pack('<HH', 0x0102, 0x0304)
for flag in (0, 2):
    any_sender(0x09, route + bytes([flag]), 'on_set_route_requested', 'P8SN00000009', 0x0102, 0x0304, flag != 0, False)
    any_sender(0x13, route + bytes([flag]), 'on_set_route_requested', 'P8SN00000009', 0x0102, 0x0304, False, True)
dropped(0x09, route); dropped(0x13, route)
print('route       : 0x09 and 0x13, from 21 bytes')

for target in (UNIT, ME, STRANGER):
    body = target + struct.pack('<H', 0x0102)
    any_sender(0x0C, body + struct.pack('<H', int(RCKey.KEY_SELECT)), 'on_key_transmit_requested', U(target), 0x0102,
               RCKey.KEY_SELECT)
    any_sender(0x0E, body + struct.pack('<H', 1), 'on_action_transmit_requested', U(target), 0x0102,
               RCAction.ACTION_POWER_ON)
    any_sender(0x0C, body + b'\xFE\xFE', 'on_key_transmit_requested', U(target), 0x0102, 0xFEFE)
    any_sender(0x0E, body + b'\xFE\xFE', 'on_action_transmit_requested', U(target), 0x0102, 0xFEFE)
    dropped(0x0C, body + b'\x01'); dropped(0x0E, body + b'\x01')
print('key, action : 0x0C and 0x0E, a code without a name too')

def ir(count, timings, tail=b''):
    return UNIT + bytes([1, 3, 0xA5, 0xA5]) + struct.pack('<IHHHHB', 0x01020304, 50, 38000, count, 2, 7) \
        + bytes([0xA5] * 3) + struct.pack('<%dH' % len(timings), *timings) + tail
any_sender(0x48, ir(3, (100, 200, 300), b'\x11\x22'), 'on_ir_transmit_requested',
           IrTransmitRequest(U(UNIT), 1, 3, 0x01020304, IrSignal(50, 38000, 2, 7, (100, 200, 300))))
dropped(0x48, ir(1, (100, 200)), ir(3, (100, 200)))
print('ir          : 0x48, only what its target would send')

any_sender(0x21, b'', 'on_detect_bays_requested')

wall = UNIT + struct.pack('<6H', 64, 8, 640, 360, 1920, 1080)
window = VideoWallWindow(64, 8, 640, 360, 1920, 1080)
any_sender(0x49, wall + b'\0' + bytes(3), 'on_video_wall_requested', U(UNIT), VideoWallOperation.PREVIEW, window)
any_sender(0x49, wall + b'\1' + bytes(3), 'on_video_wall_requested', U(UNIT), VideoWallOperation.STORE, window)
any_sender(0x49, wall + b'\2' + bytes(3), 'on_video_wall_requested', U(UNIT), VideoWallOperation.REVERT, None)
any_sender(0x49, wall + b'\x09' + bytes(3), 'on_video_wall_requested', U(UNIT), 9, window)
dropped(0x49, wall + b'\0' + bytes(2))
print('video wall  : 0x49, a revert without a window')

# ---- for another device from anyone; for this client and for all from management
def managed(opcode, payload_of, event_of, every=()):
    for sender in (MANAGER, PLAIN):
        for target in (UNIT, STRANGER):
            assert got(sender, opcode, payload_of(target)) == [event_of(U(target))], (hex(opcode), events.seen)
    assert got(MANAGER, opcode, payload_of(ME)) == [event_of(U(ME))], (hex(opcode), events.seen)
    assert got(PLAIN, opcode, payload_of(ME)) == [], f'0x{opcode:02X} for this client, from no management'
    for payload in every:
        assert got(MANAGER, opcode, payload) == [event_of(None)], (hex(opcode), events.seen)
        assert got(PLAIN, opcode, payload) == [], f'0x{opcode:02X} for all, from no management'
    assert got(STRANGER, opcode, payload_of(UNIT)) == []

managed(0x34, lambda t: t + struct.pack('<H', int(EdidProfile.TEMPLATE_1080P_STEREO)),
        lambda t: ('on_edid_profile_change_requested', t, EdidProfile.TEMPLATE_1080P_STEREO))
managed(0x34, lambda t: t + b'\xFE\xFE', lambda t: ('on_edid_profile_change_requested', t, 0xFEFE))
dropped(0x34, UNIT + b'\1')
managed(0x28, lambda t: t, lambda t: ('on_reboot_requested', t), every=(b'', b'\xFF'))
managed(0x3A, lambda t: t, lambda t: ('on_factory_reset_requested', t), every=(b'', b'\xFF'))
for opcode in (0x28, 0x3A):
    dropped(opcode, b'\0', UNIT[:15], UNIT + b'\0')
assert got(MANAGER, 0x2C, b'') == [('on_video_processor_upgrade_requested',)]
assert got(PLAIN, 0x2C, b'') == []
for flag in (0, 1):
    managed(0x41, lambda t: t + bytes([flag]), lambda t: ('on_power_save_requested', t, flag == 1), every=(bytes([flag]),))
assert got(MANAGER, 0x41, b'\2') == [('on_power_save_requested', None, False)], 'the flag is compared with 1'
dropped(0x41, b'', b'\1\0', UNIT, UNIT + b'\1\0')
network = UnitNetConfig('10.0.0.1', '255.0.0.0', '10.0.0.2', '10.0.0.3', '10.0.0.4')
managed(0x50, lambda t: t + bytes([4, 4, 0, 0]),
        lambda t: ('on_unit_command_requested', t, UnitCommandKind.LOCATE, UnitCommandFlag(4), None))
managed(0x50, lambda t: t + bytes([2, 1, 0, 0, 10, 0, 0, 1, 255, 0, 0, 0, 10, 0, 0, 2, 10, 0, 0, 3, 10, 0, 0, 4]),
        lambda t: ('on_unit_command_requested', t, UnitCommandKind.NET_CONFIG, UnitCommandFlag(1), network))
managed(0x50, lambda t: t + bytes([0xEE, 0, 0, 0]),
        lambda t: ('on_unit_command_requested', t, 0xEE, UnitCommandFlag(0), None))
dropped(0x50, UNIT + bytes(3))
print('managed     : 0x28, 0x2C, 0x34, 0x3A, 0x41 and 0x50')

# ---- only what the target takes
def name(target, value, size=40):
    return (target + struct.pack('<H', 0x0102) + value.ljust(16, b'\xA5') + bytes(6))[:size]
def renamed(target, value):
    return [('on_bay_name_change_requested', U(target), 0x0102, value)]
for target, takes in ((UNIT, False), (OLD, True), (ME, False)):
    assert got(MANAGER, 0x22, name(target, b'TV\0')) == renamed(target, 'TV'), events.seen
    assert got(PLAIN, 0x22, name(target, b'TV\0')) == (renamed(target, 'TV') if takes else []), events.seen
    assert got(MANAGER, 0x22, name(target, b'\0')) == (renamed(ME, '') if (target == ME) else []), events.seen
assert got(MANAGER, 0x22, name(UNIT, b'A' * 16)) == renamed(UNIT, 'A' * 15), 'the 16th byte is the terminator'
dropped(0x22, name(UNIT, b'TV\0', size=39))
print('name        : 0x22, an empty one for this client alone')

def viewer(target, op, params):
    return target + bytes([op]) + bytes([0xA5] * 7) + params
def command(target, op, params):
    return [('on_multiviewer_command', U(target), op, params)]
for target, takes in ((UNIT, False), (OLD, True), (ME, False)):
    assert got(MANAGER, 0x42, viewer(target, 1, b'\x05')) == command(target, MultiviewerOpcode.VIEW_MODE, b'\x05')
    assert got(PLAIN, 0x42, viewer(target, 1, b'\x05')) \
        == (command(target, MultiviewerOpcode.VIEW_MODE, b'\x05') if takes else []), events.seen
assert got(MANAGER, 0x42, viewer(UNIT, 0x77, b'')) == command(UNIT, 0x77, b'')
assert got(PLAIN, 0x42, viewer(UNIT, 0, PLAIN)) == command(UNIT, MultiviewerOpcode.STATUS, PLAIN)
dropped(0x42, UNIT)
print('multiviewer : 0x42, and a status from any device')

# ---- discover: always answered, reported from a device that is known
for payload, asked in ((b'', True), (ME, True), (ME + b'\0', True), (UNIT, False)):
    assert got(PLAIN, 0x01, payload) == ([('on_discover_request',)] if asked else []), (payload, events.seen)
    assert bool(sent) == asked
assert got(STRANGER, 0x01, b'') == [] and sent, 'a stranger is answered, and not reported'
print('discover    : for every device and for this client')

# ---- the controller this client follows is management to it
mx.set_mesh_controller(U(PLAIN))
assert got(PLAIN, 0x28, ME) == [('on_reboot_requested', U(ME))]
assert got(PLAIN, 0x22, name(ME, b'TV\0')) == renamed(ME, 'TV')
assert got(UNIT, 0x28, ME) == []
print('controller  : its requests to this client are reported')

print('ALL OK')
