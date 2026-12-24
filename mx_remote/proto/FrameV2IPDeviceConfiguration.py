######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for OneIP device configuration (stream addresses, scaling, options).'''

from functools import cached_property
from typing import Any
import ipaddress, struct
from .FrameBase import FrameBase
from .FrameHeader import FrameHeader
from .Text import wire_text
from ..Uid import MxrDeviceUid
from ..Interface import (DeviceBase, DeviceRegistry, DeviceOneIPDetails, DeviceOneIPScalingSettings,
                         DeviceOneIPSink, OneIPAudioFormat, OneIPDeviceSettings, OneIPDscpConfig,
                         OneIPDownmix, OneIPDownmixStatus, OneIPPowerSaveSchedule, OneIPPtpMessages, OneIPPtpState,
                         OneIPStreamSource, OneIPTiling, OneIPVlan, _wire_enum)
from .Constants import (ONEIP_DEVICE_SETTINGS_BLOCK, ONEIP_LOCALE_MAX, ONEIP_DEVICE_SETTINGS_PTP, OneIPDownmixLevel, OneIPDownmixMode, OneIPPtpFlag, OneIPPtpLock, OneIPPtpMode, OneIPDeviceSetting, OneIPVideoProcessorFeature, OneIPVlanFlag, MXR_SCALING_FLAG_AUTO_SCALING,
                        MXR_SCALING_FLAG_MODE_VALID,
                        MXR_SCALING_FLAG_OPTIONS_VALID, MXR_SCALING_FLAG_OPTIONS2_VALID,
                        MXR_SCALING_OPTIONS2_SETTINGS, MXR_ONEIP_DSCP_SET, MxrSignalType,
                        oneip_dscp_value, oneip_rate_valid)
from .V2IPConfig import V2IPStreamSourceImpl, parse_v2ip_av_source

# v2ip_device_config_update wire layout (little-endian, ALIGN(8) per inner struct):
#     0..16   uid (mxr_uid)
#    16..40   v2ip_av_source source (3 x v2ip_stream_source)
#    40..48   options: u8 tx_rate, u8 dscp_video, u8 dscp_audio, u8 dscp_anc, 4 pad
#    48..56   v2ip_stream_source audio_return (arc)
#    56..64   mxr_scaling_config: u16 mode, u16 refresh, u8 flags, 3 pad
#    64..88   mxr_v2ip_tiling_config: mxr_uid, 4 x u16
# v2ip_device_config_update_options trailer:
#    88..112  v2ip_av_source sink, zero when no route is active
#   112..120  v2ip_audio_format sink_audio_fmt
#   120..128  u64 video processor feature mask
#   128..176  device settings: u32 valid, u32 flags, u32 stored ir profiles,
#             s8 ir_profile, s8 ir_profile_sink, u16 idle minutes before power
#             save, then the power save schedule: 7 x u16 start at 144,
#             7 x u16 end at 158, then u8 PTP mode, u8 PTP domain and
#             u8 PTP priority1 at 172..175, then u8 power save level at 175
#   176..192  VLAN: u16 flags, u16 device id, 3 x u16 port ids (SFP, UTP with
#             PoE, UTP), u8 pinned uplink, u8 uplink in use, u8 revert
#             seconds, 3 reserved
#   192..216  PTP state: u8 flags, u8 mode, u8 domain, u8 IEEE 1588
#             portState, u8 lock, 3 reserved, then the 8-byte clock identity
#             and the 8-byte grandmaster clock identity
#   216..224  the settings' own block: the PTP announce, sync and delay
#             request intervals as i8, u8 announce timeout, u8 PTP DSCP,
#             u8 SAP expiry in minutes, u16 SAP interval in seconds, and
#             from a device with the stream TTL, u8 TTL, a reserved byte,
#             u16 output rotation and u16 rotation step at 224..230, 2
#             reserved
#   232..248  from a device with the downmix: u32 second valid word, then
#             the downmix's u8 mode, level, LFE percent, state and channels
#             at 236..241, 3 reserved, then from a device with a live
#             preview its group at 244..248, an address in network order
#   248..256  from a device with locales the locale's name, such as NL_NL,
#             NUL padded
#
# That block is the last of its frame, so it is read by its length: shorter
# than 8 carries none of its values, and 8, which every device without the TTL
# sends, carries all but the TTL. A write grows it to 16 only when it carries
# the TTL or the rotation, and to 32 only for the downmix, so the frames other
# writes send are unchanged for units that predate them. A block too short to
# hold the downmix's channels carries no bit of the second valid word, one too
# short to hold the preview group, like a group of 0, is firmware that sends no
# preview, and one too short to hold the whole locale name says nothing about
# the locale.
#
# Each of those blocks was appended behind what came before it, leaving every
# offset ahead of it where it was, so the length is what says whether one is
# there and no stamp separates the forms.
#
# Every field carries its own validity marker and is applied only behind it,
# because a controller writing one field leaves the rest zeroed:
#
#   addresses   multicast with a non-zero port, video and anc both;
#               audio is optional and rides along
#   tx_rate     inside 5..100
#   dscp        per byte, MXR_ONEIP_DSCP_SET
#   scaling     MXR_SCALING_FLAG_MODE_VALID covers mode and refresh,
#               MXR_SCALING_FLAG_OPTIONS_VALID auto-scaling, and
#               MXR_SCALING_FLAG_OPTIONS2_VALID match-source and skip-420
#   tiling      a non-zero uid; every real window carries one, so an all-zero
#               block means 'not carried' while a stamped uid with zero
#               geometry is a real clear
#
# DeviceOneIPDetails.merge() carries the unmarked fields forward. Replacing the
# cache wholesale reports a peer's addresses as 0.0.0.0 the moment a controller
# writes anything else. The sink trailer is the exception: present or absent by
# length, with no marker, and taken only from a device describing itself.
# The settings block marks each setting with its own bit in valid. It grew from
# 16 bytes to 48: a sender whose block ends at the idle minutes reports those,
# and one that stops short of the schedule, or of the PTP settings, reports
# none of them whatever its valid bits say.
#
# Read the scaling block only from a peer whose hello carries
# MXR_FEATURE_CONFIG_INITIALISED, as a unit does. Without it the sender may have
# built those flags on uninitialised stack, making MODE_VALID and the mode and
# refresh behind it meaningless and AUTO_SCALING spurious, and nothing within a
# frame distinguishes that from a real config. The firmware version cannot substitute
# for the bit: release builds use low majors while development builds use major
# 10 and above, so a numeric compare orders the two families wrongly.
#
# Only an output's own frame moves its tiling here: an output may refuse a
# window a controller writes, and reports none it refused.
_CONFIG_BASE_SIZE   = 64
'''The configuration as it was before the tiling window was appended to it,
which is the shortest whole one any sender emits. Every field ahead of the
window sits at the same offset in both forms, so a sender of this one is decoded
in full rather than refused: it is a complete configuration, just an older one.

Shorter than this is a frame no device acts on, and the fields it does carry are
not worth holding a configuration nothing else believes in.'''

_TILING_OFFSET      = 64
'''The tiling window: the uid that marks it as carried, then its origin and size.'''
_BASE_SIZE          = 88
_OPTIONS_SIZE       = 32
_WITH_OPTIONS_SIZE  = _BASE_SIZE + _OPTIONS_SIZE
_SINK_OFFSET        = _BASE_SIZE
_SINK_AUDIO_OFFSET  = _BASE_SIZE + 24
_CODEC_OFFSET       = _WITH_OPTIONS_SIZE
_CODEC_SIZE         = 8
_SETTINGS_OFFSET    = _CODEC_OFFSET + _CODEC_SIZE
_SETTINGS_SIZE      = 16
'''The settings up to the idle minutes, which is all a sender that predates the
power save schedule carries.'''
_WITH_SETTINGS_SIZE = _SETTINGS_OFFSET + _SETTINGS_SIZE
_SCHEDULE_SIZE      = 28
'''The power save schedule, behind the idle minutes: seven start times, then
seven end times.'''
_PTP_SIZE           = 3
'''The PTP settings, behind the schedule: mode, domain and priority1, one byte
each.'''
_LEVEL_AT           = _SETTINGS_SIZE + _SCHEDULE_SIZE + _PTP_SIZE
'''The power save level, the last byte of the settings block.'''
_VLAN_OFFSET        = _SETTINGS_OFFSET + _SETTINGS_SIZE + _SCHEDULE_SIZE + 4
'''The VLAN configuration, behind the whole 48-byte settings block.'''
_VLAN_SIZE          = 16
_PTP_STATE_OFFSET   = _VLAN_OFFSET + _VLAN_SIZE
'''The PTP state, behind the VLAN configuration.'''
_PTP_STATE_SIZE     = 24
SETTINGS_BLOCK_OFFSET = _PTP_STATE_OFFSET + _PTP_STATE_SIZE
'''The values of the settings in ONEIP_DEVICE_SETTINGS_BLOCK, behind the PTP
state.'''
SETTINGS_BLOCK_SIZE = 8
_STREAM_TTL_AT = 8
_SINK_ROTATION_AT = 10
_SINK_ROTATION_STEP_AT = 12
_SETTINGS_BLOCK_LONG_SIZE = 16
_VALID_EXT_OFFSET = SETTINGS_BLOCK_OFFSET + _SETTINGS_BLOCK_LONG_SIZE
'''The second valid word of the settings, behind the block of their own.'''
_DOWNMIX_OFFSET = _VALID_EXT_OFFSET + 4
_DOWNMIX_SIZE = 5
_PREVIEW_AT = _DOWNMIX_OFFSET + _DOWNMIX_SIZE + 3
'''The live preview's group, behind the downmix and three reserved bytes.'''
_PREVIEW_SIZE = 4
_LOCALE_AT = _PREVIEW_AT + _PREVIEW_SIZE
'''The locale's name, NUL padded, at the end of the settings block.'''
_WITH_DOWNMIX_SIZE = SETTINGS_BLOCK_OFFSET + 32
'''The frame a downmix write sends: the settings block run on to 32 bytes.'''
_SETTING_EXT_DOWNMIX = 1 << 0
'''The bit of the second valid word that carries the downmix.'''
_SETTING_EXT_LOCALE = 1 << 1
'''The bit of the second valid word that carries the locale.'''

def carries_settings_block(settings:OneIPDeviceSettings) -> bool:
    '''Whether settings carry a value only the block of their own can hold.'''
    return bool(settings.valid & ONEIP_DEVICE_SETTINGS_BLOCK)

def own_settings_block(settings:OneIPDeviceSettings) -> bytes:
    '''The block the settings in ONEIP_DEVICE_SETTINGS_BLOCK travel in: 8
    bytes, or 16 when the settings carry the stream TTL, at 8, or the output's
    rotation, a u16 at 10. Only a device that has either reads past 8, so a
    frame without them keeps the length every device knows. The rotation's
    step at 12 is the device's to report, and is left 0.'''
    m = settings.ptp_messages or OneIPPtpMessages()
    block = struct.pack('<bbbBBBH', m.log_announce_interval, m.log_sync_interval,
                        m.log_delay_req_interval, m.announce_timeout, m.dscp, m.sap_expire_min,
                        m.sap_interval_s)
    ttl = (OneIPDeviceSetting.STREAM_TTL in settings.valid)
    rotation = (OneIPDeviceSetting.SINK_ROTATION in settings.valid)
    if not (ttl or rotation):
        return block
    tail = bytearray(_SETTINGS_BLOCK_LONG_SIZE - len(block))
    if ttl:
        tail[_STREAM_TTL_AT - len(block)] = m.stream_ttl
    if rotation:
        struct.pack_into('<H', tail, _SINK_ROTATION_AT - len(block), m.sink_rotation)
    return block + bytes(tail)

def parse_own_settings_block(block:bytes, valid:OneIPDeviceSetting) -> tuple[OneIPPtpMessages, OneIPDeviceSetting]:
    '''The block the settings in ONEIP_DEVICE_SETTINGS_BLOCK travel in, and
    valid without their bits when it is too short to hold their values.'''
    if (len(block) < SETTINGS_BLOCK_SIZE):
        return (OneIPPtpMessages(), valid & ~ONEIP_DEVICE_SETTINGS_BLOCK)
    if (len(block) <= _STREAM_TTL_AT):
        valid &= ~OneIPDeviceSetting.STREAM_TTL
    ttl = block[_STREAM_TTL_AT] if (len(block) > _STREAM_TTL_AT) else 0
    rotation, step = 0, 0
    if (len(block) >= _SINK_ROTATION_STEP_AT + 2):
        rotation, step = struct.unpack_from('<HH', block, _SINK_ROTATION_AT)
    else:
        valid &= ~OneIPDeviceSetting.SINK_ROTATION
    announce, sync, delay_req, timeout, dscp, expire, interval = struct.unpack_from('<bbbBBBH', block)
    return (OneIPPtpMessages(log_announce_interval=announce, log_sync_interval=sync,
                             log_delay_req_interval=delay_req, announce_timeout=timeout, dscp=dscp,
                             sap_expire_min=expire, sap_interval_s=interval, stream_ttl=ttl,
                             sink_rotation=rotation, sink_rotation_step=step), valid)

def settings_block(settings:OneIPDeviceSettings) -> bytes:
    '''The 48-byte device settings block.

    A value not named in settings.valid is not read, so it goes out as zero.'''
    schedule = settings.power_save_schedule or OneIPPowerSaveSchedule()
    return (struct.pack('<IIIbbH', int(settings.valid), int(settings.flags),
                        settings.stored_ir_profiles or 0, settings.ir_profile or 0,
                        settings.ir_profile_sink or 0, settings.auto_power_save or 0)
            + struct.pack('<7H7H', *schedule.start, *schedule.end)
            + struct.pack('<BBBB', int(settings.ptp_mode or 0), settings.ptp_domain or 0,
                          settings.ptp_priority1 or 0, int(settings.power_save_level or 0)))

def parse_settings_block(block:bytes, own:bytes) -> OneIPDeviceSettings:
    '''A device settings block, from its first 16 bytes on, and the block of
    their own the settings in ONEIP_DEVICE_SETTINGS_BLOCK travel in.

    A bit claiming the schedule, the PTP settings, the power save level or a
    value of the block of their own in a frame too short to hold them is
    dropped.'''
    valid, flags, profiles, profile, profile_sink, minutes = struct.unpack_from('<IIIbbH', block)
    valid = OneIPDeviceSetting(valid)
    schedule = None
    if (len(block) >= (_SETTINGS_SIZE + _SCHEDULE_SIZE)):
        times = struct.unpack_from('<7H7H', block, _SETTINGS_SIZE)
        schedule = OneIPPowerSaveSchedule(start=times[:7], end=times[7:])
    else:
        valid &= ~OneIPDeviceSetting.POWER_SAVE_SCHEDULE
    ptp = (0, 0, 0)
    if (len(block) >= (_SETTINGS_SIZE + _SCHEDULE_SIZE + _PTP_SIZE)):
        ptp = struct.unpack_from('<BBB', block, _SETTINGS_SIZE + _SCHEDULE_SIZE)
    else:
        valid &= ~ONEIP_DEVICE_SETTINGS_PTP
    level = 0
    if (len(block) > _LEVEL_AT):
        level = block[_LEVEL_AT]
    else:
        valid &= ~OneIPDeviceSetting.POWER_SAVE_LEVEL
    messages, valid = parse_own_settings_block(own, valid)
    return OneIPDeviceSettings(valid=valid, flags=OneIPDeviceSetting(flags), ir_profiles=profiles,
                              ir_profile=profile, ir_profile_sink=profile_sink,
                              auto_power_save=minutes, power_save=schedule,
                              ptp_mode=ptp[0], ptp_domain=ptp[1], ptp_priority1=ptp[2],
                              power_save_level=level, ptp_messages=messages)

class V2IPDeviceOptions:
    '''Parsed OneIP device options (TX rate and per-stream DSCP marking).'''
    def __init__(self, data:bytes) -> None:
        self._raw_tx_rate = int.from_bytes(data[0:1], "little")
        self._dscp = OneIPDscpConfig(
            video=oneip_dscp_value(data[1] if (len(data) > 1) else None),
            audio=oneip_dscp_value(data[2] if (len(data) > 2) else None),
            anc=oneip_dscp_value(data[3] if (len(data) > 3) else None),
        )

    @property
    def raw_tx_rate(self) -> int:
        '''TX rate byte exactly as it arrived, valid range or not.'''
        return self._raw_tx_rate

    @property
    def tx_rate(self) -> int|None:
        '''TX rate in units of 10Mb/s, or None when the sender offered no rate.

        A rate-only write carries the rate on its own; every other controller
        write puts a value outside 5..100 here, which firmware drops as invalid
        so that address-only and scaling writes leave the peer's rate alone.'''
        return self._raw_tx_rate if oneip_rate_valid(self._raw_tx_rate) else None

    @property
    def dscp(self) -> OneIPDscpConfig:
        '''Per-stream DSCP marking; each stream reads None when its byte is unset.'''
        return self._dscp

    def __str__(self) -> str:
        rate = f"{self._raw_tx_rate * 10}Mb/s" if (self.tx_rate is not None) else "not set"
        return f"tx rate: {rate}, dscp: {self._dscp}"

class V2IPScalingSettingsImpl(DeviceOneIPScalingSettings):
    '''Concrete implementation of OneIP output scaling settings.'''
    # Bits 2 and 3 have no meaning. A sender without
    # MXR_FEATURE_CONFIG_INITIALISED builds this byte on uninitialised stack, so
    # mask at decode rather than where the value is used: a first frame has
    # nothing to merge against and would otherwise cache the noise whole.
    _DEFINED_FLAGS = (MXR_SCALING_FLAG_MODE_VALID
                      | MXR_SCALING_FLAG_OPTIONS_VALID
                      | MXR_SCALING_FLAG_OPTIONS2_VALID
                      | MXR_SCALING_OPTIONS2_SETTINGS
                      | MXR_SCALING_FLAG_AUTO_SCALING)

    def __init__(self, data:bytes, initialised:bool) -> None:
        '''Read the block, keeping the bits this sender can be believed about:
        every defined one from a sender announcing
        MXR_FEATURE_CONFIG_INITIALISED, and none from any other, as a unit has
        it.

        A sender without the announcement builds the block over uninitialised
        stack memory, so its mode, refresh and every flag can be junk. No
        released build announces the bit, so a released unit's scaling is not
        read at all; with no validity bit read, neither is the mode or refresh.
        '''
        self._mode = int.from_bytes(data[0:2], 'little')
        self._refresh = (int(data[3]) << 8) | int(data[2])
        believable = V2IPScalingSettingsImpl._DEFINED_FLAGS if initialised else 0
        self._flags = (data[4] & believable)

    @property
    def mode(self) -> int:
        return self._mode

    @property
    def refresh(self) -> int:
        return self._refresh

    @property
    def flags(self) -> int:
        return self._flags

_OPCODE = 0x3C

_RATE_UNSET = 0xFF
'''The tx_rate a frame that is not setting a rate carries.

The field's valid range ends at ONEIP_SOURCE_RATE_MAX, and a receiver drops an
out-of-range rate and keeps the one it had. A plain zero would ask for a rate of
zero.'''

class FrameV2IPDeviceConfiguration(FrameBase):
    '''OneIP device configuration with stream addresses and scaling settings.'''
    def __init__(self, header:FrameHeader, timestamp:float):
        super().__init__(header=header, timestamp=timestamp)
        if (self.payload is None) or (len(self.payload) < _CONFIG_BASE_SIZE):
            raise Exception("invalid v2ip configuration")
        self.video = V2IPStreamSourceImpl("video", self.payload[16:22])
        self.audio = V2IPStreamSourceImpl("audio", self.payload[24:30])
        self.anc = V2IPStreamSourceImpl("anc", self.payload[32:38])
        self.options = V2IPDeviceOptions(self.payload[40:44])
        self.arc = V2IPStreamSourceImpl("arc", self.payload[48:54])
        # The mask is the sender's own standing, not the subject's: it says
        # whether the bytes in front of us were built over an initialised block.
        sender = self.remote_device
        self.scaling = V2IPScalingSettingsImpl(self.payload[56:61],
                                               initialised=((sender is not None)
                                                            and sender.config_initialised))

    @staticmethod
    def construct_scaling(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                          mode:MxrSignalType, refresh:int, flags:int) -> FrameBase|None:
        '''Build the 0x3C write that moves one sink's scaling block and nothing else.

        88 bytes, which is both the receiver's minimum and the whole of
        v2ip_device_config_update: uid 0..16, source 16..40, the options word at
        40, audio return 48..56, scaling 56..64, tiling 64..88.

        **88 rather than the 120-byte form.** The longer form appends a sink
        block, and a receiver copies that block into its record for the target
        with no validity test of its own - unlike the source, rate, marking,
        scaling and tiling fields, which each sit behind one. This frame is a
        broadcast, so every device on the network runs that copy, not just the
        addressee: sending the long form with the block zeroed would replace the
        whole network's idea of where the target's sink is subscribed, as a side
        effect of setting one scaling flag. At 88 the block is absent rather
        than zeroed and nothing reads it.

        **The source block at 16..40 must stay zeroed**, and does. A receiver
        hands this frame's addresses to its encoder unconditionally, on every
        frame it applies rather than only on the ones that carry addresses; what
        stops a scaling write from repointing the encoder is that the call
        refuses a video address which is not multicast. Zero is not multicast.
        Anything that is, written here, would move a transceiver's stream.

        Which halves of the scaling block a receiver reads is chosen by the
        validity bits in flags, not by this layout: the mode and refresh are
        read behind MXR_SCALING_FLAG_MODE_VALID and the options behind
        MXR_SCALING_FLAG_OPTIONS_VALID, so a write that carries neither bit
        lands as a no-op rather than as a request to zero the settings.
        '''
        payload = bytearray(target_uid.byte_value)
        if (len(payload) != 16):
            raise ValueError(f"invalid uid length: {len(payload)}")
        # source: three stream slots, left zeroed so the encoder keeps its own.
        payload += bytes(40 - len(payload))
        payload.append(_RATE_UNSET)
        # Three dscp bytes with no MXR_ONEIP_DSCP_SET bit, so no marking is
        # applied, then the padding that aligns the audio-return slot, then the
        # audio return itself, zeroed, which reads as carrying no address.
        payload += bytes(56 - len(payload))
        payload += mode.byte_value
        payload += refresh.to_bytes(2, 'little')
        payload.append(flags & 0xFF)
        # The scaling struct is 8-aligned, so its five bytes of fields are
        # followed by three of padding; then the tiling window, whose zero uid
        # is what says no window is carried.
        payload += bytes(_BASE_SIZE - len(payload))
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=bytes(payload))

    @staticmethod
    def construct_dscp(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                       video:int, audio:int, anc:int) -> FrameBase|None:
        '''Build the 0x3C write that marks a source's three streams and nothing else.

        The 88 bytes of construct_scaling(), with the video, audio and ancillary
        markings at 41, 42 and 43, each behind MXR_ONEIP_DSCP_SET, and no scaling
        validity bit. A receiver applies a marking only when all three carry it.
        '''
        payload = bytearray(target_uid.byte_value)
        if (len(payload) != 16):
            raise ValueError(f"invalid uid length: {len(payload)}")
        # source: three stream slots, left zeroed so the encoder keeps its own.
        payload += bytes(40 - len(payload))
        payload.append(_RATE_UNSET)
        payload += bytes(MXR_ONEIP_DSCP_SET | m for m in (video, audio, anc))
        payload += bytes(_BASE_SIZE - len(payload))
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=bytes(payload))

    @staticmethod
    def construct_settings(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                           settings:OneIPDeviceSettings) -> FrameBase|None:
        '''Build the 0x3C write that changes a device's settings and nothing else.

        176 bytes: the configuration as construct_scaling() lays it out but with
        no scaling validity bit, then the options trailer - the sink block at
        88..120, the processor's feature word at 120..128 and the settings at
        128..176. The settings are the last block, so a frame that carries them
        carries the two before them too.

        The settings go out whole. A receiver whose block ends at the idle
        minutes takes a frame of 144 bytes or more; one with the schedule
        ignores the settings of a frame shorter than 176.

        **Both of those go out zeroed.** A device leaves the feature word zero on
        a frame about another device, and a receiver takes the sink block only
        from a device describing itself - except on a receiver that predates the
        settings block, which copies it into its record of the target until the
        target next reports. That is the frame a controlling device sends for
        the same change.

        Only the settings named in settings.valid are carried; the device keeps
        the rest.

        Settings that carry one of ONEIP_DEVICE_SETTINGS_BLOCK run on to 224
        bytes: a zeroed VLAN block at 176, which without its valid bit carries
        nothing, a zeroed PTP state at 192, which a receiver takes only from a
        device describing itself, and the block of their own at 216, which runs
        on to 232 when it carries the stream TTL. Other writes keep the length
        every device knows.
        '''
        payload = bytearray(target_uid.byte_value)
        if (len(payload) != 16):
            raise ValueError(f"invalid uid length: {len(payload)}")
        # source: three stream slots, left zeroed so the encoder keeps its own.
        payload += bytes(40 - len(payload))
        payload.append(_RATE_UNSET)
        # No dscp, no audio return, a scaling block without a validity bit and a
        # tiling window whose zero uid says none is carried; then the zeroed
        # sink block and feature word.
        payload += bytes(_SETTINGS_OFFSET - len(payload))
        payload += settings_block(settings)
        if carries_settings_block(settings):
            payload += bytes(SETTINGS_BLOCK_OFFSET - len(payload))
            payload += own_settings_block(settings)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=bytes(payload))

    @staticmethod
    def construct_downmix(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                          downmix:OneIPDownmix) -> FrameBase|None:
        '''Build the 0x3C write that changes how a device's output mixes down to
        stereo and nothing else.

        248 bytes: the frame construct_settings() builds, with a settings block
        that carries no setting, zeroed to 232, then the second valid word
        carrying the downmix and its mode, level and LFE percent at 236..239.
        The state and channels at 239 and 240 are the device's to report, and
        are left 0.
        '''
        frame = FrameV2IPDeviceConfiguration.construct_settings(
            mxr=mxr, target=target, target_uid=target_uid, settings=OneIPDeviceSettings())
        if (frame is None):
            return None
        payload = bytearray(frame.payload or b"")
        payload += bytes(_WITH_DOWNMIX_SIZE - len(payload))
        struct.pack_into('<IBBB', payload, _VALID_EXT_OFFSET, _SETTING_EXT_DOWNMIX,
                         int(downmix.mode), int(downmix.level), downmix.lfe)
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=bytes(payload))

    @staticmethod
    def construct_locale(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                         locale:str) -> FrameBase|None:
        '''Build the 0x3C write that changes a device's locale and nothing else.

        256 bytes, as construct_downmix() builds them and then the preview group
        left 0 and the locale's name at 248, NUL padded, with the second valid
        word carrying the locale alone. A device takes the locale only from a
        block that holds the whole name. The caller keeps the name to
        ONEIP_LOCALE_MAX printable ASCII bytes.
        '''
        frame = FrameV2IPDeviceConfiguration.construct_settings(
            mxr=mxr, target=target, target_uid=target_uid, settings=OneIPDeviceSettings())
        if (frame is None):
            return None
        payload = bytearray(frame.payload or b"")
        payload += bytes(_LOCALE_AT - len(payload))
        struct.pack_into('<I', payload, _VALID_EXT_OFFSET, _SETTING_EXT_LOCALE)
        payload += locale.encode('ascii').ljust(ONEIP_LOCALE_MAX, b'\0')
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=bytes(payload))

    @staticmethod
    def construct_vlan(mxr:DeviceRegistry, target:Any, target_uid:MxrDeviceUid,
                       vlan:OneIPVlan) -> FrameBase|None:
        '''Build the 0x3C write that changes a device's VLAN configuration and
        nothing else.

        192 bytes: the frame construct_settings() builds, with a settings block
        that carries no setting, then the VLAN block at 176..192. A receiver
        reads that block only from a frame long enough to hold it, so one that
        predates it takes the frame as that settings write.

        The block goes out as given; the caller clears what a writer does not set.
        '''
        frame = FrameV2IPDeviceConfiguration.construct_settings(
            mxr=mxr, target=target, target_uid=target_uid, settings=OneIPDeviceSettings())
        if (frame is None):
            return None
        payload = (frame.payload or b"") + struct.pack('<HH3HBBB', int(vlan.flags), vlan.device, *vlan.port,
                                              vlan.uplink, vlan.active_uplink, vlan.revert_s)
        payload += bytes(_VLAN_OFFSET + _VLAN_SIZE - len(payload))
        return FrameBase.construct_base(target=target, mxr=mxr, opcode=_OPCODE, payload=payload)

    @property
    def target_uid(self) -> MxrDeviceUid|None:
        return self.payload_uuid(idx=0)

    @property
    def target_self(self) -> bool:
        return (self.remote_id == self.target_uid)

    @cached_property
    def subject_device(self) -> DeviceBase|None:
        '''The device this configuration is about, None when nothing would act on it.

        The payload names its subject in the first sixteen bytes, and that is
        what decides whose configuration this is - not who sent it. Equal to the
        sender it is a device describing itself, which is what almost every one
        of these frames is. Different, it is a write for the device it names,
        and a receiver takes one only from a sender it treats as management.
        Anything else is dropped rather than filed against the sender, because a
        frame the network ignores must not move a record here.
        '''
        return self.config_subject(self.target_uid)

    @cached_property
    def details(self) -> DeviceOneIPDetails:
        # A sink's own report carries its whole scaling state, so one with the
        # options but no mode says manual scaling is off. Only from a sender
        # that initialises the block: from any other, the options bit may be junk.
        sender = self.remote_device
        whole_scaling = self.target_self and (sender is not None) and sender.config_initialised
        return DeviceOneIPDetails(video=self.video, audio=self.audio, anc=self.anc, arc=self.arc,
                                 tx_rate=self.options.tx_rate, scaling=self.scaling,
                                 dscp=self.options.dscp, whole_scaling=whole_scaling)

    @cached_property
    def video_processor_features(self) -> OneIPVideoProcessorFeature|None:
        '''What the subject's video processor supports, None when nothing is known.

        Read only from a frame a device sent about itself. A device leaves the
        word zero on one it sends to configure someone else, so a third party's
        frame says nothing about the subject's processor - and a client that did
        fill the field in could otherwise redefine a device's capabilities from
        across the network.

        An empty mask is nothing known rather than a device that supports
        nothing. The word is zero until the processor answers after boot, and an
        older processor answers with none of the optional commands; the two are
        identical on the wire, so neither can be a capability set.
        '''
        if (self.payload is None) or (len(self.payload) < (_CODEC_OFFSET + _CODEC_SIZE)):
            return None
        if not self.target_self:
            return None
        mask = int.from_bytes(self.payload[_CODEC_OFFSET:(_CODEC_OFFSET + _CODEC_SIZE)], 'little')
        if (mask == 0):
            return None
        return OneIPVideoProcessorFeature(mask)

    @cached_property
    def sink(self) -> DeviceOneIPSink|None:
        '''Sink-side state a longer frame appends to the configuration; None when
        the frame stops in front of it.

        Read only from a frame a device sent about itself. A controller writing
        another device's configuration sends the block zeroed, because it has
        nothing to say about that sink's subscription, and caching those zeros
        would clear the route on every unrelated write.
        '''
        if (self.payload is None) or (len(self.payload) < _WITH_OPTIONS_SIZE):
            return None
        if not self.target_self:
            return None
        return DeviceOneIPSink(
            addresses=parse_v2ip_av_source(self.payload, _SINK_OFFSET),
            audio_fmt=OneIPAudioFormat.from_bytes(self.payload[_SINK_AUDIO_OFFSET:_SINK_AUDIO_OFFSET + 8]),
        )

    @cached_property
    def settings(self) -> OneIPDeviceSettings|None:
        '''The device settings block, as the subject will hold it; None when the
        frame stops in front of it or nothing would act on it.

        A device reports every setting it has. A controller sends only the ones
        it changes, and the device applies only those it has, so a write is
        limited here to what the device will take from it and no further.
        '''
        if (self.payload is None) or (len(self.payload) < _WITH_SETTINGS_SIZE):
            return None
        if ((dev := self.subject_device) is None):
            return None
        frame = parse_settings_block(self.payload[_SETTINGS_OFFSET:], self.payload[SETTINGS_BLOCK_OFFSET:])
        if self.target_self:
            return frame
        return frame.as_applied_to(dev.oneip_settings)

    @cached_property
    def vlan(self) -> OneIPVlan|None:
        '''The VLAN configuration the subject reports; None when the frame stops
        in front of it, the block is not valid, or another device sent it.

        Only the device knows what it runs. A controller's frame about it is a
        write the device may yet revert, or the confirmation of one.
        '''
        if (self.payload is None) or (len(self.payload) < (_VLAN_OFFSET + _VLAN_SIZE)):
            return None
        if not self.target_self:
            return None
        flags, device, p0, p1, p2, uplink, active, revert = \
            struct.unpack_from('<HH3HBBB', self.payload, _VLAN_OFFSET)
        flags = OneIPVlanFlag(flags)
        if OneIPVlanFlag.VALID not in flags:
            return None
        return OneIPVlan(flags=flags, device=device, port=(p0, p1, p2), uplink=uplink,
                        active_uplink=active, revert_s=revert)

    @cached_property
    def ptp(self) -> OneIPPtpState|None:
        '''The PTP state the subject reports; None when the frame stops in front
        of it or another device sent it.

        Only the device can read its own video processor, so a controller's
        frame about it carries none. A block without OneIPPtpFlag.VALID says the
        device has no state now, which replaces what it reported before, so it
        is returned as it is rather than as None.
        '''
        if (self.payload is None) or (len(self.payload) < (_PTP_STATE_OFFSET + _PTP_STATE_SIZE)):
            return None
        if not self.target_self:
            return None
        flags, mode, domain, port_state, lock, clock, grandmaster = \
            struct.unpack_from('<BBBBB3x8s8s', self.payload, _PTP_STATE_OFFSET)
        return OneIPPtpState(flags=OneIPPtpFlag(flags), mode=_wire_enum(OneIPPtpMode, mode), domain=domain,
                             port_state=port_state, lock=_wire_enum(OneIPPtpLock, lock),
                             clock_identity=clock, grandmaster_identity=grandmaster)

    @property
    def carries_downmix(self) -> bool:
        '''Whether the frame is long enough to say whether it carries a downmix.'''
        return (self.payload is not None) and (len(self.payload) >= (_DOWNMIX_OFFSET + _DOWNMIX_SIZE))

    @cached_property
    def downmix(self) -> OneIPDownmix|None:
        '''The downmix the frame carries, None when it carries none: in a frame
        too short to hold it, or without its bit of the second valid word.

        From the subject itself, None reports that it has no downmix; from
        another sender it is a write, of which only the mode, level and LFE
        percent count.'''
        if not self.carries_downmix:
            return None
        p = self.payload or b""
        valid_ext, mode, level, lfe, state, channels = struct.unpack_from('<IBBBBB', p, _VALID_EXT_OFFSET)
        if not (valid_ext & _SETTING_EXT_DOWNMIX):
            return None
        return OneIPDownmix(mode=_wire_enum(OneIPDownmixMode, mode), level=_wire_enum(OneIPDownmixLevel, level),
                            lfe=lfe, status=OneIPDownmixStatus(state=state, channels=channels))

    @cached_property
    def tiling(self) -> OneIPTiling|None:
        '''The video wall window the frame carries, None when it carries none:
        in a frame too short to hold one, or without the uid that marks it.'''
        p = self.payload or b""
        if (len(p) < _BASE_SIZE) or not any(p[_TILING_OFFSET:_TILING_OFFSET + 16]):
            return None
        return OneIPTiling(*struct.unpack_from('<4H', p, _TILING_OFFSET + 16))

    @property
    def carries_locale(self) -> bool:
        '''Whether the frame is long enough to say whether it carries a locale.'''
        return (self.payload is not None) and (len(self.payload) >= _LOCALE_AT + ONEIP_LOCALE_MAX)

    @cached_property
    def locale(self) -> str|None:
        '''The locale the frame carries by its name, such as NL_NL, None when it
        carries none: in a frame too short to hold the whole name, or without
        its bit of the second valid word. A name may fill its field.

        From the subject itself, None reports that its firmware has no locales;
        from another sender it is a write.'''
        if not self.carries_locale:
            return None
        p = self.payload or b""
        valid_ext = struct.unpack_from('<I', p, _VALID_EXT_OFFSET)[0]
        if not (valid_ext & _SETTING_EXT_LOCALE):
            return None
        return wire_text(p[_LOCALE_AT:_LOCALE_AT + ONEIP_LOCALE_MAX])

    @cached_property
    def preview(self) -> str|None:
        '''The group the subject sends its live preview to, on
        ONEIP_PREVIEW_PORT; None in a frame too short to hold it and for a group
        of 0, both of which are firmware that sends no preview.

        Only the subject's own report names it: from another sender the bytes
        say nothing about the subject.'''
        p = self.payload or b""
        if len(p) < _PREVIEW_AT + _PREVIEW_SIZE:
            return None
        group = ipaddress.IPv4Address(p[_PREVIEW_AT:_PREVIEW_AT + _PREVIEW_SIZE])
        return None if group.is_unspecified else str(group)

    def process(self) -> None:
        '''Update the cache of the device this configuration names, not of its sender.'''
        if ((dev := self.subject_device) is None):
            return
        dev.on_mxr_update(self.details)
        if ((sink := self.sink) is not None):
            dev.on_mxr_update(sink)
        if ((features := self.video_processor_features) is not None):
            dev.on_mxr_update(features)
        if ((settings := self.settings) is not None):
            dev.on_mxr_update(settings)
        if ((vlan := self.vlan) is not None):
            dev.on_mxr_update(vlan)
        if ((ptp := self.ptp) is not None):
            dev.on_mxr_update(ptp)
        if self.carries_downmix:
            dev.on_mxr_update(self)
        if self.target_self and ((tiling := self.tiling) is not None):
            dev.on_mxr_update(tiling)

    def __str__(self) -> str:
        sink_str = f" sink=[{self.sink}]" if (self.sink is not None) else ""
        fpga_str = f" video processor={self.video_processor_features}" if (self.video_processor_features is not None) else ""
        settings_str = f" settings=[{self.settings}]" if (self.settings is not None) else ""
        vlan_str = f" vlan=[{self.vlan}]" if (self.vlan is not None) else ""
        ptp_str = "" if (self.ptp is None) else \
            f" ptp=[{self.ptp}]" if (OneIPPtpFlag.VALID in self.ptp.flags) else " ptp=none"
        locale_str = f" locale={self.locale}" if (self.locale is not None) else ""
        preview_str = f" preview={self.preview}" if (self.target_self and (self.preview is not None)) else ""
        return f"OneIP device configuration self={self.target_self} {self.video} {self.audio} {self.anc} {self.arc} options={self.options}{sink_str}{fpga_str}{settings_str}{vlan_str}{ptp_str}{locale_str}{preview_str}"