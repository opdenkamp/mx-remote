######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The clip level kept for an amplifier output (0x11).

An amplifier sends a level only when it changes, 0 included, and never again.
So a level stands however long it lasts, and one is dropped when the amplifier
goes offline or may have restarted, since the 0 that ended it may be lost.
'''

import logging, os, struct, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
from datetime import timedelta
import mx_remote
from mx_remote import MxrDeviceUid
from mx_remote.proto.Constants import DeviceFeature
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
AMP = bytes([0x61]) * 16
FIRST, SECOND = 9, 10

seen = []
reports = []
class Events(mx_remote.MxrCallbacks):
    def on_audio_clip(self, bay, clip):
        reports.append((bay.port, clip))
    def on_audio_clip_changed(self, bay, level):
        seen.append((bay.port, level, bay.clip_level))

mx = mx_remote.Remote(open_connection=False, callbacks=Events())
mx._uid = bytes(range(16))
mx.transmit = lambda data, to=None: len(data)

def rx(opcode, payload):
    mx.process_frame(0.0, create_mxr_frame(AMP, opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def hello(features=0, version='5.0.0'):
    rx(0x00, struct.pack('<H', 0x30) + text('Amp') + text('P9SN00000061') + text(version) + struct.pack('<I', int(features)))

def out(port, num):
    return bytes([port, 1, num, 0, 0]) + text(f'Out {num}') + text(f'Out {num}') + text('') + struct.pack('<II', 0, 1)

def clip(port, level):
    rx(0x11, bytes([port, level]))

def took():
    events = seen[:]
    seen.clear()
    return events

hello()
rx(0x02, out(FIRST, 0) + out(SECOND, 1))
amp = mx.get_by_uid(MxrDeviceUid(AMP))
first, second = amp.bays[FIRST], amp.bays[SECOND]
updates = []
first.register_callback(updates.append)
assert (first.clip_level, first.clipping) == (None, False)

for level in (1, 2, 3, 0xFF):
    clip(FIRST, level)
    assert (first.clip_level, first.clipping) == (level, True)
    assert took() == [(FIRST, level, level)]
assert updates == [first] * 4, updates
assert second.clip_level is None, 'the level is of one output'
clip(FIRST, 0xFF)
assert took() == [] and len(updates) == 4, 'the same level again is no change'
clip(FIRST, 0)
assert (first.clip_level, first.clipping) == (0, False)
assert took() == [(FIRST, 0, 0)]
print('level       : kept per output until the next one, 0 ends it')

def clipping():
    clip(FIRST, 2)
    assert first.clipping
    took()

clipping()
mx._probe_once()
hello()
hello(version='5.0.1')
assert first.clipping and took() == [], 'an amplifier that keeps running keeps its level'

amp._last_ping -= timedelta(seconds=amp.offline_window)
mx._probe_once()
assert (first.clip_level, first.clipping) == (None, False)
assert took() == [(FIRST, None, None)], 'and only the output that had a level changed'
reports.clear()
clip(FIRST, 2)
assert reports == [(FIRST, 2)], 'a report from an amplifier already offline is still reported'
assert first.clip_level is None and took() == [], 'but its level is not kept'
print('offline     : dropped, and not taken back until a hello')

hello()
clipping()
amp._last_ping -= timedelta(seconds=amp.offline_window)
hello()
assert first.clip_level is None and took() == [(FIRST, None, None)], 'back before the loop saw it go'

clipping()
hello(DeviceFeature.BOOT_BIT)
assert first.clip_level is None and took() == [(FIRST, None, None)]

clipping()
hello(DeviceFeature.BOOT_BIT | DeviceFeature.STATUS_REBOOTING)
assert first.clip_level is None and took() == [(FIRST, None, None)]
print('restart     : dropped by a hello after silence, a flipped boot bit, a reboot')

print('ALL OK')
