######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for amplifier Dolby audio settings.'''

from .FrameBase import FrameBase
from .FrameHeader import FrameHeader
from ..Interface import DeviceBase, DeviceRegistry, AmpDolbySettings
from .FrameUnitCommand import AMP_UNIT_PROTOCOL
from ..Uid import MxrDeviceUid
import logging

_LOGGER = logging.getLogger(__name__)

AMP_DOLBY_MODE_MAX = 2
'''The highest Dolby mode an amplifier takes: 0 standard, 1 three-zone Dolby,
2 four-zone Dolby. The amplifier applies any mode it is sent unchecked.'''

class FrameAmpDolbySettings(FrameBase):
    '''Amplifier Dolby audio processing settings.'''
    @staticmethod
    def construct(mxr:DeviceRegistry, target:DeviceBase, mode:int, pcm_upmix:bool) -> FrameBase|None:
        '''Build a request for the amplifier target to take mode and PCM
        up-mix, which it applies together.

        Wire layout (mxr_amp_dolby_settings, ALIGN(8)):
            0..16   target uid
            16      mode
            17      flags: bit 0 PCM up-mix, the only bit the amplifier reads
            18..24  padding'''
        payload = target.remote_id.byte_value + bytes([mode, int(pcm_upmix)]) + bytes(6)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=0x3E, payload=payload)

    @property
    def target_device(self) -> DeviceBase|None:
        '''Target device for the Dolby settings.'''
        if (self.target_uid is None) or self.target_uid.empty:
            return self.mxr.get_by_uid(self.header.remote_id)
        return self.mxr.get_by_uid(self.target_uid)

    @property
    def target_uid(self) -> MxrDeviceUid|None:
        '''UID of the target device.'''
        return self.payload_uuid(0)

    @property
    def dolby_mode(self) -> int|None:
        '''Active Dolby processing mode.'''
        return self.payload_u8(16)

    @property
    def pcm_upmix(self) -> bool|None:
        '''Whether PCM upmix is enabled.'''
        payload = self.payload_u8(17)
        if payload is None:
            return None
        return ((payload & 0x1) != 0)

    @property
    def dolby_detected(self) -> bool|None:
        '''Whether a Dolby signal is detected.'''
        payload = self.payload_u8(17)
        if payload is None:
            return None
        return ((payload & 0x2) != 0)

    @property
    def pcm_upmix_active(self) -> bool|None:
        '''Whether PCM upmix is currently active.'''
        payload = self.payload_u8(17)
        if payload is None:
            return None
        return ((payload & 0x4) != 0)

    @property
    def volume_backup(self) -> bool|None:
        '''Whether the amplifier restores its volumes on startup: bit 3, set
        only in an amplifier's own report, and the amplifier's only from
        AMP_UNIT_PROTOCOL. A request addressed to it leaves the bit clear, and
        the amplifier ignores it there.'''
        payload = self.payload_u8(17)
        device = self.target_device
        if (payload is None) or not self.reported or (device is None) or (device.protocol < AMP_UNIT_PROTOCOL):
            return None
        return ((payload & 0x8) != 0)

    @property
    def reported(self) -> bool:
        '''Whether this is the amplifier's own report, which names no target,
        rather than a request addressed to it.'''
        return (self.target_uid is None) or self.target_uid.empty

    def as_settings(self) -> AmpDolbySettings:
        '''Convert parsed frame data to an AmpDolbySettings object.'''
        settings = AmpDolbySettings()
        settings.mode = self.dolby_mode if (self.dolby_mode is not None) else 0
        settings.pcm_upmix = self.pcm_upmix if (self.pcm_upmix is not None) else False
        settings.pcm_upmix_active = self.pcm_upmix_active if (self.pcm_upmix_active is not None) else False
        settings.dolby_detected = self.dolby_detected if (self.dolby_detected is not None) else False
        return settings

    def process(self) -> None:
        '''Update the local device cache with Dolby settings.'''
        device = self.target_device
        if device is not None:
            device.dolby_settings = self.as_settings()
            if ((backup := self.volume_backup) is not None) and hasattr(device, 'on_amp_volume_backup'):
                device.on_amp_volume_backup(backup)

    def __str__(self) -> str:
        return f"amp dolby settings {self.target_device}: mode={self.dolby_mode} upmix={self.pcm_upmix} dolby detected={self.dolby_detected} upmix active={self.pcm_upmix_active}"
