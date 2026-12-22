######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A volume command against the reports that follow it.

A ProAmp8 up to 5.1.12 answers a 0x14 with a 0x12 that carries the new volume
and the mute it had before, and reports the new mute only later; a report built
before the command can arrive seconds after it. So after a command, reports
that disagree with it are held back, the unit is asked for its state once per
burst of commands, and when the guard runs out the latest report is taken,
whatever it says. Outside a guard every report applies at once.
'''

import os, struct, sys, logging, time
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask as F, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.remote import Bay as BayModule
from mx_remote.remote.Bay import VOLUME_ASK_DELAY, VOLUME_REPORT_GUARD

ADDR = ('192.0.2.9', 8812)

class Watching(mx_remote.MxrCallbacks):
    def __init__(self):
        self.volumes = []
    def on_volume_changed(self, bay, volume):
        self.volumes.append((bay.port, volume.volume, volume.muted))

seen = Watching()
mx = mx_remote.Remote(open_connection=False, callbacks=seen)
mx._uid = bytes(range(0x20, 0x30))
sent = []
sending = [True]
mx.transmit = lambda data, to=None: (sent.append(bytes(data)), len(data) if sending[0] else 0)[1]

class Clock:
    now = 1000.0
    def time(self):
        return self.now
clock = Clock()
BayModule.time = clock

def uid(n):
    return bytes([n]) * 16
def nm(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))
def rx(sender, opcode, payload=b''):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = 0x28
    mx.process_frame(time.time(), bytes(frame), ADDR)
def rec(port, mode, num, features):
    unset = 0xFF if (mode == 1) else 0
    return (bytes([port, mode, num, unset, unset]) + nm(f'Bay {port}') + nm(f'Zone {port}') + nm('')
            + struct.pack('<II', 0, int(features)))

AMP = uid(0x40)
rx(AMP, 0x00, struct.pack('<H', 0x39) + nm('PROAMP8') + nm('P8SN00000040') + nm('5.1.12')
              + struct.pack('<I', int(DeviceFeature.VOLUME_CONTROL | DeviceFeature.AUDIO_ROUTING)))
rx(AMP, 0x02, rec(0, 0, 0, F.AUDIO_ANA_IN) + rec(8, 1, 0, F.AUDIO_AMP_OUT) + rec(15, 1, 7, F.AUDIO_AMP_OUT))
amp = mx.get_by_uid(MxrDeviceUid(AMP))
zone, other = amp.get_by_portnum(15), amp.get_by_portnum(8)
assert zone is not None and zone.has_volume_control

def report(port, volume, muted):
    rx(AMP, 0x12, bytes([port, volume, volume, 3 if muted else 0]))
def state(bay=None):
    bay = bay or zone
    return (bay.volume, bay.muted)
def tick(at):
    clock.now = at
    return amp.tick_volume(at)
def commands():
    return [d for d in sent if int.from_bytes(d[20:22], 'little') == 0x14]
def discovers():
    return [d for d in sent if int.from_bytes(d[20:22], 'little') == 0x01]

# ---------------------------------------------- outside a guard
report(15, 30, True)
report(8, 20, False)
assert state() == (30, True) and state(other) == (20, False)
report(15, 31, True)
assert state() == (31, True), 'a report outside a guard was not taken'
print('no guard    : every report applies at once')

# ---------------------------------------------- one command, early report with the old mute
sent.clear(); seen.volumes.clear()
t0 = clock.now = 1000.0
assert zone.mute_set(False)
assert commands()[-1][24 + 16:24 + 21] == struct.pack('<H', 15) + bytes([31, 31, 0]), commands()[-1].hex()
assert state() == (31, False) and seen.volumes == [(15, 31, False)], 'the command was not shown at once'
report(15, 31, True)        # the amp's early report: new volume, old mute
assert state() == (31, False) and len(seen.volumes) == 1, 'the early report undid the command'
report(8, 25, False)
assert state(other) == (25, False), 'another zone\'s report was held back'
assert not tick(t0 + VOLUME_ASK_DELAY - 0.1) and discovers() == [], 'asked before the burst was over'
assert tick(t0 + VOLUME_ASK_DELAY)
assert len(discovers()) == 1 and discovers()[0][24:] == AMP, 'the discover does not name the amp'
assert not tick(t0 + VOLUME_ASK_DELAY + 0.5) and len(discovers()) == 1, 'asked twice'
report(15, 31, False)       # the answer to the discover
assert state() == (31, False)
tick(t0 + VOLUME_REPORT_GUARD)
assert state() == (31, False) and zone._volume_guard is None
print('command     : shown at once, an early report with the old mute held back, the unit asked once')

# ---------------------------------------------- a lost command shows as lost
t0 = clock.now = 2000.0
assert zone.mute_set(True)
assert state() == (31, True)
tick(t0 + VOLUME_ASK_DELAY)
report(15, 31, False)       # the unit's answer: still unmuted
assert state() == (31, True), 'a contradiction was taken before the guard ran out'
tick(t0 + VOLUME_REPORT_GUARD - 0.1)
assert state() == (31, True)
tick(t0 + VOLUME_REPORT_GUARD)
assert state() == (31, False), 'the unit\'s own state was not taken when the guard ran out'
print('lost        : the latest report is taken when the guard runs out, a contradiction included')

# ---------------------------------------------- an earlier contradiction, then agreement
t0 = clock.now = 3000.0
assert zone.mute_set(True)
report(15, 31, False)
report(15, 31, True)
tick(t0 + VOLUME_REPORT_GUARD)
assert state() == (31, True), 'a contradiction that was not the latest report was taken'
print('latest      : only the latest report counts')

# ---------------------------------------------- a burst of commands
sent.clear()
t0 = clock.now = 4000.0
assert zone.mute_set(False)
clock.now = t0 + 0.2
report(15, 31, True)
assert zone.mute_set(True)
clock.now = t0 + 0.4
assert zone.mute_set(False)
assert len(commands()) == 3 and state() == (31, False)
assert not tick(t0 + VOLUME_ASK_DELAY) and discovers() == [], 'asked before the burst\'s last command was a second old'
assert tick(t0 + 0.4 + VOLUME_ASK_DELAY) and len(discovers()) == 1
tick(t0 + 0.4 + VOLUME_REPORT_GUARD - 0.1)
assert zone._volume_guard is not None, 'the guard ran from the burst\'s first command'
tick(t0 + 0.4 + VOLUME_REPORT_GUARD)
assert state() == (31, False), 'a report from before the last command survived it'
print('burst       : the guard and the one ask run from the last command')

# ---------------------------------------------- one ask for several zones
sent.clear()
t0 = clock.now = 5000.0
assert zone.volume_set(35) and other.volume_set(26)
assert tick(t0 + VOLUME_ASK_DELAY) and len(discovers()) == 1, 'one discover per zone'
assert zone._volume_guard.ask_at is None and other._volume_guard.ask_at is None, 'a zone\'s guard was not run'
tick(t0 + VOLUME_REPORT_GUARD)
assert zone._volume_guard is None and other._volume_guard is None, 'a zone\'s guard did not end'
print('device      : one discover for all of its guarded zones')

# ---------------------------------------------- what the command carries
CLIENT = uid(0x41)
rx(CLIENT, 0x00, struct.pack('<H', 0x39) + nm('Other') + nm('P8SN00000041') + nm('1.0')
                 + struct.pack('<I', int(DeviceFeature.MANAGER)))
sent.clear()
report(15, 30, True)
assert zone.volume_set(35)
assert commands()[-1][24 + 18:24 + 21] == bytes([35, 35, 3]), 'a volume did not carry the reported mute'
assert zone.volume_up() and commands()[-1][24 + 18:24 + 21] == bytes([36, 36, 3]), 'a step changed the mute'
tick(clock.now + VOLUME_REPORT_GUARD)
report(15, 30, False)
assert zone.volume_set(20, muted=True)
assert commands()[-1][24 + 18:24 + 21] == bytes([20, 20, 3]), 'the mute asked for was not sent'
tick(clock.now + VOLUME_REPORT_GUARD)
rx(AMP, 0x02, rec(16, 1, 6, F.AUDIO_AMP_OUT))
fresh = amp.get_by_portnum(16)
assert fresh.volume_status is None
assert fresh.volume_set(40)
assert commands()[-1][24 + 18:24 + 21] == bytes([40, 40, 0xFF]), 'a bay with no known state was muted'
rx(CLIENT, 0x14, AMP + struct.pack('<H', 16) + bytes([0xFF, 0xFF, 3]) + bytes(3))   # a mute alone
assert (fresh.volume, fresh.muted) == (40, True), 'a report of the mute the command left open was held back'
report(16, 40, False)
assert (fresh.volume, fresh.muted) == (40, False), 'a report agreeing with every setting the command set was held back'
tick(clock.now + VOLUME_REPORT_GUARD)
rx(AMP, 0x02, rec(18, 1, 5, F.AUDIO_AMP_OUT))
unknown = amp.get_by_portnum(18)
sent.clear()
assert not unknown.mute_set(True) and commands() == [] and unknown.volume_status is None, 'a mute went to a bay with no known volume'
print('command     : the reported mute goes along unless one is asked for, an unknown bay is not muted')

# ---------------------------------------------- the limits
tick(clock.now + VOLUME_REPORT_GUARD)
report(15, 100, False)
sent.clear()
assert zone.volume_up() and zone.volume_set(150)
tick(clock.now + VOLUME_REPORT_GUARD)
report(15, 0, False)
assert zone.volume_down() and zone.volume_set(-5)
assert [d[24 + 18:24 + 21] for d in commands()] == [bytes([100, 100, 0])] * 2 + [bytes([0, 0, 0])] * 2, \
    'a volume past a limit was not sent as the limit'
tick(clock.now + VOLUME_REPORT_GUARD)
print('limits      : a volume past 0 or 100 goes as the limit, a step at a limit included')

# ---------------------------------------------- another client's command
def their_command(volume, muted):
    rx(CLIENT, 0x14, AMP + struct.pack('<H', 15) + bytes([volume, volume, 3 if muted else 0]) + bytes(3))
their_command(44, False)
assert state() == (44, False), 'another client\'s command outside a guard was not shown'
t0 = clock.now = 6000.0
assert zone.mute_set(True)
their_command(44, False)
assert state() == (44, True), 'another client\'s command undid this one during the guard'
tick(t0 + VOLUME_REPORT_GUARD)
assert state() == (44, False), 'another client\'s later command was lost'
print('other       : another client\'s command shows at once, or when this one\'s guard runs out')

# ---------------------------------------------- held reports merge
t0 = clock.now = 6500.0
assert zone.mute_set(True)
report(15, 44, False)                       # held: the unit still unmuted
rx(CLIENT, 0x14, AMP + struct.pack('<H', 15) + bytes([46, 46, 0xFF]) + bytes(3))   # a volume, mute left out
assert state() == (44, True)
tick(t0 + VOLUME_REPORT_GUARD)
assert state() == (46, False), 'a later report leaving the mute out lost the mute an earlier one held'
print('merge       : a held report leaving a setting out keeps an earlier one\'s')

# ---------------------------------------------- Dolby zones follow zone 0
DOLBY = uid(0x42)
rx(DOLBY, 0x00, struct.pack('<H', 0x39) + nm('PROAMP8') + nm('P8SN00000042') + nm('5.1.12')
                + struct.pack('<I', int(DeviceFeature.VOLUME_CONTROL | DeviceFeature.AUDIO_ROUTING)))
rx(DOLBY, 0x02, b''.join(rec(8 + n, 1, n, F.AUDIO_AMP_OUT | F.DOLBY) for n in range(4)))
dolby = mx.get_by_uid(MxrDeviceUid(DOLBY))
z0, z1 = dolby.get_by_portnum(8), dolby.get_by_portnum(9)
assert z0.volume_set(50) and z1.volume == 50, 'a Dolby zone did not follow zone 0'
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
rx(DOLBY, 0x12, bytes([9, 10, 10, 0]))
assert (z0.volume, z1.volume) == (50, 10), 'Dolby zones share one state'
print('dolby       : the zones following zone 0 take its command, each its own copy')

# ---------------------------------------------- a ProAmp8's Dolby zone 0 takes a mute only without a volume
def tail(d):
    return d[24 + 18:24 + 21]
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
rx(DOLBY, 0x12, bytes([8, 50, 50, 0]))
sent.clear()
assert z0.mute_set(True)
assert [tail(d) for d in commands()] == [bytes([0xFF, 0xFF, 3])], [tail(d).hex() for d in commands()]
assert (z0.volume, z0.muted) == (50, True)
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
rx(DOLBY, 0x12, bytes([8, 50, 46, 3]))
assert z0.mute_set(False) and tail(commands()[-1]) == bytes([0xFF, 0xFF, 0])
assert (z0.volume_status._volume_left, z0.volume_status._volume_right, z0.muted) == (50, 46, False), 'a mute alone changed the volumes'
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
sent.clear()
assert z0.volume_set(55, muted=False)
assert [tail(d) for d in commands()] == [bytes([55, 55, 0xFF]), bytes([0xFF, 0xFF, 0])], 'volume first, then the mute alone'
assert (z0.volume, z0.muted) == (55, False)
rx(DOLBY, 0x12, bytes([8, 55, 55, 3]))       # the volume frame's report, with the mute as it was
assert (z0.volume, z0.muted) == (55, False), 'the volume frame\'s report undid the mute'
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
assert (z0.volume, z0.muted) == (55, True)
sent.clear()
assert z0.volume_set(60)
assert [tail(d) for d in commands()] == [bytes([60, 60, 0xFF]), bytes([0xFF, 0xFF, 3])], 'a raise left a muted zone 0 unmuted'
assert (z0.volume, z0.muted) == (60, True)
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
sent.clear()
assert z0.volume_set(60) and z0.volume_set(40)
assert [tail(d) for d in commands()] == [bytes([60, 60, 3]), bytes([40, 40, 3])], 'the same or a lower volume went in parts'
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
rx(DOLBY, 0x12, bytes([8, 40, 40, 0]))
sent.clear()
assert z0.volume_set(45)
assert [tail(d) for d in commands()] == [bytes([45, 45, 0])], 'a raise of an unmuted zone 0 went in parts'
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD)
sent.clear()
levels = [zone.volume]
assert zone.mute_set(True)
assert [tail(d) for d in commands()] == [bytes([v, v, 3]) for v in levels], 'a zone other than a Dolby group\'s zone 0 went in parts'
V2 = uid(0x43)
rx(V2, 0x00, struct.pack('<H', 0x39) + nm('PROAMPv2') + nm('P8SN00000043') + nm('1.0')
             + struct.pack('<I', int(DeviceFeature.VOLUME_CONTROL | DeviceFeature.AUDIO_ROUTING)))
rx(V2, 0x02, rec(8, 1, 0, F.AUDIO_AMP_OUT | F.DOLBY))
rx(V2, 0x12, bytes([8, 20, 20, 0]))
v2 = mx.get_by_uid(MxrDeviceUid(V2)).get_by_portnum(8)
assert v2.mute_set(True) and tail(commands()[-1]) == bytes([20, 20, 3]), 'another model\'s Dolby zone went in parts'
mx.get_by_uid(MxrDeviceUid(V2)).tick_volume(clock.now + VOLUME_REPORT_GUARD)
dolby.tick_volume(clock.now + VOLUME_REPORT_GUARD); tick(clock.now + VOLUME_REPORT_GUARD)
print('dolby mute  : on zone 0 of a ProAmp8\'s Dolby group a mute goes without the volume, after it if one is given')

# ---------------------------------------------- what a ProAmp8 refuses
from mx_remote.Interface import AmpDolbySettings
rx(DOLBY, 0x02, rec(16, 1, 8, F.AUDIO_AMP_OUT))
sub9 = dolby.get_by_portnum(16)
z1._audio_volume = mx_remote.VolumeMuteStatus(10, 10, False, False)
sub9._audio_volume = mx_remote.VolumeMuteStatus(10, 10, False, False)
sent.clear()
assert not z1.volume_set(20) and not z1.mute_set(True), 'a Dolby follower took a command'
assert not sub9.volume_set(20) and not sub9.mute_set(True), 'output 9 took a command'
assert commands() == [] and (z1.volume, z1.muted) == (10, False), 'a refused command was sent or shown'
with mock.patch.object(BayModule.Bay, 'linked_bay', new_callable=mock.PropertyMock, return_value=zone):
    assert not z1.volume_set(20) and not z1.mute_set(True)
assert commands() == [], 'a refused command went to the linked bay'
rx(AMP, 0x02, rec(17, 0, 2, 0))
plain = amp.get_by_portnum(17)
assert not plain.has_volume_control
with mock.patch.object(BayModule.Bay, 'linked_bay', new_callable=mock.PropertyMock, return_value=z1):
    assert not plain.volume_set(20) and not plain.mute_set(True)
assert commands() == [], 'a command through a link reached a bay the ProAmp8 refuses'
standard = AmpDolbySettings()
standard.mode = 0
dolby._dolby_settings = standard
assert z1.mute_set(True) and len(commands()) == 1, 'a bay with a stale DOLBY bit was refused in mode 0'
assert not sub9.mute_set(True) and len(commands()) == 1, 'output 9 took a command in mode 0'
rx(V2, 0x02, rec(9, 1, 1, F.AUDIO_AMP_OUT | F.DOLBY) + rec(16, 1, 8, F.AUDIO_AMP_OUT))
rx(V2, 0x12, bytes([9, 20, 20, 0]))
v2_bays = mx.get_by_uid(MxrDeviceUid(V2))
assert v2.volume_set(30) and v2_bays.get_by_portnum(9).volume_set(30), 'another model\'s Dolby follower was refused'
assert amp.get_by_portnum(16).volume_set(30), 'an output that is not output 9 was refused'
dolby._dolby_settings = None
for d in (dolby, amp, mx.get_by_uid(MxrDeviceUid(V2))):
    d.tick_volume(clock.now + VOLUME_REPORT_GUARD)
tick(clock.now + VOLUME_REPORT_GUARD)
print('refused     : a ProAmp8 refuses its Dolby followers outside mode 0, and output 9, with nothing sent')

# ---------------------------------------------- a command that did not go
report(15, 30, True)
seen.volumes.clear()
sending[0] = False
assert not zone.mute_set(False)
sending[0] = True
assert state() == (30, True) and seen.volumes == [] and zone._volume_guard is None, 'an unsent command was shown'
print('unsent      : a command that did not go changes nothing')

# ---------------------------------------------- the probe loop runs the guards
assert zone.mute_set(False)
report(15, 30, True)
zone._volume_guard.until = 0.0
mx._probe_once()
assert state() == (30, True) and zone._volume_guard is None, 'the probe loop did not end the guard'
print('probe       : the probe loop runs every device\'s volume guards')

# ---------------------------------------------- one discover a pass
tick(clock.now + VOLUME_REPORT_GUARD)
assert zone.mute_set(True)
zone._volume_guard.ask_at, zone._volume_guard.until = 0.0, float("inf")   # the probe loop runs on real time
amp.check_configuration_complete_timeout = lambda: False   # its configuration overdue: a re-ask is due too
mx._discover_timeout = 0.0
sent.clear()
mx._probe_once()
assert len(discovers()) == 1, f'{len(discovers())} discovers to one device in one pass'
print('one ask     : a device asked for its volume is not asked again in the same pass')
print('ALL OK')
