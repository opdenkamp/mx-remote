######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A signed frame: the protocol flags and the 28-byte trailer.

    header   'P8' | u16 protocol | uid[16] | u16 opcode | u16 len
             protocol = stamp | AUTH (0x8000) [| SEALED (0x4000)]
    payload  len bytes, ciphertext when sealed
    trailer  u32 key_id | u32 session | u32 counter | tag[16]
    tag      HMAC(mac key, header ‖ payload ‖ trailer[0:12])[0:16]

len stays the payload length, so a signed datagram is 24 + len + 28.'''

from __future__ import annotations
import struct
from .crypto import FRAME_TAG_LEN, EpochKeys, ct_eq

HEADER_LEN = 24
FLAG_AUTH = 0x8000
'''Set in a signed frame's protocol field.'''
FLAG_SEALED = 0x4000
'''Set, besides FLAG_AUTH, in a sealed frame's protocol field.'''
STAMP_MASK = 0x3FFF
'''The bits of the protocol field that carry the opcode's stamp.'''
TRAILER_LEN = 28
'''Width of the trailer that follows a signed frame's payload.'''
MAX_PAYLOAD = 1448 - TRAILER_LEN
'''The largest payload any frame carries while authentication is on, signed or
not: frames are built before it is known whether they will be signed.'''
TRAILER_SIGNED_LEN = TRAILER_LEN - FRAME_TAG_LEN
'''The trailer's fields before the tag, which the tag covers.'''

def is_signed(data:bytes) -> bool:
    '''Whether data's protocol field carries FLAG_AUTH.'''
    return (len(data) >= 4) and bool(struct.unpack_from('<H', data, 2)[0] & FLAG_AUTH)

def sign(frame:bytes, keys:EpochKeys, session:int, counter:int, seal:bool) -> bytes:
    '''The datagram of frame, a complete unflagged frame, signed: the flags set,
    the payload sealed if asked, the trailer appended.'''
    out = bytearray(frame)
    protocol = (struct.unpack_from('<H', out, 2)[0] & STAMP_MASK) | FLAG_AUTH | (FLAG_SEALED if seal else 0)
    struct.pack_into('<H', out, 2, protocol)
    if seal:
        out[HEADER_LEN:] = keys.seal_payload(bytes(out[4:20]), session, counter, bytes(out[HEADER_LEN:]))
    out += struct.pack('<III', keys.key_id, session, counter)
    out += keys.tag(bytes(out))
    return bytes(out)

class Signed:
    '''A received datagram whose protocol field carries FLAG_AUTH and whose
    length is exactly 24 + len + 28.'''

    __slots__ = ('data',)

    def __init__(self, data:bytes) -> None:
        self.data = bytes(data)

    @classmethod
    def parse(cls, data:bytes) -> 'Signed|None':
        '''data as a signed frame, or None when it is not flagged or its length
        is not exactly the header's payload length plus the trailer. The magic
        is the caller's check.'''
        if (len(data) < HEADER_LEN + TRAILER_LEN) or not is_signed(data):
            return None
        length = struct.unpack_from('<H', data, 22)[0]
        return cls(data) if (len(data) == HEADER_LEN + length + TRAILER_LEN) else None

    @property
    def sealed(self) -> bool:
        return bool(struct.unpack_from('<H', self.data, 2)[0] & FLAG_SEALED)

    @property
    def stamp(self) -> int:
        '''The opcode's stamp, flags cleared.'''
        return struct.unpack_from('<H', self.data, 2)[0] & STAMP_MASK

    @property
    def sender(self) -> bytes:
        return self.data[4:20]

    @property
    def _trailer_at(self) -> int:
        return len(self.data) - TRAILER_LEN

    @property
    def key_id(self) -> int:
        return struct.unpack_from('<I', self.data, self._trailer_at)[0]

    @property
    def session(self) -> int:
        return struct.unpack_from('<I', self.data, self._trailer_at + 4)[0]

    @property
    def counter(self) -> int:
        return struct.unpack_from('<I', self.data, self._trailer_at + 8)[0]

    @property
    def tag(self) -> bytes:
        return self.data[self._trailer_at + TRAILER_SIGNED_LEN:]

    def verify(self, keys:EpochKeys) -> bool:
        '''Whether the tag is the one keys gives for this frame.'''
        return ct_eq(keys.tag(self.data[:self._trailer_at + TRAILER_SIGNED_LEN]), self.tag)

    def _unflagged(self) -> bytearray:
        out = bytearray(self.data[:self._trailer_at])
        struct.pack_into('<H', out, 2, self.stamp)
        return out

    def strip(self, keys:EpochKeys) -> bytes:
        '''The frame as it would have arrived unsigned: flags cleared, trailer
        dropped, payload unsealed under keys when it was sealed.'''
        out = self._unflagged()
        if self.sealed:
            out[HEADER_LEN:] = keys.seal_payload(self.sender, self.session, self.counter, bytes(out[HEADER_LEN:]))
        return bytes(out)

    def strip_unsealed(self) -> bytes|None:
        '''The frame unsigned without unsealing: for a frame under a key this
        unit does not hold, which is taken as plain only when it is not
        sealed.'''
        return None if self.sealed else bytes(self._unflagged())
