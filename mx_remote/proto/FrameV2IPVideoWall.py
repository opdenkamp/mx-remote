######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Protocol frame for OneIP video wall window control.'''

from functools import cached_property
from .FrameBase import FrameBase
from .Constants import VideoWallOperation, video_wall_geometry_valid
from ..Interface import DeviceBase, DeviceRegistry, VideoWallWindow, _wire_enum
from ..Uid import MxrDeviceUid
import struct

# vw_mesh_frame wire layout (little-endian, alignment 4, no ALIGN() attribute):
#   0..16    mxr_uid target      the addressed sink
#   16..18   u16 pos_x
#   18..20   u16 pos_y
#   20..22   u16 width
#   22..24   u16 height
#   24..26   u16 raster_w        horizontal active pixels the window was drawn against
#   26..28   u16 raster_h        vertical active pixels
#   28..29   u8  op              vw_mesh_op
#   29..32   padding, zeroed
#
# Defined by the v2ipwall module, which MatrixOS does not carry - it reserves
# only the opcode number. The receiver accepts 32 bytes or more and ignores the rest.
#
# A wrong offset here is quiet at `op` and loud everywhere else. A shifted
# window is visibly in the wrong place; a misread op is still a valid op, so a
# store behaves as a preview and reverts when the sink restarts. Suspect these
# offsets when a wall forgets its setting across a reboot.
_FRAME_SIZE = 32

class FrameV2IPVideoWall(FrameBase):
    '''A request to a sink to adopt a video wall window.

    A command with no reply: controller to sink, one frame per wall member. A
    wall has no wire representation of its own, so configuring an N-member wall
    means N independent frames.

    Replaces rather than merges. No field carries a validity marker, and a zero
    width or height spells "clear the wall and show the full frame" rather than
    "unset".

    Only a STORE here persists a window; a 0x40 write to a sink running the
    v2ipwall module is transient, as its reconciler restores the stored window
    within a second.
    '''
    @staticmethod
    def construct(mxr:DeviceRegistry, target:DeviceBase, operation:VideoWallOperation,
                  window:VideoWallWindow) -> FrameBase|None:
        '''Build the command for target. A revert carries a window of zeros.'''
        payload = target.remote_id.byte_value + struct.pack(
            '<6HB3x', window.pos_x, window.pos_y, window.width, window.height, window.raster_width,
            window.raster_height, int(operation))
        return FrameBase.construct_base(mxr=mxr, target=target, opcode=0x49, payload=payload)

    @cached_property
    def target_uid(self) -> MxrDeviceUid|None:
        '''UID of the sink this window is addressed to.'''
        return self.payload_uuid(0)

    @cached_property
    def target_device(self) -> DeviceBase|None:
        '''Sink this window is addressed to, if it is known to us.'''
        if ((uid := self.target_uid) is None):
            return None
        return self.mxr.get_by_uid(uid)

    @cached_property
    def operation(self) -> VideoWallOperation|None:
        '''What the sink is being asked to do with the window.'''
        if ((pl := self.payload_u8(28)) is None):
            return None
        try:
            return VideoWallOperation(pl)
        except ValueError:
            return None

    @cached_property
    def has_window(self) -> bool:
        '''Whether this frame carries geometry at all.

        A revert zeroes the window and raster and the receiver ignores those
        bytes, so their zeros must not be read as a clear.
        '''
        return (self.operation != VideoWallOperation.REVERT)

    @cached_property
    def position_x(self) -> int|None:
        '''Horizontal start position of the window, or None on a revert.'''
        return self.payload_u16(16) if self.has_window else None

    @cached_property
    def position_y(self) -> int|None:
        '''Vertical start position of the window, or None on a revert.'''
        return self.payload_u16(18) if self.has_window else None

    @cached_property
    def width(self) -> int|None:
        '''Window width, or None on a revert. Zero clears the wall.'''
        return self.payload_u16(20) if self.has_window else None

    @cached_property
    def height(self) -> int|None:
        '''Window height, or None on a revert. Zero clears the wall.'''
        return self.payload_u16(22) if self.has_window else None

    @cached_property
    def raster_width(self) -> int|None:
        '''Horizontal active pixels the window was authored against.

        The raster travels with the window because only the controller knows
        what the installer drew against; a sink deriving it from whatever it
        happens to be showing would store the window against the wrong picture.
        '''
        return self.payload_u16(24) if self.has_window else None

    @cached_property
    def raster_height(self) -> int|None:
        '''Vertical active pixels the window was authored against.'''
        return self.payload_u16(26) if self.has_window else None

    @cached_property
    def clears_wall(self) -> bool:
        '''Whether this window asks the sink to show the full frame again.'''
        return self.has_window and ((self.width == 0) or (self.height == 0))

    @cached_property
    def geometry_valid(self) -> bool:
        '''Whether the window satisfies the constraints a sink enforces.

        The controller checks this before transmitting, so a frame failing it
        came from somewhere else and the sink will refuse the window.
        '''
        if not self.has_window:
            return True
        if (self.position_x is None) or (self.width is None) or (self.height is None):
            return False
        return video_wall_geometry_valid(pos_x=self.position_x, width=self.width, height=self.height)

    def process(self) -> None:
        '''Report the command. Nothing is cached: there is no ack, and the sink
        reports the window it shows in its device configuration (0x3C).'''
        p = self.payload or b''
        if (len(p) < _FRAME_SIZE) or ((dev := self.remote_device) is None) or ((target := self.target_uid) is None):
            return
        window = VideoWallWindow(*struct.unpack_from('<6H', p, 16)) if self.has_window else None
        self.mxr.callbacks.on_video_wall_requested(dev, target, _wire_enum(VideoWallOperation, p[28]), window)

    def __str__(self) -> str:
        target = self.target_device if (self.target_device is not None) else self.target_uid
        op = self.operation
        if not self.has_window:
            return f"{target} video wall: {op}"
        if self.clears_wall:
            return f"{target} video wall: {op} - cleared"
        geom = f"x={self.position_x} y={self.position_y} {self.width}x{self.height}"
        raster = f" of {self.raster_width}x{self.raster_height}"
        invalid = "" if self.geometry_valid else " (invalid geometry)"
        return f"{target} video wall: {op} - {geom}{raster}{invalid}"
