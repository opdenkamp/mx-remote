######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The power status of a display while it is switching.

It has the state a command leads to at once. A bay status (0x39, 0x02) with the
old power, or with none while the display is off CEC, does not take it back; time
running out does. A change the unit reports counts at once, except on again just
after a power off command, which a unit may report falsely: that one has to last.
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask as F, BayStatusMask as S, DeviceFeature, MxrDeviceUid, PowerStatus
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
UNIT, LISTER = bytes([0x51]) * 16, bytes([0x52]) * 16
seen, sent = [], []

class Events(mx_remote.MxrCallbacks):
    def on_power_changed(self, bay, power):
        seen.append((bay.device.remote_id.byte_value, power))

mx = mx_remote.Remote(open_connection=False, callbacks=Events())
mx._uid = bytes(range(16))
def transmit(data, to=None):
    sent.append(bytes(data))
    return len(data)
mx.transmit = transmit

def rx(sender, opcode, payload):
    mx.process_frame(0.0, create_mxr_frame(sender, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def status(power, signal=S.HPD_DETECTED | S.SIGNAL_DETECTED):
    '''The unit's bay list. power 0 is a display that is not on CEC.'''
    word = signal | power | (S.CEC_DETECTED if power else 0)
    rx(UNIT, 0x02, bytes([127, 1, 0, 0xFF, 0xFF]) + text('Out') + text('Out') + text('')
       + struct.pack('<II', int(word), int(F.HDMI_OUT | F.ONEIP_SINK_LOCAL)))

def change(power):
    '''A 0x05: the display's power changed.'''
    rx(UNIT, 0x05, struct.pack('<BB', 127, int(power == PowerStatus.ON)))

for n in (UNIT, LISTER):
    rx(n, 0x00, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % n[0]) + text('5.0.0')
       + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
status(S.POWERED_OFF)
own = mx.get_by_uid(MxrDeviceUid(UNIT)).get_by_portnum(127)
# A mesh bay on another unit that stands for the same output.
rx(LISTER, 0x44, struct.pack('<HH', 2 << 1, 127) + bytes(4) + LISTER + UNIT)
mesh = mx.get_by_uid(MxrDeviceUid(LISTER)).get_by_portnum(128)
assert mesh.mesh_owner is own, 'the fixture mesh bay does not stand for the output'

ON, OFF = PowerStatus.ON, PowerStatus.OFF
BIT = {ON: S.POWERED_ON, OFF: S.POWERED_OFF}

def expect(power, transition, changes, why):
    '''Both bays have this power and transition, after these power changes.'''
    for bay in (own, mesh):
        assert (bay.power_status, bay.power_transition) == (power, transition), \
            (why, bay.power_status, bay.power_transition)
        assert not (bay.powered_off if (power == ON) else bay.powered_on), why
        if (transition is not None):
            assert bay.powered_on if (power == ON) else bay.powered_off, why
    got = [p for uid, p in seen if uid == UNIT]
    assert got == changes, (why, got)

def later(seconds):
    '''The probe loop's pass this many seconds on.'''
    own._power_deadline -= seconds
    if (own._power_off_at is not None):
        own._power_off_at -= seconds
    mx._probe_once()

def settled(power):
    '''The display is in this state, and nothing is under way.'''
    change(power)
    status(BIT[power])
    later(100)
    seen.clear()
    expect(power, None, [], 'the fixture')

def command(bay, power, result=True):
    assert asyncio.run(bay.power_on() if (power == ON) else bay.power_off()) is result

# ---- a command shows at once, and once
for bay in (own, mesh):
    for old, new in ((OFF, ON), (ON, OFF)):
        settled(old)
        command(bay, new)
        expect(new, new, [new], 'the command')
        status(BIT[old])
        status(0, signal=0)
        status(0)
        expect(new, new, [new], 'a status from before the display reacted')
        change(new)
        expect(new, None, [new], 'the change')
        status(0, signal=0 if (new == ON) else S.HPD_DETECTED | S.SIGNAL_DETECTED)
        expect(new, None, [new], 'off CEC on its way')
        status(BIT[new])
        expect(new, None, [new], 'the new status')
print('command     : shown at once, one change')

# ---- a display that does not follow
for old, new in ((OFF, ON), (ON, OFF)):
    settled(old)
    command(own, new)
    status(BIT[old])
    later(19)
    expect(new, new, [new], 'too early to give up')
    later(1)
    expect(old, None, [new, old], 'a display that did not follow')
settled(OFF)
mx.transmit = lambda data, to=None: 0
command(own, ON, result=False)
mx.transmit = transmit
expect(OFF, None, [], 'a command that was not sent')
print('no reaction : back to what the unit reports')

# ---- on again after a power off command
def commanded_off(seconds):
    '''A command took the display to standby this many seconds ago.'''
    settled(ON)
    command(own, OFF)
    change(OFF)
    later(seconds)

for seconds in (8, 29):
    for correct in (True, False):
        commanded_off(seconds)
        change(ON)
        later(10)
        status(S.POWERED_ON)
        later(4)
        expect(OFF, None, [OFF], 'on again, not yet for 15 seconds')
        if correct:
            change(OFF)
        later(1)
        expect(OFF if correct else ON, None, [OFF] if correct else [OFF, ON], 'when time is up')
commanded_off(8)
change(ON)
change(OFF)
change(ON)
expect(OFF, None, [OFF], 'falsely on for the second time')
commanded_off(2)
change(ON)
later(15)
change(OFF)
change(ON)
expect(ON, None, [OFF, ON, OFF, ON], 'on again after it was shown once')
commanded_off(30)
change(ON)
expect(ON, None, [OFF, ON], 'on again later than a unit gets wrong')
commanded_off(8)
command(own, OFF)
change(ON)
expect(OFF, None, [OFF], 'a second power off command')
commanded_off(8)
change(ON)
command(own, ON)
expect(ON, ON, [OFF, ON], 'a power on command shows at once')
change(OFF)
expect(ON, ON, [OFF, ON], 'the false report put right')
change(ON)
expect(ON, None, [OFF, ON], 'the display on')
change(OFF)
change(ON)
expect(ON, None, [OFF, ON, OFF, ON], 'a power on command ends the wait')
commanded_off(8)
change(ON)
change(OFF)
later(16)
status(0)
expect(OFF, None, [OFF], 'off CEC after the false report was put right')
commanded_off(1)
command(own, ON)
later(20)
change(ON)
expect(ON, None, [OFF, ON, OFF, ON], 'on after a power on command that ran out of time')
settled(OFF)
command(own, OFF)
change(ON)
expect(ON, None, [ON], 'on, after a command to a display that was off')
settled(OFF)
command(own, ON)
later(19)
command(own, ON)
later(19)
expect(ON, ON, [ON], 'a second command starts the time again')
print('off, then on: shown only if it lasts')

# ---- switched with its own remote control
settled(OFF)
change(ON)
status(0, signal=0)
status(0)
expect(ON, None, [ON], 'off CEC while it starts')
change(OFF)
expect(OFF, None, [ON, OFF], 'a real change counts at once')
settled(ON)
status(0, signal=0)
expect(OFF, None, [OFF], 'no power reported and nothing under way')
settled(OFF)
change(ON)
status(0, signal=0)
later(20)
expect(OFF, None, [ON, OFF], 'still off CEC when time is up')
settled(OFF)
change(ON)
later(19)
status(S.POWERED_ON)
later(1)
status(0, signal=0)
expect(OFF, None, [ON, OFF], 'the same power again gave it more time')
print('own remote  : no jump while it starts, a real change at once')

# ---- commands that follow each other, or change nothing
settled(ON)
command(own, ON)
expect(ON, None, [], 'already on')
change(OFF)
expect(OFF, None, [OFF], 'switched off after it')
settled(ON)
command(own, OFF)
command(own, ON)
expect(ON, ON, [OFF, ON], 'on again before the display went off')
change(OFF)
expect(ON, ON, [OFF, ON], 'the first command taking effect')
change(ON)
expect(ON, None, [OFF, ON], 'the second')
settled(OFF)
told = []
own.register_callback(lambda bay: told.append((bay.power_status, bay.power_transition)))
command(own, ON)
change(ON)
assert told == [(ON, ON), (ON, None)], ('the bay callback', told)
print('in a row    : the last command counts')

print('ALL OK')
