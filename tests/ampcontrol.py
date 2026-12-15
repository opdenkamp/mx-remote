######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Driving a ProAmp8: its Dolby settings (0x3E), routing a zone (0x09), an
unrouted zone in its bay configuration, its volume backup and test tones (0x50).

Each command is asserted in both directions: every refusal sits next to a
command that goes out, to a device it is valid for.
'''

import asyncio, os, struct, sys, logging, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask as F, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)

class Watching(mx_remote.MxrCallbacks):
    def __init__(self):
        self.backups = []
    def on_amp_volume_backup_changed(self, device, enabled):
        self.backups.append((device, enabled))

seen = Watching()
mx = mx_remote.Remote(open_connection=False, callbacks=seen)
mx._uid = bytes(range(0x20, 0x30))
sent = []
mx.transmit = lambda data, to=None: (sent.append(bytes(data)), len(data))[1]

AMP = DeviceFeature.VOLUME_CONTROL | DeviceFeature.AUDIO_ROUTING

def uid(n):
    return bytes([n]) * 16

def nm(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))

def rx(sender, opcode, payload=b''):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = 0x28
    mx.process_frame(time.time(), bytes(frame), ADDR)

def hello(n, features, serial, protocol=0x28):
    rx(uid(n), 0x00, struct.pack('<H', protocol) + nm('PROAMP8') + nm(serial) + nm('10.12.155')
                   + struct.pack('<I', int(features)))
    return mx.get_by_uid(MxrDeviceUid(uid(n)))

def rec(port, mode, num, features, video=None, audio=None):
    '''A bay record. An output's source ports default to 0xFF, unrouted; an
    input carries its EDID profile and remote-control type there instead.'''
    unset = 0xFF if (mode == 1) else 0
    video = unset if (video is None) else video
    audio = unset if (audio is None) else audio
    return (bytes([port, mode, num, video, audio]) + nm(f'Bay {port}') + nm(f'Zone {port}') + nm('')
            + struct.pack('<II', 0, int(features)))

def amp(n, serial, protocol=0x28):
    '''Inputs on ports 0 and 1, zone outputs on ports 8 and 9, and the
    subwoofer zone, output bay 8, on port 16.'''
    dev = hello(n, AMP, serial, protocol)
    rx(uid(n), 0x02, rec(0, 0, 0, F.AUDIO_ANA_IN) + rec(1, 0, 1, F.AUDIO_ANA_IN)
                     + rec(8, 1, 0, F.AUDIO_AMP_OUT) + rec(9, 1, 1, F.AUDIO_AMP_OUT)
                     + rec(16, 1, 8, F.AUDIO_AMP_OUT))
    return dev

def dolby_report(n, mode, flags, target=None):
    '''Dolby settings from amplifier n: its own report names no target, a
    request addressed to it does.'''
    target = uid(n) if (target is None) else target
    rx(uid(n), 0x3E, target + bytes([mode, flags]) + bytes([0xA5] * 6))

def last(opcode):
    '''The payload of the one frame sent since the last call, checked to carry
    opcode at its minimum protocol.'''
    assert len(sent) == 1, f'{len(sent)} frames sent'
    frame = sent.pop()
    assert struct.unpack_from('<H', frame, 20)[0] == opcode, frame.hex()
    assert frame[4:20] == mx._uid, 'not sent under the client\'s own uid'
    return frame[2], frame[24:]

def run(coro):
    return asyncio.run(coro)

dev = amp(0x10, 'P9SN66667000')
other = amp(0x11, 'P9SN66667001')

# ------------------------------------------------------------- Dolby settings

assert not run(dev.set_amp_dolby_settings(1, True)) and not sent, 'sent to an amp that reported no Dolby settings'
DETECTED, ACTIVE = 1 << 1, 1 << 2
dolby_report(0x10, 0, DETECTED | ACTIVE)
assert run(dev.set_amp_dolby_settings(2, True)), 'refused a valid request'
protocol, payload = last(0x3E)
assert protocol == 0x1C, hex(protocol)
assert payload == uid(0x10) + bytes([2, 1]) + bytes(6), payload.hex()
held = dev.dolby_settings
assert (held.mode, held.pcm_upmix, held.dolby_detected, held.pcm_upmix_active) == (2, True, True, True), \
    'the sent settings were not held, or the reported state was not kept'
assert run(dev.set_amp_dolby_settings(0, False))
assert last(0x3E)[1][16:18] == bytes([0, 0])
for mode in (3, -1, 0xFF, True, 1.5):
    assert not run(dev.set_amp_dolby_settings(mode, False)) and not sent, mode
print('0x3E dolby  : uid, mode at 16, up-mix in bit 0 of 17, 24 bytes; held after the send')

# -------------------------------------------------------------------- routing

zone, zone2 = dev.get_by_portnum(8), dev.get_by_portnum(9)
src, src2 = dev.get_by_portnum(0), dev.get_by_portnum(1)
assert run(zone.set_route(src2)), 'refused a valid route'
protocol, payload = last(0x09)
assert protocol == 0x01, hex(protocol)
assert payload == nm('P9SN66667000') + struct.pack('<HHB', 8, 1, 0), payload.hex()
assert zone.audio_source is None, 'the route was taken before the amp reported it'
assert run(zone2.set_route(None))
assert last(0x09)[1][16:] == struct.pack('<HHB', 9, 0xFFFE, 0)

assert not run(src.set_route(src2)), 'routed an input'
assert not run(zone.set_route(zone2)), 'routed an output as the source'
assert not run(zone.set_route(other.get_by_portnum(0))), 'routed an input of another device'
oneip = hello(0x12, DeviceFeature.ONEIP_SINK, 'RX0001')
rx(uid(0x12), 0x02, rec(0, 0, 0, F.HDMI_IN) + rec(127, 1, 0, F.HDMI_OUT | F.ONEIP_SINK_LOCAL))
assert not run(oneip.get_by_portnum(127).set_route(oneip.get_by_portnum(0))), 'routed a OneIP unit'
assert not sent, 'a refused route was sent'
print('0x09 route  : serial, sink and source u16, no_power_on 0, 21 bytes; 0xFFFE for none')

# ------------------------------------------------- an amp's 0xFF unroutes a zone

rx(uid(0x10), 0x02, rec(8, 1, 0, F.AUDIO_AMP_OUT, 1, 1))
assert zone.audio_source is src2, 'the reported route was not taken'
rx(uid(0x10), 0x02, rec(8, 1, 0, F.AUDIO_AMP_OUT, 0xFF, 0xFF))
assert (zone.video_source, zone.audio_source) == (None, None), 'an amp zone kept a source it reports as 0xFF'
print('amp 0xFF    : a zone reported with no source is unrouted')

# ------------------------------------------------------------- volume backup

BACKUP = 1 << 3
new = amp(0x13, 'P9SN66667013', protocol=0x39)
assert new.amp_volume_backup is None, 'a backup before any report'
dolby_report(0x13, 0, BACKUP, target=bytes(16))
assert new.amp_volume_backup is True and seen.backups == [(new, True)], seen.backups
dolby_report(0x13, 0, BACKUP, target=bytes(16))
assert seen.backups == [(new, True)], 'a repeated report was reported as a change'
dolby_report(0x13, 0, 0, target=bytes(16))
assert new.amp_volume_backup is False, 'a report with the bit clear'
dolby_report(0x13, 0, BACKUP)
assert new.amp_volume_backup is False, 'a request addressed to the amp set its backup'
dolby_report(0x10, 0, BACKUP, target=bytes(16))
assert dev.amp_volume_backup is None, 'an amp below 0x39 reported a backup'
print('backup rx   : bit 3 of the amp\'s own Dolby report, from 0x39')

# The refusals of both commands: an amplifier one protocol short of them, and a
# OneIP unit that takes unit commands but is no amplifier.
older = amp(0x14, 'P9SN66667014', protocol=0x38)
unit = hello(0x15, DeviceFeature.ONEIP_SINK, 'RX0015', protocol=0x39)
rx(uid(0x15), 0x02, rec(127, 1, 0, F.HDMI_OUT | F.ONEIP_SINK_LOCAL))

seen.backups.clear()
assert run(new.set_amp_volume_backup(True)), 'refused a valid request'
assert last(0x50)[1] == uid(0x13) + bytes([7, 1 << 4, 0, 0]), 'not AMP_VOLUME_BACKUP with VOLUME_BACKUP_ON'
assert new.amp_volume_backup is True and seen.backups == [(new, True)], 'the sent setting was not held'
assert run(new.set_amp_volume_backup(False))
assert last(0x50)[1][16:18] == bytes([7, 0])
assert not run(older.set_amp_volume_backup(True)), 'sent to an amp below 0x39'
assert not run(unit.set_amp_volume_backup(True)), 'sent to a OneIP unit'
assert not sent, 'a refused backup was sent'
print('backup tx   : command 7, flag bit 4, held after the send; refused below 0x39 and off amps')

# ------------------------------------------------------------------ test tone

out0, out1, sub = new.get_by_portnum(8), new.get_by_portnum(9), new.get_by_portnum(16)
assert run(out1.play_amp_test_tone(mx_remote.AmpTestTone.LEFT_NOISE, 10)), 'refused a valid tone'
assert last(0x50)[1] == uid(0x13) + bytes([6, 0, 0, 0, 1, 2, 10, 0]), 'not bay, tone, seconds at 20'
assert run(out0.play_amp_test_tone(mx_remote.AmpTestTone.BOTH_NOISE, 2))
assert last(0x50)[1][20:] == bytes([0, 5, 2, 0])
assert run(out0.play_amp_test_tone(mx_remote.AmpTestTone.LEFT_TONE, 255))
assert last(0x50)[1][20:] == bytes([0, 0, 255, 0])
assert run(out1.stop_amp_test_tone())
assert last(0x50)[1][20:] == bytes([1, 0xFF, 0, 0]), 'not a stop'
for tone, seconds in ((6, 10), (True, 10), (0, 1), (0, 256), (0, True), (0, 2.5)):
    assert not run(out0.play_amp_test_tone(tone, seconds)), (tone, seconds)
assert not run(sub.play_amp_test_tone(0, 10)), 'played on the subwoofer zone'
assert not run(new.get_by_portnum(0).play_amp_test_tone(0, 10)), 'played on an input'
assert not run(older.get_by_portnum(8).play_amp_test_tone(0, 10)), 'played on an amp below 0x39'
assert not run(unit.get_by_portnum(127).play_amp_test_tone(0, 10)), 'played on a OneIP unit'
assert not sent, 'a refused tone was sent'
print('test tone   : command 6, bay, tone, seconds at 20; 0xFF stops; bays 0-7 from 0x39')

print('ALL OK')
