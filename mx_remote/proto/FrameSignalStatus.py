######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for signal status change notifications.'''

from functools import cached_property
from .FrameBase import FrameBase
from ..Interface import BayBase, ConnectStatus, SignalStatus

class FrameSignalStatus(FrameBase):
    ''' signal status changed '''
    @cached_property
    def bay(self)  -> BayBase|None:
        return self.payload_bay(device=self.remote_device, idx=0)

    @cached_property
    def signal(self) -> bool|None:
        '''The flag: a signal on an input. An output's says something else, see
        process().'''
        return self.payload_flag(1)

    @cached_property
    def signal_type(self) -> str|None:
        '''Signal type description.'''
        if len(self) <= 2:
            return None
        return self.payload_str(2)

    def process(self) -> None:
        '''Update the local device cache with the new signal status.

        Matrices up to at least 3.11.19 send this for an input, the text running
        to the end of the frame. A form no release sends ends the text with a
        NUL and a signal type; only there does an output's flag mean anything:
        hot-plug.'''
        if ((bay := self.bay) is None) or ((signal := self.signal) is None):
            return
        if bay.is_output:
            if (0 in (self.payload or b'')[2:]):
                bay.on_mxr_update(ConnectStatus.CONNECTED if signal else ConnectStatus.DISCONNECTED)
            bay.on_mxr_update(SignalStatus(detected=None, description=self.signal_type))
            return
        bay.on_mxr_update(SignalStatus(detected=signal, description=self.signal_type))

    def __str__(self) -> str:
        return f"signal status {str(self.bay)} - detected={self.signal} type={self.signal_type}"
