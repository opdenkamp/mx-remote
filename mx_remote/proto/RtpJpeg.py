######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Whole JPEG pictures out of a OneIP unit's live preview, RFC 2435 RTP/JPEG.

A unit sends each picture as one burst of RTP packets, payload type 26, with
type 1 (4:2:0), Q 1..127 and no restart markers. The packets carry the scan
alone: a receiver rebuilds the JPEG headers from the type, Q and size, with
the tables of RFC 2435 appendix A and the headers of appendix B.

What this module takes, it takes from packets already decrypted
(PreviewCipher.decrypt_packet()). What the unit never sends - types 64..127
with restart markers, Q 0, Q 128..255 with in-band tables, a zero width or
height - drops the picture.'''

from __future__ import annotations
from dataclasses import dataclass
import struct

RTP_VERSION = 2
'''The only RTP version taken.'''
RTP_JPEG_PAYLOAD_TYPE = 26
'''The payload type of RFC 2435 RTP/JPEG.'''
JPEG_HEADER_LEN = 8
'''Width of the RFC 2435 main JPEG header ahead of each packet's scan bytes.'''
SCAN_MAX = 1 << 20
'''The largest scan taken, 1 MiB; a picture that grows past it is dropped.'''

_LUMA = bytes((
    16, 11, 12, 14, 12, 10, 16, 14, 13, 14, 18, 17, 16, 19, 24, 40,
    26, 24, 22, 22, 24, 49, 35, 37, 29, 40, 58, 51, 61, 60, 57, 51,
    56, 55, 64, 72, 92, 78, 64, 68, 87, 69, 55, 56, 80, 109, 81, 87,
    95, 98, 103, 104, 103, 62, 77, 113, 121, 112, 100, 120, 92, 101, 103, 99))
'''RFC 2435 appendix A luma quantizer, in zigzag order.'''
_CHROMA = bytes((
    17, 18, 18, 24, 21, 24, 47, 26, 26, 47, 99, 66, 56, 66, 99, 99)) + bytes([99] * 48)
'''RFC 2435 appendix A chroma quantizer, in zigzag order.'''

# The Annex K tables of ITU T.81 as RFC 2435 appendix B lists them: code lengths,
# then symbols.
_LUMA_DC = (bytes((0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0)), bytes(range(12)))
_CHROMA_DC = (bytes((0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0)), bytes(range(12)))
_LUMA_AC = (bytes((0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D)), bytes((
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
    0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xA1, 0x08, 0x23, 0x42, 0xB1, 0xC1, 0x15, 0x52, 0xD1, 0xF0,
    0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0A, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2A, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49,
    0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5A, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69,
    0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7A, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7,
    0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3, 0xC4, 0xC5,
    0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA, 0xE1, 0xE2,
    0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9, 0xEA, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8,
    0xF9, 0xFA)))
_CHROMA_AC = (bytes((0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77)), bytes((
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61, 0x71,
    0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91, 0xA1, 0xB1, 0xC1, 0x09, 0x23, 0x33, 0x52, 0xF0,
    0x15, 0x62, 0x72, 0xD1, 0x0A, 0x16, 0x24, 0x34, 0xE1, 0x25, 0xF1, 0x17, 0x18, 0x19, 0x1A, 0x26,
    0x27, 0x28, 0x29, 0x2A, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48,
    0x49, 0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5A, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68,
    0x69, 0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7A, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87,
    0x88, 0x89, 0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5,
    0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3,
    0xC4, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA,
    0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9, 0xEA, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8,
    0xF9, 0xFA)))

def quant_tables(q:int) -> tuple[bytes, bytes]:
    '''The luma and chroma tables, zigzag order, that Q 1..127 stands for:
    RFC 2435 appendix A, which scales as libjpeg's quality does. Q above 99
    scales as 99, and every value is held to 1..255.'''
    factor = min(max(q, 1), 99)
    scale = (5000 // factor) if (factor < 50) else (200 - factor * 2)
    def scaled(table:bytes) -> bytes:
        return bytes(min(max((v * scale + 50) // 100, 1), 255) for v in table)
    return scaled(_LUMA), scaled(_CHROMA)

def _segment(marker:int, body:bytes) -> bytes:
    return struct.pack('>BBH', 0xFF, marker, len(body) + 2) + body

def jpeg_headers(jpeg_type:int, q:int, width:int, height:int) -> bytes:
    '''The headers RFC 2435 appendix B builds ahead of the scan of a type 0
    (4:2:2) or type 1 (4:2:0) picture of width x height pixels: SOI, both
    DQT, SOF0, four DHT and SOS, with no APP0.'''
    luma, chroma = quant_tables(q)
    sampling = 0x21 if (jpeg_type == 0) else 0x22
    out = [b'\xFF\xD8',
           _segment(0xDB, b'\x00' + luma),
           _segment(0xDB, b'\x01' + chroma),
           _segment(0xC0, struct.pack('>BHHB', 8, height, width, 3) + bytes((0, sampling, 0, 1, 0x11, 1, 2, 0x11, 1)))]
    for table_id, (lengths, symbols) in ((0x00, _LUMA_DC), (0x10, _LUMA_AC), (0x01, _CHROMA_DC), (0x11, _CHROMA_AC)):
        out.append(_segment(0xC4, bytes([table_id]) + lengths + symbols))
    out.append(_segment(0xDA, bytes((3, 0, 0x00, 1, 0x11, 2, 0x11, 0, 63, 0))))
    return b''.join(out)

@dataclass(frozen=True)
class JpegFrame:
    '''One whole picture of a live preview.'''
    jpeg: bytes
    '''The picture as a JPEG file.'''
    width: int
    '''Its width in pixels.'''
    height: int
    '''Its height in pixels.'''
    rtp_timestamp: int
    '''The RTP timestamp its packets carried, on the unit's 90 kHz clock.'''

    def __repr__(self) -> str:
        return f'JpegFrame({self.width}x{self.height}, {len(self.jpeg)} bytes, ts={self.rtp_timestamp})'

@dataclass
class _Partial:
    timestamp: int
    seq: int
    shape: tuple[int, int, int, int]
    '''type, Q, width and height in 8-pixel units, as every packet must carry them.'''
    scan: bytearray
    broken: bool = False

class RtpJpegAssembler:
    '''Puts the packets of one RTP/JPEG stream back together, a picture at a
    time.

    The unit sends a picture as one burst, so only one is ever assembled: a
    packet with another timestamp drops what was gathered, and so does a packet
    at offset 0. A picture is given out on its marker packet, and only whole:
    any lost or reordered packet, one at another offset than the bytes so far,
    one disagreeing on type, Q or size, or a scan over SCAN_MAX drops it. A
    picture whose first packet was lost is never started.'''

    def __init__(self) -> None:
        self._partial:_Partial|None = None

    def push(self, packet:bytes) -> JpegFrame|None:
        '''Take one decrypted packet; the picture it completes, if any.'''
        found = _parse(bytes(packet))
        if (found is None):
            return None
        timestamp, seq, marker, offset, shape, scan = found
        p = self._partial
        if (p is not None) and (p.timestamp != timestamp):
            p = self._partial = None
        if (offset == 0):
            p = self._partial = _Partial(timestamp, seq, shape, bytearray())
        elif (p is None):
            return None
        elif (seq != ((p.seq + 1) & 0xFFFF)) or (offset != len(p.scan)) or (shape != p.shape):
            p.broken = True
        p.seq = seq
        if not p.broken:
            p.scan += scan
            if (len(p.scan) > SCAN_MAX):
                p.broken = True
        if not marker:
            return None
        self._partial = None
        jpeg_type, q, w8, h8 = p.shape
        if p.broken or (jpeg_type > 1) or not (0 < q < 128) or (w8 == 0) or (h8 == 0):
            return None
        width, height = w8 * 8, h8 * 8
        tail = b'' if p.scan.endswith(b'\xFF\xD9') else b'\xFF\xD9'
        return JpegFrame(jpeg_headers(jpeg_type, q, width, height) + bytes(p.scan) + tail, width, height, timestamp)

def _parse(p:bytes) -> tuple[int, int, bool, int, tuple[int, int, int, int], bytes]|None:
    '''timestamp, seq, marker, fragment offset, shape and scan bytes of an RTP/JPEG
    packet; None for one that is not RTP version 2 payload type 26, or is cut
    short.'''
    if (len(p) < 12) or ((p[0] >> 6) != RTP_VERSION) or ((p[1] & 0x7F) != RTP_JPEG_PAYLOAD_TYPE):
        return None
    start = 12 + 4 * (p[0] & 0x0F)
    if (p[0] & 0x10):
        if (len(p) < start + 4):
            return None
        start += 4 + 4 * struct.unpack_from('>H', p, start + 2)[0]
    end = len(p)
    if (p[0] & 0x20):
        end -= p[-1]
    if (start + JPEG_HEADER_LEN > end):
        return None
    seq, timestamp = struct.unpack_from('>HI', p, 2)
    offset = int.from_bytes(p[start + 1:start + 4], 'big')
    shape = (p[start + 4], p[start + 5], p[start + 6], p[start + 7])
    return timestamp, seq, bool(p[1] & 0x80), offset, shape, p[start + JPEG_HEADER_LEN:end]
