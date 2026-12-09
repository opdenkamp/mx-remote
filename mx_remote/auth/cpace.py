######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''CPace, as draft-irtf-cfrg-cpace-21 specifies it for the suite
CPACE-X25519-SHA512, with the initiator-responder transcript.

The Elligator 2 map runs on Python integers, whose arithmetic takes time that
depends on its operands. Its input hashes the pairing code, so a party timing
this process closely could learn about the code; the code lives only for the
one run it was typed for.'''

from __future__ import annotations
import hashlib
from .crypto import x25519

DSI = b'CPace255'
DSI_ISK = b'CPace255_ISK'
SHA512_BLOCK = 128
'''The input block size of SHA-512.'''

P = 2**255 - 19
J = 486662
'''Curve25519's A.'''

def _leb128(n:int) -> bytes:
    out = bytearray()
    while True:
        low = n & 0x7F
        n >>= 7
        if (n == 0):
            out.append(low)
            return bytes(out)
        out.append(low | 0x80)

def prepend_len(data:bytes) -> bytes:
    '''data with its length in front, as LEB128.'''
    return _leb128(len(data)) + bytes(data)

def lv_cat(*parts:bytes) -> bytes:
    return b''.join(prepend_len(p) for p in parts)

def generator_string(prs:bytes, ci:bytes, sid:bytes) -> bytes:
    '''lv_cat(DSI, PRS, zero padding, CI, sid), the padding filling the first
    SHA-512 block after DSI and PRS.'''
    zpad = max(0, SHA512_BLOCK - (1 + len(prepend_len(prs)) + len(DSI) + 1))
    return lv_cat(DSI, prs, bytes(zpad), ci, sid)

def elligator2(u:int) -> int:
    '''RFC 9380's map_to_curve_elligator2 for Curve25519 (Z = 2), keeping the
    u-coordinate alone.

    Two of the RFC's general cases cannot arise in this field, so the map
    leaves them out:
    - 1 + 2u² = 0 would need u² = -1/2, a non-square;
    - gx1 = x1 (x1² + J x1 + 1) is never 0: x1 = -J / (1 + 2u²) is not, and the
      quadratic has no root, as J² - 4 is a non-square.'''
    x1 = (-J * pow((2 * u * u + 1) % P, P - 2, P)) % P
    gx1 = (((x1 + J) * x1 + 1) * x1) % P
    x2 = (-x1 - J) % P
    return x1 if (pow(gx1, (P - 1) // 2, P) == 1) else x2

def calculate_generator(prs:bytes, ci:bytes, sid:bytes) -> bytes:
    '''The generator for one run: SHA-512 of the generator string, its first 32
    bytes read as a u-coordinate, mapped onto Curve25519 by Elligator 2.'''
    h = bytearray(hashlib.sha512(generator_string(prs, ci, sid)).digest()[:32])
    h[31] &= 0x7F
    return (elligator2(int.from_bytes(h, 'little') % P)).to_bytes(32, 'little')

def scalar_mult(scalar:bytes, point:bytes) -> bytes|None:
    '''X25519(scalar, point): a share when point is the generator. None when it
    is the neutral element.'''
    return x25519(scalar, point)

def secret_point(scalar:bytes, share:bytes) -> bytes|None:
    '''K from this side's scalar and the other side's share, or None when it is
    the neutral element: the share was a low-order point, and the run
    aborts.'''
    return x25519(scalar, share)

def isk(sid:bytes, k:bytes, ya:bytes, ad_a:bytes, yb:bytes, ad_b:bytes) -> bytes:
    '''ISK = SHA-512(lv_cat(DSI_ISK, sid, K) ‖ lv_cat(Ya, ADa) ‖ lv_cat(Yb, ADb)).'''
    return hashlib.sha512(lv_cat(DSI_ISK, sid, k) + lv_cat(ya, ad_a) + lv_cat(yb, ad_b)).digest()

def pake_ci(controller:bytes, unit:bytes) -> bytes:
    '''The channel identifier of a pairing run: the controller's uid, then the
    unit's.'''
    return bytes(controller) + bytes(unit)

def pake_ci_password(controller:bytes, unit:bytes, salt:bytes, iterations:int) -> bytes:
    '''The channel identifier of a password run: pake_ci(), then the unit's
    salt and iteration count, so a transcript of a code run never passes as a
    password run.'''
    return pake_ci(controller, unit) + bytes(salt) + iterations.to_bytes(4, 'little')
