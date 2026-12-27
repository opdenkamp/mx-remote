######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frames for OneIP audio configuration, routing, and control.'''

from enum import IntEnum
from functools import cached_property
import logging
import struct
from typing import Callable
from ..compat import override

from .FrameHeader import FrameHeader
from .FrameBase import FrameBase
from ..Interface import DeviceBase, DeviceRegistry, MxrDeviceUid, OneIPStreamSource, AudioFeatures, AudioEndpoint, AudioEndpoints, AudioChangeSource, AudioLink, AudioLinks, Aes67Export
from .Constants import Aes67Flag


V2IP_AUDIO_EP_ID_NONE = 0xFF
_AUDIO_CMD_SIZE = 20
_AUDIO_DEV_HEADER_SIZE = 16
_AUDIO_ENTRY_SIZE = 16
_AUDIO_ENTRY_SIZE_LEGACY = 24
'''The entry width of the audio module on released firmware up to 4.4.2, which
sends no links behind its entries.'''
_ENTRIES_AT = 36
_SELECT_INPUT_SIZE = 56
'''The length of a current SELECT_INPUT: the header, two uids and two ids.'''
AUDIO_LAYOUT_SINCE = 0x27
'''The protocol of the earliest firmware known to carry the current audio module
layout; a unit below it that has not reported its endpoints is taken to carry
the older one.'''
AUDIO_REPORT_GUARD = 0.5
'''How long after a command to a unit, in seconds, its features and links
reports are ignored, so one it sent before taking the command cannot undo the
state held for it. An AES67 command holds back features reports only, and not
one that shows what was commanded.'''
_AUDIO_LINKS_HEADER_SIZE = 4
_AUDIO_LINK_SIZE = 20

_LOGGER = logging.getLogger(__name__)

class AudioCommandOpcode(IntEnum):
    '''Opcodes for OneIP audio sub-commands.'''
    UNKNOWN = 0xFFFF
    FEATURES = 0
    MUTE = 1
    TRIGGER = 2
    SELECT_INPUT = 3
    VOLUME = 4
    LINKS = 5
    LOCK = 6
    AES67_EXPORT = 7
    AES67_OFFSET = 8
    AES67_OUTPUT_EXPORT = 9

class AudioEntryType(IntEnum):
    '''Type discriminator for audio configuration entries.'''
    PROCESSOR = 0
    ENDPOINT = 1
    ADDRESS = 2
    ROUTE_IN = 3
    PARENT = 5
    AES67 = 6
    '''The device's AES67 export, on the entry about the device itself.'''
    UNKNOWN = 0xFF

class EndpointStatus:
    '''Mute and trigger status flags for an audio endpoint.'''
    STATUS_TRIGGER = (1 << 7)
    STATUS_MUTE = (1 << 8)

    def __init__(self, value:int) -> None:
        self._value = value

    @property
    def muted(self) -> bool:
        return ((self._value & self.STATUS_MUTE) != 0)

    @property
    def trigger_active(self) -> bool:
        return ((self._value & self.STATUS_TRIGGER) != 0)

    def __str__(self) -> str:
        rv = ""
        if self.muted:
            rv += "[muted]"
        if self.trigger_active:
            rv += "[trigger]"
        if (rv == ""):
            return "[none]"
        return rv

    def __repr__(self) -> str:
        return str(self)

class StreamAddress(OneIPStreamSource):
    '''IP stream address for an audio endpoint.'''
    def __init__(self, data:bytes|None) -> None:
        self.data = data
        if (self.data is None) or (len(self.data) < 6):
            raise Exception("invalid data")

    @property
    @override
    def label(self) -> str:
        return "audio"

    @property
    @override
    def ip(self) -> str:
        return f"{self.data[0]}.{self.data[1]}.{self.data[2]}.{self.data[3]}" # pyright: ignore[reportOptionalSubscript]

    @property
    @override
    def port(self) -> int:
        return self.data[5] << 8 | self.data[4] # pyright: ignore[reportOptionalSubscript]

    def __str__(self) -> str:
        return f"{self.ip}:{self.port}"

    def __repr__(self) -> str:
        return str(self)

class AudioEntry:
    '''Single entry in the audio configuration descriptor.'''
    def __init__(self, frame:FrameBase, idx:int) -> None:
        self._frame = frame
        self._idx = idx

    @cached_property
    def id(self) -> int|None:
        return self._frame.payload_u8(idx=self._idx)

    @cached_property
    def entry_type(self) -> AudioEntryType:
        val = self._frame.payload_u8(idx=(self._idx + 1))
        if (val is None) or (val not in AudioEntryType._value2member_map_):
            return AudioEntryType.UNKNOWN
        return AudioEntryType(value=val)

    @cached_property
    def features(self) -> AudioFeatures|None:
        if (self.entry_type != AudioEntryType.ENDPOINT):
            return None
        val = self._frame.payload_u32(idx=(self._idx + 8))
        if (val is None):
            return None
        return AudioFeatures(value=val)

    @cached_property
    def status(self) -> EndpointStatus|None:
        if (self.entry_type != AudioEntryType.ENDPOINT):
            return None
        val = self._frame.payload_u32(idx=(self._idx + 12))
        if (val is None):
            return None
        return EndpointStatus(value=val)

    @cached_property
    def raw_status(self) -> int|None:
        '''The status word behind an endpoint's features, on the same bits.'''
        if (self.entry_type != AudioEntryType.ENDPOINT):
            return None
        return self._frame.payload_u32(idx=(self._idx + 12))

    @cached_property
    def supported_routes(self) -> int|None:
        if (self.entry_type != AudioEntryType.ROUTE_IN):
            return None
        return self._frame.payload_u32(idx=(self._idx + 8))

    @cached_property
    def active_routes(self) -> int|None:
        if (self.entry_type != AudioEntryType.ROUTE_IN):
            return None
        return self._frame.payload_u32(idx=(self._idx + 12))

    @cached_property
    def parent_id(self) -> int|None:
        if (self.entry_type != AudioEntryType.PARENT):
            return None
        return self._frame.payload_u8(idx=(self._idx + 8))

    @cached_property
    def aes67(self) -> Aes67Export|None:
        '''The export an AES67 entry reports: its flags at 8, the play-out
        offset at 12.'''
        if (self.entry_type != AudioEntryType.AES67):
            return None
        flags = self._frame.payload_u32(idx=(self._idx + 8))
        offset = self._frame.payload_u32(idx=(self._idx + 12))
        if (flags is None) or (offset is None):
            return None
        return Aes67Export(flags=Aes67Flag(flags), offset_us=offset)

    @cached_property
    def stream_address(self) -> StreamAddress|None:
        if (self.entry_type != AudioEntryType.ADDRESS):
            return None
        b = self._frame.payload_bytes(idx=(self._idx + 8))
        if b is None:
            return None
        b = b[0:24]
        return StreamAddress(data=self._frame.payload_bytes(idx=(self._idx + 8)))

    def __str__(self) -> str:
        return f"{self.id}={self.entry_type}"

    def __repr__(self) -> str:
        return str(self)

class AudioEndpointImpl(AudioEndpoint):
    '''Concrete implementation of an audio endpoint with features and routing.'''
    def __init__(self, container:AudioEndpoints, id:int, features:AudioFeatures) -> None:
        AudioEndpoint.__init__(self, container=container)
        self._id = id
        self._features = features
        self._address:OneIPStreamSource|None = None
        self._parent_id:int|None = None
        self._in_routes_supported:int|None = None
        self._in_routes:int|None = None

    @property
    def id(self) -> int:
        return self._id

    @property
    def features(self) -> AudioFeatures:
        return self._features

    @property
    def is_oneip(self) -> bool:
        return self.features.is_oneip_rx or self.features.is_oneip_tx

    @property
    def is_hdmi(self) -> bool:
        return self.features.is_hdmi

    @property
    def is_spdif(self) -> bool:
        return self.features.is_spdif

    @property
    def is_rca(self) -> bool:
        return self.features.is_rca

    @property
    def is_input(self) -> bool:
        return self.features.is_input

    @property
    def is_output(self) -> bool:
        return self.features.is_output

    @property
    def address(self) -> OneIPStreamSource|None:
        return self._address

    @address.setter
    def address(self, address:OneIPStreamSource) -> None:
        self._address = address

    @property
    def parent_id(self) -> int|None:
        return self._parent_id

    @parent_id.setter
    def parent_id(self, parent:int) -> None:
        self._parent_id = parent

    @property
    def inputs_available(self) -> list['AudioEndpoint']:
        rv:list[AudioEndpoint] = []
        if (self.in_routes_supported is not None):
            for id in range(32):
                if (self.in_routes_supported & (1 << id)) != 0:
                    ep = self.container.get(id=id)
                    if (ep is not None):
                        rv.append(ep)
        return rv

    @property
    def input(self) -> 'AudioEndpoint|None':
        if (self.in_routes is None):
            return None
        for id in range(32):
            if (self.in_routes & (1 << id)) != 0:
                return self.container.get(id=id)
        return None

    @property
    def in_routes(self) -> int|None:
        return self._in_routes

    @in_routes.setter
    def in_routes(self, routes:int) -> None:
        self._in_routes = routes

    @property
    def in_routes_supported(self) -> int|None:
        return self._in_routes_supported

    @in_routes_supported.setter
    def in_routes_supported(self, routes:int) -> None:
        self._in_routes_supported = routes

    def __eq__(self, value: object) -> bool:
        if (not isinstance(value, AudioEndpoint) and not isinstance(value, AudioEndpointImpl)):
            return False
        return (self.id == value.id) and (self.features == value.features) and (self.parent_id == value.parent_id)

    def __str__(self) -> str:
        serial = ''
        if (self.bay is not None):
            serial = f'{self.bay.device.serial}-'
        if self.is_oneip:
            address = self.address
            if (address is None):
                address = '<unknown>'
            else:
                address = str(address)
            return f"{serial}{str(self.id)}@{address}"
        return f"{serial}{str(self.id)}[{self.features}]"

    def __repr__(self) -> str:
        return str(self)

class AudioLinkImpl(AudioLink):
    '''Concrete implementation of a link between two audio endpoints.'''
    def __init__(self, frame:FrameBase, idx:int) -> None:
        self._frame = frame
        self._idx = idx

    @cached_property
    def endpoint(self) -> int:
        val = self._frame.payload_u8(idx=self._idx)
        if (val is None):
            return -1
        return val

    @cached_property
    def link_endpoint(self) -> int:
        val = self._frame.payload_u8(idx=self._idx + 1)
        if (val is None):
            return -1
        return val

    @cached_property
    def link_device(self) -> MxrDeviceUid|None:
        return self._frame.payload_uuid(idx=self._idx + 4)

    @cached_property
    def valid(self) -> bool:
        ld = self.link_device
        if (ld is None):
            return False
        return not ld.empty

    def __str__(self) -> str:
        return f'link ep:{self.endpoint}->{self.link_device}:{self.link_endpoint}'

    def __repr__(self) -> str:
        return str(self)

class AudioLinksImpl(AudioLinks):
    '''Collection of audio links parsed from a frame payload.'''
    def __init__(self, data:FrameBase, idx:int=0) -> None:
        self.data = data
        self._idx = idx

    @cached_property
    def nb_links(self) -> int:
        val = self.data.payload_u16(idx=self._idx)
        if (val is None):
            return 0
        return val

    @cached_property
    def complete(self) -> bool:
        '''Whether the block holds every link it counts; a unit takes none from
        one that does not.'''
        return len(self.data.payload or b'') >= (self._idx + _AUDIO_LINKS_HEADER_SIZE + self.nb_links * _AUDIO_LINK_SIZE)

    @property
    @override
    def received(self) -> float|None:
        return self.data.timestamp

    @cached_property
    def entries(self) -> list[AudioLink]:
        rv = []
        for x in range(self.nb_links):
            link = AudioLinkImpl(frame=self.data, idx=(4 + self._idx + (x * 20)))
            if link.valid:
                rv.append(link)
        return rv

    def __str__(self) -> str:
        return str([str(link) for link in self.entries])

    def __repr__(self) -> str:
        return str(self)

class AudioConfig:
    '''Parsed audio configuration containing endpoints and their properties.'''
    def __init__(self, data:FrameBase, stride:int=_AUDIO_ENTRY_SIZE) -> None:
        self.data = data
        self._stride = stride

    @cached_property
    def features(self) -> int|None:
        return self.data.payload_u32(idx=20)

    @cached_property
    def status(self) -> int|None:
        return self.data.payload_u32(idx=24)

    @cached_property
    def nb_endpoints(self) -> int:
        val = self.data.payload_u16(idx=28)
        if (val is None):
            return 0
        return val

    @cached_property
    def entries(self) -> list[AudioEntry]:
        rv = []
        for x in range(self.nb_endpoints):
            rv.append(AudioEntry(frame=self.data, idx=(_ENTRIES_AT + (x * self._stride))))
        return rv

    @cached_property
    def control_address(self) -> StreamAddress|None:
        for entry in self.entries:
            if (entry.entry_type == AudioEntryType.ADDRESS) and (entry.id == 0xFF):
                return entry.stream_address
        return None

    @cached_property
    def aes67(self) -> Aes67Export|None:
        '''The device's AES67 export, from its entry about itself.'''
        for entry in self.entries:
            if (entry.entry_type == AudioEntryType.AES67) and (entry.id == V2IP_AUDIO_EP_ID_NONE):
                return entry.aes67
        return None

    @cached_property
    def endpoints(self) -> AudioEndpoints:
        rv = AudioEndpoints(legacy_layout=((self._stride == _AUDIO_ENTRY_SIZE_LEGACY)
                                           if (self.nb_endpoints > 0) else None),
                            address=self.control_address, received=self.data.timestamp,
                            aes67=self.aes67)
        eps:dict[int,AudioEndpointImpl] = {}

        for entry in self.entries:
            id = entry.id
            if (id is None):
                continue
            if (entry.entry_type == AudioEntryType.ENDPOINT):
                features = entry.features
                if (features is not None):
                    ep = AudioEndpointImpl(id=id, features=features, container=rv)
                    if ((status := entry.raw_status) is not None):
                        ep.status = AudioFeatures(value=status)
                    rv.add(ep)
                    eps[ep.id] = ep
                else:
                    _LOGGER.warning(f'endpoint {id} without features')

        for entry in self.entries:
            id = entry.id
            if (id is None) or (not id in eps):
                continue
            if (entry.entry_type == AudioEntryType.ADDRESS):
                address = entry.stream_address
                if (address is not None):
                    eps[id].address = address
            elif (entry.entry_type == AudioEntryType.PARENT):
                parent = entry.parent_id
                if (parent is not None):
                    eps[id].parent_id = parent
                    parent_ep = rv.get(id=parent)
                    if (parent_ep is not None):
                        parent_ep.add_child(eps[id])
                        eps[id].set_parent(parent_ep)
            elif (entry.entry_type == AudioEntryType.ROUTE_IN):
                routes_supported = entry.supported_routes
                routes = entry.active_routes
                if (routes_supported is not None) and (routes is not None):
                    eps[id].in_routes_supported = routes_supported
                    eps[id].in_routes = routes
        return rv

    def __str__(self) -> str:
        return f"endpoint config: ({len(self.entries)} for {len(self.endpoints.endpoints)} endpoints) {self.endpoints}"

# SELECT_INPUT payload, as construct() below writes it:
#   0..2     u16 sub-opcode
#   2..4     u16 flags, zero on every command
#   4..20    device uid    (the hop this frame is addressed to)
#   20..36   target uid    (the sink, whose endpoint changes source)
#   36..52   source uid
#   52..54   u16 target endpoint id
#   54..56   u16 source endpoint id
#
# Read the route from the body alone. The uid at 4 names whichever device is
# addressed for the hop that carried this frame, which is the sink only when the
# route has one hop - so taking the sink from there mislabels every longer
# route, even though a single-hop command puts the same uid in both.
#
# The firmware struct calls the body's first uid the source and its second the
# target, the reverse of what they hold, so the field names cannot settle the
# orientation either. Nothing on the wire tells a swapped reading from a correct
# one; the test vector is what holds it.

class AudioChangeSourceImpl(AudioChangeSource):
    '''Parsed audio source change request with source and target identifiers.'''
    def __init__(self, data:FrameBase) -> None:
        self.data = data

    @property
    def legacy(self) -> bool:
        '''Whether this is the 8-byte body of the audio module on released
        firmware up to 4.4.2: the sink endpoint and the endpoint to feed it,
        both on the unit the header names.'''
        return len(self.data.payload or b'') < _SELECT_INPUT_SIZE

    @property
    def source_uid(self) -> MxrDeviceUid|None:
        '''Device supplying the audio.'''
        return self.data.payload_uuid(idx=4) if self.legacy else self.data.payload_uuid(idx=36)

    @property
    def target_uid(self) -> MxrDeviceUid|None:
        '''Device whose endpoint is changing source, read from the body.'''
        return self.data.payload_uuid(idx=4) if self.legacy else self.data.payload_uuid(idx=20)

    @property
    def source_id(self) -> int|None:
        '''Endpoint id on the source device.'''
        if self.legacy:
            source = self.data.payload_u32(idx=24)
            return source if ((source is None) or (source <= 0xFFFF)) else None
        return self.data.payload_u16(idx=54)

    @property
    def target_id(self) -> int|None:
        '''Endpoint id on the target device.'''
        return self.data.payload_u16(idx=20) if self.legacy else self.data.payload_u16(idx=52)

    def __str__(self) -> str:
        return f"source change {self.source_uid}:{self.source_id} -> {self.target_uid}:{self.target_id}"

    def __repr__(self) -> str:
        return str(self)

def _audio_param_on(data:FrameBase) -> bool|None:
    '''The value of a mute, trigger or lock command: a u32, on when any bit is
    set, as a unit reads it.'''
    value = data.payload_u32(idx=24)
    return None if (value is None) else (value != 0)

class AudioMute:
    '''Parsed audio mute state for an endpoint.'''
    def __init__(self, data:FrameBase) -> None:
        self.data = data

    @cached_property
    def endpoint(self) -> int|None:
        return self.data.payload_u16(idx=20)

    @cached_property
    def mute(self) -> bool|None:
        return _audio_param_on(self.data)

    def __str__(self) -> str:
        return f"mute endpoint {self.endpoint}: {self.mute}"

class AudioTrigger:
    '''Parsed audio trigger state for an endpoint.'''
    def __init__(self, data:FrameBase) -> None:
        self.data = data

    @cached_property
    def endpoint(self) -> int|None:
        return self.data.payload_u16(idx=20)

    @cached_property
    def trigger(self) -> bool|None:
        return _audio_param_on(self.data)

    def __str__(self) -> str:
        return f"trigger endpoint {self.endpoint}: {self.trigger}"

class AudioVolume:
    '''Parsed audio volume level for an endpoint.'''
    def __init__(self, data:FrameBase) -> None:
        self.data = data

    @cached_property
    def endpoint(self) -> int|None:
        return self.data.payload_u16(idx=20)

    @cached_property
    def volume(self) -> int|None:
        return self.data.payload_u32(idx=24)

    def __str__(self) -> str:
        return f"volume endpoint {self.endpoint}: {self.volume}"


class AudioLock:
    '''Parsed audio source lock state for an endpoint.'''
    def __init__(self, data:FrameBase) -> None:
        self.data = data

    @cached_property
    def endpoint(self) -> int|None:
        return self.data.payload_u16(idx=20)

    @cached_property
    def locked(self) -> bool|None:
        return _audio_param_on(self.data)

    def __str__(self) -> str:
        return f"lock endpoint {self.endpoint}: {self.locked}"

class AudioStreamAddress:
    '''Writable IPv4 + UDP-port pair used in audio endpoint addresses.'''
    __slots__ = ("ip", "port")

    def __init__(self, ip: str = "0.0.0.0", port: int = 0) -> None:
        octets = [int(o) for o in ip.split(".")]
        if len(octets) != 4 or any((o < 0 or o > 255) for o in octets):
            raise ValueError(f"invalid ipv4: {ip!r}")
        if not (0 <= port <= 0xFFFF):
            raise ValueError(f"port out of range: {port}")
        self.ip = ip
        self.port = port

    def pack(self) -> bytes:
        octets = bytes(int(o) for o in self.ip.split("."))
        return octets + struct.pack("<HH", self.port, 0)


class AudioLinkData:
    '''Writable audio link entry.'''
    __slots__ = ("endpoint", "link_endpoint", "link_dev")

    def __init__(self, endpoint: int, link_endpoint: int, link_dev: MxrDeviceUid) -> None:
        self.endpoint = endpoint & 0xFF
        self.link_endpoint = link_endpoint & 0xFF
        self.link_dev = link_dev

    def pack(self) -> bytes:
        return (
            bytes([self.endpoint, self.link_endpoint, 0, 0])
            + self.link_dev.byte_value
        )


class AudioEndpointData:
    '''Writable audio endpoint that serialises to one or more wire entries.'''
    __slots__ = (
        "id", "features", "status", "address",
        "parent_id", "in_routes_supported", "in_routes",
    )

    def __init__(
        self,
        *,
        id: int,
        features: int,
        status: int = 0,
        address: AudioStreamAddress | None = None,
        parent_id: int | None = None,
        in_routes_supported: int | None = None,
        in_routes: int | None = None,
    ) -> None:
        if not (0 <= id <= 0xFF):
            raise ValueError(f"endpoint id out of range: {id}")
        self.id = id
        self.features = features & 0xFFFFFFFF
        self.status = status & 0xFFFFFFFF
        self.address = address
        self.parent_id = parent_id
        self.in_routes_supported = in_routes_supported
        self.in_routes = in_routes

    def entries_needed(self) -> int:
        n = 1
        if self.address is not None and self.address.port != 0:
            n += 1
        if self.parent_id is not None:
            n += 1
        if self.in_routes_supported is not None and self.in_routes is not None:
            n += 1
        return n


class AudioDeviceData:
    '''Writable audio device descriptor that packs to the FEATURES body.'''
    __slots__ = ("features", "status", "control_address", "endpoints", "links")

    def __init__(
        self,
        *,
        features: int = 0,
        status: int = 0,
        control_address: AudioStreamAddress | None = None,
        endpoints: list[AudioEndpointData] | None = None,
        links: list[AudioLinkData] | None = None,
    ) -> None:
        self.features = features & 0xFFFFFFFF
        self.status = status & 0xFFFFFFFF
        self.control_address = control_address
        self.endpoints = endpoints or []
        self.links = links or []


def _pack_audio_entry_endpoint(ep: AudioEndpointData) -> bytes:
    return (
        bytes([ep.id, int(AudioEntryType.ENDPOINT), 0, 0, 0, 0, 0, 0])
        + struct.pack("<II", ep.features, ep.status)
    )


def _pack_audio_entry_address(ep_id: int, address: AudioStreamAddress) -> bytes:
    return (
        bytes([ep_id & 0xFF, int(AudioEntryType.ADDRESS), 0, 0, 0, 0, 0, 0])
        + address.pack()
    )


def _pack_audio_entry_parent(ep_id: int, parent_id: int) -> bytes:
    body = struct.pack("<II", parent_id & 0xFF, 0)
    return bytes([ep_id & 0xFF, int(AudioEntryType.PARENT), 0, 0, 0, 0, 0, 0]) + body


def _pack_audio_entry_route_in(ep_id: int, supported: int, active: int) -> bytes:
    return (
        bytes([ep_id & 0xFF, int(AudioEntryType.ROUTE_IN), 0, 0, 0, 0, 0, 0])
        + struct.pack("<II", supported & 0xFFFFFFFF, active & 0xFFFFFFFF)
    )


def pack_audio_features(dev: AudioDeviceData) -> bytes:
    '''Pack the mxr_v2ip_audio_dev FEATURES body.

    Entry order matches the audio module's own serialiser:
    optional device control address first, then for each endpoint the
    ENDPOINT entry, optional ADDRESS, optional PARENT, optional ROUTE_IN.
    '''
    entries: list[bytes] = []
    if dev.control_address is not None and dev.control_address.port != 0:
        entries.append(_pack_audio_entry_address(V2IP_AUDIO_EP_ID_NONE, dev.control_address))
    for ep in dev.endpoints:
        entries.append(_pack_audio_entry_endpoint(ep))
        if ep.address is not None and ep.address.port != 0:
            entries.append(_pack_audio_entry_address(ep.id, ep.address))
        if ep.parent_id is not None:
            entries.append(_pack_audio_entry_parent(ep.id, ep.parent_id))
        if ep.in_routes_supported is not None and ep.in_routes is not None:
            entries.append(_pack_audio_entry_route_in(ep.id, ep.in_routes_supported, ep.in_routes))

    nb_entries = len(entries)
    header = struct.pack("<IIH", dev.features, dev.status, nb_entries) + b"\x00" * 6
    return header + b"".join(entries)


def pack_audio_links(links: list[AudioLinkData]) -> bytes:
    '''Pack the mxr_v2ip_audio_links body. Empty links list returns an empty bytestring.'''
    if not links:
        return b""
    header = struct.pack("<H", len(links)) + b"\x00\x00"
    return header + b"".join(link.pack() for link in links)


def _audio_cmd_header(opcode: AudioCommandOpcode, target: MxrDeviceUid) -> bytes:
    return struct.pack("<H", int(opcode)) + b"\x00\x00" + target.byte_value


def _pack_audio_param(endpoint_id: int, param: int) -> bytes:
    return struct.pack("<HHI", endpoint_id & 0xFFFF, 0, param & 0xFFFFFFFF)


class FrameV2IPAudio(FrameBase):
    '''OneIP audio frame dispatcher that delegates to sub-type frames based on opcode.'''
    @cached_property
    def _frame(self) -> 'FrameV2IPAudio':
        '''Resolve to the appropriate sub-type frame based on the audio command opcode.'''
        if (self.opcode == AudioCommandOpcode.FEATURES):
            return FrameV2IPAudioConfig(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.MUTE):
            return FrameV2IPAudioMute(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.TRIGGER):
            return FrameV2IPAudioTrigger(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.SELECT_INPUT):
            return FrameV2IPAudioChangeSource(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.LINKS):
            return FrameV2IPAudioLinks(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.VOLUME):
            return FrameV2IPAudioVolume(header=self.header, timestamp=self.timestamp)
        elif (self.opcode == AudioCommandOpcode.LOCK):
            return FrameV2IPAudioLock(header=self.header, timestamp=self.timestamp)
        raise Exception(f"unhandled audio opcode {self.opcode}")

    @cached_property
    def acted_on(self) -> bool:
        '''Whether a unit acts on this frame.

        The header names a unit at 4: for a features or links report the
        sender itself, as a unit reports only its own, and for a command the
        unit that must act, which takes it only from management unless it runs
        released firmware.'''
        if ((sender := self.remote_device) is None) or ((uid := self.uid) is None):
            return False
        if self.opcode in (AudioCommandOpcode.FEATURES, AudioCommandOpcode.LINKS):
            return (uid == sender.remote_id)
        return (self.command_subject(uid) is not None)

    def process(self) -> None:
        '''Dispatch processing to the resolved sub-type frame.'''
        if not self.acted_on:
            return
        # An AES67 command caches nothing: the unit reports its endpoints again
        # once it has acted.
        if self.opcode in (AudioCommandOpcode.AES67_EXPORT, AudioCommandOpcode.AES67_OFFSET,
                           AudioCommandOpcode.AES67_OUTPUT_EXPORT):
            return
        try:
            self._frame.process()
        except Exception as e:
            _LOGGER.warning(e)

    def _report_param(self, report:Callable[[DeviceBase, int, int], None]) -> None:
        '''Hand a command about one endpoint to report, as the unit that must
        act, the endpoint and the value: from a sender it takes one from, and
        only whole.'''
        endpoint, value = self.payload_u16(20), self.payload_u32(24)
        target = self.mxr.get_by_uid(self.uid)
        if (target is not None) and (endpoint is not None) and (value is not None) and self.takes_command(target):
            report(target, endpoint, value)

    @staticmethod
    def construct_select_input(mxr:DeviceRegistry, sink:MxrDeviceUid, sink_ep:AudioEndpoint|int, source:MxrDeviceUid,
                               source_ep:AudioEndpoint|int, legacy:bool=False,
                               addressee:MxrDeviceUid|None=None) -> FrameBase|None:
        '''Build an audio input selection frame for transmission, in the layout
        of released firmware up to 4.4.2 when legacy is set, for addressee to
        act on: the sink unless given.'''
        return FrameV2IPAudioChangeSource.construct(mxr=mxr, sink=sink, sink_ep=sink_ep, source=source,
                                                    source_ep=source_ep, legacy=legacy, addressee=addressee)

    @staticmethod
    def construct_features(
        mxr:DeviceRegistry,
        *,
        own_uid:MxrDeviceUid,
        dev:AudioDeviceData,
    ) -> FrameBase|None:
        '''Build a FEATURES broadcast frame describing this device's audio endpoints.'''
        body = _audio_cmd_header(AudioCommandOpcode.FEATURES, own_uid) + pack_audio_features(dev)
        if dev.links:
            body += pack_audio_links(dev.links)
        return FrameBase.construct_base(mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_mute(mxr:DeviceRegistry, target:MxrDeviceUid, endpoint_id:int, mute:bool) -> FrameBase|None:
        body = _audio_cmd_header(AudioCommandOpcode.MUTE, target) + _pack_audio_param(endpoint_id, 1 if mute else 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_trigger(mxr:DeviceRegistry, target:MxrDeviceUid, endpoint_id:int, trigger:bool) -> FrameBase|None:
        body = _audio_cmd_header(AudioCommandOpcode.TRIGGER, target) + _pack_audio_param(endpoint_id, 1 if trigger else 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_volume(mxr:DeviceRegistry, target:MxrDeviceUid, endpoint_id:int, volume:int) -> FrameBase|None:
        '''Always None. No unit acts on the command: the audio module defines it
        but neither sends nor handles it, and a unit on released firmware reads
        the same sub-opcode as a request to select an output.'''
        return None

    @staticmethod
    def construct_lock(mxr:DeviceRegistry, target:MxrDeviceUid, endpoint_id:int, locked:bool) -> FrameBase|None:
        body = _audio_cmd_header(AudioCommandOpcode.LOCK, target) + _pack_audio_param(endpoint_id, 1 if locked else 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_aes67_export(mxr:DeviceRegistry, target:MxrDeviceUid, export:bool) -> FrameBase|None:
        '''Mark or unmark the target's AES67 flow for export: sub-opcode 7 about
        the device itself.'''
        body = _audio_cmd_header(AudioCommandOpcode.AES67_EXPORT, target) \
            + _pack_audio_param(V2IP_AUDIO_EP_ID_NONE, 1 if export else 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_aes67_output_export(mxr:DeviceRegistry, target:MxrDeviceUid, export:bool) -> FrameBase|None:
        '''Set or clear the mesh controller's export mark on the target's AES67
        flow: sub-opcode 9 about the device itself.'''
        body = _audio_cmd_header(AudioCommandOpcode.AES67_OUTPUT_EXPORT, target) \
            + _pack_audio_param(V2IP_AUDIO_EP_ID_NONE, 1 if export else 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @staticmethod
    def construct_aes67_offset(mxr:DeviceRegistry, target:MxrDeviceUid, offset_us:int) -> FrameBase|None:
        '''Set the play-out offset the target announces for its AES67 flow:
        sub-opcode 8 about the device itself.'''
        body = _audio_cmd_header(AudioCommandOpcode.AES67_OFFSET, target) \
            + _pack_audio_param(V2IP_AUDIO_EP_ID_NONE, offset_us)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x43, payload=body)

    @cached_property
    def opcode(self) -> AudioCommandOpcode:
        val = self.payload_u16(idx=0)
        if (val is None) or (val > AudioCommandOpcode.AES67_OUTPUT_EXPORT.value):
            return AudioCommandOpcode.UNKNOWN
        return AudioCommandOpcode(value=val)

    @cached_property
    def uid(self) -> MxrDeviceUid|None:
        '''The unit the header names: the reporting unit, or the one that must act.'''
        return self.payload_uuid(idx=4)

    def __str__(self) -> str:
        if self.opcode == AudioCommandOpcode.AES67_EXPORT:
            return f"audio AES67 export of {self.uid}: {self.payload_u32(idx=24)}"
        if self.opcode == AudioCommandOpcode.AES67_OFFSET:
            return f"audio AES67 offset of {self.uid}: {self.payload_u32(idx=24)} us"
        if self.opcode == AudioCommandOpcode.AES67_OUTPUT_EXPORT:
            return f"audio AES67 output export of {self.uid}: {self.payload_u32(idx=24)}"
        try:
            return str(self._frame)
        except Exception as e:
            return str(e)
class FrameV2IPAudioConfig(FrameV2IPAudio):
    '''Audio endpoint configuration and features report.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.FEATURES):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def layout(self) -> tuple[int, int|None]|None:
        '''How wide the report's entries are and where a link block behind them
        starts, or None for a report no unit would take.

        The audio module on released firmware up to 4.4.2 sends 24-byte entries
        and no links, under the same stamp. The length alone can read either
        way once links trail the entries, so the current layout is taken
        whenever its own link count accounts for the length, and the older one
        only when the length is exactly its entries.'''
        count = AudioConfig(data=self).nb_endpoints
        length = len(self.payload or b'')
        end = _ENTRIES_AT + (count * _AUDIO_ENTRY_SIZE)
        if (length == end):
            return (_AUDIO_ENTRY_SIZE, None)
        if ((links := self.payload_u16(end)) is not None) \
                and (length == end + _AUDIO_LINKS_HEADER_SIZE + (links * _AUDIO_LINK_SIZE)):
            return (_AUDIO_ENTRY_SIZE, end)
        if (length == _ENTRIES_AT + (count * _AUDIO_ENTRY_SIZE_LEGACY)):
            return (_AUDIO_ENTRY_SIZE_LEGACY, None)
        return None

    @cached_property
    def audio_config(self) -> AudioConfig:
        return AudioConfig(data=self, stride=(self.layout[0] if (self.layout is not None) else _AUDIO_ENTRY_SIZE))

    @cached_property
    def complete(self) -> bool:
        '''Whether the report holds exactly the entries it counts, and the
        links behind them when it carries any; a unit takes nothing else.'''
        return (self.layout is not None)

    @cached_property
    def has_audio_links(self) -> bool:
        return (self.layout is not None) and (self.layout[1] is not None)

    @cached_property
    def audio_links(self) -> AudioLinks|None:
        if (self.layout is not None) and ((at := self.layout[1]) is not None):
            return AudioLinksImpl(data=self, idx=at)
        return None

    @override
    def process(self) -> None:
        '''Update the local device cache with audio endpoint configuration and links.'''
        if (self.remote_device is None) or not self.complete:
            return
        self.remote_device.on_mxr_update(data=self.audio_config.endpoints)
        if self.has_audio_links:
            self.remote_device.on_mxr_update(data=self.audio_links)

    def __str__(self) -> str:
        links = self.audio_links
        links_str = f" links: {links}" if links is not None else ''
        return f"{str(self.remote_device)} audio config: {self.audio_config}{links_str}"

class FrameV2IPAudioChangeSource(FrameV2IPAudio):
    '''Audio input source change notification or command.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.SELECT_INPUT):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def select_input(self) -> AudioChangeSource:
        if (self.opcode == AudioCommandOpcode.SELECT_INPUT):
            return AudioChangeSourceImpl(data=self)
        raise Exception(f"{self.opcode} is not an AudioChangeSource frame")

    @override
    def process(self) -> None:
        '''Hand a command the unit in the header takes to that unit.'''
        if ((target := self.mxr.get_by_uid(self.uid)) is None) or not self.takes_command(target):
            return
        target.on_mxr_update(data=self.select_input)

    @staticmethod
    def construct(mxr:DeviceRegistry, sink:MxrDeviceUid, sink_ep:AudioEndpoint|int, source:MxrDeviceUid,
                  source_ep:AudioEndpoint|int, legacy:bool=False, addressee:MxrDeviceUid|None=None) -> FrameBase|None:
        '''Build an audio source change frame for transmission.

        The body names the route end to end and the header names addressee,
        the unit that must act on this frame: a route through several units
        goes to each of them with the same body.

        legacy builds the 8-byte body the audio module on released firmware up
        to 4.4.2 reads, which names two of the addressee's own endpoints, so it
        is refused for a route reaching it from another unit. Neither layout
        checks the length, so each unit is sent only its own.'''
        if (addressee is None):
            addressee = sink
        sink_id = sink_ep if isinstance(sink_ep, int) else sink_ep.id
        source_id = source_ep if isinstance(source_ep, int) else source_ep.id
        if legacy:
            if (source != addressee) or (sink != addressee):
                return None
            return FrameBase.construct_base(mxr=mxr, opcode=0x43, payload=(
                _audio_cmd_header(AudioCommandOpcode.SELECT_INPUT, addressee) + _pack_audio_param(sink_id, source_id)))
        payload = AudioCommandOpcode.SELECT_INPUT.value.to_bytes(2, 'little') + bytes(2) \
            + addressee.byte_value \
            + sink.byte_value \
            + source.byte_value \
            + sink_id.to_bytes(2, 'little') \
            + source_id.to_bytes(2, 'little')
        return FrameBase.construct_base(mxr=mxr, opcode=0x43, payload=payload)

    def __str__(self) -> str:
        return f"{str(self.remote_device)} audio route: {self.select_input}"

class FrameV2IPAudioLinks(FrameV2IPAudio):
    '''Audio link configuration between endpoints on different devices.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.LINKS):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def audio_links(self) -> AudioLinksImpl:
        '''The link block, behind the command header.'''
        return AudioLinksImpl(data=self, idx=_AUDIO_CMD_SIZE)

    @override
    def process(self) -> None:
        '''Update the local device cache with audio link configuration.'''
        if (self.remote_device is None) or not self.audio_links.complete:
            return
        self.remote_device.on_mxr_update(data=self.audio_links)

    def __str__(self) -> str:
        return f"{str(self.remote_device)} audio links: {self.audio_links}"

class FrameV2IPAudioMute(FrameV2IPAudio):
    '''Audio endpoint mute state notification.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.MUTE):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def param(self) -> AudioMute:
        return AudioMute(data=self)

    @override
    def process(self) -> None:
        '''Report the command. Nothing is cached: the unit reports its endpoints
        again once it has acted.'''
        self._report_param(lambda dev, endpoint, value:
                           self.mxr.callbacks.on_audio_mute_requested(dev, endpoint, bool(self.param.mute)))

    def __str__(self) -> str:
        return f"{str(self.remote_device)} {self.param}"

class FrameV2IPAudioTrigger(FrameV2IPAudio):
    '''Audio endpoint trigger state notification.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.TRIGGER):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def param(self) -> AudioTrigger:
        return AudioTrigger(data=self)

    @override
    def process(self) -> None:
        '''Report the command. Nothing is cached: the unit reports its endpoints
        again once it has acted.'''
        self._report_param(lambda dev, endpoint, value:
                           self.mxr.callbacks.on_audio_trigger_requested(dev, endpoint, bool(self.param.trigger)))

    def __str__(self) -> str:
        return f"{str(self.remote_device)} {self.param}"

class FrameV2IPAudioVolume(FrameV2IPAudio):
    '''Audio endpoint volume level notification.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.VOLUME):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def param(self) -> AudioVolume:
        return AudioVolume(data=self)

    @override
    def process(self) -> None:
        '''Report the command. Nothing is cached: the unit reports its endpoints
        again once it has acted.'''
        self._report_param(lambda dev, endpoint, value:
                           self.mxr.callbacks.on_audio_volume_requested(dev, endpoint, value))

    def __str__(self) -> str:
        return f"{str(self.remote_device)} {self.param}"

class FrameV2IPAudioLock(FrameV2IPAudio):
    '''Audio endpoint source lock command.

    Nothing is cached from it: a device answers a lock by reporting its
    endpoints again, and the status in that report is what is recorded.'''
    def __init__(self, header: FrameHeader, timestamp:float|None=None):
        super().__init__(header, timestamp)
        if (self.opcode != AudioCommandOpcode.LOCK):
            raise Exception(f"invalid opcode {self.opcode}")

    @cached_property
    def param(self) -> AudioLock:
        return AudioLock(data=self)

    @override
    def process(self) -> None:
        self._report_param(lambda dev, endpoint, value:
                           self.mxr.callbacks.on_audio_lock_requested(dev, endpoint, bool(self.param.locked)))

    def __str__(self) -> str:
        return f"{str(self.remote_device)} {self.param}"
