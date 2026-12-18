######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Frame authentication as one unit runs it: what it takes, what it signs, and
the member side of key management.

Time and randomness come in from the caller, so every rule here runs in a test
without a socket or a clock. Uids are their 16 bytes; times are seconds on any
clock that only moves forward.'''

from __future__ import annotations
from dataclasses import dataclass, field, replace
import os
import struct
from typing import Callable
from . import cpace, msg
from .claim import ClaimCode, PairFlags, PairKey, PairingCode, PasswordSalt
from .crypto import EpochKeys, KeyPair, ct_eq, pake_tag
from .frame import STAMP_MASK, Signed, sign
from .msg import AUTH_OPCODE, MEMBERS_PER_PAGE, AuthOp
from .replay import Dropped, Learnt, Precheck, Replay, ResponseLimit, SendChallenge
from .store import AuthMode, AuthStore, Epoch, Pin, Record

HEADER_LEN = 24
ZERO_UID = bytes(16)
OP_HELLO = 0x00
OP_DISCOVER = 0x01
OP_MESH_OPERATION = 0x3B

PRESENCE_AFTER = 60.0
'''How long a keyed member may go without a verified frame before its plain
hello is taken again, for presence only, and before the controller of the keys
takes its plain frames as a sign it lost the keys.'''
KEYS_LOST_HOLD = 120.0
'''How long a lost-keys or unkeyed mark lasts after the frame that last set
it.'''
SUCCESSION_AFTER = 600.0
'''How long the pinned controller must be silent before a member takes a
SUCCESSION.'''
STALE_EPOCH_EVERY = 60.0
'''How often a keyed peer heard on a dropped key id is reported.'''
HOUR = 3600.0
JOINS_MAX = 16
'''The join requests a mesh controller holds.'''
SALTS_MAX = 32
'''The units whose PasswordSalt a mesh controller holds.'''
JOIN_LISTED = 120.0
'''How long a join request is listed after its last JOIN.'''
JOIN_REJECTED = HOUR
'''How long a rejected unit's join requests are ignored.'''
PAKE_RUNS_MAX = 16
'''The CPace runs a controller holds at once.'''
PAKE_RUN_LIFE = 60.0
'''How long a CPace run waits for its PAKE_REPLY.'''
MOVE_SLOTS = 4
'''The controllers a pinned unit may be moving to at once.'''
MOVE_LIFE = 600.0
'''How long a pinned unit takes a controller's KEY after its last PAIR.'''
PAIRING_ATTEMPTS = 10
'''The wrong codes that lock pairing with another controller.'''
PAIRING_LOCK = 600.0
'''How long pairing with another controller stays locked.'''
RELEASE_WITHIN = 30.0
'''How long after a verified UNREGISTER this unit drops its keys once it
follows no mesh controller.'''
CONTROLLER_SILENT = 600.0
'''How long the pinned controller must be silent before it counts as gone:
this unit then asks to join with PINNED, and takes that controller's PAIR as of
one it moves to.'''
PINNED_JOIN_AFTER_REGISTER = 120.0
'''How long a unit asks to join with PINNED after it dropped a REGISTER of
itself: a plain one from outside its mesh, or one of its own controller under
an epoch it does not hold.'''

MESH_OPERATION_LEN = 40
'''The shortest 0x3B payload that is a mesh operation.'''
MESH_REGISTER = 0
MESH_UNREGISTER = 1
MESH_REPLACE = 2
MESH_PROMOTE = 5

# ---- what the engine reports ----

@dataclass(frozen=True)
class KeysLostMark:
    '''How long a unit's frames have said that keys are missing: the frame
    that set the mark, and the latest that kept it.'''
    since: float
    last: float

@dataclass(frozen=True)
class MoveGrant:
    '''The old controller's approval of a unit's move, which only the unit can
    check: it carries the code the installer reads off the old controller,
    locked for the unit.'''
    grant: bytes = field(repr=False)

    @property
    def unit(self) -> bytes:
        '''The unit it lets move.'''
        return msg.grant_fields(self.grant).unit

    @property
    def seq(self) -> int:
        '''The old controller's key-management seq it carries: a later grant
        for the same move carries a higher one.'''
        return msg.grant_fields(self.grant).seq

class AuthEvent:
    '''Something frame authentication tells the application, through
    MxrCallbacks.on_auth(). Uids are MxrDeviceUid.'''

@dataclass(frozen=True)
class Changed(AuthEvent):
    '''The pinned controller, the epoch keys, the mode or the member list
    changed.'''

@dataclass(frozen=True)
class KeyAcked(AuthEvent):
    '''A verified KEY_ACK addressed to this client.'''
    peer: bytes
    '''The peer that acked.'''
    epoch: int
    '''The epoch it names.'''
    seq: int
    '''The seq of the KEY, HANDOVER or SUCCESSION it answers, or the last
    page's seq of a MEMBERS batch.'''

@dataclass(frozen=True)
class PubkeyReceived(AuthEvent):
    '''A PUBKEY addressed to this client, in answer to its PAIR.
    PairFlags.pairing() says how to pair the unit.'''
    peer: bytes
    flags: PairFlags
    public: bytes

@dataclass(frozen=True)
class PubkeyNotJoined(AuthEvent):
    '''A PUBKEY addressed to this client carried another public key than the
    unit's last JOIN: the pairing fails, as someone else answered for the unit
    or it was reset since.'''
    peer: bytes

@dataclass(frozen=True)
class JoinRequested(AuthEvent):
    '''A unit asked this mesh controller to join it, or asked again with other
    flags or another public key. A JOIN carries no authority: anyone can send
    one for any uid.'''
    peer: bytes
    flags: PairFlags
    public: bytes
    '''Its public key, which the PUBKEY that pairs it must carry.'''
    other_mesh: bytes|None
    '''The controller whose keys it holds, with PairFlags.pinned: it is moving
    from that controller's mesh.'''

@dataclass(frozen=True)
class JoinHeard(AuthEvent):
    '''This mesh controller heard a JOIN, from its member or any other unit,
    other than one whose request it rejected. Reported on every JOIN; a member
    that may pair on upgrade repeats one every 30 seconds. A JOIN carries no
    authority: anyone can send one for any uid.'''
    peer: bytes
    flags: PairFlags
    public: bytes
    other_mesh: bytes|None

@dataclass(frozen=True)
class HandedOver(AuthEvent):
    '''A HANDOVER named this client the controller of the keys: it is now
    pinned to itself. It continues the seq at seq + 65536, pairs with every
    peer, and rekeys with ACTIVATE.'''
    peer: bytes
    '''The controller that handed the keys over.'''
    seq: int

@dataclass(frozen=True)
class StaleEpoch(AuthEvent):
    '''A keyed peer signed under a key id this client does not hold: it lost or
    missed a rekey. Reported at most once a minute per peer and key id.'''
    peer: bytes
    key_id: int
    '''The key id it signed under (auth_key_id() of that epoch's mesh key).'''

@dataclass(frozen=True)
class PakeAgreed(AuthEvent):
    '''A unit answered this client's PAKE (Remote.auth_build_pake(),
    Remote.auth_build_pake_password()) with the code or password the
    installer typed: key is the pair key with it, to store and pass as claimed
    to every KEY, MEMBERS and HANDOVER for it.'''
    peer: bytes
    flags: PairFlags
    '''Its flags, as the run bound them.'''
    key: PairKey

@dataclass(frozen=True)
class WrongCode(AuthEvent):
    '''A unit answered this client's PAKE under another code or password than
    the one the installer typed, or its share was a low-order point. The run
    is over: the installer may type it again, which starts a new run. Wrong
    codes and wrong passwords count towards one lock on the unit.'''
    peer: bytes

@dataclass(frozen=True)
class KeysLost(AuthEvent):
    '''This controller of the keys took peer, a keyed peer, as having lost the
    mesh keys: it sent a plain frame after a minute without a verified one, so
    it stays offline while the mesh keys it. Engine.keys_lost() says since
    when.'''
    peer: bytes

@dataclass(frozen=True)
class KeysFound(AuthEvent):
    '''The KeysLost mark on peer cleared: it sent a verified frame, sent no
    plain frame for 2 minutes, left the member list or paired again.'''
    peer: bytes

@dataclass(frozen=True)
class Unkeyed(AuthEvent):
    '''This unpinned unit heard its mesh controller sign under a key it does
    not hold: that controller still keys it, and drops its plain frames.
    Engine.unkeyed() says since when.'''
    controller: bytes

@dataclass(frozen=True)
class Keyed(AuthEvent):
    '''The Unkeyed mark cleared: this unit pinned, follows another mesh
    controller or none, or heard no such frame for 2 minutes.'''

@dataclass(frozen=True)
class SessionLearnt(AuthEvent):
    '''A RESPONSE taught this client the peer's session: its signed frames
    verify from now on. A frame the peer owes an ack for can go again.'''
    peer: bytes

@dataclass(frozen=True)
class PeerHeard(AuthEvent):
    '''The peer's hello was heard while this client held no record of it, or
    after it had gone offline. A frame the peer owes an ack for can go
    again.'''
    peer: bytes

@dataclass(frozen=True)
class MoveRequested(AuthEvent):
    '''Another controller asks this controller of the keys to let its keyed peer
    unit move to it. A request carries no authority: anyone can send one. The
    member list does not say which keyed peers are management applications:
    leave those out before listing a request. The installer approves it
    (Remote.auth_build_move_approval()) or rejects it
    (Remote.auth_build_move_rejection()).'''
    peer: bytes
    '''The controller asking.'''
    unit: bytes
    public: bytes
    '''Its public key, which the grant names: the fingerprint the installer
    approves.'''

@dataclass(frozen=True)
class MoveReplied(AuthEvent):
    '''The controller asked to let unit move (Remote.auth_build_move_request())
    answered. Nothing authenticates it here: a forged approval gets no further
    than a pairing that fails, and a forged rejection only stops the move. Act
    on it only for a move this client started, from the controller it
    asked.'''
    peer: bytes
    '''The controller that answered.'''
    unit: bytes
    grant: MoveGrant|None
    '''The grant when it approved, naming this client and its public key, to
    pass on to the unit before every PAKE for it
    (Remote.auth_build_move_grant()); None when it rejected.'''

@dataclass(frozen=True)
class CarryFrame:
    '''One CARRY page as received, still locked (CarryReceived).'''
    header: bytes = field(repr=False)
    page: msg.LockedCarry

    @property
    def seq(self) -> int:
        '''The page's seq, which its KEY_ACK names: the page number plus
        one.'''
        return self.page.seq

    @property
    def sender(self) -> bytes:
        '''The controller that sent it.'''
        return _sender_of(self.header)

@dataclass(frozen=True)
class CarryReceived(AuthEvent):
    '''A controller of the keys this client paired, and gave its KEY, lists the
    units it brings along: one CARRY page, sent until acked. Nothing is
    checked but its shape: open it under the pair key with the sender
    (Remote.auth_open_carry()), then ack its seq
    (Remote.auth_build_key_ack()), every copy alike.'''
    peer: bytes
    '''The controller moving to this one.'''
    frame: CarryFrame
    '''The page, still locked.'''

@dataclass(frozen=True)
class PasswordSaltReceived(AuthEvent):
    '''A unit with PairFlags.password told how it derives its login verifier:
    after its PUBKEY to this client, or after a JOIN this mesh controller
    lists, when it changed. Nothing authenticates it: a wrong salt only makes
    the password run fail. Remote.auth_password_salt() keeps the latest.'''
    peer: bytes
    salt: PasswordSalt

def _carry_shaped(p:msg.LockedCarry) -> bool:
    '''A CARRY page within its batch: at most CARRY_PAGES_MAX pages, each
    carrying seq page + 1, and a page's share of the list.'''
    return (p.page < p.pages) and (p.pages <= msg.CARRY_PAGES_MAX) and (p.seq == p.page + 1) \
        and (p.count <= MEMBERS_PER_PAGE)

# ---- what the engine hands the caller ----

@dataclass(frozen=True)
class Outbound:
    '''A frame the engine wants sent: a 0x5A op, or a directed discover.'''
    opcode: int
    payload: bytes
    to: bytes
    '''The unit it is for: sent to it alone when it is known, else to every
    unit.'''

@dataclass(frozen=True)
class Verdict:
    '''What to do with a received datagram: drop it (frame None), or handle
    frame, the datagram as it would have arrived unsigned.'''
    frame: bytes|None
    verified: bool = False
    '''Its tag verified under a key this unit holds.'''
    authority: bool = True
    '''It may act as management or as the mesh controller.'''

DROP = Verdict(None)

@dataclass
class _MembersBatch:
    first: int
    pages: int
    got: list[list[tuple[bytes, bytes]]|None]

@dataclass
class _PakeRun:
    '''The controller's half of one CPace run with a unit.'''
    sid: bytes
    scalar: bytes = field(repr=False)
    share: bytes
    member_public: bytes
    started: float

@dataclass
class Joining:
    '''One unit's join request, as a mesh controller holds it.'''
    flags: PairFlags
    public: bytes
    other_mesh: bytes|None
    heard: float
    rejected: float|None = None
    '''When the installer rejected it: its JOINs are ignored for an hour.'''

    def rejected_at(self, now:float) -> bool:
        return (self.rejected is not None) and ((now - self.rejected) < JOIN_REJECTED)

    def listed_at(self, now:float) -> bool:
        return not self.rejected_at(now) and ((now - self.heard) < JOIN_LISTED)

@dataclass
class _PlainCount:
    hour: int = 0
    this: int = 0
    last: int = 0

@dataclass
class _MoveSlot:
    '''A controller a pinned unit is moving to: it answered its PAIR.'''
    uid: bytes
    heard: float
    '''Its last PAIR.'''
    counted: bool = False
    '''A wrong code was counted since that PAIR.'''

class JoinFrom:
    '''How a unit takes a JOIN, by its own role and the sender's.'''
    IGNORED = 0
    '''It is not a mesh controller: it ignores JOINs.'''
    MEMBER = 1
    '''From its mesh member: reported, not listed as a request.'''
    STRANGER = 2
    '''From any other unit: reported, and listed as a request.'''

def _u16(b:bytes, at:int) -> int|None:
    return struct.unpack_from('<H', b, at)[0] if (len(b) >= at + 2) else None

def _sender_of(frame:bytes) -> bytes:
    return bytes(frame[4:20])

class Engine:
    '''One unit's frame authentication.'''

    def __init__(self, store:AuthStore, me:bytes, now:float, random:Callable[[int], bytes]=os.urandom) -> None:
        '''Load the record store holds. A record that cannot be read is treated
        as none: the unit starts unpaired and signs nothing.'''
        try:
            loaded = store.load()
        except OSError:
            loaded = None
        rec = (Record.decode(loaded) if (loaded is not None) else None) or Record()
        self._store = store
        self.me = bytes(me)
        self._random = random
        self._started = now
        self.rec = Record()
        self.keys:KeyPair|None = None
        self.current:EpochKeys|None = None
        self.next:EpochKeys|None = None
        self._replay = Replay()
        self._responses = ResponseLimit()
        self._counter = 0
        self._expect_pairing:bytes|None = None
        '''The controller a management application was told to pair with.'''
        self._pair_asked_by:bytes|None = None
        '''The controller whose PAIR this unit answered, while nothing is
        pinned.'''
        self._members_rx:_MembersBatch|None = None
        self._handed_over_from:tuple[bytes, int]|None = None
        '''The controller a HANDOVER moved the pin away from, and its seq.'''
        self._last_verified:dict[bytes, float] = {}
        self._pinned_heard:float|None = None
        self._stale_reported:dict[tuple[bytes, int], float] = {}
        self._plain_counts:dict[bytes, _PlainCount] = {}
        self._lost:dict[bytes, tuple[KeysLostMark, bytes|None]] = {}
        '''The keyed peers this controller of the keys takes as having lost the
        keys, with the public key each had in the member list then.'''
        self._mesh_controller = ZERO_UID
        '''The mesh controller this unit follows, all zero for none.'''
        self._unkeyed:tuple[KeysLostMark, bytes]|None = None
        '''Since when this unpinned unit's mesh controller signs under a key it
        does not hold, and that controller.'''
        self._events:list[AuthEvent] = []
        self.verified_frames = 0
        '''How many received frames verified since this client started.'''
        self._moving:list[_MoveSlot] = []
        '''The controllers this pinned unit is moving to.'''
        self._locked_until:float|None = (now + PAIRING_LOCK) if rec.pairing_locked else None
        '''Until when pairing with another controller is locked.'''
        self._release_until:float|None = None
        '''Until when a verified UNREGISTER releases the keys, once this unit
        follows no mesh controller.'''
        self._register_dropped:float|None = None
        '''When a REGISTER of this unit was dropped: a plain one from outside
        the mesh, or its own controller's under an epoch it does not hold.'''
        self._dropped = False
        '''The pinned controller registered this unit under an epoch it does not
        hold: it dropped this unit, and counts as gone until heard. Nothing
        verifies that REGISTER, so this is a hint and never proof.'''
        self._joins:dict[bytes, Joining] = {}
        '''The join requests this unit took as a mesh controller.'''
        self._pake_runs:dict[bytes, _PakeRun] = {}
        self._salts:dict[bytes, tuple[PasswordSalt, float]] = {}
        '''The latest SALT of each unit, and when it arrived.'''
        '''The CPace runs this unit started as the controller of the keys.'''
        self._session = self._fresh_session()
        self._adopt(rec)

    def __repr__(self) -> str:
        return f'Engine(me={self.me.hex()}, mode={self.rec.mode.name}, epoch={self.epoch})'

    def _fresh_session(self) -> int:
        while True:
            s = struct.unpack('<I', self._random(4))[0]
            if (s != 0):
                return s

    def _adopt(self, rec:Record) -> None:
        '''Make rec the state, deriving the keys it implies. A controller that
        dropped this unit no longer counts as gone: the record pins another,
        none, or the same one by a KEY.'''
        self._dropped = False
        self.keys = KeyPair(rec.secret) if (rec.secret is not None) else None
        self.current = EpochKeys(rec.current.key) if (rec.current is not None) else None
        self.next = EpochKeys(rec.next.key) if (rec.next is not None) else None
        self.rec = rec

    def _persist(self) -> None:
        try:
            self._store.save(self.rec.encode())
        except OSError:
            pass
        self._events.append(Changed())

    def take_events(self) -> list[AuthEvent]:
        events, self._events = self._events, []
        return events

    @property
    def key_id(self) -> int|None:
        '''The current epoch's key id, None while no key is held.'''
        return None if (self.current is None) else self.current.key_id

    @property
    def epoch(self) -> int:
        '''The current epoch, or 0 while no key is held.'''
        return 0 if (self.rec.current is None) else self.rec.current.number

    @property
    def public(self) -> bytes|None:
        return None if (self.keys is None) else self.keys.public

    def key_pair(self) -> KeyPair:
        '''This unit's key pair, made now if it has none.'''
        if (self.keys is not None):
            return self.keys
        self.rec.secret = self._random(32)
        self.keys = KeyPair(self.rec.secret)
        self._persist()
        return self.keys

    def _is_member(self, uid:bytes) -> bool:
        return (uid != self.me) and any(u == uid for u, _ in self.rec.members)

    def _member_public(self, uid:bytes) -> bytes|None:
        return next((p for u, p in self.rec.members if (u == uid)), None)

    def _keys_for(self, key_id:int) -> EpochKeys|None:
        return next((k for k in (self.current, self.next) if (k is not None) and (k.key_id == key_id)), None)

    def _signing(self) -> bool:
        return (self.current is not None) and (self.rec.mode != AuthMode.OFF)

    def expect_pairing(self, controller:bytes|None) -> None:
        self._expect_pairing = controller

    def forget(self) -> None:
        '''Delete the key pair, the keys, the pin and the member list.'''
        try:
            self._store.clear()
        except OSError:
            pass
        self._adopt(Record())
        self._replay.clear()
        self._pair_asked_by = None
        self._members_rx = None
        self._handed_over_from = None
        self._pake_runs.clear()
        self._moving.clear()
        self._locked_until = None
        self._release_until = None
        self._register_dropped = None
        self._events.append(Changed())

    # ---- admission ----

    def claim_code(self) -> ClaimCode|None:
        '''This unit's claim code, making its key pair now if it has none. A
        pinned unit keeps it, to move to another mesh; None on the controller
        of the keys, which never moves.'''
        if self.key_controller:
            return None
        return ClaimCode(self.key_pair().claim_code())

    def claim_code_held(self) -> ClaimCode|None:
        '''This unit's claim code while it has a key pair and is not the
        controller of the keys.'''
        if (self.keys is None) or self.key_controller:
            return None
        return ClaimCode(self.keys.claim_code())

    @property
    def key_controller(self) -> bool:
        return (self.rec.pin is not None) and (self.rec.pin.uid == self.me)

    # ---- moving to another mesh ----

    def pairing_lock_left(self, now:float) -> float|None:
        '''What is left of the pairing lock, None while pairing is open.'''
        if (self._locked_until is None):
            return None
        left = self._locked_until - now
        return left if (left > 0) else None

    def _pairing_locked(self, now:float) -> bool:
        '''Whether pairing with another controller is locked now. A lock that
        ran out is cleared.'''
        if (self.pairing_lock_left(now) is not None):
            return True
        if (self._locked_until is not None):
            self._locked_until = None
            self.rec.pairing_locked = False
            self._persist()
        return False

    def unlock_pairing(self) -> None:
        '''End a pairing lock and clear the wrong codes counted.'''
        self._locked_until = None
        if self.rec.pairing_locked or (self.rec.pairing_attempts != 0):
            self.rec.pairing_locked = False
            self.rec.pairing_attempts = 0
            self._persist()

    def _count_wrong_code(self, now:float) -> None:
        '''Count a wrong code; the tenth locks pairing with another controller.
        Only pinning a controller, which also ends a lock, an unlock or a lock
        clears the count: a KEY of its own controller leaves it.'''
        self.rec.pairing_attempts = min(255, self.rec.pairing_attempts + 1)
        if (self.rec.pairing_attempts >= PAIRING_ATTEMPTS):
            self.rec.pairing_attempts = 0
            self.rec.pairing_locked = True
            self._locked_until = now + PAIRING_LOCK
        self._persist()

    def _hear_pinned(self, now:float) -> None:
        '''Note a frame of the pinned controller that counts as hearing it.'''
        self._pinned_heard = now
        self._dropped = False

    def _controller_gone(self, now:float) -> bool:
        '''Whether the pinned controller counts as gone: silent for
        CONTROLLER_SILENT, or it dropped this unit and has not been heard
        since.'''
        heard = self._started if (self._pinned_heard is None) else self._pinned_heard
        return self._dropped or ((now - heard) >= CONTROLLER_SILENT)

    def _moves_to(self, sender:bytes, now:float) -> bool:
        '''Whether this pinned unit answers sender's PAIR as of a controller it
        moves to: one other than its own, or its own once gone.'''
        pin = self.rec.pin
        if (pin is None) or (pin.uid == self.me) or (sender == self.me):
            return False
        if (sender == pin.uid) and not self._controller_gone(now):
            return False
        return not self._pairing_locked(now)

    def _hear_mover(self, sender:bytes, now:float) -> None:
        '''Take sender's PAIR into the controllers this unit moves to. A fifth
        replaces the one heard from longest ago.'''
        self._moving = [s for s in self._moving if ((now - s.heard) < MOVE_LIFE) and (s.uid != sender)]
        if (len(self._moving) >= MOVE_SLOTS):
            self._moving.remove(min(self._moving, key=lambda s: s.heard))
        self._moving.append(_MoveSlot(sender, now))

    def _mover(self, sender:bytes, now:float) -> _MoveSlot|None:
        return next((s for s in self._moving if (s.uid == sender) and ((now - s.heard) < MOVE_LIFE)), None)

    def _note_unregister(self, sender:bytes, frame:bytes, now:float) -> None:
        '''A verified UNREGISTER from the pinned controller: the keys go once
        this unit follows no mesh controller, within 30 seconds.'''
        pin = self.rec.pin
        if (pin is None) or (pin.uid != sender) or (pin.uid == self.me):
            return
        if (_u16(frame, 20) != OP_MESH_OPERATION):
            return
        p = frame[HEADER_LEN:]
        if (len(p) >= MESH_OPERATION_LEN) and (p[0] == MESH_UNREGISTER) and (p[4:20] == self.me):
            self._release_until = now + RELEASE_WITHIN

    def left_mesh(self, now:float) -> None:
        '''This unit follows no mesh controller any more: within 30 seconds of a
        verified UNREGISTER, it drops its pin and keys and pairs as a new unit,
        keeping its key pair.'''
        until, self._release_until = self._release_until, None
        if (until is not None) and (now < until):
            self._release()

    def _release(self) -> None:
        self._adopt(Record(secret=self.rec.secret, pairing_attempts=self.rec.pairing_attempts,
                           pairing_locked=self.rec.pairing_locked))
        self._pair_asked_by = None
        self._members_rx = None
        self._handed_over_from = None
        self._pinned_heard = None
        self._moving.clear()
        self._register_dropped = None
        self._persist()

    def join(self, now:float) -> bytes|None:
        '''The JOIN this unit sends now: plain while it has pinned no controller;
        with PINNED for two minutes after it dropped a REGISTER of itself, and
        while its controller counts as gone. None when none is due.'''
        public = self.key_pair().public
        flags = self.pair_flags()
        pin = self.rec.pin
        if (pin is None):
            return msg.join(flags, public, None)
        if (pin.uid == self.me):
            return None
        asked = (self._register_dropped is not None) and ((now - self._register_dropped) < PINNED_JOIN_AFTER_REGISTER)
        return msg.join(flags, public, pin.uid) if (asked or self._controller_gone(now)) else None

    def pair_flags(self) -> PairFlags:
        '''The flags this unit's PUBKEY and JOIN carry.'''
        return PairFlags(claim=True, pinned=(self.rec.pin is not None))

    def joins(self, now:float) -> list[tuple[bytes, Joining]]:
        '''The join requests listed: heard within two minutes, not rejected, and
        from a unit that is not a keyed peer.'''
        return sorted(((uid, j) for uid, j in self._joins.items() if j.listed_at(now) and not self._is_member(uid)),
                      key=lambda e: e[0])

    def reject_join(self, peer:bytes, now:float) -> bool:
        '''Reject peer's join request: its JOINs are ignored for an hour. False
        when no request from it is held.'''
        if ((j := self._joins.get(peer)) is None):
            return False
        j.rejected = now
        return True

    def start_pake(self, member:bytes, member_public:bytes, code:PairingCode, now:float) -> bytes|None:
        '''Start a CPace run with member, whose public key is member_public,
        under the code the installer typed, and return its PAKE. A run already
        held with member is dropped, as is the oldest when PAKE_RUNS_MAX are
        held. None for a low-order member_public.'''
        return self._start_run(member, member_public, code.ascii, cpace.pake_ci(self.me, member), 0, now)

    def start_pake_password(self, member:bytes, member_public:bytes, verifier:bytes, salt:PasswordSalt,
                            now:float) -> bytes|None:
        '''start_pake() under the unit's login verifier, which it derives with
        salt.'''
        ci = cpace.pake_ci_password(self.me, member, salt.salt, salt.iterations)
        return self._start_run(member, member_public, bytes(verifier), ci, msg.PAKE_FLAG_PASSWORD, now)

    def _start_run(self, member:bytes, member_public:bytes, prs:bytes, ci:bytes, flags:int,
                   now:float) -> bytes|None:
        keys = self.key_pair()
        if not keys.pairs_with(member_public):
            return None
        sid = self._random(16)
        scalar = self._random(32)
        g = cpace.calculate_generator(prs, ci, sid)
        if ((share := cpace.scalar_mult(scalar, g)) is None):
            return None
        self._pake_runs.pop(member, None)
        if (len(self._pake_runs) >= PAKE_RUNS_MAX):
            del self._pake_runs[min(self._pake_runs, key=lambda u: self._pake_runs[u].started)]
        self._pake_runs[member] = _PakeRun(sid, scalar, share, bytes(member_public), now)
        return msg.pake(member, flags, sid, keys.public, share)

    def _take_salt(self, sender:bytes, to_me:bool, salt:PasswordSalt, now:float) -> None:
        '''Keep a unit's SALT: one to this client answers its PAIR, one to every
        unit follows a JOIN, kept only from a unit whose request this mesh
        controller holds. The oldest goes once SALTS_MAX units are held.'''
        if not to_me and (sender not in self._joins):
            return
        held = self._salts.get(sender)
        changed = (held is None) or (held[0] != salt)
        if (held is None) and (len(self._salts) >= SALTS_MAX):
            del self._salts[min(self._salts, key=lambda u: self._salts[u][1])]
        self._salts[sender] = (salt, now)
        if to_me or changed:
            self._events.append(PasswordSaltReceived(sender, salt))

    def password_salt(self, peer:bytes) -> PasswordSalt|None:
        '''The latest SALT peer sent.'''
        held = self._salts.get(peer)
        return None if (held is None) else held[0]

    def _take_pake_reply(self, sender:bytes, reply:msg.PakeReply, now:float) -> None:
        '''Take a PAKE_REPLY to a run this unit holds with sender. A reply for
        another sid or from another public key leaves the run waiting; any
        other reply ends it.'''
        run = self._pake_runs.get(sender)
        if (run is None):
            return
        if ((now - run.started) >= PAKE_RUN_LIFE):
            del self._pake_runs[sender]
            return
        if (run.sid != reply.sid) or (run.member_public != reply.public):
            return
        del self._pake_runs[sender]
        keys = self.key_pair()
        agreed = None
        if ((k := cpace.secret_point(run.scalar, reply.share)) is not None):
            isk = cpace.isk(run.sid, k, run.share, keys.public, reply.share, reply.public + bytes([reply.flags]))
            if ct_eq(pake_tag(isk), reply.tag):
                agreed = keys.pake_pair_key(reply.public, isk)
        if (agreed is not None):
            self._events.append(PakeAgreed(sender, PairFlags.from_wire(reply.flags), PairKey(agreed)))
        else:
            self._events.append(WrongCode(sender))

    def _hear_join(self, sender:bytes, join_from:int, join:msg.Join, now:float) -> None:
        if (join_from == JoinFrom.IGNORED) or (sender == self.me):
            return
        if ((held := self._joins.get(sender)) is not None) and held.rejected_at(now):
            return
        if (join_from == JoinFrom.STRANGER):
            self._take_join(sender, join, now)
        self._events.append(JoinHeard(sender, join.flags, join.public, join.other_mesh))

    def _take_join(self, sender:bytes, join:msg.Join, now:float) -> None:
        if (sender == self.me) or self._is_member(sender):
            return
        held = self._joins.get(sender)
        if (held is not None) and held.rejected_at(now):
            return
        if (held is None) and (len(self._joins) >= JOINS_MAX):
            del self._joins[min(self._joins, key=lambda u: self._joins[u].heard)]
        unchanged = (held is not None) and held.listed_at(now) and (held.public == join.public) \
            and (held.flags == join.flags) and (held.other_mesh == join.other_mesh)
        self._joins[sender] = Joining(join.flags, join.public, join.other_mesh, now)
        if not unchanged:
            self._events.append(JoinRequested(sender, join.flags, join.public, join.other_mesh))

    def pin_to(self, controller:bytes, public:bytes, now:float) -> bool:
        '''Pin controller as the controller of the keys, keeping the epoch keys,
        mode, member list and seqs: a controller that handed the keys over goes
        on as a member. False, changing nothing, for a low-order public key.'''
        keys = self.key_pair()
        if ((pair_key := keys.pair_key(controller, public, self.me, keys.public)) is None):
            return False
        self.rec.pin = Pin(bytes(controller), bytes(public), pair_key)
        self._hear_pinned(now)
        self._persist()
        return True

    def set_record(self, rec:Record) -> None:
        '''Replace the whole record: for the controller of the keys, which sets
        its own state.'''
        self._adopt(rec)
        self._persist()

    # ---- receive ----

    def inbound(self, data:bytes, ceiling:int, now:float, out:list[Outbound]) -> Verdict:
        '''Apply rules 1-9 to a received datagram. ceiling is the newest stamp
        this unit takes.'''
        data = bytes(data)
        if (len(data) < HEADER_LEN) or (data[:2] != b'P8'):
            return DROP
        protocol = _u16(data, 2) or 0
        if not (protocol & ~STAMP_MASK):
            return self._plain(data, now)
        stamp = protocol & STAMP_MASK
        signed = Signed.parse(data)
        if (signed is None):
            return DROP
        sender = signed.sender
        if (stamp > ceiling) or (stamp == 2) or (sender == self.me):
            return DROP
        keys = self._keys_for(signed.key_id)
        if (keys is None):
            if (self.rec.pin is None) and (sender == self._mesh_controller):
                self._mark_unkeyed(sender, now)
            if self._is_member(sender):
                self._report_stale(sender, signed.key_id, now)
            if ((frame := signed.strip_unsealed()) is None):
                return DROP
            self._note_dropped(sender, frame, now)
            return self._plain(frame, now)
        session, counter = signed.session, signed.counter
        check = self._replay.precheck(sender, session, counter, signed.tag, now)
        if (check == Precheck.COPY):
            # The same counter and tag are no proof of the same frame: only
            # the tag, checked, binds the bytes it came with.
            if not signed.verify(keys):
                return DROP
            return self._verified(sender, signed.strip(keys), now)
        if (check == Precheck.REPLAY) or not signed.verify(keys):
            return DROP
        if (check == Precheck.VERIFY):
            self._replay.accept(sender, counter, signed.tag, now)
            return self._verified(sender, signed.strip(keys), now)
        frame = signed.strip(keys)
        result = self._replay.unknown(sender, session, counter, self._response_nonce(frame), now,
                                      lambda: self._random(16))
        if isinstance(result, Learnt):
            self._heard_verified(sender, now)
            self._events.append(SessionLearnt(sender))
            out.append(Outbound(OP_DISCOVER, sender, sender))
        elif isinstance(result, SendChallenge):
            out.append(Outbound(AUTH_OPCODE, msg.challenge(AuthOp.CHALLENGE, sender, result.nonce), sender))
        # While its session is being learnt, a hello that verifies makes its
        # sender known, and carries nothing else.
        if (_u16(frame, 20) == OP_HELLO):
            return Verdict(frame, verified=False, authority=False)
        return DROP

    def _response_nonce(self, frame:bytes) -> bytes|None:
        '''The nonce of a RESPONSE addressed to this unit.'''
        if (_u16(frame, 20) != AUTH_OPCODE):
            return None
        m = msg.parse(frame[HEADER_LEN:])
        return m.nonce if isinstance(m, msg.Response) and (m.target == self.me) else None

    def heard(self, peer:bytes) -> None:
        '''Report that peer's hello was heard while this client held no record
        of it, or after it had gone offline.'''
        self._events.append(PeerHeard(peer))

    def last_verified(self, peer:bytes) -> float|None:
        '''When peer last sent a frame that verified, since this client
        started.'''
        return self._last_verified.get(peer)

    @property
    def controller_heard(self) -> float|None:
        '''When the pinned controller was last heard as the succession rule
        counts it: a verified frame, or in mode off any frame.'''
        return self._pinned_heard

    def _heard_verified(self, sender:bytes, now:float) -> None:
        self.verified_frames += 1
        self._last_verified[sender] = now
        if (self._lost.pop(sender, None) is not None):
            self._events.append(KeysFound(sender))
        if (self.rec.pin is not None) and (self.rec.pin.uid == sender):
            self._hear_pinned(now)

    def _verified(self, sender:bytes, frame:bytes, now:float) -> Verdict:
        self._heard_verified(sender, now)
        self._note_unregister(sender, frame, now)
        return Verdict(frame, verified=True, authority=True)

    def _report_stale(self, peer:bytes, key_id:int, now:float) -> None:
        last = self._stale_reported.get((peer, key_id))
        if (last is None) or ((now - last) >= STALE_EPOCH_EVERY):
            self._stale_reported[(peer, key_id)] = now
            self._events.append(StaleEpoch(peer, key_id))

    def _plain(self, frame:bytes, now:float) -> Verdict:
        '''Rules 7-9, for a frame that carries no tag this unit verified.'''
        sender = _sender_of(frame)
        if (self.rec.pin is not None) and (self.rec.pin.uid == sender) and (self.rec.mode == AuthMode.OFF):
            self._hear_pinned(now)
        if (self.current is None) or (self.rec.mode == AuthMode.OFF):
            return Verdict(frame, authority=True)
        if self._is_member(sender):
            return self._plain_from_member(frame, sender, now)
        if self._changes_my_membership(frame):
            if self._registers_me(frame):
                self._register_dropped = now
            return DROP
        return Verdict(frame, authority=(self.rec.mode == AuthMode.SIGNING))

    def _quiet_since(self, sender:bytes, now:float) -> float:
        return now - self._last_verified.get(sender, self._started)

    def _plain_from_member(self, frame:bytes, sender:bytes, now:float) -> Verdict:
        opcode = _u16(frame, 20)
        quiet = self._quiet_since(sender, now) >= PRESENCE_AFTER
        # Every 0x5A op but RESPONSE and KEY_ACK goes unsigned by design: a
        # lock under the pair key, or the op's own checks, authenticate it.
        plain_by_design = (opcode == AUTH_OPCODE) and (len(frame) > HEADER_LEN) \
            and (frame[HEADER_LEN] not in (AuthOp.RESPONSE, AuthOp.KEY_ACK))
        if not plain_by_design and (opcode != OP_HELLO) and quiet:
            self._count_plain(sender, now)
        if not plain_by_design and quiet and self.key_controller:
            self._mark_lost(sender, now)
        if plain_by_design or ((opcode == OP_HELLO) and quiet):
            return Verdict(frame, authority=False)
        return DROP

    def _hour(self, now:float) -> int:
        return int((now - self._started) // HOUR)

    def _count_plain(self, sender:bytes, now:float) -> None:
        hour = self._hour(now)
        c = self._plain_counts.setdefault(sender, _PlainCount())
        if (c.hour != hour):
            c.last = c.this if (c.hour + 1 == hour) else 0
            c.this = 0
            c.hour = hour
        c.this += 1

    def plain_frames(self, peer:bytes, now:float) -> tuple[int, int]:
        '''The plain frames a keyed peer sent while it had sent no verified
        frame for a minute: this hour and the hour before.'''
        hour, c = self._hour(now), self._plain_counts.get(peer)
        if (c is not None) and (c.hour == hour):
            return (c.this, c.last)
        if (c is not None) and (c.hour + 1 == hour):
            return (0, c.this)
        return (0, 0)

    def _mark_lost(self, peer:bytes, now:float) -> None:
        held = self._lost.get(peer)
        if (held is None):
            self._lost[peer] = (KeysLostMark(now, now), self._member_public(peer))
            self._events.append(KeysLost(peer))
        else:
            self._lost[peer] = (replace(held[0], last=now), held[1])

    def _mark_unkeyed(self, controller:bytes, now:float) -> None:
        if (self._unkeyed is None):
            self._unkeyed = (KeysLostMark(now, now), controller)
            self._events.append(Unkeyed(controller))
        else:
            self._unkeyed = (replace(self._unkeyed[0], last=now), controller)

    def _clear_unkeyed(self) -> None:
        if (self._unkeyed is not None):
            self._unkeyed = None
            self._events.append(Keyed())

    def keys_lost(self, peer:bytes) -> KeysLostMark|None:
        '''Since when this controller of the keys takes peer as having lost the
        keys, None while it does not.'''
        held = self._lost.get(peer)
        return None if (held is None) else held[0]

    def keys_lost_peers(self) -> list[tuple[bytes, KeysLostMark]]:
        '''The keyed peers this controller of the keys takes as having lost the
        keys, with since when, by uid.'''
        return [(peer, held[0]) for peer, held in sorted(self._lost.items())]

    def unkeyed(self) -> KeysLostMark|None:
        '''Since when this unpinned unit's mesh controller signs under a key it
        does not hold, None while it does not.'''
        return None if (self._unkeyed is None) else self._unkeyed[0]

    def set_mesh_controller(self, controller:bytes) -> None:
        '''Follow controller as mesh controller, all zero for none. The Unkeyed
        mark holds only while this unit follows the controller that set it.'''
        self._mesh_controller = bytes(controller)
        if (self._unkeyed is not None) and (self._unkeyed[1] != self._mesh_controller):
            self._clear_unkeyed()

    def tick(self, now:float) -> None:
        '''Clear the marks that lapsed, once a second: a lost-keys mark after 2
        minutes without a plain frame, or when its peer left the member list or
        paired again; the unkeyed mark after 2 minutes without such a frame, or
        once this unit pinned.'''
        for peer, (mark, public) in sorted(self._lost.items()):
            if ((now - mark.last) >= KEYS_LOST_HOLD) or (self._member_public(peer) != public):
                del self._lost[peer]
                self._events.append(KeysFound(peer))
        if (self._unkeyed is not None) and \
                ((self.rec.pin is not None) or ((now - self._unkeyed[0].last) >= KEYS_LOST_HOLD)):
            self._clear_unkeyed()

    def _changes_my_membership(self, frame:bytes) -> bool:
        '''Rule 8: a plain mesh operation that would change this unit's
        membership or controller.'''
        if (_u16(frame, 20) != OP_MESH_OPERATION):
            return False
        p = frame[HEADER_LEN:]
        if (len(p) < MESH_OPERATION_LEN):
            return False
        if p[0] in (MESH_REGISTER, MESH_UNREGISTER):
            return p[4:20] == self.me
        return p[0] in (MESH_REPLACE, MESH_PROMOTE)

    def _note_dropped(self, sender:bytes, frame:bytes, now:float) -> None:
        '''Note a REGISTER of this pinned unit from its own controller under an
        epoch it does not hold: that controller dropped it.'''
        pin = self.rec.pin
        if (pin is not None) and (pin.uid == sender) and (pin.uid != self.me) and self._registers_me(frame):
            self._dropped = True
            self._register_dropped = now

    def _registers_me(self, frame:bytes) -> bool:
        '''A REGISTER of this unit.'''
        p = frame[HEADER_LEN:]
        return (_u16(frame, 20) == OP_MESH_OPERATION) and (len(p) >= MESH_OPERATION_LEN) \
            and (p[0] == MESH_REGISTER) and (p[4:20] == self.me)

    # ---- send ----

    def outbound(self, frame:bytes, direct_to:bytes|None) -> list[bytes]:
        '''The datagrams to write for frame, an unsigned frame this unit built.
        direct_to is the one unit it goes to alone, if any.'''
        frame = bytes(frame)
        opcode = _u16(frame, 20)
        op = frame[HEADER_LEN] if (len(frame) > HEADER_LEN) else None
        always_signed = (opcode == AUTH_OPCODE) and (op in (AuthOp.RESPONSE, AuthOp.KEY_ACK))
        never_signed = (opcode == AUTH_OPCODE) and not always_signed
        if (self.current is None) or never_signed:
            return [frame]
        if always_signed:
            return [self._sign(frame)]
        if not self._signing() or ((direct_to is not None) and not self._is_member(direct_to)):
            return [frame]
        signed = self._sign(frame)
        return [signed, frame] if (opcode == OP_HELLO) else [signed]

    def _sign(self, frame:bytes) -> bytes:
        if (self._counter == 0xFFFFFFFF):
            self._session = self._fresh_session()
            self._counter = 0
        self._counter += 1
        assert (self.current is not None), 'signing needs a current key'
        return sign(frame, self.current, self._session, self._counter, False)

    # ---- key management, member side ----

    def on_auth(self, frame:bytes, verified:bool, mesh_controller:bytes, join_from:int, now:float,
                out:list[Outbound]) -> None:
        '''Handle a 0x5A frame: from a sender whose hello this unit has, or a
        CHALLENGE or KEY_ACK from any sender. frame is the frame as handed on:
        unsigned, flags cleared. mesh_controller is the unit this one stores as
        its mesh controller, all zero for none. join_from says how this unit
        takes the sender's JOIN.'''
        frame = bytes(frame)
        if ((m := msg.parse(frame[HEADER_LEN:])) is None):
            return
        target, sender = m.target, _sender_of(frame)
        if (target != ZERO_UID) and (target != self.me):
            return
        header = frame[:HEADER_LEN]
        if isinstance(m, msg.Challenge):
            if (self.current is not None) and self._responses.allow(sender, now):
                out.append(Outbound(AUTH_OPCODE, msg.challenge(AuthOp.RESPONSE, sender, m.nonce), sender))
        elif isinstance(m, msg.Pair):
            if (self.rec.pin is None):
                in_no_mesh = (mesh_controller == ZERO_UID) and (sender != self.me)
                asked = in_no_mesh or (sender == mesh_controller) or (sender == self._expect_pairing)
                if asked:
                    self._pair_asked_by = sender
            else:
                asked = self._moves_to(sender, now)
                if asked:
                    self._hear_mover(sender, now)
            if asked:
                public = self.key_pair().public
                out.append(Outbound(AUTH_OPCODE, msg.pubkey(sender, self.pair_flags(), public), sender))
        elif isinstance(m, msg.LockedKey):
            self._take_key(sender, header, m, now, out)
        elif isinstance(m, msg.LockedMembers):
            self._take_members(sender, header, m, out)
        elif isinstance(m, msg.LockedHandover):
            self._take_handover(sender, header, m, out)
        elif isinstance(m, msg.LockedSuccession):
            self._take_succession(sender, header, m, now, out)
        elif isinstance(m, msg.KeyAck) and verified:
            self._joins.pop(sender, None)
            self._events.append(KeyAcked(sender, m.epoch, m.seq))
        elif isinstance(m, msg.Pubkey):
            joined = self._joins.get(sender)
            if (joined is not None) and (joined.public != m.public):
                self._events.append(PubkeyNotJoined(sender))
            else:
                self._events.append(PubkeyReceived(sender, m.flags, m.public))
        elif isinstance(m, msg.Join):
            self._hear_join(sender, join_from, m, now)
        elif isinstance(m, msg.PakeReply) and (target == self.me):
            self._take_pake_reply(sender, m, now)
        elif isinstance(m, msg.MoveRequest) and (target == self.me) and self.key_controller \
                and self._is_member(m.unit):
            self._events.append(MoveRequested(sender, m.unit, m.public))
        elif isinstance(m, msg.MoveReply) and (target == self.me):
            self._take_move_reply(sender, m.flags, m.grant)
        elif isinstance(m, msg.Salt):
            try:
                salt = PasswordSalt(m.salt, m.iterations)
            except ValueError:
                return
            self._take_salt(sender, target == self.me, salt, now)
        elif isinstance(m, msg.LockedCarry) and (target == self.me) and _carry_shaped(m):
            self._events.append(CarryReceived(sender, CarryFrame(header, m)))

    def _take_move_reply(self, sender:bytes, flags:int, grant:bytes) -> None:
        '''A MOVE_REPLY to this client: an approval counts only when its grant
        names the sender as the old controller and this client, with its public
        key, as the new one.'''
        f = msg.grant_fields(grant)
        if not (flags & msg.MOVE_FLAG_APPROVED):
            self._events.append(MoveReplied(sender, f.unit, None))
            return
        if (f.old_controller == sender) and (f.new_controller == self.me) and (self.public == f.new_controller_public):
            self._events.append(MoveReplied(sender, f.unit, MoveGrant(grant)))

    def _ack(self, to:bytes, epoch:int, seq:int, out:list[Outbound]) -> None:
        out.append(Outbound(AUTH_OPCODE, msg.key_ack(to, epoch, seq), to))

    def _take_key(self, sender:bytes, header:bytes, k:msg.LockedKey, now:float, out:list[Outbound]) -> None:
        '''Take a KEY. While nothing is pinned, the KEY must be locked under the
        claimed pair key. A pinned unit takes its controller's under the pinned
        pair key, and one of a controller it moves to under the claimed pair
        key.'''
        try:
            mode = AuthMode(k.mode)
        except ValueError:
            return
        pin = self.rec.pin
        if (pin is not None):
            if (pin.uid == sender) and (pin.public == k.controller_public) \
                    and (k.unlock(header, pin.pair_key) is not None):
                self._hear_pinned(now)
                pair_key = pin.pair_key
            else:
                self._take_moving_key(sender, header, k, mode, now, out)
                return
        elif (self._pair_asked_by == sender):
            if ((pair := self.key_pair().member_pair_keys(sender, k.controller_public, self.me)) is None):
                return
            pair_key = pair[0]
        else:
            return
        if ((mesh_key := k.unlock(header, pair_key)) is None):
            return
        if (pin is not None):
            if (k.seq < self.rec.last_key_seq):
                return
            if (k.seq == self.rec.last_key_seq):
                self._ack(sender, k.epoch, k.seq, out)
                return
        rec = replace(self.rec, pin=Pin(sender, k.controller_public, pair_key), mode=mode, last_key_seq=k.seq,
                      members=list(self.rec.members))
        epoch = Epoch(k.epoch, mesh_key)
        current = 0 if (rec.current is None) else rec.current.number
        if (k.epoch == current) and (current != 0):
            rec.current = epoch
        elif (k.epoch > current):
            if k.activate:
                rec.current, rec.next = epoch, None
            else:
                rec.next = epoch
        if (pin is None):
            rec.pairing_attempts = 0
            rec.pairing_locked = False
            self._locked_until = None
        self._pair_asked_by = None
        self._adopt(rec)
        self._persist()
        self._ack(sender, k.epoch, k.seq, out)

    def _take_moving_key(self, sender:bytes, header:bytes, k:msg.LockedKey, mode:AuthMode, now:float,
                         out:list[Outbound]) -> None:
        '''A KEY of a controller this pinned unit moves to: under the claimed
        pair key it drops the old mesh's keys and pins that controller; under
        any other key it counts a wrong code, once per PAIR.'''
        if (self._mover(sender, now) is None) or self._pairing_locked(now):
            return
        if ((pair := self.key_pair().member_pair_keys(sender, k.controller_public, self.me)) is None):
            return
        claimed = pair[0]
        if ((mesh_key := k.unlock(header, claimed)) is None):
            slot = self._mover(sender, now)
            if (slot is not None) and not slot.counted:
                slot.counted = True
                self._count_wrong_code(now)
            return
        self._adopt(Record(secret=self.rec.secret, pin=Pin(sender, k.controller_public, claimed),
                           current=Epoch(k.epoch, mesh_key), mode=mode, last_key_seq=k.seq))
        self._pair_asked_by = None
        self._members_rx = None
        self._handed_over_from = None
        self._hear_pinned(now)
        self._moving.clear()
        self._release_until = None
        self._register_dropped = None
        self._locked_until = None
        self._persist()
        self._ack(sender, k.epoch, k.seq, out)

    def _take_members(self, sender:bytes, header:bytes, p:msg.LockedMembers, out:list[Outbound]) -> None:
        pin = self.rec.pin
        if (pin is None) or (pin.uid != sender):
            return
        if (p.pages == 0) or (p.page >= p.pages) or (p.count > MEMBERS_PER_PAGE):
            return
        if ((entries := p.unlock(header, pin.pair_key)) is None):
            return
        first = (p.seq - p.page) & 0xFFFFFFFF
        last = (first + p.pages - 1) & 0xFFFFFFFF
        if (last <= self.rec.last_members_seq):
            if (last == self.rec.last_members_seq):
                self._ack(sender, self.epoch, last, out)
            return
        batch = self._members_rx
        if (batch is None) or (batch.first != first) or (batch.pages != p.pages):
            batch = self._members_rx = _MembersBatch(first, p.pages, [None] * p.pages)
        batch.got[p.page] = entries
        if any(g is None for g in batch.got):
            return
        self._members_rx = None
        self.rec.members = [e for page in batch.got for e in (page or [])]
        self.rec.last_members_seq = last
        self._persist()
        self._ack(sender, self.epoch, last, out)

    def _take_handover(self, sender:bytes, header:bytes, h:msg.LockedHandover, out:list[Outbound]) -> None:
        if (self._handed_over_from == (sender, h.seq)) and (self.rec.pin is not None) \
                and (self.rec.pin.uid == h.controller):
            self._ack(sender, self.epoch, h.seq, out)
            return
        pin = self.rec.pin
        if (pin is None) or (pin.uid != sender):
            return
        if not h.verify(header, pin.pair_key) or (h.seq <= self.rec.last_key_seq) \
                or (self._member_public(h.controller) != h.controller_public):
            return
        if (h.controller == self.me):
            pair_key = bytes(32)
        else:
            keys = self.key_pair()
            if ((pair_key := keys.pair_key(h.controller, h.controller_public, self.me, keys.public)) is None):
                return
        self.rec.pin = Pin(h.controller, h.controller_public, pair_key)
        self.rec.last_key_seq = h.seq
        self._handed_over_from = (sender, h.seq)
        self._persist()
        if (h.controller == self.me):
            self._events.append(HandedOver(sender, h.seq))
        self._ack(sender, self.epoch, h.seq, out)

    def _take_succession(self, sender:bytes, header:bytes, s:msg.LockedSuccession, now:float,
                         out:list[Outbound]) -> None:
        pin = self.rec.pin
        if (pin is None):
            return
        quiet = now - (self._started if (self._pinned_heard is None) else self._pinned_heard)
        if (pin.uid == self.me) or (quiet < SUCCESSION_AFTER) or (self._member_public(sender) != s.controller_public) \
                or (s.seq <= self.rec.last_key_seq):
            return
        keys = self.key_pair()
        if ((pair_key := keys.pair_key(sender, s.controller_public, self.me, keys.public)) is None):
            return
        if not s.verify(header, pair_key):
            return
        self.rec.pin = Pin(sender, s.controller_public, pair_key)
        self.rec.last_key_seq = s.seq
        self._hear_pinned(now)
        self._persist()
        self._ack(sender, self.epoch, s.seq, out)
