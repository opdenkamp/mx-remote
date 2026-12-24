######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The sources an output can select: BayBase.available_video_sources and
available_audio_sources.

Bays are reported out of port order, and two inputs share a port name. Audio
links are set on the bays, as only where a link leads matters here.
'''

import os, struct, sys, logging
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import BayFeaturesMask as F, BayStatusMask as S, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
mx = mx_remote.Remote(open_connection=False)
mx._uid = bytes(range(16))
mx.transmit = lambda data, to=None: len(data)

def uid(n):
    return bytes([n]) * 16

def rx(n, opcode, payload):
    mx.process_frame(0.0, create_mxr_frame(uid(n), opcode, payload), ADDR)

def text(s):
    return s.encode('ascii').ljust(16, b'\0')

def bay(port, mode, name, features, status=0):
    return bytes([port, mode, port % 16, 0xFF, 0xFF]) + text(name) + text(name) + text('') \
        + struct.pack('<II', int(status), int(features))

def device(n, *bays):
    rx(n, 0x00, struct.pack('<H', 0x30) + text('Unit') + text('P8SN%08d' % n) + text('5.0.0')
       + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
    if bays:
        rx(n, 0x02, b''.join(bays))
    return mx.get_by_uid(MxrDeviceUid(uid(n)))

def ports(sources):
    return [(b.device.remote_id.byte_value[0], b.port) for b in sources]

a = device(1, bay(127, 1, 'Out 1', F.HDMI_OUT), bay(3, 0, 'In', F.HDMI_IN), bay(1, 0, 'In', F.HDMI_IN),
           bay(2, 0, 'Audio', F.AUDIO_DIG_IN), bay(4, 0, 'Hidden', F.HDMI_IN, S.HIDDEN),
           bay(128, 1, 'Out 2', F.HDMI_OUT))
b = device(2, bay(127, 1, 'Out', F.HDMI_OUT), bay(0, 0, 'In', F.HDMI_IN))
a1, a2, b1 = a.get_by_portnum(127), a.get_by_portnum(128), b.get_by_portnum(127)
assert a.get_by_portnum(4).hidden and a.get_by_portnum(2).is_audio, 'the fixture bays are not what they say'

# ---- in port order, both of one name, nothing hidden, audio for sound alone
assert ports(a1.available_video_sources) == [(1, 1), (1, 3)], ports(a1.available_video_sources)
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (1, 3)], ports(a1.available_audio_sources)
assert a.get_by_portnum(1).available_video_sources == [] == a.get_by_portnum(1).available_audio_sources
print('inputs      : in port order, two of one name both there')

# ---- links: what feeds an input goes before it
def link(source, target):
    '''Input source is fed by bay target.'''
    source._audio_endpoint = SimpleNamespace(link=lambda registry: SimpleNamespace(bay=target))
link(a.get_by_portnum(3), b1)
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (2, 0), (1, 3)], ports(a1.available_audio_sources)
assert ports(a1.available_video_sources) == [(1, 1), (1, 3)], 'a link moves only the sound'
link(a.get_by_portnum(3), b.get_by_portnum(0))
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (1, 3)], 'a link to an input adds nothing'
link(a.get_by_portnum(3), None)
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (1, 3)], 'a link to no bay'
link(a.get_by_portnum(3), b1)

# A loop, and a link back through another output of the first device, which
# lists the same inputs again.
link(b.get_by_portnum(0), a1)
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (2, 0), (1, 3)], ports(a1.available_audio_sources)
link(b.get_by_portnum(0), a2)
assert ports(a1.available_audio_sources) == [(1, 1), (1, 2), (1, 3), (2, 0)], ports(a1.available_audio_sources)
print('links       : each source once, also in a loop')

# ---- a mesh input is described by the bay it stands for
owner = device(3, bay(0, 0, 'In', F.AUDIO_DIG_IN))
lister = device(4, bay(127, 1, 'Out', F.HDMI_OUT | F.ONEIP_SINK_LOCAL))
rx(4, 0x44, struct.pack('<HH', (2 << 1) | 1, 1) + bytes(4) + uid(3) + uid(5))
out = lister.get_by_portnum(127)
assert lister.get_by_portnum(1).mesh_owner is owner.get_by_portnum(0) and not lister.get_by_portnum(1).is_audio
assert ports(out.available_video_sources) == [(4, 2)], ports(out.available_video_sources)
assert ports(out.available_audio_sources) == [(4, 1), (4, 2)]
rx(3, 0x02, bay(0, 0, 'In', F.AUDIO_DIG_IN, S.HIDDEN))
assert ports(out.available_audio_sources) == [(4, 2)], 'hidden on the unit it belongs to'
print('mesh inputs : an audio input, or a hidden one, on its own unit')

print('ALL OK')
