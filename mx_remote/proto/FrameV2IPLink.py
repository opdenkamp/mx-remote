######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for OneIP remote control link status.'''

from functools import cached_property
from .FrameBase import FrameBase
from ..Uid import MxrDeviceUid

class FrameV2IPLinkStatus(FrameBase):
    '''OneIP remote control link status notification.'''
    @cached_property
    def target_uid(self) -> MxrDeviceUid|None:
        '''The unit at the other end of the link.'''
        return self.payload_uuid(0)

    def process(self) -> None:
        '''Report the link.'''
        if ((dev := self.remote_device) is not None) and ((target := self.target_uid) is not None):
            self.mxr.callbacks.on_oneip_link_changed(dev, target)

    def __str__(self) -> str:
        return f"OneIP remote control link with {self.uid_to_user_string(self.target_uid)}"
