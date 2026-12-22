######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Decrypting a OneIP unit's live preview.

A unit in a mesh sends its output's preview as RFC 2435 RTP/JPEG with the JPEG
scan in AES-128-CTR. The stream key is
AES-CMAC(content key, 0xAB || key generator || key version as u32 BE), and
keystream block n of a packet is AES(stream key, IV || (counter + n) as u64 BE),
where the counter is the one the packet's full IV counter header extension
carries. Every packet decrypts on its own.'''

import struct
from dataclasses import dataclass, field
try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.cmac import CMAC
except ImportError:     # the optional extra mx_remote[auth]
    pass
from ..Interface import OneIPPrivacyStream

STREAM_KEY_TAG = 0xAB
'''The byte a stream key's CMAC input opens with.'''
RTP_HEADER_LEN = 12
'''Width of the RTP fixed header.'''
ONE_BYTE_PROFILE = 0xBEDE
'''The profile of an RFC 8285 one-byte header extension.'''
FULL_COUNTER_LEN = 15
'''The data length of the full IV counter element, whose last 8 bytes are the
counter.'''
JPEG_HEADER_LEN = 8
'''Width of the RFC 2435 JPEG header, which goes in the clear.'''

def stream_key(content_key:bytes, key_generator:bytes, key_version:int) -> bytes:
    '''AES-CMAC(content key, 0xAB || key generator || key version as u32 BE).'''
    mac = CMAC(algorithms.AES(bytes(content_key)))
    mac.update(bytes([STREAM_KEY_TAG]) + bytes(key_generator) + struct.pack('>I', key_version))
    return mac.finalize()

@dataclass(frozen=True)
class StreamKey:
    '''The key a OneIP stream is encrypted under, and the content key id that
    names its mesh key in a privacy report.'''
    key_id: bytes
    '''The content key id of the mesh key, 8 bytes.'''
    key: bytes = field(repr=False)
    '''The stream key, 16 bytes: AES-CMAC(content key, 0xAB || key generator ||
    key version as u32 BE). Every stream under one key generator and version
    shares it, and only the IV tells them apart.'''

class PreviewCipher:
    '''Decrypts one OneIP unit's live preview, holding only that stream's key.

    The key changes when the unit restarts or the mesh rekeys, and the unit's
    privacy report says so: build a new one when the unit's oneip_privacy
    changes.'''

    def __init__(self, content_key:bytes, stream:OneIPPrivacyStream) -> None:
        self._start(stream_key(content_key, stream.key_generator, stream.key_version), stream.iv, stream.full_id)

    @classmethod
    def from_stream_key(cls, key:bytes, iv:bytes, full_id:int) -> 'PreviewCipher':
        '''The cipher of a stream whose stream key is given, as a controller's
        driver proxy hands it out.'''
        cipher = cls.__new__(cls)
        cipher._start(key, iv, full_id)
        return cipher

    def _start(self, key:bytes, iv:bytes, full_id:int) -> None:
        self._cipher = Cipher(algorithms.AES(bytes(key)), modes.ECB())
        self._iv = bytes(iv)
        self._full_id = full_id

    @property
    def full_id(self) -> int:
        '''The RTP header extension id that carries the full IV counter.'''
        return self._full_id

    def decrypt(self, counter:int, data:bytes) -> bytes:
        '''data, a packet's encrypted bytes, decrypted from keystream block 0
        at counter.'''
        blocks = (len(data) + 15) // 16
        counters = b''.join(self._iv + struct.pack('>Q', (counter + n) & 0xFFFFFFFFFFFFFFFF) for n in range(blocks))
        enc = self._cipher.encryptor()
        stream = enc.update(counters) + enc.finalize()
        return bytes(a ^ b for a, b in zip(data, stream))

    def decrypt_packet(self, packet:bytes) -> bytes|None:
        '''A whole RTP packet with its JPEG scan decrypted: every payload byte
        after the 8-byte JPEG header, less any RTP padding. The RTP header,
        its extension and the JPEG header are kept as they are.

        None for a packet that is not RTP version 2, is cut short, or carries no
        full IV counter under full_id in a one-byte header extension.'''
        packet = bytes(packet)
        if ((found := self._scan_of(packet)) is None):
            return None
        counter, start, end = found
        return packet[:start] + self.decrypt(counter, packet[start:end]) + packet[end:]

    def _scan_of(self, p:bytes) -> tuple[int, int, int]|None:
        '''The counter a packet carries and the range of its encrypted bytes.'''
        if (len(p) == 0) or ((p[0] >> 6) != 2) or not (p[0] & 0x10):
            return None
        ext = RTP_HEADER_LEN + 4 * (p[0] & 0x0F)
        if (len(p) < ext + 4):
            return None
        profile, words = struct.unpack_from('>HH', p, ext)
        data_end = ext + 4 + 4 * words
        if (len(p) < data_end) or (profile != ONE_BYTE_PROFILE):
            return None
        if ((counter := self._counter_in(p[ext + 4:data_end])) is None):
            return None
        end = len(p)
        if (p[0] & 0x20):
            end -= p[-1]
        start = data_end + JPEG_HEADER_LEN
        if (start > end):
            return None
        return counter, start, end

    def _counter_in(self, e:bytes) -> int|None:
        '''The full IV counter among RFC 8285 one-byte elements: a u64 BE in
        the last 8 of its 15 data bytes. Id 0 is padding; id 15 ends them.'''
        i = 0
        while (i < len(e)):
            head = e[i]
            ident, length = head >> 4, (head & 0x0F) + 1
            if (ident == 0):
                i += 1
                continue
            if (ident == 15):
                return None
            if (i + 1 + length > len(e)):
                return None
            if (ident == self._full_id) and (length == FULL_COUNTER_LEN):
                return struct.unpack_from('>Q', e, i + 1 + 7)[0]
            i += 1 + length
        return None

    def __repr__(self) -> str:
        return f'PreviewCipher(full_id={self._full_id}, ..)'
