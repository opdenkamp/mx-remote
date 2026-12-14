######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for routing change requests (MX_SET_ROUTE, opcode 0x09).'''

from functools import cached_property
import struct
from .FrameBase import FrameBase, append_payload_str
from ..Interface import DeviceBase, DeviceRegistry

ROUTE_REQUEST_SIZE = 21
'''The shortest routing request a unit takes, of either opcode.'''
PORT_NOT_ROUTED = 0xFFFE
'''The source port a routing request names to route nothing.'''

class FrameSetRoute(FrameBase):
    '''Routing change request payload: mxr_routing_change_request.

    Wire layout (PACKED; mbay_port_id is uint16_t):
        0..16   mxr_serial   serial      ASCII serial, NUL-padded
        16..18  mbay_port_id sink_bay    output bay to switch
        18..20  mbay_port_id source_bay  source bay to use
        20..21  uint8_t      no_power_on 1 = skip power-on commands

    Same struct as the audio routing request (0x13) with the trailing byte
    added, so the two must agree on their bay widths. A unit takes either only
    at ROUTE_REQUEST_SIZE bytes or more.
    '''
    @staticmethod
    def construct(mxr:DeviceRegistry, target:DeviceBase, sink:int, source:int) -> FrameBase|None:
        '''Build a request for target to route its source port to its sink
        port, PORT_NOT_ROUTED for none. The device is named by its serial: the
        request carries no uid.'''
        payload = bytes(append_payload_str(payload=[], value=target.serial, sz=16))
        payload += struct.pack('<HHB', sink, source, 0)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x09, payload=payload)

    @cached_property
    def serial(self) -> str | None:
        return self.payload_str(0, 16)

    @cached_property
    def sink_bay(self) -> int | None:
        return self.payload_u16(16)

    @cached_property
    def source_bay(self) -> int | None:
        return self.payload_u16(18)

    @cached_property
    def no_power_on(self) -> bool | None:
        return self.payload_bool(20)

    def __str__(self) -> str:
        return f"set route on {self.serial}: sink={self.sink_bay} source={self.source_bay} no_power_on={self.no_power_on}"
