######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The payloads of opcode 0x5A, stamped 0x37.

Every op starts with the same 20 bytes, and every op has an exact length:

    0   u8 op | 1 u8 flags | 2 pad[2] | 4 uid[16] target (all zero = every unit)

Only PUBKEY, JOIN and PAKE_REPLY carry flags (PairFlags), and MOVE_REPLY its
approval; every other op sends 0.

KEY, MEMBERS, HANDOVER and SUCCESSION are locked with XChaCha20-Poly1305 under
the pair key. Their associated data is the 24-byte header as sent followed by
every payload byte before the nonce; the ciphertext follows the nonce, then the
16-byte mac.'''

from __future__ import annotations
from dataclasses import dataclass, field, replace
import struct
from .claim import FLAG_PINNED, PairFlags
from .crypto import AEAD_MAC_LEN, grant_key, lock, unlock

AUTH_PROTOCOL = 0x37
'''The stamp every 0x5A frame carries, and the protocol version that announces
a unit verifies signed frames and pairs.'''
AUTH_OPCODE = 0x5A
HEADER_LEN = 24
ZERO_UID = bytes(16)

class AuthOp:
    '''The ops of 0x5A. 7 is unassigned.'''
    CHALLENGE = 0
    RESPONSE = 1
    PUBKEY = 2
    KEY = 3
    KEY_ACK = 4
    MEMBERS = 5
    HANDOVER = 6
    PAIR = 8
    SUCCESSION = 9
    JOIN = 10
    SHOW_CODE = 11
    PAKE = 12
    PAKE_REPLY = 13
    CANCEL = 14
    MOVE_REQUEST = 15
    MOVE_REPLY = 16
    MOVE_GRANT = 17
    CARRY = 18
    SALT = 19

MOVE_FLAG_APPROVED = 1
'''Set in MOVE_REPLY's flags: the old controller approved the move.'''
PAKE_FLAG_PASSWORD = 1
'''Set in PAKE's flags: the run is under the unit's login verifier.'''
KEY_FLAG_ACTIVATE = 1
'''Set in KEY's flags: the key becomes current on receipt.'''
MEMBERS_PER_PAGE = 28
'''The most keyed peers one MEMBERS page carries.'''
CARRY_PAGES_MAX = 4
'''The most pages one CARRY batch has.'''
MEMBER_ENTRY_LEN = 16 + 32
'''One MEMBERS entry: a keyed peer's uid and public key.'''

COMMON_LEN = 20
CHALLENGE_LEN = 36
PUBKEY_LEN = 52
JOIN_PINNED_LEN = 68
'''A JOIN with PairFlags.pinned: the plain one, then the uid of the controller
whose keys the sender holds.'''
KEY_LEN = 136
KEY_ACK_LEN = 28
MEMBERS_FIXED_LEN = 72
HANDOVER_LEN = 120
SUCCESSION_LEN = 108
PAKE_LEN = 100
PAKE_REPLY_LEN = 116
MOVE_REQUEST_LEN = 68
SALT_LEN = 40

GRANT_LEN = 128
'''A move grant:

    0 unit[16] | 16 old_controller[16] | 32 new_controller[16]
    48 new_controller_public[32] | 80 u32 seq | 84 nonce[24] | 108 code[4]
    112 mac[16]

The code is the u32 0 to 999999 the new controller pairs by, locked under
grant_key() of the unit's pair key with the old controller, with [0:84] as
associated data.'''
GRANT_SIGNED_LEN = 84
GRANT_NONCE_AT = 84
GRANT_CODE_AT = 108
GRANT_MAC_AT = 112
GRANT_CODE_MAX = 999_999
MOVE_GRANT_LEN = COMMON_LEN + GRANT_LEN
'''MOVE_REPLY and MOVE_GRANT: the common part, then a grant.'''

KEY_NONCE_AT = 64
MEMBERS_NONCE_AT = 32
HANDOVER_NONCE_AT = 80
SUCCESSION_NONCE_AT = 68

def plain_header(sender:bytes, length:int) -> bytes:
    '''The header a key-management frame is sent with, which its associated
    data starts with.'''
    return b'P8' + struct.pack('<H', AUTH_PROTOCOL) + bytes(sender) + struct.pack('<HH', AUTH_OPCODE, length)

def _common(op:int, target:bytes, flags:int=0) -> bytearray:
    return bytearray([op, flags, 0, 0]) + bytes(target)

def _lock_tail(payload:bytearray, nonce_at:int, sender:bytes, key:bytes) -> bytes:
    '''payload with everything after its nonce locked and the mac appended.'''
    ad = plain_header(sender, len(payload) + AEAD_MAC_LEN) + bytes(payload[:nonce_at])
    nonce = bytes(payload[nonce_at:nonce_at + 24])
    text, mac = lock(key, nonce, ad, bytes(payload[nonce_at + 24:]))
    return bytes(payload[:nonce_at + 24]) + text + mac

def _unlock_tail(header:bytes, payload:bytes, nonce_at:int, key:bytes) -> bytes|None:
    '''The plaintext of a locked op whose nonce is at nonce_at, given the header
    it arrived with.'''
    if (len(header) < HEADER_LEN):
        return None
    mac_at = len(payload) - AEAD_MAC_LEN
    ad = bytes(header[:HEADER_LEN]) + bytes(payload[:nonce_at])
    return unlock(key, payload[nonce_at:nonce_at + 24], ad, payload[nonce_at + 24:mac_at], payload[mac_at:])

# ---- decoded ops ----

@dataclass(frozen=True)
class Challenge:
    target: bytes
    nonce: bytes

@dataclass(frozen=True)
class Response:
    target: bytes
    nonce: bytes

@dataclass(frozen=True)
class Pubkey:
    target: bytes
    flags: PairFlags
    public: bytes

@dataclass(frozen=True)
class LockedKey:
    '''KEY as received: the cleartext fields, and the payload to unlock.

        20 controller_public[32] | 52 u32 epoch | 56 u32 seq | 60 u8 mode
        61 u8 flags | 62 pad[2] | 64 nonce[24] | 88 mesh_key[32] | 120 mac[16]'''
    target: bytes
    controller_public: bytes
    epoch: int
    seq: int
    mode: int
    flags: int
    payload: bytes = field(repr=False)

    @property
    def activate(self) -> bool:
        return bool(self.flags & KEY_FLAG_ACTIVATE)

    def unlock(self, header:bytes, pair_key:bytes) -> bytes|None:
        '''The mesh key, or None when the mac does not verify under pair_key.'''
        text = _unlock_tail(header, self.payload, KEY_NONCE_AT, pair_key)
        return None if (text is None) else text[:32]

@dataclass(frozen=True)
class KeyAck:
    target: bytes
    epoch: int
    seq: int

@dataclass(frozen=True)
class LockedPage:
    '''A MEMBERS or CARRY page as received, which share a layout and lock.

        20 u8 page | 21 u8 pages | 22 u16 count | 24 u32 seq | 28 pad[4]
        32 nonce[24] | 56 (uid[16] ‖ public[32]) × count | mac[16]'''
    target: bytes
    page: int
    pages: int
    count: int
    seq: int
    '''This page's own seq: the batch's first seq plus page.'''
    payload: bytes = field(repr=False)

    def unlock(self, header:bytes, pair_key:bytes) -> list[tuple[bytes, bytes]]|None:
        '''The page's entries, or None when the mac does not verify.'''
        text = _unlock_tail(header, self.payload, MEMBERS_NONCE_AT, pair_key)
        if (text is None):
            return None
        return [(text[i:i + 16], text[i + 16:i + MEMBER_ENTRY_LEN]) for i in range(0, len(text), MEMBER_ENTRY_LEN)]

@dataclass(frozen=True)
class LockedMembers(LockedPage):
    '''MEMBERS as received: one page of the keyed peers.'''

@dataclass(frozen=True)
class LockedCarry(LockedPage):
    '''CARRY as received: a controller moving to this one lists the units it
    brings along, page page carrying seq page + 1.'''

@dataclass(frozen=True)
class LockedHandover:
    '''HANDOVER as received. It locks no text: the mac authenticates the fields.

        20 controller uid[16] | 36 controller_public[32] | 68 u32 seq
        72 pad[8] | 80 nonce[24] | 104 mac[16]'''
    target: bytes
    controller: bytes
    controller_public: bytes
    seq: int
    payload: bytes = field(repr=False)

    def verify(self, header:bytes, pair_key:bytes) -> bool:
        return _unlock_tail(header, self.payload, HANDOVER_NONCE_AT, pair_key) is not None

@dataclass(frozen=True)
class Pair:
    target: bytes

@dataclass(frozen=True)
class LockedSuccession:
    '''SUCCESSION as received. It locks no text.

        20 controller_public[32] | 52 u32 seq | 56 pad[12] | 68 nonce[24] | 92 mac[16]'''
    target: bytes
    controller_public: bytes
    seq: int
    payload: bytes = field(repr=False)

    def verify(self, header:bytes, pair_key:bytes) -> bool:
        return _unlock_tail(header, self.payload, SUCCESSION_NONCE_AT, pair_key) is not None

@dataclass(frozen=True)
class Join:
    '''20 public[32] | 52 other_mesh[16], with PINNED only.'''
    flags: PairFlags
    public: bytes
    other_mesh: bytes|None
    '''The controller whose keys the sender holds.'''
    target: bytes = ZERO_UID

@dataclass(frozen=True)
class ShowCode:
    target: bytes

@dataclass(frozen=True)
class Pake:
    '''20 sid[16] | 36 controller_public[32] | 68 Ya[32]'''
    target: bytes
    sid: bytes
    public: bytes
    share: bytes

@dataclass(frozen=True)
class Salt:
    '''20 salt[16] | 36 u32 iterations: how a unit derives its login
    verifier, to target or every unit.'''
    target: bytes
    salt: bytes
    iterations: int

@dataclass(frozen=True)
class PakeReply:
    '''20 unit_public[32] | 52 Yb[32] | 84 sid[16] | 100 Tb[16]'''
    target: bytes
    flags: int
    '''As sent: CPace binds the whole byte, bits PairFlags does not know
    included.'''
    public: bytes
    share: bytes
    sid: bytes
    tag: bytes

@dataclass(frozen=True)
class Cancel:
    target: bytes

@dataclass(frozen=True)
class MoveRequest:
    '''20 unit[16] | 36 requester_public[32]'''
    target: bytes
    unit: bytes
    public: bytes

@dataclass(frozen=True)
class MoveReply:
    '''1 flags | 20 grant[128]'''
    target: bytes
    flags: int
    grant: bytes

@dataclass(frozen=True)
class MoveGrant:
    '''20 grant[128]'''
    target: bytes
    grant: bytes

AuthMsg = (Challenge | Response | Pubkey | LockedKey | KeyAck | LockedMembers | LockedCarry | LockedHandover | Pair
           | LockedSuccession | Join | ShowCode | Pake | PakeReply | Cancel | MoveRequest | MoveReply | MoveGrant | Salt)

def parse(p:bytes) -> AuthMsg|None:
    '''A 0x5A payload decoded, or None for an unknown op or a length that is
    not exactly the op's.'''
    p = bytes(p)
    if (len(p) < COMMON_LEN):
        return None
    op, target, n = p[0], p[4:20], len(p)
    u32 = lambda at: struct.unpack_from('<I', p, at)[0]
    if (op == AuthOp.CHALLENGE) and (n == CHALLENGE_LEN):
        return Challenge(target, p[20:36])
    if (op == AuthOp.RESPONSE) and (n == CHALLENGE_LEN):
        return Response(target, p[20:36])
    if (op == AuthOp.PUBKEY) and (n == PUBKEY_LEN):
        return Pubkey(target, PairFlags.from_wire(p[1]), p[20:52])
    if (op == AuthOp.KEY) and (n == KEY_LEN):
        return LockedKey(target, p[20:52], u32(52), u32(56), p[60], p[61], p)
    if (op == AuthOp.KEY_ACK) and (n == KEY_ACK_LEN):
        return KeyAck(target, u32(20), u32(24))
    if (op in (AuthOp.MEMBERS, AuthOp.CARRY)) and (n >= 24):
        count = struct.unpack_from('<H', p, 22)[0]
        if (n != MEMBERS_FIXED_LEN + MEMBER_ENTRY_LEN * count):
            return None
        cls = LockedMembers if (op == AuthOp.MEMBERS) else LockedCarry
        return cls(target, p[20], p[21], count, u32(24), p)
    if (op == AuthOp.HANDOVER) and (n == HANDOVER_LEN):
        return LockedHandover(target, p[20:36], p[36:68], u32(68), p)
    if (op == AuthOp.PAIR) and (n == COMMON_LEN):
        return Pair(target)
    if (op == AuthOp.SUCCESSION) and (n == SUCCESSION_LEN):
        return LockedSuccession(target, p[20:52], u32(52), p)
    if (op == AuthOp.JOIN):
        if (target != ZERO_UID):
            return None
        flags = PairFlags.from_wire(p[1])
        if (n == PUBKEY_LEN):
            return Join(replace(flags, pinned=False), p[20:52], None)
        if (n == JOIN_PINNED_LEN) and flags.pinned:
            return Join(flags, p[20:52], p[52:68])
        return None
    if (op == AuthOp.SHOW_CODE) and (n == COMMON_LEN):
        return ShowCode(target)
    if (op == AuthOp.SALT) and (n == SALT_LEN):
        return Salt(target, p[20:36], u32(36))
    if (op == AuthOp.PAKE) and (n == PAKE_LEN):
        return Pake(target, p[20:36], p[36:68], p[68:100])
    if (op == AuthOp.PAKE_REPLY) and (n == PAKE_REPLY_LEN):
        return PakeReply(target, p[1], p[20:52], p[52:84], p[84:100], p[100:116])
    if (op == AuthOp.CANCEL) and (n == COMMON_LEN):
        return Cancel(target)
    if (op == AuthOp.MOVE_REQUEST) and (n == MOVE_REQUEST_LEN):
        return MoveRequest(target, p[20:36], p[36:68])
    if (op == AuthOp.MOVE_REPLY) and (n == MOVE_GRANT_LEN):
        return MoveReply(target, p[1], p[COMMON_LEN:])
    if (op == AuthOp.MOVE_GRANT) and (n == MOVE_GRANT_LEN):
        return MoveGrant(target, p[COMMON_LEN:])
    return None

# ---- builders ----

def challenge(op:int, target:bytes, nonce:bytes) -> bytes:
    '''CHALLENGE or RESPONSE: the nonce after the common bytes.'''
    return bytes(_common(op, target) + nonce)

def pubkey(target:bytes, flags:PairFlags, public:bytes) -> bytes:
    return bytes(_common(AuthOp.PUBKEY, target, flags.to_wire()) + public)

def join(flags:PairFlags, public:bytes, other_mesh:bytes|None) -> bytes:
    '''JOIN: sent to every unit, so its target is all zero. With other_mesh,
    the controller whose keys the sender holds, it is pinned.'''
    wire = (flags.to_wire() & ~FLAG_PINNED) | (FLAG_PINNED if (other_mesh is not None) else 0)
    return bytes(_common(AuthOp.JOIN, ZERO_UID, wire) + public + (other_mesh or b''))

def show_code(target:bytes) -> bytes:
    return bytes(_common(AuthOp.SHOW_CODE, target))

def pake(target:bytes, flags:int, sid:bytes, public:bytes, share:bytes) -> bytes:
    '''PAKE: the controller's half of a CPace run with target.'''
    return bytes(_common(AuthOp.PAKE, target, flags) + sid + public + share)

def salt(target:bytes, salt:bytes, iterations:int) -> bytes:
    '''SALT: how a unit derives its login verifier, to target or every
    unit.'''
    return bytes(_common(AuthOp.SALT, target) + salt + struct.pack('<I', iterations))

def pake_reply(target:bytes, flags:int, public:bytes, share:bytes, sid:bytes, tag:bytes) -> bytes:
    '''PAKE_REPLY: a unit's half of the run, to the controller target.'''
    return bytes(_common(AuthOp.PAKE_REPLY, target, flags) + public + share + sid + tag)

def cancel(target:bytes) -> bytes:
    return bytes(_common(AuthOp.CANCEL, target))

def pair(target:bytes) -> bytes:
    return bytes(_common(AuthOp.PAIR, target))

def key_ack(target:bytes, epoch:int, seq:int) -> bytes:
    return bytes(_common(AuthOp.KEY_ACK, target) + struct.pack('<II', epoch, seq))

def move_request(target:bytes, unit:bytes, public:bytes) -> bytes:
    '''MOVE_REQUEST: the new controller asks the old one, target, to let unit
    move to it, whose key is public.'''
    return bytes(_common(AuthOp.MOVE_REQUEST, target) + unit + public)

def move_reply(target:bytes, approved:bool, grant:bytes) -> bytes:
    '''MOVE_REPLY: the old controller's answer to the new one, target.'''
    return bytes(_common(AuthOp.MOVE_REPLY, target, MOVE_FLAG_APPROVED if approved else 0) + grant)

def move_grant(target:bytes, grant:bytes) -> bytes:
    '''MOVE_GRANT: the new controller passes the grant on to the unit,
    target.'''
    return bytes(_common(AuthOp.MOVE_GRANT, target) + grant)

@dataclass(frozen=True)
class GrantFields:
    '''What a move grant names.'''
    unit: bytes
    old_controller: bytes
    new_controller: bytes
    new_controller_public: bytes
    seq: int

def grant(f:GrantFields, code:int, nonce:bytes, pair_key:bytes) -> bytes:
    '''A move grant for code, locked under the old controller's pair key with
    the unit.'''
    signed = f.unit + f.old_controller + f.new_controller + f.new_controller_public + struct.pack('<I', f.seq)
    text, mac = lock(grant_key(pair_key), nonce, signed, struct.pack('<I', code))
    return signed + nonce + text + mac

def rejected_grant(unit:bytes) -> bytes:
    '''A rejected move's grant: the unit, then zeros.'''
    return bytes(unit) + bytes(GRANT_LEN - 16)

def grant_fields(g:bytes) -> GrantFields:
    '''The grant's fields, as anyone can read them.'''
    return GrantFields(g[0:16], g[16:32], g[32:48], g[48:80], struct.unpack_from('<I', g, 80)[0])

def grant_code(g:bytes, pair_key:bytes) -> int|None:
    '''The code a grant carries, as the unit reads it under its pair key with
    the old controller; None when the mac fails or the code is out of
    range.'''
    text = unlock(grant_key(pair_key), g[GRANT_NONCE_AT:GRANT_CODE_AT], g[:GRANT_SIGNED_LEN],
                  g[GRANT_CODE_AT:GRANT_MAC_AT], g[GRANT_MAC_AT:])
    if (text is None):
        return None
    code = struct.unpack('<I', text)[0]
    return code if (code <= GRANT_CODE_MAX) else None

@dataclass(frozen=True)
class KeyFields:
    '''What a KEY carries besides its lock.'''
    target: bytes
    controller_public: bytes
    epoch: int
    seq: int
    mode: int
    flags: int
    mesh_key: bytes

def key(sender:bytes, f:KeyFields, nonce:bytes, pair_key:bytes) -> bytes:
    '''KEY, sent by sender, locked under pair_key.'''
    p = _common(AuthOp.KEY, f.target) + f.controller_public + struct.pack('<IIBBxx', f.epoch, f.seq, f.mode, f.flags)
    return _lock_tail(p + nonce + f.mesh_key, KEY_NONCE_AT, sender, pair_key)

def members(sender:bytes, target:bytes, page:int, pages:int, seq:int, entries:list[tuple[bytes, bytes]],
            nonce:bytes, pair_key:bytes) -> bytes:
    '''One MEMBERS page, sent by sender, locked under pair_key. entries is this
    page's share of the list, at most MEMBERS_PER_PAGE.'''
    return paged(AuthOp.MEMBERS, sender, target, page, pages, seq, entries, nonce, pair_key)

def paged(op:int, sender:bytes, target:bytes, page:int, pages:int, seq:int, entries:list[tuple[bytes, bytes]],
          nonce:bytes, pair_key:bytes) -> bytes:
    '''One page of op, MEMBERS or CARRY, which share a layout.'''
    p = _common(op, target) + struct.pack('<BBHI4x', page, pages, len(entries), seq) + nonce
    for uid, public in entries:
        p += uid + public
    return _lock_tail(p, MEMBERS_NONCE_AT, sender, pair_key)

def handover(sender:bytes, target:bytes, controller:bytes, controller_public:bytes, seq:int, nonce:bytes,
             pair_key:bytes) -> bytes:
    '''HANDOVER, sent by sender (the old controller), locked under its pair key
    with target.'''
    p = _common(AuthOp.HANDOVER, target) + controller + controller_public + struct.pack('<I8x', seq) + nonce
    return _lock_tail(p, HANDOVER_NONCE_AT, sender, pair_key)

def succession(sender:bytes, target:bytes, controller_public:bytes, seq:int, nonce:bytes, pair_key:bytes) -> bytes:
    '''SUCCESSION, sent by sender (the successor), locked under its pair key
    with target.'''
    p = _common(AuthOp.SUCCESSION, target) + controller_public + struct.pack('<I12x', seq) + nonce
    return _lock_tail(p, SUCCESSION_NONCE_AT, sender, pair_key)
