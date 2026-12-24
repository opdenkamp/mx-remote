######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for SYS_MONITORING_PULSE (opcode 0x2B).

A controller broadcasts this to tell every unit to check its update server for
new firmware now. Payload is empty.
'''

from .FrameBase import FrameBase
from ..Interface import DeviceRegistry

class FrameMonitoringPulse(FrameBase):
    '''Monitoring pulse: every unit checks its update server for new firmware.'''

    @staticmethod
    def construct(mxr:DeviceRegistry) -> FrameBase|None:
        '''Build the pulse for transmission.'''
        return FrameBase.construct_base(mxr=mxr, opcode=0x2B)

    def process(self) -> None:
        '''Report the pulse.'''
        if ((dev := self.remote_device) is not None):
            self.mxr.callbacks.on_monitoring_pulse(dev)

    def __str__(self) -> str:
        return f"monitoring pulse from {self.remote_device}"
