######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''This client as a OneIP unit: a OneIP input, output or both, described to the
mesh as a unit describes itself, taking routes, stream groups, renames,
hiding and mesh membership from the mesh.

The library keeps the unit's state and speaks for it on the wire. Playing a
route, sending the streams, and storing the membership, the names and the
hidden flags are the application's: it hears what the mesh asks through
MxrCallbacks and answers with Remote.set_oneip_unit().'''

from __future__ import annotations
from dataclasses import dataclass, field
from enum import IntEnum
import ipaddress
import logging
import math
import random
import socket
import struct
import time
from typing import TYPE_CHECKING, Any, cast

from ..Interface import BayBase, DeviceRegistry, MxrCallbacks, MxrDeviceUid, OneIPAudioFormat, MeshOperationMessage
from ..proto.Constants import BayStatusMask, DeviceFeature, MeshOperation, MeshOperationFlag
from ..proto.FrameBase import FrameBase
from ..proto.FrameMeshOperation import FrameMeshOperation

if TYPE_CHECKING:
    from ..auth.engine import Engine

_LOGGER = logging.getLogger(__name__)

ONEIP_VIDEO_PORT = 50020
'''The port a OneIP video stream goes to when its port is given as 0.'''
ONEIP_ANC_PORT = 50021
'''The port a OneIP ancillary stream goes to when its port is given as 0.'''
ONEIP_AUDIO_PORT = 50022
'''The port a OneIP audio stream goes to when its port is given as 0.'''

UNIT_INPUT_PORT = 0
'''The port number of the unit's input.'''
UNIT_OUTPUT_PORT = 127
'''The port number of the unit's output.'''

UNIT_SERIAL_MAX = 13
'''The longest serial a OneIP unit client announces.'''
UNIT_NAME_MAX = 15
'''The longest bay name, in characters.'''

UNIT_SOURCES_MAX = 126
'''How many other units the output numbers as sources: 1 to this, 0 being the
unit's own input.'''

UNIT_REPEAT = 45.0
'''The least time between two whole descriptions of the unit, in seconds,
before UNIT_REPEAT_RAND and the mesh's size stretch it.'''
UNIT_REPEAT_RAND = 15.0
'''The random part added to UNIT_REPEAT, in seconds.'''
UNIT_DISCOVER_RAND = 5.0
'''The longest a discover to every device waits for the description, in
seconds, before the mesh's size stretches it.'''
UNIT_DEVICES_PER_STEP = 32
'''Every this many devices known, this one included, multiply the waits.'''

_BAY_RECORD = 61
_STATUS_RECORD = 32
_SIGNAL_RECORD = 112
_CONFIG_SIZE = 256
_MAPPING_PAGE = 88
_NO_PORT = 0xFF
_NO_VIDEO = 0xFFFE
_NO_AUDIO = 0xFFFF
_NO_SIGNAL = 'no signal'
_INPUT_FEATURES = (1 << 1) | (1 << 15)
_OUTPUT_FEATURES = (1 << 0) | (1 << 16)
_OUTPUT_SIGNAL_FLAGS = 0xA000
'''What a routed output's signal report says of its scaler: not scaling.'''
_HIDE_SIZE = 24
_DEPTH_CODES = {8: 1, 10: 2, 12: 3, 16: 4}
_ZERO = bytes(16)
_ALL_ONES = bytes([0xFF]) * 16

@dataclass(frozen=True)
class OneIPUnitStream:
    '''Where one stream goes: a multicast group and port. 0.0.0.0 is no
    stream; port 0 the stream's standard port.'''
    ip: str = '0.0.0.0'
    port: int = 0

    @property
    def present(self) -> bool:
        '''Whether there is a stream.'''
        return (self.ip != '0.0.0.0')

    def port_or(self, standard:int) -> int:
        '''The port the stream goes to, standard when given as 0.'''
        return self.port if (self.port != 0) else standard

@dataclass(frozen=True)
class OneIPUnitVideo:
    '''The video of a signal.'''
    svd: int
    '''CTA-861 video identification code, 0 for a mode the table lacks.'''
    width: int
    height: int
    colour: int
    '''Colour space, 0 to 3.'''
    bpp: int
    '''Bits per colour: 8, 10, 12 or 16.'''
    interlaced: bool = False
    hdr: bool = False

@dataclass(frozen=True)
class OneIPUnitAudio:
    '''The audio of a signal.'''
    sample_rate: int
    channels: int

@dataclass(frozen=True)
class OneIPUnitSignal:
    '''The signal on the unit's input, or the one its output drives.'''
    video: OneIPUnitVideo
    frame_rate: int
    '''Frames per second, rounded up: 60 for 59.94.'''
    non_integer: bool = False
    '''The frame rate is frame_rate * 1000 / 1001.'''
    audio: OneIPUnitAudio|None = None

@dataclass(frozen=True)
class OneIPUnitInput:
    '''The unit's input: its name, the streams it sends, its signal, and
    whether it is hidden.'''
    name: str
    video: OneIPUnitStream = field(default_factory=OneIPUnitStream)
    audio: OneIPUnitStream = field(default_factory=OneIPUnitStream)
    anc: OneIPUnitStream = field(default_factory=OneIPUnitStream)
    signal: OneIPUnitSignal|None = None
    hidden: bool = False

@dataclass(frozen=True)
class OneIPUnitOutput:
    '''The unit's output: its name, its signal, and whether it is hidden.'''
    name: str
    signal: OneIPUnitSignal|None = None
    '''The format the output drives, with the audio and the HDR flag it
    receives. None while it plays nothing; without a route the mesh is told
    of no signal, whatever this holds.'''
    hidden: bool = False

@dataclass(frozen=True)
class OneIPUnit:
    '''What this client is as a OneIP unit: an input, an output, or both.'''
    input: OneIPUnitInput|None = None
    output: OneIPUnitOutput|None = None

@dataclass(frozen=True)
class OneIPUnitStreams:
    '''The streams an output plays, and the unit sending its video: zero when
    no known unit does.'''
    uid: MxrDeviceUid
    video: OneIPUnitStream
    audio: OneIPUnitStream
    anc: OneIPUnitStream

@dataclass(frozen=True)
class OneIPUnitRoute:
    '''What the unit's output plays: the streams, the unit its sound is from
    (zero when no known unit sends it), and the audio format, None for the
    stream's own.'''
    streams: OneIPUnitStreams
    audio_source: MxrDeviceUid
    audio_format: OneIPAudioFormat|None = None

class OneIPStreamsKind(IntEnum):
    '''What the mesh asks of the unit's streams.'''
    USE = 0
    '''Send to the groups the request names.'''
    REGENERATE = 1
    '''Pick new groups.'''
    AUTOMATIC = 2
    '''Hand the groups back to automatic assignment.'''

@dataclass(frozen=True)
class OneIPStreamsRequest:
    '''A request for the unit's input to move its streams. With USE, the
    groups to send to.'''
    kind: OneIPStreamsKind
    video: OneIPUnitStream|None = None
    audio: OneIPUnitStream|None = None
    anc: OneIPUnitStream|None = None

@dataclass(frozen=True)
class MeshMembership:
    '''The mesh controller the unit follows, None for none, and the
    membership token it gave.'''
    controller: MxrDeviceUid|None = None
    token: int = 0

def _ipv4(ip:str) -> ipaddress.IPv4Address|None:
    try:
        return ipaddress.IPv4Address(ip)
    except ValueError:
        return None

def _name_refusal(what:str, name:str) -> str|None:
    if not (1 <= len(name) <= UNIT_NAME_MAX) \
            or any(not ((0x20 <= ord(c) <= 0x7E) or (0xA0 <= ord(c) <= 0xFF)) for c in name):
        return f"the {what} name must be 1 to {UNIT_NAME_MAX} printable Latin-1 characters"
    return None

def _signal_refusal(signal:OneIPUnitSignal|None) -> str|None:
    if (signal is None):
        return None
    video = signal.video
    if (video.width <= 0) or (video.height <= 0) or (signal.frame_rate <= 0):
        return "a signal has a width, a height and a frame rate"
    if not (0 <= video.colour <= 3):
        return "a signal's colour space is 0 to 3"
    if (video.bpp not in _DEPTH_CODES):
        return "a signal has 8, 10, 12 or 16 bits per colour"
    return None

def unit_refusal(unit:OneIPUnit) -> str|None:
    '''Why a unit would be refused, None when it is valid.'''
    if (unit.input is None) and (unit.output is None):
        return "a unit has an input, an output or both"
    if (unit.output is not None):
        if ((why := _name_refusal('output', unit.output.name)) is not None):
            return why
        if ((why := _signal_refusal(unit.output.signal)) is not None):
            return why
    if ((inp := unit.input) is None):
        return None
    if ((why := _name_refusal('input', inp.name)) is not None):
        return why
    streams = ((inp.video, ONEIP_VIDEO_PORT), (inp.audio, ONEIP_AUDIO_PORT), (inp.anc, ONEIP_ANC_PORT))
    for stream, _ in streams:
        if not stream.present:
            continue
        if ((ip := _ipv4(stream.ip)) is None) or not ip.is_multicast:
            return f"stream {stream.ip} is not a multicast group"
        if not (0 <= stream.port <= 0xFFFF):
            return f"stream port {stream.port} is not a port"
    if any(s.present for s, _ in streams) and not (inp.video.present and inp.anc.present):
        return "streams need both a video and an ancillary group"
    taken = [(s.ip, s.port_or(standard)) for s, standard in streams if s.present]
    if (len(set(taken)) != len(taken)):
        return "two streams go to the same group and port"
    return _signal_refusal(inp.signal)

def serial_refusal(serial:str) -> str|None:
    '''Why a OneIP unit client cannot announce serial, None when it can: a
    serial that is empty, too long, or one a unit takes for a client without
    bays or a development unit.'''
    if not (1 <= len(serial) <= UNIT_SERIAL_MAX):
        return f"a OneIP unit's serial is 1 to {UNIT_SERIAL_MAX} characters"
    if serial.startswith('P9SN0000') or serial.startswith('P9SNDEV-'):
        return "a OneIP unit's serial does not start P9SN0000 or P9SNDEV-"
    return None

def _another_unit(uid:MxrDeviceUid|None, own:MxrDeviceUid) -> bool:
    '''Whether uid names a unit other than this one.'''
    return (uid is not None) and (uid.byte_value not in (_ZERO, _ALL_ONES)) and (uid != own)

def _stream_bytes(stream:OneIPUnitStream|None, standard:int|None) -> bytes:
    '''A stream as a record holds it: the group in network order, then the port
    in 32 bits, the standard one for 0 when standard is given.'''
    if (stream is None) or not stream.present:
        return bytes(8)
    port = stream.port_or(standard) if (standard is not None) else stream.port
    return socket.inet_aton(stream.ip) + struct.pack('<I', port)

def _stream_at(payload:bytes, offset:int) -> OneIPUnitStream:
    ip = socket.inet_ntoa(payload[offset:offset + 4])
    return OneIPUnitStream(ip, int.from_bytes(payload[offset + 4:offset + 6], 'little'))

def _text(value:str, size:int) -> bytes:
    '''value in Latin-1, NUL padded to size, its last byte always NUL.'''
    data = value.encode('latin-1', errors='replace')[:size - 1]
    return data + bytes(size - len(data))

def _signal_type(signal:OneIPUnitSignal|None) -> int:
    if (signal is None):
        return 0
    video = signal.video
    return (video.svd & 0xFF) | ((video.colour & 0xF) << 8) | (int(signal.non_integer) << 12) \
        | (_DEPTH_CODES[video.bpp] << 13)

def _signal_text(signal:OneIPUnitSignal|None) -> str:
    return _NO_SIGNAL if (signal is None) else f'{signal.video.width}x{signal.video.height}'

class RemoteUnit:
    '''Remote's part as a OneIP unit. Every method is a no-op, or refused, on a
    client that is not one.'''

    # Provided by Remote.
    remotes:dict[MxrDeviceUid, Any]
    _mesh_controller:MxrDeviceUid|None
    _authority_withheld:bool
    if TYPE_CHECKING:
        @property
        def uid(self) -> MxrDeviceUid: ...
        @property
        def callbacks(self) -> MxrCallbacks: ...
        @property
        def auth(self) -> 'Engine|None': ...
        def tx_hello(self) -> int: ...
        def transmit(self, data:bytes, to:Any=None) -> int: ...
        def get_by_stream_ip(self, ip:str, audio:bool=False) -> BayBase|None: ...
        def _deliver_auth_events(self) -> None: ...

    @property
    def _registry(self) -> DeviceRegistry:
        return cast(DeviceRegistry, self)

    def _unit_init(self, unit:OneIPUnit|None, membership:MeshMembership|None, mesh_device:bool,
                   dedicated_controller:bool, serial:str) -> None:
        '''Take the unit and the membership it restores, raising ValueError for
        what a unit client refuses.'''
        self._unit:OneIPUnit|None = None
        self._unit_route:OneIPUnitRoute|None = None
        self._unit_ports:dict[bytes, int] = {}
        self._unit_token = 0
        self._unit_started = False
        self._unit_repeat = math.inf
        self._unit_due:float|None = None
        self._unit_now = False
        self._unit_signals = False
        self._unit_rebooting = False
        restored = membership if (membership is not None) else MeshMembership()
        if (unit is None):
            if (restored != MeshMembership()):
                raise ValueError("a mesh membership is restored only for a OneIP unit")
            return
        if not mesh_device or dedicated_controller:
            raise ValueError("a OneIP unit is a mesh device, and no dedicated controller")
        if ((why := serial_refusal(serial)) is not None):
            raise ValueError(why)
        if ((why := unit_refusal(unit)) is not None):
            raise ValueError(f"not a OneIP unit: {why}")
        controller = restored.controller
        if (controller is not None) and MxrDeviceUid(controller).empty:
            controller = None
        if (controller is None) and (restored.token != 0):
            raise ValueError("a membership token needs a controller")
        if (controller is not None) and (MxrDeviceUid(controller).byte_value == _ALL_ONES):
            raise ValueError("a mesh membership's controller is a unit's uid")
        if not (0 <= restored.token <= 0xFFFFFFFF):
            raise ValueError("a membership token is 32 bits")
        self._unit = unit
        self._unit_token = restored.token
        self._mesh_controller = None if (controller is None) else MxrDeviceUid(controller)

    # ---- the public part ----

    @property
    def oneip_unit(self) -> OneIPUnit|None:
        '''What this client is as a OneIP unit, None when it is none.'''
        return self._unit

    def set_oneip_unit(self, unit:OneIPUnit) -> bool:
        '''Describe the unit anew: new names, streams, signals or hidden
        flags. The whole description goes out at once when anything changed,
        and nothing when nothing did; before the client starts it is kept for
        the start.

        Refused, returning False, for a client that is no OneIP unit, for an
        invalid unit, and for one gaining or losing its input or output.'''
        if ((current := self._unit) is None):
            _LOGGER.warning("not describing a OneIP unit: this client is none")
            return False
        if ((why := unit_refusal(unit)) is not None):
            _LOGGER.warning(f"not describing the OneIP unit: {why}")
            return False
        if ((unit.input is None) != (current.input is None)) or ((unit.output is None) != (current.output is None)):
            _LOGGER.warning("not describing the OneIP unit: its input and output cannot come or go")
            return False
        if (unit == current):
            return True
        self._unit = unit
        if self._unit_started:
            self._unit_describe()
        return True

    @property
    def oneip_unit_route(self) -> OneIPUnitRoute|None:
        '''What the unit's output plays, None for nothing.'''
        return self._unit_route

    def set_oneip_unit_route(self, route:OneIPUnitRoute|None) -> bool:
        '''Play route on the unit's output, picked here rather than by the mesh:
        the mesh hears it as the unit's own choice. A zero uid or audio source
        is looked up by its stream's group. No callback follows. Refused,
        returning False, for a client with no OneIP output.'''
        if (self._unit is None) or (self._unit.output is None):
            _LOGGER.warning("not routing the OneIP unit's output: this client has none")
            return False
        self._unit_take_route(route, own=True)
        return True

    @property
    def mesh_membership(self) -> MeshMembership:
        '''The mesh controller this client follows and the token it holds.'''
        return MeshMembership(self._mesh_controller, self._unit_token)

    # ---- what Remote calls ----

    def _unit_features(self, features:DeviceFeature) -> DeviceFeature:
        '''What a unit's hello announces in place of a management client's.'''
        unit = self._unit
        if (unit is None):
            return features
        rv = DeviceFeature.CONFIG_INITIALISED
        if (unit.input is not None):
            rv |= DeviceFeature.ONEIP_SOURCE
        if (unit.output is not None):
            rv |= DeviceFeature.ONEIP_SINK | DeviceFeature.VIDEO_ROUTING
        if (self._mesh_controller is not None):
            rv |= DeviceFeature.MESH | DeviceFeature.MESH_MEMBER
        # What the application set, as for any client, and the client's own
        # multicast standing.
        rv |= features & (DeviceFeature.SETUP_COMPLETED | DeviceFeature.OSD_SYNC | DeviceFeature.STATUS_MCAST_FAULT)
        if self._unit_rebooting:
            rv |= DeviceFeature.STATUS_REBOOTING
        return rv

    def _unit_opening(self) -> None:
        '''The client starts again: its hello no longer says it goes away.'''
        self._unit_rebooting = False

    def _unit_start(self) -> None:
        '''The sockets opened: describe the unit after the hello.'''
        if (self._unit is None):
            return
        self._unit_started = True
        self._unit_describe()

    def _unit_moved(self) -> None:
        '''The sockets moved: announce and describe the unit again.'''
        if (self._unit is None) or not self._unit_started:
            return
        self.tx_hello()
        self._unit_describe()

    def _unit_close(self) -> None:
        '''The client stops: the unit's last hello says it goes away.'''
        if (self._unit is None) or not self._unit_started:
            return
        self._unit_started = False
        self._unit_rebooting = True
        self.tx_hello()

    def _unit_discovered(self, target:MxrDeviceUid|None) -> None:
        '''A discover: naming this client, the description goes at once;
        to every device, within a random wait stretched by the mesh's size,
        never later than it was due.'''
        if (self._unit is None) or not self._unit_started:
            return
        if (target is not None):
            self._unit_describe()
            return
        due = time.time() + (random.random() * UNIT_DISCOVER_RAND * self._unit_factor())
        if (self._unit_due is None) or (due < self._unit_due):
            self._unit_due = due

    def _unit_tick(self) -> None:
        '''Once a second: the description when due, else the signals when
        asked.'''
        if (self._unit is None) or not self._unit_started:
            return
        now = time.time()
        if self._unit_now or (now >= self._unit_repeat) or ((self._unit_due is not None) and (now >= self._unit_due)):
            self._unit_describe()
        elif self._unit_signals:
            self._unit_signals = False
            frames = self._unit_status_frames()
            if not self._unit_send(frames):
                self._unit_now = True

    def _unit_on_frame(self, frame:FrameBase) -> None:
        '''What a frame from a known device asks of the unit.'''
        if (self._unit is None):
            return
        opcode = frame.header.opcode
        payload = frame.payload or b''
        sender = frame.remote_id
        if (opcode == 0x31):
            if (len(payload) == 0) or ((len(payload) == 16) and (payload == self.uid.byte_value)):
                self._unit_signals = True
            return
        if (opcode == 0x3B):
            self._unit_mesh_operation(frame, sender)
            return
        if not self._unit_managed(sender) or (len(payload) < 16) or (payload[0:16] != self.uid.byte_value):
            return
        if (opcode == 0x1F):
            self._unit_source_switch(payload)
        elif (opcode == 0x24):
            self._unit_manual_switch(payload)
        elif (opcode == 0x3C):
            self._unit_streams(payload)
        elif (opcode == 0x22):
            self._unit_rename(payload)
        elif (opcode == 0x27):
            self._unit_hide(payload)

    # ---- taking from the mesh ----

    def _unit_managed(self, sender:MxrDeviceUid) -> bool:
        '''Whether a unit takes a command from sender: its controller, or a
        device announcing MANAGER, unless frame authentication withheld the
        frame's authority.'''
        if self._authority_withheld:
            return False
        if (self._mesh_controller is not None) and (sender == self._mesh_controller):
            return True
        device = self.remotes.get(sender)
        return (device is not None) and (device.features is not None) and (DeviceFeature.MANAGER in device.features)

    def _unit_known_streams(self, ip:str, audio:bool) -> tuple[MxrDeviceUid, OneIPUnitStream, OneIPUnitStream, OneIPUnitStream]|None:
        '''The uid and streams of the unit whose first input sends video, or
        audio, to ip: this unit's own input first.'''
        own = self._unit.input if (self._unit is not None) else None
        if (own is not None):
            mine = own.audio if audio else own.video
            if mine.present and (mine.ip == ip):
                return (self.uid,
                        OneIPUnitStream(own.video.ip, own.video.port_or(ONEIP_VIDEO_PORT)) if own.video.present else OneIPUnitStream(),
                        OneIPUnitStream(own.audio.ip, own.audio.port_or(ONEIP_AUDIO_PORT)) if own.audio.present else OneIPUnitStream(),
                        OneIPUnitStream(own.anc.ip, own.anc.port_or(ONEIP_ANC_PORT)) if own.anc.present else OneIPUnitStream())
        bay = self.get_by_stream_ip(ip=ip, audio=audio)
        if (bay is None) or ((sources := bay.oneip_source) is None):
            return None
        def stream(s:Any) -> OneIPUnitStream:
            return OneIPUnitStream(s.ip, s.port) if (s is not None) and (s.ip != '0.0.0.0') else OneIPUnitStream()
        return (bay.device.remote_id, stream(sources.video), stream(sources.audio), stream(sources.anc))

    def _unit_audio_return(self, ip:str) -> OneIPUnitStream|None:
        '''The audio return of a known unit at ip, with its port.'''
        for device in self.remotes.values():
            details = getattr(device, 'oneip_details', None)
            arc = getattr(details, 'arc', None) if (details is not None) else None
            if (arc is not None) and (arc.ip == ip) and (ip != '0.0.0.0'):
                return OneIPUnitStream(arc.ip, arc.port)
        return None

    def _unit_source_switch(self, payload:bytes) -> None:
        '''0x1F: play the unit sending video to one group, and the sound of the
        one sending audio to another.'''
        if (self._unit is None) or (self._unit.output is None) or (len(payload) < 24):
            return
        video_ip = socket.inet_ntoa(payload[16:20])
        audio_ip = socket.inet_ntoa(payload[20:24])
        none = OneIPUnitStream()
        if (video_ip == '0.0.0.0') and (audio_ip == '0.0.0.0'):
            self._unit_take_route(None, own=False)
            return
        zero = MxrDeviceUid(None)
        current = self._unit_route
        if (video_ip != '0.0.0.0'):
            known = self._unit_known_streams(video_ip, audio=False)
            if (known is not None):
                uid, video, vaudio, anc = known
                audio, audio_source = vaudio, (uid if vaudio.present else zero)
            else:
                uid, video, anc = zero, OneIPUnitStream(video_ip, ONEIP_VIDEO_PORT), OneIPUnitStream(video_ip, ONEIP_ANC_PORT)
                audio, audio_source = none, zero
        elif (current is not None):
            uid, video, anc = current.streams.uid, current.streams.video, current.streams.anc
            audio, audio_source = current.streams.audio, current.audio_source
        else:
            uid, video, anc, audio, audio_source = zero, none, none, none, zero
        if (audio_ip != '0.0.0.0'):
            known = self._unit_known_streams(audio_ip, audio=True)
            if (known is not None):
                audio, audio_source = known[2], known[0]
            elif ((arc := self._unit_audio_return(audio_ip)) is not None):
                audio, audio_source = arc, zero
            else:
                audio, audio_source = OneIPUnitStream(audio_ip, ONEIP_AUDIO_PORT), zero
        self._unit_take_route(OneIPUnitRoute(OneIPUnitStreams(uid, video, audio, anc), audio_source, None), own=False)

    def _unit_manual_switch(self, payload:bytes) -> None:
        '''0x24: play the streams the frame names, on their ports as sent.'''
        if (self._unit is None) or (self._unit.output is None) or (len(payload) < 40):
            return
        video, audio, anc = _stream_at(payload, 16), _stream_at(payload, 24), _stream_at(payload, 32)
        if not (video.present or audio.present or anc.present):
            self._unit_take_route(None, own=False)
            return
        fmt = None
        if (len(payload) >= 48) and (payload[44] != 0):
            fmt = OneIPAudioFormat(int.from_bytes(payload[40:44], 'little'), payload[44])
        self._unit_take_route(OneIPUnitRoute(OneIPUnitStreams(MxrDeviceUid(None), video, audio, anc),
                                             MxrDeviceUid(None), fmt), own=False)

    def _unit_take_route(self, route:OneIPUnitRoute|None, own:bool) -> None:
        '''Keep route, a zero uid or audio source looked up by its group, number
        its sources, describe the unit and report the route: to the mesh, and
        to the application unless it picked it.'''
        if (route is not None):
            uid, source = route.streams.uid, route.audio_source
            if uid.empty and route.streams.video.present \
                    and ((known := self._unit_known_streams(route.streams.video.ip, audio=False)) is not None):
                uid = known[0]
            if source.empty and route.streams.audio.present \
                    and ((known := self._unit_known_streams(route.streams.audio.ip, audio=True)) is not None):
                source = known[0]
            route = OneIPUnitRoute(OneIPUnitStreams(uid, route.streams.video, route.streams.audio, route.streams.anc),
                                   source, route.audio_format)
            self._unit_number(route)
        self._unit_route = route
        self._unit_describe(route_report=own)
        if not own:
            self.callbacks.on_oneip_unit_route(route)

    def _unit_number(self, route:OneIPUnitRoute) -> None:
        '''Give the units route plays from a number each, in the order first
        played, restarting the numbering with route once it would run out.'''
        uids = [u.byte_value for u in (route.streams.uid, route.audio_source)
                if not u.empty and (u != self.uid)]
        new = [u for i, u in enumerate(uids) if (u not in self._unit_ports) and (u not in uids[:i])]
        if (len(self._unit_ports) + len(new) > UNIT_SOURCES_MAX):
            self._unit_ports = {}
            new = [u for i, u in enumerate(uids) if (u not in uids[:i])]
        for u in new:
            self._unit_ports[u] = len(self._unit_ports) + 1

    def _unit_port(self, uid:MxrDeviceUid) -> int|None:
        '''The number of the unit uid as a source: 0 for this one, None for none.'''
        if uid.empty:
            return None
        if (uid == self.uid):
            return UNIT_INPUT_PORT
        return self._unit_ports.get(uid.byte_value)

    def _unit_streams(self, payload:bytes) -> None:
        '''0x3C naming a multicast video group: the mesh asks the input to send
        to the groups it names. Already sending there, the description
        confirms it; otherwise the application is asked.'''
        if (self._unit is None) or ((inp := self._unit.input) is None) or (len(payload) < 64):
            return
        ip = _ipv4(socket.inet_ntoa(payload[16:20]))
        if (ip is None) or not ip.is_multicast:
            return
        video, audio, anc = _stream_at(payload, 16), _stream_at(payload, 24), _stream_at(payload, 32)
        def same(have:OneIPUnitStream, want:OneIPUnitStream, standard:int) -> bool:
            if not have.present or not want.present:
                return (have.present == want.present)
            return (have.ip == want.ip) and (have.port_or(standard) == want.port_or(standard))
        if same(inp.video, video, ONEIP_VIDEO_PORT) and same(inp.audio, audio, ONEIP_AUDIO_PORT) \
                and same(inp.anc, anc, ONEIP_ANC_PORT):
            self._unit_describe()
            return
        self.callbacks.on_oneip_unit_streams(OneIPStreamsRequest(OneIPStreamsKind.USE, video, audio, anc))

    def _unit_rename(self, payload:bytes) -> None:
        '''0x22 for the unit's input or output: the application is asked to
        rename it; an empty name asks for the default one.'''
        if (self._unit is None) or (len(payload) < 18):
            return
        port = int.from_bytes(payload[16:18], 'little')
        if not self._unit_has_port(port):
            return
        raw = payload[18:18 + UNIT_NAME_MAX].split(b'\0', 1)[0]
        self.callbacks.on_oneip_unit_name_requested(port, raw.decode('latin-1'))

    def _unit_hide(self, payload:bytes) -> None:
        '''0x27 for the unit's input or output: the application is asked to
        hide or show it.'''
        if (len(payload) < _HIDE_SIZE):
            return
        port = int.from_bytes(payload[16:18], 'little')
        if self._unit_has_port(port):
            self.callbacks.on_oneip_unit_hidden_requested(port, payload[18] != 0)

    def _unit_has_port(self, port:int) -> bool:
        '''Whether port is the unit's input or output.'''
        unit = self._unit
        if (unit is None):
            return False
        return ((port == UNIT_INPUT_PORT) and (unit.input is not None)) \
            or ((port == UNIT_OUTPUT_PORT) and (unit.output is not None))

    # ---- membership ----

    def _unit_mesh_operation(self, frame:FrameBase, sender:MxrDeviceUid) -> None:
        '''0x3B: a request for new streams, or a change to the unit's mesh
        membership.'''
        if self._authority_withheld or not isinstance(frame, FrameMeshOperation):
            return
        if ((message := frame.message) is None):
            return
        own:MxrDeviceUid = self.uid
        op, target, param = message.operation, message.target, message.param
        managed = self._unit_managed(sender)
        controller, token = self._mesh_controller, self._unit_token
        if (op in (MeshOperation.REGENERATE_ADDRESSES, MeshOperation.AUTO_ADDRESSES)):
            if (target == own) and managed:
                kind = OneIPStreamsKind.REGENERATE if (op == MeshOperation.REGENERATE_ADDRESSES) else OneIPStreamsKind.AUTOMATIC
                self.callbacks.on_oneip_unit_streams(OneIPStreamsRequest(kind))
            return
        if (op == MeshOperation.REGISTER):
            if (target != own) or not _another_unit(param, own) or not (managed or (sender == param)):
                return
            keep = (param == controller) and (token != 0) and (sender != param)
            self._unit_follow(param, token if keep else message.token, notify=True)
        elif (op == MeshOperation.UNREGISTER):
            if (target != own) or not (managed or (controller is None)):
                return
            self._unit_follow(None, 0, notify=True)
        elif (op == MeshOperation.REPLACE):
            if not managed:
                return
            if (target == own):
                self._unit_follow(None, 0, notify=True)
            elif (controller is not None) and (target == controller) and _another_unit(param, own):
                self._unit_follow(param, token, notify=True)
        elif (op == MeshOperation.PROMOTE_CONTROLLER):
            if not _another_unit(target, own) or not (managed or (sender == target)):
                return
            if (controller is not None) and self._unit_dedicated_online(controller) \
                    and not self._unit_dedicated(target):
                return
            if (param == own):
                corrective = MeshOperationFlag.PROMOTE_CORRECTIVE in message.flags
                if corrective and (token != 0) and (message.token != 0) and (token != message.token):
                    return
                self._unit_follow(target, token if (corrective and (token != 0)) else message.token, notify=True)
            elif ((target == controller) or (param == controller)) and (controller is not None):
                self._unit_follow(target, token, notify=True)
            elif (controller is None) and not _another_unit(param, own):
                self._unit_follow(target, token, notify=True)

    def _unit_dedicated(self, uid:MxrDeviceUid) -> bool:
        device = self.remotes.get(uid)
        return (device is not None) and device.dedicated_controller

    def _unit_dedicated_online(self, uid:MxrDeviceUid) -> bool:
        device = self.remotes.get(uid)
        return (device is not None) and device.dedicated_controller and device.online

    def _unit_follow(self, controller:MxrDeviceUid|None, token:int, notify:bool) -> None:
        '''Follow controller, None for none, holding token, and tell the mesh,
        frame authentication and, when notify, the application.'''
        old, old_token = self._mesh_controller, self._unit_token
        if (controller is None):
            token = 0
        self._mesh_controller, self._unit_token = controller, token
        if (old == controller) and (old_token == token):
            self._unit_report()
            return
        engine = self.auth
        if (engine is not None):
            engine.set_mesh_controller(_ZERO if (controller is None) else controller.byte_value)
        left = old if (controller is None) else None
        if (left is not None):
            # Before the keys go, so both still go out signed: the old mesh
            # drops plain ones.
            self._unit_send([FrameMeshOperation.construct_message(
                mxr=self._registry, message=MeshOperationMessage.unregister(self.uid, left))])
            self._unit_report()
        elif (old == controller):
            self._unit_report()
        if (left is not None) and (engine is not None):
            engine.left_mesh(time.time())
        if (old != controller):
            self.tx_hello()
            if self._unit_started:
                self._unit_describe()
        self._deliver_auth_events()
        if notify:
            self.callbacks.on_mesh_membership(self.mesh_membership)

    def _unit_set_controller(self, controller:MxrDeviceUid|None) -> None:
        '''Remote.set_mesh_controller() on a unit: follow controller from now
        on, with a fresh token, or none. Its own uid is ignored, and the
        controller it follows already only reports the membership again.'''
        if (controller is not None) and (controller == self.uid):
            return
        if (controller == self._mesh_controller):
            self._unit_report()
            return
        self._unit_follow(controller, 0, notify=False)

    def _unit_report(self) -> None:
        self._unit_send([self._unit_membership_frame()])

    def _unit_membership_frame(self) -> FrameBase|None:
        return FrameMeshOperation.construct_message(mxr=self._registry, message=MeshOperationMessage.report_membership_with_token(
            self._mesh_controller, self._unit_token))

    # ---- describing ----

    def _unit_factor(self) -> int:
        '''How much the mesh's size stretches the waits.'''
        return math.ceil((len(self.remotes) + 1) / UNIT_DEVICES_PER_STEP)

    def _unit_send(self, frames:list[FrameBase|None]) -> bool:
        '''Send frames to every device, True when all of them went out whole.'''
        ok = True
        for frame in frames:
            if (frame is None) or (self.transmit(frame.frame) != len(frame.frame)):
                ok = False
        return ok

    def _unit_describe(self, route_report:bool|None=None) -> None:
        '''Send the whole description, then after a route change the route,
        route_report saying whether the unit picked it; and arm the next
        repeat. A frame that did not go out has it all go again on the next
        tick.

        Sent in one go, so an older description never follows a newer one.'''
        if (self._unit is None):
            return
        frames = self._unit_frames()
        if (route_report is not None) and (self._unit.output is not None):
            frames.append(self._unit_route_frame(route_report))
        ok = self._unit_send(frames)
        self._unit_now = not ok
        self._unit_signals = False
        self._unit_due = None
        self._unit_repeat = time.time() + (UNIT_REPEAT + random.random() * UNIT_REPEAT_RAND) * self._unit_factor()

    def _unit_frames(self) -> list[FrameBase|None]:
        '''The description in the order a unit sends it.'''
        unit = self._unit
        assert unit is not None
        frames:list[FrameBase|None] = [self._unit_base(0x02, self._unit_bays()), self._unit_base(0x26, self._unit_sources())]
        mappings = self._unit_mappings()
        frames += [self._unit_base(0x44, page) for page in mappings]
        frames.append(self._unit_base(0x3C, self._unit_config()))
        if (unit.output is not None):
            route = self._unit_route
            frames.append(self._unit_base(0x20, _ZERO if (route is None) else route.streams.uid.byte_value))
        frames.append(self._unit_membership_frame())
        frames += self._unit_status_frames()
        return frames

    def _unit_status_frames(self) -> list[FrameBase|None]:
        '''The bay status, then each bay's signal.'''
        frames:list[FrameBase|None] = [self._unit_base(0x39, self._unit_status())]
        frames += [self._unit_base(0x31, payload) for payload in self._unit_signal_reports()]
        return frames

    def _unit_base(self, opcode:int, payload:bytes) -> FrameBase|None:
        return FrameBase.construct_base(mxr=self._registry, opcode=opcode, payload=payload)

    def _unit_output_signal(self) -> OneIPUnitSignal|None:
        '''The signal the output reports: none without a route.'''
        if (self._unit is None) or (self._unit.output is None) or (self._unit_route is None):
            return None
        return self._unit.output.signal

    def _unit_input_status(self) -> int:
        '''The input's bay status word.'''
        inp = self._unit.input if (self._unit is not None) else None
        if (inp is None):
            return 0
        rv = BayStatusMask(0)
        if (inp.signal is not None):
            rv |= BayStatusMask.SIGNAL_DETECTED
        if inp.hidden:
            rv |= BayStatusMask.HIDDEN
        return int(rv)

    def _unit_output_status(self) -> int:
        '''The output's bay status word. A controller shows an output's signal
        by HPD_DETECTED and DECODER_DISABLED, not by SIGNAL_DETECTED.'''
        output = self._unit.output if (self._unit is not None) else None
        if (output is None):
            return 0
        rv = BayStatusMask(0)
        if (self._unit_route is None):
            rv |= BayStatusMask.DECODER_DISABLED
        elif (output.signal is not None):
            rv |= BayStatusMask.SIGNAL_DETECTED | BayStatusMask.HPD_DETECTED
        if output.hidden:
            rv |= BayStatusMask.HIDDEN
        return int(rv)

    def _unit_bays(self) -> bytes:
        unit = self._unit
        assert unit is not None
        out = b''
        if ((inp := unit.input) is not None):
            signal = inp.signal
            out += bytes([UNIT_INPUT_PORT, 0, 0, 0, 0]) + _text('Input 1', 16) + _text(inp.name, 16) \
                + _text(_signal_text(signal), 14) + struct.pack('<HII', _signal_type(signal),
                                                                 self._unit_input_status(), _INPUT_FEATURES)
        if ((output := unit.output) is not None):
            video, audio = self._unit_route_ports()
            signal = self._unit_output_signal()
            out += bytes([UNIT_OUTPUT_PORT, 1, 0, _NO_PORT if (video is None) else video,
                          _NO_PORT if (audio is None) else audio]) \
                + _text('Output 1', 16) + _text(output.name, 16) + _text(_signal_text(signal), 14) \
                + struct.pack('<HII', _signal_type(signal), self._unit_output_status(), _OUTPUT_FEATURES)
        return out

    def _unit_route_ports(self) -> tuple[int|None, int|None]:
        '''The numbers of the units the output plays video and sound from.'''
        route = self._unit_route
        if (route is None):
            return (None, None)
        video = self._unit_port(route.streams.uid) if route.streams.video.present else None
        audio = self._unit_port(route.audio_source) if route.streams.audio.present else None
        return (video, audio)

    def _unit_sources(self) -> bytes:
        '''The input's own stream record, nothing without an input.'''
        unit = self._unit
        assert unit is not None
        if ((inp := unit.input) is None):
            return b''
        return self.uid.byte_value + self._unit_own_streams()

    def _unit_own_streams(self) -> bytes:
        inp = self._unit.input if (self._unit is not None) else None
        if (inp is None):
            return bytes(24)
        return _stream_bytes(inp.video, ONEIP_VIDEO_PORT) + _stream_bytes(inp.audio, ONEIP_AUDIO_PORT) \
            + _stream_bytes(inp.anc, ONEIP_ANC_PORT)

    def _unit_mappings(self) -> list[bytes]:
        '''The units the output numbers, in pages.'''
        numbered = sorted(self._unit_ports.items(), key=lambda item: item[1])
        pages = []
        for first in range(0, len(numbered), _MAPPING_PAGE):
            page = numbered[first:first + _MAPPING_PAGE]
            pages.append(struct.pack('<HH', (len(page) << 1) | 1, page[0][1]) + bytes(4) + b''.join(u for u, _ in page))
        return pages

    def _unit_config(self) -> bytes:
        out = bytearray(_CONFIG_SIZE)
        out[0:16] = self.uid.byte_value
        out[16:40] = self._unit_own_streams()
        out[40] = 0xFF
        if ((route := self._unit_route) is not None):
            out[88:96] = _stream_bytes(route.streams.video, None)
            out[96:104] = _stream_bytes(route.streams.audio, None)
            out[104:112] = _stream_bytes(route.streams.anc, None)
            if ((fmt := route.audio_format) is not None):
                out[112:116] = struct.pack('<I', fmt.sample_rate)
                out[116] = fmt.channels & 0xFF
        return bytes(out)

    def _unit_status(self) -> bytes:
        unit = self._unit
        assert unit is not None
        out = b''
        if ((inp := unit.input) is not None):
            signal = inp.signal
            out += struct.pack('<H', UNIT_INPUT_PORT) + _text(_signal_text(signal), 14) \
                + struct.pack('<HHII', _signal_type(signal), 0, self._unit_input_status(), _INPUT_FEATURES) + bytes(4)
        if (unit.output is not None):
            signal = self._unit_output_signal()
            out += struct.pack('<H', UNIT_OUTPUT_PORT) + _text(_signal_text(signal), 14) \
                + struct.pack('<HHII', _signal_type(signal), 0, self._unit_output_status(), _OUTPUT_FEATURES) + bytes(4)
        return out

    def _unit_signal_reports(self) -> list[bytes]:
        unit = self._unit
        assert unit is not None
        reports = []
        if ((inp := unit.input) is not None):
            reports.append(_signal_report(UNIT_INPUT_PORT, inp.signal, self._unit_input_status(), 0))
        if (unit.output is not None):
            reports.append(_signal_report(UNIT_OUTPUT_PORT, self._unit_output_signal(), self._unit_output_status(),
                                          0 if (self._unit_route is None) else _OUTPUT_SIGNAL_FLAGS))
        return reports

    def _unit_route_frame(self, own:bool) -> FrameBase|None:
        '''0x08: what the output plays, by source number.'''
        video, audio = self._unit_route_ports()
        video_port = _NO_VIDEO if (video is None) else video
        audio_port = _NO_AUDIO if (audio is None) else audio
        payload = struct.pack('<HHHBHB', UNIT_OUTPUT_PORT, video_port, video_port, 0, audio_port, int(own))
        return self._unit_base(0x08, payload)

def _signal_report(port:int, signal:OneIPUnitSignal|None, status:int, flags:int) -> bytes:
    '''A bay's 0x31 signal report.'''
    out = bytearray(_SIGNAL_RECORD)
    if (signal is not None):
        video = signal.video
        out[2] = 0x01 | 0x02 | 0x04 | 0x40 | (0x20 if (signal.audio is not None) else 0)
        out[3] = (int(video.interlaced) << 1) | (int(signal.non_integer) << 3) | (int(video.hdr) << 4)
        out[4] = video.bpp
        if ((audio := signal.audio) is not None):
            out[34] = 1
            out[35] = audio.channels & 0xFF
            out[36:40] = struct.pack('<I', audio.sample_rate)
        out[40:43] = bytes([video.svd & 0xFF, video.colour & 0xFF, video.bpp])
        out[48:50] = struct.pack('<H', signal.frame_rate)
        out[58:60] = struct.pack('<H', video.width)
        out[68:70] = struct.pack('<H', video.height)
    out[100:102] = struct.pack('<H', port)
    out[102:106] = struct.pack('<I', status)
    out[106:108] = struct.pack('<H', flags)
    return bytes(out)
