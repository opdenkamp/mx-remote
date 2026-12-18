######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A unit's status report (0x4F), and the commands sent to one unit (0x50).

The report is composed from its declaration, not captured: counters above
0xFFFF so a narrowed read shows, addresses whose four bytes differ so a reversed
one shows, nine temperatures claimed where six fit, and a message that fills its
48 bytes with no terminator.

Commands are asserted in both directions: every refusal sits next to a command
that goes out.
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import DeviceFeature, MxrDeviceUid, UnitNetConfig
from mx_remote.proto.Constants import (OneIPPowerSaveLevel, UnitCommandFlag, UnitCommandKind, UnitFlag,
                                       UnitPowerSave)
from mx_remote.proto.Factory import create_mxr_frame, process_mxr_frame

ADDR = ('192.0.2.9', 8812)
mx = mx_remote.Remote(open_connection=False)
mx._uid = bytes(range(0x20, 0x30))

def uid(n):
    return bytes([n]) * 16

def name(s, sz=16):
    b = s.encode('latin-1')[:sz]
    return b + bytes(sz - len(b))

def frame(sender, opcode, payload, protocol=0x2C):
    out = bytearray(create_mxr_frame(sender, opcode, payload))
    out[2] = protocol
    return bytes(out)

def rx(sender, opcode, payload=b'', protocol=0x2C):
    mx.process_frame(0.0, frame(sender, opcode, payload, protocol), ADDR)

def hello(sender, protocol, features, model='ONEIP'):
    rx(sender, 0x00, struct.pack('<H', protocol) + name(model) + name('P8SN12345678')
                   + name('5.0.0') + struct.pack('<I', int(features)), protocol=protocol)
    return mx.get_by_uid(MxrDeviceUid(sender))

ADDRESSES = bytes([10, 1, 2, 3, 255, 255, 254, 0, 10, 1, 2, 254, 8, 8, 4, 4, 9, 9, 9, 10])
NETWORK = UnitNetConfig('10.1.2.3', '255.255.254.0', '10.1.2.254', '8.8.4.4', '9.9.9.10')

def report():
    flags = UnitFlag.DHCP | UnitFlag.BOOT_COUNT | UnitFlag.FAN_SPEED
    out = (struct.pack('<6I', int(flags), 0x00010203, 0x00020304, 0x00030405, 0x00040506, 0x00050607)
           + ADDRESSES + struct.pack('<H', 0x0A0B) + bytes([55, 3, 17, 9])
           + struct.pack('<6b', 41, -5, 60, 61, 62, 63) + b'm' * 48)
    assert len(out) == 104, len(out)
    return out

UNIT = int(DeviceFeature.ONEIP_SINK)

# ------------------------------------------------------------- status report

# Every field at its own offset.
dev = hello(uid(0x10), 0x2C, UNIT)
rx(uid(0x10), 0x4F, report())
s = dev.unit_status
assert s is not None, 'no unit status was read'
assert UnitFlag.DHCP in s.flags
assert s.uptime == 0x00010203, hex(s.uptime)
assert s.boot_count == 0x00020304, s.boot_count
assert s.reboot_count == 0x00030405
assert (s.encoder_health, s.decoder_health) == (0x00040506, 0x00050607)
assert s.network == NETWORK, s.network
assert s.fan_rpm == 0x0A0B, s.fan_rpm
assert (s.fan_duty, s.status, s.net_revert_s) == (55, 3, 17)
assert s.temperatures == (41, -5, 60, 61, 62, 63), f'nine claimed, six fit: {s.temperatures}'
assert s.status_message == 'm' * 48, s.status_message
print('decode      :', s)

# A count or fan speed the flags do not claim is not reported.
unflagged = bytearray(report())
unflagged[0:4] = struct.pack('<I', int(UnitFlag.DHCP))
rx(uid(0x10), 0x4F, bytes(unflagged))
assert (dev.unit_status.boot_count, dev.unit_status.fan_rpm) == (None, None), dev.unit_status
print('flags       : boot count and fan speed only behind their bits')

# The report grows at the back, so a short one is read as far as it goes and
# what it does not reach reads as zero.
short = hello(uid(0x11), 0x2C, UNIT)
rx(uid(0x11), 0x4F, report()[:44])
s = short.unit_status
assert s.network.dns2 == '9.9.9.10', s.network
assert s.fan_rpm == 0, s.fan_rpm
assert s.temperatures == () and s.status_message == '', s
print('short       : read as far as it goes')

# One byte per power save level behind the message, REDUCED first. Each differs,
# so a read one byte off shows; a 104-byte report predates them.
P = UnitPowerSave
LEVELS = bytes([int(P.SUPPORTED | P.INPUT_WAKE), int(P.SUPPORTED), 0, int(P.SUPPORTED | P.OUTPUT_WAKE)])
rx(uid(0x10), 0x4F, report() + LEVELS)
s = dev.unit_status
assert s.status_message == 'm' * 48, 'the levels ran into the message'
assert s.power_save_level(OneIPPowerSaveLevel.REDUCED) == P.SUPPORTED | P.INPUT_WAKE, s.power_save
assert s.power_save_level(OneIPPowerSaveLevel.LOW) == P.SUPPORTED, s.power_save
assert s.power_save_level(OneIPPowerSaveLevel.OFF) == P(0), s.power_save
assert s.power_save[3] == P.SUPPORTED | P.OUTPUT_WAKE, s.power_save
assert s.power_save_level(OneIPPowerSaveLevel.NONE) == P(0), 'NONE is no level'
rx(uid(0x10), 0x4F, report())
assert dev.unit_status.power_save == (), 'a report predating the levels claimed some'
print('power save  : one byte per level behind the message')

# ------------------------------------------------------------------ commands

sent = []
def call(coro):
    return asyncio.new_event_loop().run_until_complete(coro)

def wire():
    def tx(data, to=None):
        sent.append(data)
        return len(data)
    mx.transmit = tx

def command():
    out = sent.pop()
    assert int.from_bytes(out[20:22], 'little') == 0x50, out[20:22].hex()
    assert out[2] == 0x2C, f'stamped {out[2]:#x}'
    return out[24:]

def refused(coro, why):
    n = len(sent)
    assert call(coro) is False, why
    assert len(sent) == n, f'{why}: refused, but transmitted anyway'

wire()
unit = hello(uid(0x20), 0x2C, UNIT)
assert call(unit.clear_unit_status()) is True
p = command()
assert len(p) == 20, len(p)
assert p[:16] == uid(0x20), 'the frame names another unit'
assert p[16:20] == bytes(4), 'clear status, no flags'

assert call(unit.upgrade_unit_video_processor(force=True)) is True
assert command()[16:18] == bytes([1, 1]), 'upgrade, forced'
assert call(unit.upgrade_unit_video_processor()) is True
assert command()[16:18] == bytes([1, 0]), 'upgrade, not forced'
assert call(unit.confirm_unit_network()) is True
assert command()[16:18] == bytes([3, 0]), 'confirm'

assert call(unit.set_unit_network(NETWORK)) is True
p = command()
assert len(p) == 40, len(p)
assert p[16:18] == bytes([2, 0]), 'a static network'
assert p[20:40] == ADDRESSES, p[20:40].hex()

assert call(unit.set_unit_dhcp()) is True
p = command()
assert len(p) == 40, 'a network change carries its addresses'
assert p[16:18] == bytes([2, 2]), 'DHCP'
assert p[20:40] == bytes(20)
print('send        : each command names its unit, stamped 0x2C')

# A command goes only to a OneIP unit new enough to take it, and a network a
# unit cannot hold is refused before anything is sent.
old = hello(uid(0x21), 0x2B, UNIT)
refused(old.clear_unit_status(), 'a unit below 0x2C')
matrix = hello(uid(0x22), 0x2C, DeviceFeature.VIDEO_ROUTING, model='FF88')
refused(matrix.clear_unit_status(), 'a device that is not a OneIP unit')
good = UnitNetConfig('10.1.2.3', '255.255.255.0')
assert good.is_valid()
for bad in (UnitNetConfig('0.0.0.0', '255.255.255.0'), UnitNetConfig('239.1.2.3', '255.255.255.0'),
            UnitNetConfig('255.255.255.255', '255.255.255.0'), UnitNetConfig('10.1.2.3', '255.0.255.0'),
            UnitNetConfig('10.1.2.3', '0.0.0.0'), UnitNetConfig('10.1.2', '255.255.255.0'),
            UnitNetConfig('10.1.2.3', '255.255.255.0', dns1='dns')):
    assert not bad.is_valid(), bad
    refused(unit.set_unit_network(bad), f'network [{bad}]')
print('refusals    : old units, non-units and networks a unit cannot hold')

# ------------------------------------------------------------------ bay links

HDMI_OUT, HDMI_IN = (1 << 0), (1 << 1)

def bay_rec(port, mode, num, port_name, user_name, features=None, signal='1080p'):
    if (features is None):
        features = HDMI_OUT if mode == 1 else HDMI_IN
    return bytes([port, mode, num, 0, 0]) + name(port_name) + name(user_name) + name(signal) \
        + struct.pack('<I', 0) + struct.pack('<I', features)

def hello_as(sender, protocol, serial, features=UNIT, model='ONEIP'):
    # The header carries the hello's own stamp; the version it announces is in
    # the payload.
    rx(sender, 0x00, struct.pack('<H', protocol) + name(model) + name(serial)
                   + name('5.0.0') + struct.pack('<I', int(features)))
    return mx.get_by_uid(MxrDeviceUid(sender))

def padded(t):
    return t.encode().ljust(17, b'\0')

# A link names the unit's bay by direction and number, and the linked bay by
# its device's serial and its name, each NUL-padded to 17 bytes. Every value
# differs from its neighbours', so a field moved or swapped shows.
lu = hello_as(uid(0x40), 0x38, 'LK0001')
rx(uid(0x40), 0x02, bay_rec(3, 1, 2, 'Output 3', 'Kitchen') + bay_rec(4, 0, 5, 'Input 6', 'Bluray'))
amp = hello_as(uid(0x41), 0x2C, 'AMP0123456789AB', DeviceFeature.MESH, model='PROAMP8')
rx(uid(0x41), 0x02, bay_rec(1, 0, 1, 'Input 1', 'In') + bay_rec(2, 1, 1, 'Output 1', 'Zone'))
out3, in6 = lu.get_by_portnum(3), lu.get_by_portnum(4)
zone, amp_in = amp.get_by_portnum(2), amp.get_by_portnum(1)
assert call(out3.link_bay(zone)) is True
p = command()
assert len(p) == 56, len(p)
assert p[:16] == uid(0x40), 'the unit'
assert p[16:22] == bytes([5, 0, 0, 0, 1, 2]), 'link, an output, bay 2'
assert p[22:39] == padded('AMP0123456789AB') and p[39:56] == padded('Output 1'), p.hex()
assert call(in6.link_bay(amp_in)) is True
p = command()
assert p[20:22] == bytes([0, 5]), 'an input, bay 5'
assert p[39:56] == padded('Input 1')
assert call(out3.unlink_bay()) is True
p = command()
assert len(p) == 56 and p[16:22] == bytes([5, 0, 0, 0, 1, 2])
assert p[22:56] == bytes(34), 'empty names clear the link'

# A link goes only to a device that takes one, and names only what its bay
# report can carry back. Any device from 0x38 takes it, a OneIP unit or not.
oldlu = hello_as(uid(0x42), 0x37, 'LK0002')
rx(uid(0x42), 0x02, bay_rec(1, 1, 1, 'Output 1', 'Old'))
refused(oldlu.get_by_portnum(1).link_bay(zone), 'a device below 0x38')
refused(oldlu.get_by_portnum(1).unlink_bay(), 'unlinking on a device below 0x38')
longs = hello_as(uid(0x43), 0x38, 'LONG0123456789AB')
rx(uid(0x43), 0x02, bay_rec(1, 1, 1, 'Output 1', 'Long'))
refused(out3.link_bay(longs.get_by_portnum(1)), 'a serial of 16 characters')
blank = hello_as(uid(0x44), 0x38, '')
rx(uid(0x44), 0x02, bay_rec(1, 1, 1, 'Output 1', 'Blank'))
refused(out3.link_bay(blank.get_by_portnum(1)), 'no serial')
rx(uid(0x40), 0x02, bay_rec(7, 2, 7, 'Other 7', 'Neither', features=0))
refused(lu.get_by_portnum(7).link_bay(zone), 'a bay that is neither an input nor an output')
member = hello_as(uid(0x45), 0x38, 'PA0001', DeviceFeature.MESH, model='PROAMP8')
rx(uid(0x45), 0x02, bay_rec(1, 1, 1, 'Output 1', 'Amp'))
assert call(member.get_by_portnum(1).link_bay(zone)) is True, 'a member that is not a OneIP unit'
command()
# Names are Latin-1, one byte per character, so a bay report carries 15 of any.
latin = hello_as(uid(0x46), 0x38, 'LT0001')
rx(uid(0x46), 0x02, bay_rec(1, 1, 1, '\u00e9' * 15, 'L\u00e4tin', signal='1080p \u00b0'))
lb = latin.get_by_portnum(1)
assert (lb.bay_name, lb.user_name, lb.signal_type) == ('\u00e9' * 15, 'L\u00e4tin', '1080p \u00b0'), \
    (lb.bay_name, lb.user_name, lb.signal_type)
assert call(out3.link_bay(latin.get_by_portnum(1))) is True, 'a 15-character Latin-1 bay name'
assert command()[39:56] == b'\xe9' * 15 + bytes(2)
print('bay links   : both ends named, from 0x38 on any device, refused where the report cannot carry them')

# A link record shows on its bay as reported, also when it names a device
# outside the mesh, until a record naming no far end clears it.
def link_rec(port, serial, bay_name):
    return bytes([port, 0]) + name(serial) + name(bay_name) + struct.pack('<I', 1)
rx(uid(0x40), 0x03, link_rec(3, 'P8SN1271208', 'Output 1'))
assert out3.linked_bay is None, 'no device has that serial'
assert out3.link_configured, 'an unresolved link was hidden'
assert (out3.link.serial, out3.link.linked_bay_name) == ('P8SN1271208', 'Output 1')
rx(uid(0x40), 0x03, link_rec(3, 'P8SN\u00e9', 'Zone \u00e9'))
assert (out3.link.serial, out3.link.linked_bay_name) == ('P8SN\u00e9', 'Zone \u00e9'), 'Latin-1'
rx(uid(0x40), 0x03, link_rec(3, '', 'Output 1'))
assert not out3.link_configured, 'a record without a serial names no far end'
print('link record : shown as reported, resolved or not')

# The firmware's vectors: mxr_unit_command then mxr_unit_link.
from mx_remote.proto.FrameUnitCommand import FrameUnitCommand
source = hello_as(bytes(range(0x10, 0x20)), 0x38, 'SRC')
link = FrameUnitCommand.construct_link(mx, source, False, 8, 'P8SN1271208', 'Output 1').payload
assert link.hex() == ('101112131415161718191a1b1c1d1e1f0500000000085038534e313237313230380000000000'
                      '004f75747075742031000000000000000000'), link.hex()
unlink = FrameUnitCommand.construct_link(mx, source, True, 0, '', '').payload
assert unlink.hex() == ('101112131415161718191a1b1c1d1e1f05000000010000000000000000000000000000000000'
                        '000000000000000000000000000000000000'), unlink.hex()
print("link vector : the firmware's two LINK payloads")

# A unit says it can be located in bit 16 of its status flags, and that it is
# being located in bit 17.
def report_flags(flags):
    return struct.pack('<I', flags) + report()[4:]
found = hello(uid(0x23), 0x2C, UNIT)
rx(uid(0x23), 0x4F, report_flags(1 << 16))
assert found.unit_status.flags == UnitFlag.LOCATE_SUPPORTED, found.unit_status.flags
rx(uid(0x23), 0x4F, report_flags(1 << 17))
assert found.unit_status.flags == UnitFlag.LOCATE, found.unit_status.flags

# A unit says it was offered a firmware upgrade in bit 18 of its status flags,
# and that it is writing one in bit 19.
rx(uid(0x23), 0x4F, report_flags(1 << 18))
assert found.unit_status.flags == UnitFlag.FIRMWARE_UPGRADE, found.unit_status.flags
rx(uid(0x23), 0x4F, report_flags(1 << 19))
assert found.unit_status.flags == UnitFlag.UPGRADE_INSTALLING, found.unit_status.flags

# A unit is located for 30 s or until stopped, only once it has reported that it
# can be, and the cached status says so at once.
located = hello(uid(0x24), 0x2C, UNIT)
refused(located.locate_unit(timed=True), 'a unit that has not reported its status')
rx(uid(0x24), 0x4F, report_flags(int(UnitFlag.FAN_SPEED)))
refused(located.locate_unit(timed=True), 'a unit that cannot be located')
refused(located.stop_locating_unit(), 'a unit that cannot be located')
rx(uid(0x24), 0x4F, report_flags(int(UnitFlag.LOCATE_SUPPORTED | UnitFlag.FAN_SPEED) | (1 << 30)))
assert call(located.locate_unit(timed=True)) is True
p = command()
assert p[:16] == uid(0x24) and p[16:18] == bytes([4, 0x08]), p.hex()
assert UnitFlag.LOCATE in located.unit_status.flags, 'the cached status was not marked located'
assert call(located.locate_unit()) is True
assert command()[16:18] == bytes([4, 0x04]), 'until stopped'
assert call(located.stop_locating_unit()) is True
assert command()[16:18] == bytes([4, 0x00]), 'stop'
assert located.unit_status.flags == UnitFlag(int(UnitFlag.LOCATE_SUPPORTED | UnitFlag.FAN_SPEED) | (1 << 30)), \
    f'a stop clears the flag and nothing else: {located.unit_status.flags!r}'
print('locate      : timed, until stopped and stop, once the unit says it can be')

# -------------------------------------------------- this client's own report

# This client's own status goes to every device as the 112-byte report a unit
# sends, stamped 0x2C, each field at its own offset, and a peer reads it back
# whole.
from mx_remote import UnitStatus
own = UnitStatus(flags=UnitFlag.FIRMWARE_UPGRADE | UnitFlag.VIDEO_PROCESSOR_UPGRADE | UnitFlag.BOOT_COUNT
                 | UnitFlag.FAN_SPEED,
                 uptime=0x00010203, boot_count=0x00020304, reboot_count=0x00030405,
                 encoder_health=0x00040506, decoder_health=0x00050607, network=NETWORK,
                 fan_rpm=0x0A0B, fan_duty=55, status=3, net_revert_s=17, temperatures=(41, -5),
                 status_message='m' * 48, power_save=tuple(UnitPowerSave(b) for b in (1, 3, 5, 7)))
assert call(mx.send_unit_status(own)) is True
out = sent.pop()
assert out[2] == 0x2C, f'stamped {out[2]:#x}'
assert int.from_bytes(out[20:22], 'little') == 0x4F, out[20:22].hex()
p = out[24:]
assert len(p) == 112, len(p)
assert p[:4] == struct.pack('<I', (1 << 18) | (1 << 15) | (1 << 14) | (1 << 1)), p[:4].hex()
assert p[4:24] == struct.pack('<5I', 0x00010203, 0x00020304, 0x00030405, 0x00040506, 0x00050607), p[4:24].hex()
assert p[24:44] == ADDRESSES, p[24:44].hex()
assert p[44:50] == bytes([0x0B, 0x0A, 55, 3, 17, 2]), p[44:50].hex()
assert p[50:56] == bytes([41, 251, 0, 0, 0, 0]), p[50:56].hex()
assert p[56:104] == b'm' * 48
assert p[104:] == bytes([1, 3, 5, 7, 0, 0, 0, 0]), p[104:].hex()
peer = hello(uid(0x25), 0x2C, UNIT)
rx(uid(0x25), 0x4F, p)
assert peer.unit_status == own, peer.unit_status

# A boot count or fan speed not reported goes out as zero, and levels past the
# four a unit reports stay out of the padding.
assert call(mx.send_unit_status(UnitStatus(power_save=(UnitPowerSave(1),) * 5))) is True
p = sent.pop()[24:]
assert p[8:12] == bytes(4) and p[44:46] == bytes(2), p.hex()
assert p[104:] == bytes([1, 1, 1, 1, 0, 0, 0, 0]), p[104:].hex()

# A status a unit couldn't send is refused before anything is sent.
refused(mx.send_unit_status(UnitStatus(temperatures=(1,) * 7)), 'seven temperatures')
refused(mx.send_unit_status(UnitStatus(status_message='m' * 49)), 'a message over 48 characters')
refused(mx.send_unit_status(UnitStatus(status_message='\u00e9' * 49)), 'a message over 48 characters')
# The message is Latin-1, one byte per character, '?' for any other.
assert call(mx.send_unit_status(UnitStatus(status_message='\u00e9' * 47 + '\u20ac'))) is True
p = sent.pop()[24:]
assert p[56:104] == b'\xe9' * 47 + b'?', p[56:104].hex()
rx(uid(0x25), 0x4F, p)
assert peer.unit_status.status_message == '\u00e9' * 47 + '?', peer.unit_status.status_message
# Every byte received reads as the character of its value, C1 included.
p = p[:56] + b'\x85\x9f\xa0'.ljust(48, b'\0') + p[104:]
rx(uid(0x25), 0x4F, p)
assert peer.unit_status.status_message == '\x85\x9f\xa0', peer.unit_status.status_message
refused(mx.send_unit_status(UnitStatus(status_message='m\0')), 'a message holding a NUL')
assert call(mx.send_unit_status(UnitStatus(temperatures=(1,) * 6))) is True, 'six temperatures fit'
sent.pop()
print('own status  : 112 bytes to every device, read back whole; what cannot fit refused')

# -------------------------------------------------- a command seen on the wire

# Decoded for the log; a command too short to hold its fields carries none.
p = uid(0x30) + bytes([2, int(UnitCommandFlag.DHCP), 0xA5, 0x5A])
f = process_mxr_frame(mx, 0.0, frame(uid(0x20), 0x50, p[:19]), ADDR)
assert f.command is None and f.flags is None, f
f = process_mxr_frame(mx, 0.0, frame(uid(0x20), 0x50, p), ADDR)
assert f.target_uid == MxrDeviceUid(uid(0x30))
assert f.command is UnitCommandKind.NET_CONFIG, f.command
assert f.flags == UnitCommandFlag.DHCP, f.flags
assert f.network is None, 'a command without addresses'
f = process_mxr_frame(mx, 0.0, frame(uid(0x20), 0x50, p + ADDRESSES), ADDR)
assert f.network == NETWORK, f.network
q = bytearray(p + ADDRESSES)
q[16] = int(UnitCommandKind.LINK)
f = process_mxr_frame(mx, 0.0, frame(uid(0x20), 0x50, bytes(q)), ADDR)
assert f.command is UnitCommandKind.LINK and f.network is None, "a link's names read as addresses"
print('decode cmd  :', f)

print('ALL OK')
