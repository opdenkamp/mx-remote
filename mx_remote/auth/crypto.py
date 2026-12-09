######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The cryptography of frame authentication: key derivation, the frame tag, the
sealing stream, the pair key and the key-management AEAD.

Every function here is pure: bytes in, bytes out. Labels are ASCII with no
terminator. Uids are their 16 bytes.

XChaCha20 is ChaCha20 under the HChaCha20 subkey of the nonce's first 16 bytes,
with the last 8 as the nonce: the cryptography package has ChaCha20 and its
Poly1305 AEAD but no X variant, so HChaCha20 is computed here.'''

from __future__ import annotations
import hashlib
import hmac as _hmac
import struct

try:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except ImportError:     # the optional extra mx_remote[auth]
    ChaCha20Poly1305 = None

KEY_LEN = 32
FRAME_TAG_LEN = 16
'''Width of the tag that ends a signed frame's trailer.'''
AEAD_MAC_LEN = 16
'''Width of the Poly1305 mac that ends a key-management frame.'''

LABEL_MAC = b'P8 mx_remote mac'
LABEL_SEAL = b'P8 mx_remote seal'
LABEL_KEY_ID = b'P8 mx_remote key id'
LABEL_PAIR = b'P8 mx_remote pair'
LABEL_CLAIM = b'P8 mx_remote claim'
LABEL_CLAIM_CODE = b'P8 mx_remote claim code'
LABEL_PAKE = b'P8 mx_remote pake'
LABEL_PAKE_CONFIRM = b'P8 mx_remote pake confirm'
LABEL_MOVE_GRANT = b'P8 mx_remote move grant'
LABEL_CONTENT_KEY = b'P8 content key'
LABEL_CONTENT_KEY_ID = b'P8 content key id'
LABEL_LOGIN = b'P8 mx_remote login'
LABEL_LOGIN_CONTROLLER = b'P8 ctrl'
LABEL_LOGIN_UNIT = b'P8 unit'

CLAIM_CODE_LEN = 10

def available() -> bool:
    '''Whether the optional extra mx_remote[auth], which frame authentication
    needs, is installed.'''
    return (ChaCha20Poly1305 is not None)

def hmac(key:bytes, *parts:bytes) -> bytes:
    '''HMAC-SHA256 of the parts, concatenated.'''
    return _hmac.new(key, b''.join(parts), hashlib.sha256).digest()

def ct_eq(a:bytes, b:bytes) -> bool:
    '''Compare two byte strings in time independent of where they differ.
    Unequal lengths compare unequal.'''
    return _hmac.compare_digest(bytes(a), bytes(b))

def content_key(mesh_key:bytes) -> bytes:
    '''The content key a mesh key gives, which keys every unit's stream keys:
    the first 16 bytes of HMAC(mesh key, "P8 content key").'''
    return hmac(mesh_key, LABEL_CONTENT_KEY)[:16]

def content_key_id(mesh_key:bytes) -> bytes:
    '''The id a stream names its content key by: the first 8 bytes of
    HMAC(mesh key, "P8 content key id").'''
    return hmac(mesh_key, LABEL_CONTENT_KEY_ID)[:8]

def login_key(pair_key:bytes) -> bytes:
    '''The login key a pair key gives for a unit's HTTP API:
    HMAC(pair key, "P8 mx_remote login").'''
    return hmac(pair_key, LABEL_LOGIN)

def login_proof(login:bytes, controller:bool, nonce:bytes, cnonce:bytes) -> bytes:
    '''A mesh login's proofs, HMAC(login key, label || nonce || cnonce): the
    controller's under "P8 ctrl" when controller is set, the unit's under
    "P8 unit" otherwise.'''
    return hmac(login, LABEL_LOGIN_CONTROLLER if controller else LABEL_LOGIN_UNIT, bytes(nonce), bytes(cnonce))

# ---- XChaCha20 ----

_SIGMA = struct.unpack('<4I', b'expand 32-byte k')

def _rotl(v:int, n:int) -> int:
    return ((v << n) & 0xFFFFFFFF) | (v >> (32 - n))

def _quarter(s:list[int], a:int, b:int, c:int, d:int) -> None:
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF; s[d] = _rotl(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF; s[b] = _rotl(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF; s[d] = _rotl(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF; s[b] = _rotl(s[b] ^ s[c], 7)

def hchacha20(key:bytes, nonce16:bytes) -> bytes:
    '''HChaCha20: the subkey XChaCha20 runs under for the nonce's first 16
    bytes.'''
    s = list(_SIGMA) + list(struct.unpack('<8I', key)) + list(struct.unpack('<4I', nonce16))
    for _ in range(10):
        _quarter(s, 0, 4, 8, 12); _quarter(s, 1, 5, 9, 13); _quarter(s, 2, 6, 10, 14); _quarter(s, 3, 7, 11, 15)
        _quarter(s, 0, 5, 10, 15); _quarter(s, 1, 6, 11, 12); _quarter(s, 2, 7, 8, 13); _quarter(s, 3, 4, 9, 14)
    return struct.pack('<8I', *(s[0:4] + s[12:16]))

def xchacha20(key:bytes, nonce:bytes, data:bytes) -> bytes:
    '''data XORed with the XChaCha20 stream under key and the 24-byte nonce,
    from block 0. Its own inverse.'''
    sub = hchacha20(key, nonce[:16])
    enc = Cipher(algorithms.ChaCha20(sub, bytes(8) + nonce[16:]), mode=None).encryptor()
    return enc.update(bytes(data))

def lock(key:bytes, nonce:bytes, ad:bytes, text:bytes) -> tuple[bytes, bytes]:
    '''text locked under key with XChaCha20-Poly1305 (IETF), binding ad: the
    ciphertext and the mac that follows it.'''
    out = ChaCha20Poly1305(hchacha20(key, nonce[:16])).encrypt(bytes(4) + nonce[16:], bytes(text), bytes(ad))
    return out[:-AEAD_MAC_LEN], out[-AEAD_MAC_LEN:]

def unlock(key:bytes, nonce:bytes, ad:bytes, text:bytes, mac:bytes) -> bytes|None:
    '''text unlocked, or None when the mac does not verify.'''
    try:
        return ChaCha20Poly1305(hchacha20(key, nonce[:16])).decrypt(bytes(4) + nonce[16:], bytes(text) + bytes(mac),
                                                                    bytes(ad))
    except InvalidTag:
        return None

# ---- epoch keys ----

class EpochKeys:
    '''The keys one epoch's mesh key gives:
    mac = HMAC(mesh, "P8 mx_remote mac"), seal = HMAC(mesh, "P8 mx_remote
    seal"), key_id = u32le(HMAC(mac, "P8 mx_remote key id")[0:4]).'''

    __slots__ = ('mac', 'seal', 'key_id')

    def __init__(self, mesh_key:bytes) -> None:
        self.mac = hmac(mesh_key, LABEL_MAC)
        '''Keys the frame tag.'''
        self.seal = hmac(mesh_key, LABEL_SEAL)
        '''Keys the sealing stream.'''
        self.key_id:int = struct.unpack_from('<I', hmac(self.mac, LABEL_KEY_ID))[0]
        '''Names the epoch in a trailer without revealing its key.'''

    def __repr__(self) -> str:
        return f'EpochKeys(key_id={self.key_id:#010x})'

    def __eq__(self, other:object) -> bool:
        return isinstance(other, EpochKeys) and ct_eq(self.mac, other.mac) and ct_eq(self.seal, other.seal)

    def tag(self, signed:bytes) -> bytes:
        '''The tag of a signed frame: the first 16 bytes of
        HMAC(mac, header ‖ payload ‖ trailer[0:12]), with the flags already in
        the header and a sealed payload as ciphertext.'''
        return hmac(self.mac, signed)[:FRAME_TAG_LEN]

    def seal_payload(self, sender:bytes, session:int, counter:int, payload:bytes) -> bytes:
        '''A payload sealed or unsealed: XChaCha20 under the seal key from
        block 0, with nonce sender uid ‖ u32le(session) ‖ u32le(counter).'''
        return xchacha20(self.seal, bytes(sender) + struct.pack('<II', session, counter), payload)

def auth_key_id(mesh_key:bytes) -> int:
    '''The key id an epoch's mesh key gives: what a signed frame's trailer names
    it by.'''
    return EpochKeys(mesh_key).key_id

# ---- X25519 ----

def x25519(scalar:bytes, point:bytes) -> bytes|None:
    '''X25519(scalar, point), or None when it is all zero: a low-order point.'''
    try:
        return X25519PrivateKey.from_private_bytes(bytes(scalar)).exchange(X25519PublicKey.from_public_bytes(bytes(point)))
    except ValueError:
        return None

class KeyPair:
    '''A unit's X25519 key pair.'''

    __slots__ = ('_secret', 'public')

    def __init__(self, secret:bytes) -> None:
        self._secret = bytes(secret)
        self.public:bytes = X25519PrivateKey.from_private_bytes(self._secret).public_key().public_bytes_raw()

    def __repr__(self) -> str:
        return f'KeyPair(fingerprint={fingerprint(self.public)})'

    @property
    def secret(self) -> bytes:
        return self._secret

    def shared(self, peer:bytes) -> bytes|None:
        '''The X25519 shared secret with peer, or None when it is all zero: a
        low-order peer key, which refuses the pairing.'''
        return x25519(self._secret, peer)

    def pairs_with(self, peer:bytes) -> bool:
        '''Whether peer is a public key this unit can pair with.'''
        return self.shared(peer) is not None

    def claim_code(self) -> bytes:
        '''This unit's claim code: the first 10 bytes of
        HMAC(secret, "P8 mx_remote claim code"), keyed with the secret as
        stored, unclamped.'''
        return hmac(self._secret, LABEL_CLAIM_CODE)[:CLAIM_CODE_LEN]

    def pair_key(self, controller:bytes, controller_public:bytes, member:bytes, member_public:bytes,
                 code:bytes|None=None) -> bytes|None:
        '''The pair key between a controller and one member, claimed when code
        is the member's claim code:

            unclaimed = HMAC(X25519, "P8 mx_remote pair"  ‖ controller uid ‖ member uid
                                     ‖ controller public ‖ member public)
            claimed   = HMAC(X25519, "P8 mx_remote claim" ‖ controller uid ‖ member uid
                                     ‖ controller public ‖ member public ‖ code)

        The message order is the same on both sides; self is whichever side
        is computing.'''
        peer = member_public if ct_eq(self.public, controller_public) else controller_public
        if ((shared := self.shared(peer)) is None):
            return None
        if (code is None):
            return _unclaimed(shared, controller, controller_public, member, member_public)
        return _claimed(shared, controller, controller_public, member, member_public, code)

    def member_pair_keys(self, controller:bytes, controller_public:bytes, member:bytes) -> tuple[bytes, bytes]|None:
        '''The member side's claimed and unclaimed pair keys with controller,
        from one X25519: the claimed key under this unit's own claim code.'''
        if ((shared := self.shared(controller_public)) is None):
            return None
        return (_claimed(shared, controller, controller_public, member, self.public, self.claim_code()),
                _unclaimed(shared, controller, controller_public, member, self.public))

    def pake_pair_key(self, peer:bytes, isk:bytes) -> bytes|None:
        '''The pair key a CPace run agreed with peer:
        HMAC(X25519, "P8 mx_remote pake" ‖ ISK). The ISK binds both uids, both
        public keys and the unit's flags; the X25519 proves both secret keys.
        None for a low-order peer key.'''
        if ((shared := self.shared(peer)) is None):
            return None
        return hmac(shared, LABEL_PAKE, isk)

def _unclaimed(shared:bytes, controller:bytes, controller_public:bytes, member:bytes, member_public:bytes) -> bytes:
    return hmac(shared, LABEL_PAIR, controller, member, controller_public, member_public)

def _claimed(shared:bytes, controller:bytes, controller_public:bytes, member:bytes, member_public:bytes,
             code:bytes) -> bytes:
    return hmac(shared, LABEL_CLAIM, controller, member, controller_public, member_public, code)

def pake_tag(isk:bytes) -> bytes:
    '''The tag a unit proves its CPace run with:
    HMAC(ISK, "P8 mx_remote pake confirm")[0:16].'''
    return hmac(isk, LABEL_PAKE_CONFIRM)[:16]

def grant_key(pair_key:bytes) -> bytes:
    '''The key a move grant is locked under: its own, from the pair key of the
    unit and the controller that grants the move.'''
    return hmac(pair_key, LABEL_MOVE_GRANT)

def fingerprint(public:bytes) -> str:
    '''A public key's fingerprint: the first 8 bytes of its SHA-256, as 16
    lowercase hex digits.'''
    return hashlib.sha256(public).digest()[:8].hex()
