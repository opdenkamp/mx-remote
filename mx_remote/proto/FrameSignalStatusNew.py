######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for detailed signal status with AV stream information.'''

from enum import IntEnum
from functools import cached_property
from .FrameBase import FrameBase
from ..Interface import VideoColourSpace, VideoSignalDetails, BayBase, DeviceBase, DeviceRegistry, SignalStatus
from ..Uid import MxrDeviceUid
import struct
from .Svd import SvdMap, Svd
from .Constants import BayStatusMask, MxrSignalType, decode_enum


class AvDetailsSupportFlags:
    '''Bitmask indicating which AV detail fields are present in the frame.'''
    def __init__(self, data:int) -> None:
        self.data = data & 0xFF

    @property
    def stream_detected(self) -> bool:
        return (self.data & (1 << 0) != 0)

    @property
    def stream_valid(self) -> bool:
        return (self.data & (1 << 1) != 0)

    @property
    def have_colour_depth(self) -> bool:
        return (self.data & (1 << 2) != 0)

    @property
    def have_avi_infoframe(self) -> bool:
        return (self.data & (1 << 3) != 0)

    @property
    def have_audio_infoframe(self) -> bool:
        return (self.data & (1 << 4) != 0)

    @property
    def have_audio_details(self) -> bool:
        return (self.data & (1 << 5) != 0)

    @property
    def have_video_details(self) -> bool:
        return (self.data & (1 << 6) != 0)

    @property
    def have_link_errors(self) -> bool:
        return (self.data & (1 << 7) != 0)

class AvDetailsStreamFlags:
    '''Bitmask of stream characteristics (scrambled, interlaced, 3D, HDR, etc.).'''
    def __init__(self, data:int) -> None:
        self.data = data & 0xFF

    @property
    def video_scrambled(self) -> bool:
        return (self.data & (1 << 0) != 0)

    @property
    def video_interlaced(self) -> bool:
        return (self.data & (1 << 1) != 0)

    @property
    def video_3d(self) -> bool:
        return (self.data & (1 << 2) != 0)

    @property
    def video_non_int_clock(self) -> bool:
        return (self.data & (1 << 3) != 0)

    @property
    def video_hdr(self) -> bool:
        return (self.data & (1 << 4) != 0)

    @property
    def avmute_set(self) -> bool:
        return (self.data & (1 << 5) != 0)

    @property
    def avmute_clear(self) -> bool:
        return (self.data & (1 << 6) != 0)

    @property
    def reserved(self) -> bool:
        return (self.data & (1 << 7) != 0)

class SignalStatusAvDetailsVideo:
    '''Parsed video signal details including resolution, colour space, and timing.'''
    def __init__(self, svd:SvdMap, data:bytes) -> None:
        if len(data) != 16:
            raise Exception(f"invalid length: {len(data)}")
        self._svd = svd
        self._data = data

    @property
    def svd_id(self) -> int:
        '''The stream's video mode id as sent, 0 when it names none.'''
        return self._data[0]

    @property
    def svd(self) -> Svd|None:
        '''The CTA mode, None for a stream whose mode the table lacks.'''
        return self._svd.svd.get(self._data[0]) if self._data[0] != 0 else None

    @property
    def colour_space(self) -> VideoColourSpace|None:
        # a colour space this build has not seen is unknown, not an error
        return decode_enum(VideoColourSpace, self._data[1])

    @property
    def colour_depth(self) -> int:
        return self._data[2]

    @property
    def pixels_per_clock(self) -> int:
        return self._data[3]

    @property
    def aspect_ratio(self) -> int:
        return self._data[4]

    @property
    def format_3d(self) -> int:
        return self._data[5]

    @property
    def samping_3d(self) -> int:
        return self._data[6]

    @property
    def samping_position(self) -> int:
        return self._data[7]

    @property
    def frame_rate(self) -> int:
        '''Frame rate in Hz (uint16 at offset 8 of av_details_video).'''
        return int.from_bytes(self._data[8:10], "little")

    @property
    def tmds_clock(self) -> int:
        '''TMDS clock rate in Hz (uint32 at offset 10 of av_details_video).'''
        return int.from_bytes(self._data[10:14], "little")

    def __str__(self) -> str:
        return f"{self.svd}, rate {self.frame_rate}, tmds = {self.tmds_clock}"

# av_details wire layout (packed):
#   0..8     av_details_header
#   8..24    avi_infoframe
#   24..40   av_details_audio
#   40..56   av_details_video
#   56..88   av_details_vsync
#   88..100  av_details_hdmi_link_errors (3 x u32)
#   100..112 av_details_bay (u16 portnum, u32 status, mxr_signal_type scaling, u32 clock_rate)
_AV_DETAILS_SIZE = 112

_VSYNC_H_ACTIVE = 58
_VSYNC_V_ACTIVE = 68
'''Where the timing block gives the active width and height, which describe a
stream whose mode the CTA table lacks.'''

class FrameSignalStatusNew(FrameBase):
    ''' signal status changed

    Answered one packet per bay, not one per device. The port number naming the
    reporting bay sits in the bay block at the tail, behind the vsync and
    link-error fields, so a report shorter than the full 112 bytes cannot be
    attributed to a bay and is dropped.

    An empty payload requests a report from every device; a 16-byte payload
    requests one from the unit it addresses.

    **On a decoder's output bay the signal description is a snapshot of the
    routed source, taken when that stream last started.** Nothing refreshes it
    while the route holds, so a source that changes format in place leaves
    video, audio, infoframe and vsync all reading the format from before the
    change - worse than an unfilled field, because the value stays plausible.
    Re-routing the bay resamples them, unless the newly selected source's record
    has not arrived yet, which leaves the previous values standing rather than
    clearing them.

    bay_status and scaling are re-stamped on every scaling change as well, so
    they can be newer than the description beside them. clock_rate sits with
    them but is computed from the snapshot and carries its age.

    **For a decoder's current input format, read the input bay it is routed
    to.** That record is refreshed by the source's own reports, and it is the
    reason a decoder's own output bay can disagree with the picture on the
    cable. '''
    @staticmethod
    def construct_request(mxr:DeviceRegistry, target:DeviceBase|None) -> FrameBase|None:
        '''Build a request to target for the signal status of its bays: its uid,
        or no payload for every device.'''
        payload = target.remote_id.byte_value if (target is not None) else b''
        return FrameBase.construct_base(mxr=mxr, target=target, opcode=0x31, payload=payload)

    @cached_property
    def signal_header_version(self) -> int:
        if ((pl := self.payload_u16(0)) is not None):
            return pl
        return 0

    @cached_property
    def support_flags(self) -> AvDetailsSupportFlags|None:
        if ((pl := self.payload_u8(2)) is not None):
            return AvDetailsSupportFlags(pl)
        return None

    @cached_property
    def stream_flags(self) -> AvDetailsStreamFlags|None:
        if ((pl := self.payload_u8(3)) is not None):
            return AvDetailsStreamFlags(pl)
        return None

    @cached_property
    def infoframe(self) -> bytes:
        if ((pl := self.payload_idx(8, 24)) is not None):
            return pl
        return bytes()

    @cached_property
    def audio(self) -> bytes:
        if ((pl := self.payload_idx(24, 40)) is not None):
            return pl
        return bytes()

    @cached_property
    def video(self) -> SignalStatusAvDetailsVideo|None:
        if ((pl := self.payload_idx(40, 56)) is not None):
            return SignalStatusAvDetailsVideo(svd=self.mxr.svd_map, data=pl)
        return None

    @cached_property
    def vsync(self) -> bytes:
        if ((pl := self.payload_idx(56, 88)) is not None):
            return pl
        return bytes()

    @cached_property
    def errors(self) -> list[int]:
        if ((pl := self.payload_idx(88, 100)) is not None):
            return [struct.unpack('<L', pl[0:4])[0], struct.unpack('<L', pl[4:8])[0], struct.unpack('<L', pl[8:12])[0]]
        return []

    @cached_property
    def bay_details(self) -> bytes:
        '''av_details_bay block at the tail of the struct; empty on a short report.'''
        if ((pl := self.payload_idx(100, _AV_DETAILS_SIZE)) is not None) and (len(pl) == 12):
            return pl
        return bytes()

    @cached_property
    def port_number(self) -> int:
        details = self.bay_details
        if len(details) < 2:
            return 0xFF
        return (details[1] << 8) | (details[0])

    @cached_property
    def bay_status(self) -> BayStatusMask|None:
        '''Bay status word from the bay block, or None on a short report.'''
        details = self.bay_details
        if len(details) < 6:
            return None
        return BayStatusMask(int.from_bytes(details[2:6], "little"))

    @cached_property
    def scaling(self) -> MxrSignalType|None:
        '''Format the bay is scaling to, unset while it is not scaling, or None
        on a short report.'''
        details = self.bay_details
        if len(details) < 8:
            return None
        return MxrSignalType(details[6:8])

    @cached_property
    def clock_rate(self) -> int|None:
        '''Video clock rate in Hz, or None on a short report.

        Computed rather than measured: the pixel clock of scaling while the bay
        scales, and otherwise the signal description's own, halved for 4:2:0 and
        scaled by colour depth.'''
        details = self.bay_details
        if len(details) < 12:
            return None
        return int.from_bytes(details[8:12], "little")

    @cached_property
    def bay(self)  -> BayBase|None:
        dev = self.remote_device
        if dev is None:
            return None
        return dev.get_by_portnum(self.port_number)

    @cached_property
    def bay_name(self) -> str:
        bay = self.bay
        return str(bay) if bay is not None else "(Waiting For HELLO)"

    @cached_property
    def stream_detected(self) -> bool:
        return self.support_flags.stream_detected if (self.support_flags is not None) else False

    @cached_property
    def stream_valid(self) -> bool:
        return self.support_flags.stream_valid if (self.support_flags is not None) else False

    @cached_property
    def frame_rate(self) -> float:
        if (self.stream_flags is None) or (self.video is None):
            return 0
        if self.stream_flags.video_non_int_clock:
            return round(self.video.frame_rate * 1000 / 1001, 2)
        return self.video.frame_rate

    def process(self) -> None:
        '''Update the local device cache with detailed signal status.'''
        if (self.payload is None):
            return
        if len(self.payload) < 8:
            # request rather than a report
            return
        if len(self.payload) < _AV_DETAILS_SIZE:
            # the bay block naming the reporting bay sits at the tail, so a
            # shorter report cannot be attributed to a bay
            return
        bay = self.bay
        if bay is None:
            return

        # The description follows the device's cases: no signal without a
        # stream, invalid signal for one detected but not valid, and for a mode
        # the CTA table lacks the active area its timing measures.
        details = None
        if not self.stream_detected:
            signal_type = 'No Signal'
        elif not self.stream_valid or (self.video is None):
            signal_type = 'Invalid Signal'
        else:
            if ((svd := self.video.svd) is not None):
                width, height = svd.horizontal_active, svd.vertical_active
            else:
                width, height = self.payload_u16(_VSYNC_H_ACTIVE), self.payload_u16(_VSYNC_V_ACTIVE)
            flags = self.stream_flags
            interlaced = (flags is not None) and flags.video_interlaced
            hdr = (flags is not None) and flags.video_hdr
            # the parts signal_type is written from, so a caller can name the
            # signal its own way
            details = VideoSignalDetails(
                svd=self.video.svd_id,
                colour=self.video.colour_space,
                bpp=self.video.colour_depth,
                non_int=(flags is not None) and flags.video_non_int_clock,
                from_report=True,
                width=width, height=height, interlaced=interlaced, hdr=hdr)
            signal_type = f'{width}x{height} / {self.video.colour_space} / {self.video.colour_depth}bpp'
            if interlaced:
                signal_type += ' interlaced'
            if hdr:
                signal_type += ' HDR'
            signal_type += f' / {self.frame_rate}Hz'
        # A unit applies the status word as it does a bay configuration's, and
        # that is what says whether a signal is detected.
        status = self.bay_status
        if (status is not None):
            bay.on_mxr_update(status)
        detected = (BayStatusMask.SIGNAL_DETECTED in status) if (status is not None) else self.stream_valid
        bay.on_mxr_update(SignalStatus(detected=detected, description=signal_type, details=details))

    def __str__(self) -> str:
        if (self.payload is None):
            return "Unknown"
        if len(self.payload) < 8:
            return "signal status request"
        if len(self.payload) == 16:
            return f"signal status request for {self.uid_to_user_string(self.payload)}"
        if len(self.payload) < _AV_DETAILS_SIZE:
            return f"signal status request len {len(self.payload)}"
        if self.stream_valid:
            return f"{self.bay_name} signal status - {self.video}, errors = {self.errors}"
        if self.stream_detected:
            return f"{self.bay_name} signal status - invalid signal detected"
        return f"{self.bay_name} signal status - no signal"
