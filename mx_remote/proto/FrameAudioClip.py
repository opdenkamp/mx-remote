######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame reporting the clip level of an amplifier output.'''

from functools import cached_property
from .FrameBase import FrameBase
from ..Interface import BayBase

# mxr_audio_clip_data wire layout:
#   0..1   u8 local_bay   port id of the clipping bay on the sending device
#   1..2   u8 clip        clip level, 0 when clipping ended

class FrameAudioClip(FrameBase):
    '''The clip level of an output of the sending device.

    Sent once for each change of the level and never repeated, so a level
    stands until the next report. Any level but 0 is clipping: what each one
    means is not settled, so none is refused.

    A notification only, emitted by ProAmp8 amplifiers. Nothing in the firmware
    receives it, so a client decoding it is its only consumer. The bay is a port
    on the sending device, not a target.
    '''
    @cached_property
    def bay(self) -> BayBase|None:
        '''Output on the sending device that the level is of.'''
        return self.payload_bay(device=self.remote_device, idx=0)

    @cached_property
    def clip(self) -> int|None:
        '''Clip level, 0 when clipping ended.'''
        return self.payload_u8(1)

    def process(self) -> None:
        '''Report the level, and keep it on the bay while its device is online.'''
        if ((bay := self.bay) is not None) and ((clip := self.clip) is not None):
            # An offline device has no level: the 0 that ends it may never arrive.
            if bay.device.online:
                bay.clip_level = clip # pyright: ignore[reportAttributeAccessIssue]
            self.mxr.callbacks.on_audio_clip(bay, clip)

    def __str__(self) -> str:
        return f"{self.bay} clip level: {self.clip}"
