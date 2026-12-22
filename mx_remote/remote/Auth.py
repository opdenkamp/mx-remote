######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Frame authentication on a running client: Remote(auth=...).

The application holds the policy: which units to pair, when to rekey, whom to
hand the keys to. This client signs and checks frames, takes the keys a
controller sends it, and builds the key-management frames the application
sends as the controller of the keys.'''

from __future__ import annotations
from dataclasses import dataclass, field
import logging
import os
import time
from typing import TYPE_CHECKING
from ..Uid import MxrDeviceUid

if TYPE_CHECKING:
    from .. import Interface
    from ..auth.claim import ClaimCode, PairFlags, PairKey, PairingCode, PasswordSalt
    from ..auth.engine import CarryFrame, Engine, KeysLostMark, MoveGrant, Outbound
    from ..auth.login import MeshLogin
    from ..auth.preview import PreviewCipher, StreamKey
    from ..Interface import DeviceBase
    from ..auth.store import AuthMode, AuthStore

_LOGGER = logging.getLogger(__name__)

class AuthNotConfigured(RuntimeError):
    '''This client runs no frame authentication: Remote(auth=...) was not
    given.'''

def _uid(value:MxrDeviceUid|bytes) -> bytes:
    return value if isinstance(value, bytes) else MxrDeviceUid(value).byte_value

def _fingerprint(public:bytes) -> str:
    from ..auth.crypto import fingerprint
    return fingerprint(public)

@dataclass(frozen=True)
class AuthPeer:
    '''A keyed peer: a unit that holds the mesh keys.'''
    uid: MxrDeviceUid
    public: bytes
    '''Its X25519 public key.'''
    fingerprint: str
    '''The first 8 bytes of the SHA-256 of its public key, as 16 hex digits:
    what an installer compares against what the unit itself shows.'''

    @classmethod
    def of(cls, uid:bytes, public:bytes) -> 'AuthPeer':
        return cls(MxrDeviceUid(uid), bytes(public), _fingerprint(public))

@dataclass(frozen=True)
class AuthStatus:
    '''Where this client's frame authentication stands.'''
    mode: 'AuthMode'
    '''The mesh's mode, as the last KEY set it.'''
    epoch: int
    '''The current epoch, 0 while no mesh key is held.'''
    key_id: int|None
    '''The current epoch's key id (auth_key_id() of its mesh key), None while
    no mesh key is held.'''
    next_epoch: int
    '''The epoch held as next, 0 for none.'''
    fingerprint: str|None
    '''This client's own fingerprint, None before its first pairing made a key
    pair.'''
    controller: AuthPeer|None
    '''The controller of the keys this client takes key management from, None
    while nothing is pinned.'''
    key_controller: bool
    '''Whether this client is the controller of the keys.'''
    peers: list[AuthPeer]
    '''Every keyed peer, this client and the controller included.'''
    verified_frames: int
    '''How many received frames verified since this client started.'''
    claim_code: 'ClaimCode|None'
    '''This client's claim code, while it has a key pair and is not the
    controller of the keys (Remote.auth_claim_code()).'''
    pairing_lock_left: float|None
    '''Seconds left of the lock on pairing with another controller
    (Remote.auth_unlock_pairing()), None while pairing is open.'''

@dataclass(frozen=True)
class AuthJoin:
    '''A unit's request to join the mesh this client controls: what its last
    JOIN carried.'''
    uid: MxrDeviceUid
    '''The unit asking. Anyone can send a JOIN for any uid.'''
    flags: 'PairFlags'
    '''How it can be paired.'''
    public: bytes
    '''Its public key, which the PUBKEY that pairs it must carry.'''
    other_mesh: MxrDeviceUid|None
    '''The controller whose keys it holds, with PairFlags.pinned: it is moving
    from that controller's mesh.'''
    fingerprint: str
    '''The fingerprint of public.'''
    heard: float
    '''When its last JOIN arrived, as time.time().'''
    salt: 'PasswordSalt|None' = None
    '''How it derives its login verifier, with PairFlags.password: what its
    latest SALT carried.'''

@dataclass(frozen=True)
class AuthFrame:
    '''A key-management frame built for one unit, kept to be sent again byte
    for byte until that unit acks it (Remote.auth_send()).'''
    to: MxrDeviceUid
    '''The unit it is for.'''
    seq: int
    '''The seq it carries, which the unit's KEY_ACK names.'''
    payload: bytes = field(repr=False)
    '''The 0x5A payload.'''

@dataclass(frozen=True)
class CarryPage:
    '''One CARRY page, opened (Remote.auth_open_carry()).'''
    page: int
    '''Its number, from 0.'''
    pages: int
    '''The pages of the batch.'''
    seq: int
    '''Its seq, which the KEY_ACK for it names: page + 1.'''
    entries: list[tuple[MxrDeviceUid, bytes]]
    '''Its share of the units the controller brings along, with their public
    keys.'''

@dataclass
class AuthResend:
    '''When an unacked key-management frame goes again: every 2 s four times,
    then once a minute.'''
    sent: float
    '''When it last went, as time.time().'''
    times: int = 0
    '''How often it went again.'''

    FAST = 2.0
    FAST_TIMES = 4
    SLOW = 60.0

    def due(self, now:float) -> bool:
        '''Whether the frame is due again at now; counts the resend if so.'''
        wait = self.FAST if (self.times < self.FAST_TIMES) else self.SLOW
        if ((now - self.sent) < wait):
            return False
        self.sent = now
        self.times += 1
        return True

@dataclass(frozen=True)
class KeyControllerState:
    '''What the controller of the keys holds itself.'''
    current: tuple[int, bytes]
    '''The current epoch and its mesh key.'''
    mode: 'AuthMode'
    '''The mesh's mode.'''
    members: list[tuple[MxrDeviceUid, bytes]]
    '''Every keyed peer, the controller included, with its public key.'''
    next: tuple[int, bytes]|None = None
    '''An epoch held as next during a routine rekey, and its key.'''

class RemoteAuth:
    '''The frame authentication half of Remote.'''

    _auth_store:'AuthStore|None'
    _auth_engine:'Engine|None'

    # Provided by Remote.
    uid_raw:bytes|None
    _mesh_controller:MxrDeviceUid|None
    def _send_auth(self, payload:bytes, to:bytes) -> int: ...
    def _deliver_auth_events(self) -> None: ...
    def _auth_join_listed(self, uid:bytes) -> bool: ...
    def get_by_uid(self, remote_id:MxrDeviceUid) -> 'DeviceBase|None': ...

    @property
    def auth(self) -> 'Engine|None':
        '''The frame authentication engine, None while this client runs none or
        its uid is not loaded yet.'''
        if (self._auth_engine is None) and (self._auth_store is not None) and (self.uid_raw is not None):
            from ..auth.engine import Engine
            self._auth_engine = Engine(self._auth_store, self.uid_raw, time.time())
            if (self._mesh_controller is not None):
                self._auth_engine.set_mesh_controller(self._mesh_controller.byte_value)
        return self._auth_engine

    def _engine(self) -> 'Engine':
        if ((engine := self.auth) is None):
            raise AuthNotConfigured('frame authentication is not configured')
        return engine

    def auth_status(self) -> AuthStatus|None:
        '''Where frame authentication stands, None when this client does not
        run it.'''
        if ((e := self.auth) is None):
            return None
        rec = e.rec
        return AuthStatus(
            mode=rec.mode, epoch=e.epoch, key_id=e.key_id,
            next_epoch=(0 if (rec.next is None) else rec.next.number),
            fingerprint=(None if (e.public is None) else _fingerprint(e.public)),
            controller=(None if (rec.pin is None) else AuthPeer.of(rec.pin.uid, rec.pin.public)),
            key_controller=e.key_controller,
            peers=[AuthPeer.of(u, p) for u, p in rec.members],
            verified_frames=e.verified_frames,
            claim_code=e.claim_code_held(),
            pairing_lock_left=e.pairing_lock_left(time.time()))

    def auth_claim_code(self) -> 'ClaimCode|None':
        '''This client's claim code, which an installer enters on a controller
        to pair it, making its key pair now if it has none. A pinned client
        keeps it: entered on another mesh's controller, it moves this client
        there. None on the controller of the keys, which never moves.'''
        code = self._engine().claim_code()
        self._deliver_auth_events()
        return code

    def auth_send_join(self) -> bool:
        '''Send a JOIN to every unit: this client asks a mesh controller to pair
        it. A unit sends one every 30 s unless it is a mesh controller itself:
        while it has pinned no controller, and with PINNED, naming its
        controller, for two minutes after it dropped a plain REGISTER from
        outside its mesh and while its controller has been silent for ten
        minutes. False when none is due or it did not go out.'''
        payload = self._engine().join(time.time())
        self._deliver_auth_events()
        return (payload is not None) and (self._send_auth(payload, bytes(16)) > 0)

    def auth_joins(self) -> list[AuthJoin]:
        '''The join requests this client holds as a mesh controller: each heard
        within two minutes, not rejected, and from a unit that is neither a
        member nor a keyed peer.'''
        if ((e := self.auth) is None):
            return []
        return [AuthJoin(MxrDeviceUid(uid), j.flags, j.public,
                         None if (j.other_mesh is None) else MxrDeviceUid(j.other_mesh),
                         _fingerprint(j.public), j.heard, e.password_salt(uid))
                for uid, j in e.joins(time.time()) if self._auth_join_listed(uid)]

    def auth_reject_join(self, uid:MxrDeviceUid) -> bool:
        '''Reject uid's join request: its JOINs are ignored for an hour. Nothing
        changes on the unit. False when no request from it is held.'''
        return self._engine().reject_join(_uid(uid), time.time())

    def auth_send_show_code(self, uid:MxrDeviceUid) -> bool:
        '''Send SHOW_CODE to uid: a unit that has pinned no controller and has
        an output shows its claim code there for two minutes, or with
        PairFlags.otp its pairing codes until it pairs, is sent CANCEL, or
        hears neither SHOW_CODE nor PAKE for ten minutes.'''
        from ..auth import msg
        return self.auth_send(AuthFrame(MxrDeviceUid(uid), 0, msg.show_code(_uid(uid))))

    def auth_send_cancel(self, uid:MxrDeviceUid) -> bool:
        '''Send CANCEL to uid: it stops showing pairing codes.'''
        from ..auth import msg
        return self.auth_send(AuthFrame(MxrDeviceUid(uid), 0, msg.cancel(_uid(uid))))

    def auth_expect_pairing(self, controller:MxrDeviceUid|None) -> None:
        '''Let the controller of the keys controller pair this client, as a
        management application: its PAIR is answered while nothing is pinned.
        None stops that. The mesh controller this client follows
        (Remote.set_mesh_controller()) may pair it either way.'''
        if ((e := self.auth) is not None):
            e.expect_pairing(None if (controller is None) else _uid(controller))

    def auth_unlock_pairing(self) -> None:
        '''End a lock on pairing with another controller, which ten wrong codes
        set for ten minutes, and clear the wrong codes counted.'''
        self._engine().unlock_pairing()
        self._deliver_auth_events()

    def auth_forget(self) -> None:
        '''Delete this client's key pair, mesh keys, pin and member list. It
        signs nothing afterwards, and pairs again as a new unit.'''
        if ((e := self.auth) is not None):
            e.forget()
        self._deliver_auth_events()

    def auth_last_verified(self, peer:MxrDeviceUid) -> float|None:
        '''When peer last sent a frame that verified, as time.time(); None when
        none has since this client started.'''
        e = self.auth
        return None if (e is None) else e.last_verified(_uid(peer))

    def auth_controller_heard(self) -> float|None:
        '''When the pinned controller of the keys was last heard as succession
        counts it: a frame that verified, or in mode off any frame. None when
        it has not been since this client started; a successor then counts its
        silence from the start.'''
        e = self.auth
        return None if (e is None) else e.controller_heard

    def auth_plain_frames(self, peer:MxrDeviceUid) -> tuple[int, int]:
        '''The plain frames a keyed peer sent while it had sent no verified
        frame for a minute, this hour and the hour before: a peer that keeps
        sending plain has lost its key.'''
        e = self.auth
        return (0, 0) if (e is None) else e.plain_frames(_uid(peer), time.time())

    def auth_keys_lost(self, peer:MxrDeviceUid) -> 'KeysLostMark|None':
        '''Since when this controller of the keys takes peer as having lost the
        mesh keys, as time.time(): a keyed peer that sends plain frames after a
        minute without a verified one, which the mesh drops. None while it
        does not, and always on a client that is not the controller of the
        keys. KeysLost and KeysFound report each change.'''
        e = self.auth
        return None if (e is None) else e.keys_lost(_uid(peer))

    def auth_keys_lost_peers(self) -> list[tuple[MxrDeviceUid, 'KeysLostMark']]:
        '''Every peer auth_keys_lost() reports, with its mark, by uid.'''
        e = self.auth
        return [] if (e is None) else [(MxrDeviceUid(u), mark) for u, mark in e.keys_lost_peers()]

    def auth_unkeyed(self) -> 'KeysLostMark|None':
        '''Since when the mesh controller this unpinned client follows signs
        under a key it does not hold, as time.time(): that controller still
        keys this client and drops its plain frames. None while it does not.
        Unkeyed and Keyed report each change.'''
        e = self.auth
        return None if (e is None) else e.unkeyed()

    # ---- the controller of the keys ----

    def auth_public_key(self) -> bytes:
        '''This client's X25519 public key, making its key pair now if it has
        none.'''
        public = self._engine().key_pair().public
        self._deliver_auth_events()
        return public

    def auth_set_key_controller(self, state:KeyControllerState) -> None:
        '''Make this client the controller of the keys, holding state: it pins
        itself and signs with state.current, as the mode says. The seqs it took
        as a member are kept.'''
        from ..auth.store import Epoch, Pin
        e = self._engine()
        keys = e.key_pair()
        rec = e.rec
        rec.pin = Pin(e.me, keys.public, bytes(32))
        rec.current = Epoch(state.current[0], bytes(state.current[1]))
        rec.next = None if (state.next is None) else Epoch(state.next[0], bytes(state.next[1]))
        rec.mode = state.mode
        rec.members = [(_uid(u), bytes(p)) for u, p in state.members]
        e.set_record(rec)
        self._deliver_auth_events()

    def auth_pin_to(self, controller:MxrDeviceUid, controller_public:bytes) -> None:
        '''Pin controller as the controller of the keys, under the pair key with
        its public key: a controller that handed the keys over goes on as a
        member of the new one. The epoch keys, mode, member list and seqs stay
        as they are, so this client keeps signing and takes the new
        controller's KEY and MEMBERS from the next seq on. ValueError for a
        low-order public key.'''
        pinned = self._engine().pin_to(_uid(controller), bytes(controller_public), time.time())
        self._deliver_auth_events()
        if not pinned:
            raise ValueError('a low-order public key refuses pairing')

    def auth_succession_seq(self) -> int:
        '''The seq a successor continues at: 65536 above the newest KEY-kind or
        MEMBERS seq this client took, which is above every seq the controller
        it succeeds gave any peer.'''
        rec = self._engine().rec
        return (max(rec.last_key_seq, rec.last_members_seq) + 65536) & 0xFFFFFFFF

    def _pair_key_with(self, member:bytes, member_public:bytes, claimed:'PairKey|None') -> bytes:
        '''The pair key with member: claimed as stored, else the unclaimed key
        derived now.'''
        if (claimed is not None):
            return claimed.key
        return self._derive_pair_key(member, member_public, None)

    def _derive_pair_key(self, member:bytes, member_public:bytes, code:'ClaimCode|None') -> bytes:
        e = self._engine()
        keys = e.key_pair()
        key = keys.pair_key(e.me, keys.public, member, bytes(member_public), None if (code is None) else code.code)
        if (key is None):
            raise ValueError('a low-order public key refuses pairing')
        return key

    def auth_claimed_pair_key(self, member:MxrDeviceUid, member_public:bytes, code:'ClaimCode') -> 'PairKey':
        '''The claimed pair key with member, for the claim code the installer
        entered (PairingKind.CLAIMED). Derive it once at pairing and store it:
        every KEY, MEMBERS and HANDOVER to that peer takes it, and the code is
        not needed again.'''
        from ..auth.claim import PairKey
        return PairKey(self._derive_pair_key(_uid(member), member_public, code))

    def auth_mesh_login(self, unit:MxrDeviceUid, unit_public:bytes, claimed:'PairKey|None') -> 'MeshLogin':
        '''The login to unit's HTTP API under the pair key with it: claimed as
        stored for it, or, with claimed None, the unclaimed key derived from
        the two public keys, as auth_build_key() takes them.

        The unit trusts the controller of its keys this way; the MeshLogin
        proves the pair key and checks the unit's answer without handing the
        key out. ValueError for a low-order public key.'''
        from ..auth.login import MeshLogin
        return MeshLogin(self._pair_key_with(_uid(unit), unit_public, claimed))

    def auth_preview_cipher(self, unit:MxrDeviceUid) -> 'PreviewCipher|None':
        '''The cipher that decrypts unit's live preview, under whichever mesh
        key this client holds that the unit's report names.

        The unit names its key by the content key id of the mesh key it
        encrypts under, so during a rekey either the current or the next epoch
        may match. None until the unit has reported its preview, for a preview
        sent in the clear, and when no held mesh key matches.'''
        from ..auth.preview import PreviewCipher
        self._engine()
        device = self.get_by_uid(MxrDeviceUid(unit))
        privacy = device.oneip_privacy if (device is not None) else None
        if (privacy is None) or ((stream := privacy.preview) is None) \
                or ((key := self.auth_stream_key(stream)) is None):
            return None
        return PreviewCipher.from_stream_key(key.key, stream.iv, stream.full_id)

    def auth_stream_key(self, stream:Interface.OneIPPrivacyStream) -> 'StreamKey|None':
        '''The key that decrypts stream, an entry of a unit's privacy report,
        under whichever mesh key this client holds that the entry names.

        The entry names its mesh key by content key id, so during a rekey
        either the current or the next epoch may match. None for a stream sent
        in the clear, and when no held mesh key matches.'''
        from ..auth.crypto import content_key, content_key_id
        from ..auth.preview import StreamKey, stream_key
        engine = self._engine()
        if not stream.on:
            return None
        for epoch in (engine.rec.current, engine.rec.next):
            if (epoch is not None) and ((key_id := content_key_id(epoch.key)) == bytes(stream.key_id)):
                return StreamKey(key_id, stream_key(content_key(epoch.key), stream.key_generator, stream.key_version))
        return None

    def auth_own_stream_key(self, key_generator:bytes, key_version:int) -> 'StreamKey|None':
        '''The key for a stream this client sends itself, under the current
        mesh key, with the key id its privacy report names. None while no mesh
        key is held.

        The sender picks a random key generator at every start, and an IV of
        its own for every stream under one key, new whenever its counter
        restarts: one key, IV and counter twice give the contents away. A
        rekey changes the key id: on AuthEvent Changed ask again, and where the
        key id differs, step key_version and send under the new key.
        ValueError for a key generator that is not 16 bytes, or a key version
        that is not a u32.'''
        from ..auth.crypto import content_key, content_key_id
        from ..auth.preview import StreamKey, stream_key
        engine = self._engine()
        if (len(key_generator) != 16):
            raise ValueError(f"a key generator is 16 bytes, not {len(key_generator)}")
        if not (0 <= key_version <= 0xFFFFFFFF):
            raise ValueError(f"a key version is a u32, not {key_version}")
        if ((epoch := engine.rec.current) is None):
            return None
        return StreamKey(content_key_id(epoch.key), stream_key(content_key(epoch.key), key_generator, key_version))

    def auth_send_pair(self, member:MxrDeviceUid) -> bool:
        '''Ask member for its public key (PAIR). A unit that pinned nothing
        answers the mesh controller it follows, the controller it was told to
        pair with, or any controller while it follows none. A unit pinned to
        another controller answers with PairFlags.pinned, and then takes a KEY
        under its claimed pair key only. The answer arrives as PubkeyReceived
        through MxrCallbacks.on_auth().'''
        from ..auth import msg
        return self.auth_send(AuthFrame(MxrDeviceUid(member), 0, msg.pair(_uid(member))))

    def auth_build_pake(self, member:MxrDeviceUid, member_public:bytes, code:'PairingCode') -> AuthFrame:
        '''Start pairing member by the pairing code the installer read off its
        output: a CPace run, whose PAKE this returns. member_public is the key
        its PUBKEY or JOIN carried, with PairFlags.otp; a reply from any other
        key is ignored. Send the PAKE with auth_send(), and again as
        AuthResend says, four times at most: the unit answers every copy
        alike. The answer arrives as PakeAgreed, whose key every builder then
        takes as claimed, or as WrongCode. Building another PAKE for member
        starts a new run and ends this one; a run unanswered for a minute ends
        by itself. ValueError for a low-order public key.'''
        payload = self._engine().start_pake(_uid(member), bytes(member_public), code, time.time())
        self._deliver_auth_events()
        if (payload is None):
            raise ValueError('a low-order public key refuses pairing')
        return AuthFrame(MxrDeviceUid(member), 0, payload)

    def auth_build_pake_password(self, member:MxrDeviceUid, member_public:bytes, verifier:bytes,
                                 salt:'PasswordSalt') -> AuthFrame:
        '''Start pairing member by its login password, as auth_build_pake()
        does by a pairing code. Send it only to a unit whose latest PUBKEY or
        JOIN carried PairFlags.password. verifier is its login verifier,
        derived from the password the installer typed with salt, the unit's
        (PasswordSaltReceived, auth_password_salt()). The answer arrives as
        PakeAgreed or WrongCode. ValueError for a low-order public key.'''
        payload = self._engine().start_pake_password(_uid(member), bytes(member_public), bytes(verifier), salt,
                                                     time.time())
        self._deliver_auth_events()
        if (payload is None):
            raise ValueError('a low-order public key refuses pairing')
        return AuthFrame(MxrDeviceUid(member), 0, payload)

    def auth_password_salt(self, peer:MxrDeviceUid) -> 'PasswordSalt|None':
        '''The latest salt and iteration count peer sent
        (PasswordSaltReceived).'''
        e = self.auth
        return None if (e is None) else e.password_salt(_uid(peer))

    def auth_build_key(self, member:MxrDeviceUid, member_public:bytes, claimed:'PairKey|None', epoch:int,
                       mesh_key:bytes, mode:'AuthMode', activate:bool, seq:int) -> AuthFrame:
        '''Build a KEY for member, locked under the pair key with it: claimed
        when the unit was paired with its claim code (auth_claimed_pair_key())
        or a pairing code (auth_build_pake()), else the unclaimed key. The KEY
        that pairs a unit must carry activate: a unit holding no current key
        cannot sign its ack.'''
        from ..auth import msg
        pair_key = self._pair_key_with(_uid(member), member_public, claimed)
        fields = msg.KeyFields(_uid(member), self.auth_public_key(), epoch, seq, int(mode),
                               msg.KEY_FLAG_ACTIVATE if activate else 0, bytes(mesh_key))
        return AuthFrame(MxrDeviceUid(member), seq, msg.key(self._engine().me, fields, os.urandom(24), pair_key))

    def auth_build_members(self, member:MxrDeviceUid, member_public:bytes, claimed:'PairKey|None', first_seq:int,
                           members:list[tuple[MxrDeviceUid, bytes]]) -> list[AuthFrame]:
        '''Build the MEMBERS pages of members for member, the first carrying
        first_seq and each next one the seq after, under the pair key as
        auth_build_key() takes claimed. The unit acks the batch once with the
        last page's seq. ValueError for more than 255 pages.'''
        from ..auth import msg
        pair_key = self._pair_key_with(_uid(member), member_public, claimed)
        entries = [(_uid(u), bytes(p)) for u, p in members]
        chunks = [entries[i:i + msg.MEMBERS_PER_PAGE] for i in range(0, len(entries), msg.MEMBERS_PER_PAGE)] or [[]]
        if (len(chunks) > 255):
            raise ValueError('more members than 255 pages carry')
        me, target = self._engine().me, _uid(member)
        frames = []
        for page, chunk in enumerate(chunks):
            seq = (first_seq + page) & 0xFFFFFFFF
            frames.append(AuthFrame(MxrDeviceUid(member), seq,
                                    msg.members(me, target, page, len(chunks), seq, chunk, os.urandom(24), pair_key)))
        return frames

    def auth_build_handover(self, member:MxrDeviceUid, member_public:bytes, claimed:'PairKey|None',
                            controller:MxrDeviceUid, controller_public:bytes, seq:int) -> AuthFrame:
        '''Build a HANDOVER for member, naming controller and its public key as
        the new controller of the keys, under the pair key as auth_build_key()
        takes claimed. The member pairs with the new controller under the
        unclaimed key: this client vouches for it.'''
        from ..auth import msg
        pair_key = self._pair_key_with(_uid(member), member_public, claimed)
        return AuthFrame(MxrDeviceUid(member), seq,
                         msg.handover(self._engine().me, _uid(member), _uid(controller), bytes(controller_public), seq,
                                      os.urandom(24), pair_key))

    def auth_build_succession(self, member:MxrDeviceUid, member_public:bytes, seq:int) -> AuthFrame:
        '''Build a SUCCESSION for member: this client takes the keys of a
        controller gone silent. seq is auth_succession_seq() or above. It is
        locked under the unclaimed pair key: the member list vouches for both
        public keys.'''
        from ..auth import msg
        pair_key = self._pair_key_with(_uid(member), member_public, None)
        return AuthFrame(MxrDeviceUid(member), seq,
                         msg.succession(self._engine().me, _uid(member), self.auth_public_key(), seq,
                                        os.urandom(24), pair_key))

    def auth_build_move_request(self, old_controller:MxrDeviceUid, unit:MxrDeviceUid) -> AuthFrame:
        '''Build a MOVE_REQUEST to old_controller, the controller of the keys
        unit holds (the other_mesh of its JOIN): this client asks it to let the
        unit move here. Send it every 30 s for as long as the move is open, at
        most ten minutes while unanswered; the answer arrives as MoveReplied,
        and every approved one carries the newest grant.'''
        from ..auth import msg
        return AuthFrame(MxrDeviceUid(old_controller), 0,
                         msg.move_request(_uid(old_controller), _uid(unit), self.auth_public_key()))

    def auth_build_move_grant(self, grant:'MoveGrant') -> AuthFrame:
        '''Build the MOVE_GRANT that passes grant on to its unit. In an approved
        move this client sends no PAIR: it pairs the unit by auth_build_pake()
        with the code the installer read off the old controller and the public
        key of the unit's JOIN, and sends this right before every PAKE.'''
        from ..auth import msg
        self._engine()
        return AuthFrame(MxrDeviceUid(grant.unit), 0, msg.move_grant(grant.unit, grant.grant))

    def auth_new_move_code(self) -> 'PairingCode':
        '''A code for approving a move, drawn uniformly from 000000 to 999999 by
        the OS entropy source. Show it to the installer on this controller
        alone, and keep it for every grant of that move
        (auth_build_move_approval()).'''
        from ..auth.claim import PairingCode
        return PairingCode.random()

    def auth_build_move_approval(self, unit:MxrDeviceUid, unit_public:bytes, claimed:'PairKey|None',
                                 requester:MxrDeviceUid, requester_public:bytes, seq:int,
                                 code:'PairingCode') -> AuthFrame:
        '''Build the MOVE_REPLY that approves requester's request to move unit,
        a keyed peer of this controller of the keys, to it. The grant names
        requester and requester_public, the key the installer approved by its
        fingerprint, and carries code locked under the pair key the unit holds
        with this controller: claimed as for auth_build_key(), which for a unit
        paired by a code is the key PakeAgreed gave. A grant under any other
        key is one the unit drops.

        seq comes from the key-management counter, as a KEY's does, and is
        never also a KEY's: the unit takes key management only above it
        afterwards. Every build draws a new nonce, so answer the requester's
        repeated MOVE_REQUESTs by sending the frame already built, byte for
        byte. Build it again, with a new seq and the same code, only after
        sending the unit a KEY, HANDOVER or SUCCESSION above seq.'''
        from ..auth import msg
        pair_key = self._pair_key_with(_uid(unit), unit_public, claimed)
        fields = msg.GrantFields(_uid(unit), self._engine().me, _uid(requester), bytes(requester_public), seq)
        grant = msg.grant(fields, code.number, os.urandom(24), pair_key)
        return AuthFrame(MxrDeviceUid(requester), seq, msg.move_reply(_uid(requester), True, grant))

    def auth_build_move_rejection(self, requester:MxrDeviceUid, unit:MxrDeviceUid) -> AuthFrame:
        '''Build the MOVE_REPLY that rejects requester's request to move
        unit.'''
        from ..auth import msg
        self._engine()
        return AuthFrame(MxrDeviceUid(requester), 0, msg.move_reply(_uid(requester), False, msg.rejected_grant(_uid(unit))))

    def auth_open_carry(self, frame:'CarryFrame', from_public:bytes, claimed:'PairKey|None') -> CarryPage:
        '''Open a CARRY page (CarryReceived) under the pair key with its
        sender, whose public key is from_public, as auth_build_key() takes
        claimed: the key its KEY went under. ValueError when it does not open
        under that key.'''
        pair_key = self._pair_key_with(frame.sender, from_public, claimed)
        if ((entries := frame.page.unlock(frame.header, pair_key)) is None):
            raise ValueError('the CARRY does not open under this pair key')
        return CarryPage(frame.page.page, frame.page.pages, frame.page.seq,
                         [(MxrDeviceUid(u), p) for u, p in entries])

    def auth_build_key_ack(self, to:MxrDeviceUid, seq:int) -> AuthFrame:
        '''Build the KEY_ACK of seq for to, naming this client's current epoch:
        the answer to a CARRY page, sent for every copy.'''
        from ..auth import msg
        epoch = self._engine().epoch
        return AuthFrame(MxrDeviceUid(to), seq, msg.key_ack(_uid(to), epoch, seq))

    def auth_send(self, frame:AuthFrame) -> bool:
        '''Send a key-management frame: to its unit alone when that unit is
        known, else to every unit. Sending the same AuthFrame again is a
        resend: same seq, same nonce. False when it did not go out.'''
        self._engine()
        return self._send_auth(frame.payload, _uid(frame.to)) > 0
