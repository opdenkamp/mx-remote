######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for EDID (Extended Display Identification Data) content.'''

from dataclasses import dataclass
from functools import cached_property
from .FrameBase import FrameBase
from ..Interface import DeviceBase, DeviceRegistry, MxrDeviceUid

EDID_SIZE = 256
EDID_RECORD = 1 + EDID_SIZE
'''One EDID of a reply: the port direction, then the EDID.'''
EDID_REQUEST_SIZE = 17
'''The shortest request: the unit asked, then the port direction.'''

def _direction(output:bool) -> str:
    return "Output" if output else "Input"

@dataclass(frozen=True)
class EdidReport:
    '''An EDID a unit reported: its output's display's, or the one its input
    presents.'''
    output: bool
    edid: bytes

@dataclass(frozen=True)
class EdidRequest:
    '''A request to the unit target for the EDID of its output or input.'''
    target: MxrDeviceUid
    output: bool

class FrameEDID(FrameBase):
    '''A request for a unit's EDID, or the reply carrying one or more. The
    length tells them apart: a payload of EDID_RECORD bytes or more is a reply,
    a shorter one of at least EDID_REQUEST_SIZE a request, and one shorter still
    is neither.'''
    @staticmethod
    def construct_request(mxr:DeviceRegistry, target:DeviceBase, output:bool) -> FrameBase|None:
        '''Build a request for the EDID of target's output or input. A unit
        takes one of exactly EDID_REQUEST_SIZE bytes.'''
        return FrameBase.construct_base(mxr=mxr, target=target, opcode=0x07,
                                        payload=target.remote_id.byte_value + bytes([int(output)]))

    @cached_property
    def records(self) -> list[EdidReport]:
        '''Every whole record of a reply; empty for a request.'''
        payload = self.payload or b''
        return [EdidReport(payload[at] != 0, payload[at + 1:at + EDID_RECORD])
                for at in range(0, len(payload) - EDID_RECORD + 1, EDID_RECORD)]

    @cached_property
    def is_request(self) -> bool:
        '''Whether this asks for an EDID.'''
        return EDID_REQUEST_SIZE <= len(self.payload or b'') < EDID_RECORD

    @cached_property
    def target_uid(self) -> MxrDeviceUid|None:
        '''The unit a request asks, None for a reply.'''
        return self.payload_uuid(0) if self.is_request else None

    @cached_property
    def port(self) -> str|None:
        '''Port direction, "Input" or "Output": the one a request asks for, or
        a reply's first.'''
        if self.is_request:
            return _direction(bool(self.payload_flag(16)))
        return _direction(self.records[0].output) if self.records else None

    def process(self) -> None:
        '''Hand each EDID, or the request, to the device that sent it.'''
        if ((dev := self.remote_device) is None):
            return
        if ((target := self.target_uid) is not None):
            dev.on_mxr_update(EdidRequest(target, bool(self.payload_flag(16))))
        for record in self.records:
            dev.on_mxr_update(record)

    def __str__(self) -> str:
        if self.is_request:
            return f"EDID request to {self.mxr.uid_to_user_string(self.target_uid)}: {self.port}"
        return f"EDID data {', '.join(_direction(r.output) for r in self.records) or None}"
