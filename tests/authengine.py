#!/usr/bin/env python3
######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Frame authentication's rules, driven frame by frame: a member engine under
test, and a controller of the keys played by hand with the payload builders.
Also the replay window, the record store, and a PAKE run through the engine.

The cases are the Rust crate's engine tests, one for one, so both libraries
answer every frame alike. Relaying a driver's frames is the Rust crate's alone
and has no cases here.

Time is seconds from 0.0, so every step a case takes lands exactly.'''

import copy, os, sys, tempfile
from dataclasses import replace
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mx_remote.auth import cpace, msg
from mx_remote.auth.claim import ClaimCode, PairFlags, PairingCode, PairKey
from mx_remote.auth.crypto import EpochKeys, KeyPair, auth_key_id, pake_tag
from mx_remote.auth.engine import (
    CONTROLLER_SILENT, DROP, JOINS_MAX, JOIN_LISTED, KEYS_LOST_HOLD, Keyed, KeysFound, KeysLost, KeysLostMark,
    Unkeyed, JOIN_REJECTED, MOVE_LIFE, PAIRING_ATTEMPTS, PAIRING_LOCK,
    PAKE_RUNS_MAX, PAKE_RUN_LIFE, PINNED_JOIN_AFTER_REGISTER, PRESENCE_AFTER, RELEASE_WITHIN, SUCCESSION_AFTER,
    Changed, Engine, HandedOver, JoinFrom, JoinHeard, JoinRequested, KeyAcked, MoveGrant, MoveReplied, MoveRequested,
    PakeAgreed, PubkeyNotJoined, PubkeyReceived, StaleEpoch, WrongCode)
from mx_remote.auth.frame import Signed, sign
from mx_remote.auth.msg import AuthOp, KEY_FLAG_ACTIVATE
from mx_remote.auth.replay import (CHALLENGE_RETRY, COPY_WINDOW, IN_ALL, PER, Dropped, Learnt, Precheck, Replay,
                                   ResponseLimit, SendChallenge)
from mx_remote.auth.store import AuthMode, AuthStore, Epoch, FileAuthStore, Pin, Record

CASES = []

def case(f):
    CASES.append(f)
    return f

_next = 1

def counting(n):
    '''Deterministic, and never the same twice within a case.'''
    global _next
    out = bytearray()
    for _ in range(n):
        out.append(_next)
        _next = max(1, (_next + 1) & 0xFF)
    return bytes(out)

class MemStore(AuthStore):
    def __init__(self, record=None):
        self.record = record
    def load(self):
        return self.record
    def save(self, record):
        self.record = bytes(record)
    def clear(self):
        self.record = None

def uid(n):
    return bytes([n]) * 16

def fill(n, length=32):
    return bytes([n]) * length

CEILING = 0x37
ZERO = bytes(16)
ME, CTRL, OTHER, STRANGER, NEW = uid(0x30), uid(0x10), uid(0x50), uid(0x70), uid(0x60)
MESH_KEY, MESH_KEY_2 = fill(0xC0), fill(0xE0)

def frame(sender, opcode, stamp, payload):
    payload = bytes(payload)
    return (b'P8' + stamp.to_bytes(2, 'little') + sender + opcode.to_bytes(2, 'little')
            + len(payload).to_bytes(2, 'little') + payload)

def auth(sender, payload):
    return frame(sender, msg.AUTH_OPCODE, msg.AUTH_PROTOCOL, payload)

def hello(sender):
    return frame(sender, 0x00, 0x01, bytes(54))

def ping(sender):
    return frame(sender, 0x4A, 0x2A, b'\1\2\3')

def dropped(v):
    return v.frame is None

def passed(v):
    '''(verified, authority) of a frame that passed, None when dropped.'''
    return None if dropped(v) else (v.verified, v.authority)

class Controller:
    '''The controller of the keys, played by hand.'''

    def __init__(self):
        self.keys = KeyPair(fill(0x51))
        self.seq = 0
        self.session = 0xC0FFEE
        self.counter = 0
        self.code = None
        '''The member's claim code, as the installer entered it.'''

    def pair_key(self, member_public):
        k = self.keys.pair_key(CTRL, self.keys.public, ME, member_public,
                               None if (self.code is None) else self.code.code)
        assert k is not None
        return k

    def key(self, member_public, epoch, key, mode, flags):
        self.seq += 1
        f = msg.KeyFields(ME, self.keys.public, epoch, self.seq, mode, flags, key)
        return auth(CTRL, msg.key(CTRL, f, fill(self.seq & 0xFF, 24), self.pair_key(member_public)))

    def members(self, member_public, entries):
        pages = [entries[i:i + msg.MEMBERS_PER_PAGE] for i in range(0, len(entries), msg.MEMBERS_PER_PAGE)]
        first = self.seq + 1
        self.seq += len(pages)
        return [auth(CTRL, msg.members(CTRL, ME, i, len(pages), first + i, page, fill(0x40 + i, 24),
                                       self.pair_key(member_public)))
                for i, page in enumerate(pages)]

    def signed(self, data, key):
        self.counter += 1
        return sign(data, EpochKeys(key), self.session, self.counter, False)

class Member:
    def __init__(self):
        self.now = 0.0
        self.engine = Engine(MemStore(), ME, self.now, counting)
        self.out = []

    def later(self, seconds):
        self.now += seconds

    def receive(self, data):
        return self.engine.inbound(data, CEILING, self.now, self.out)

    def auth_with(self, data, mesh_controller, join_from):
        '''Receives a 0x5A frame and hands it on as the receive path would.'''
        v = self.receive(data)
        if not dropped(v):
            self.engine.on_auth(v.frame, v.verified, mesh_controller, join_from, self.now, self.out)

    def auth(self, data):
        self.auth_with(data, CTRL, JoinFrom.IGNORED)

    def auth_as_mesh_controller(self, data):
        '''As a mesh controller would from a unit that is not its member.'''
        self.auth_with(data, ME, JoinFrom.STRANGER)

    def auth_joining(self, data, join_from):
        self.auth_with(data, ME, join_from)

    def sent(self):
        out, self.out = self.out, []
        return [(o.opcode, msg.parse(o.payload) if (o.opcode == msg.AUTH_OPCODE) else None, o.to) for o in out]

    def public(self):
        assert self.engine.public is not None, 'a key pair'
        return self.engine.public

    def joins(self):
        return [(u, j.flags, j.public) for u, j in self.engine.joins(self.now)]

    def pinned_to(self):
        return None if (self.engine.rec.pin is None) else self.engine.rec.pin.uid

    def code(self):
        c = self.engine.claim_code()
        assert c is not None
        return c

    def become_key_controller(self):
        rec = copy.deepcopy(self.engine.rec)
        rec.pin = replace(rec.pin, uid=ME)
        self.engine.set_record(rec)

    def paired_by(self, sender):
        '''Sends a PAIR from sender: the flags of the PUBKEY that answered it.'''
        self.auth(auth(sender, msg.pair(ME)))
        sent = self.sent()
        if not sent:
            return None
        assert len(sent) == 1 and isinstance(sent[0][1], msg.Pubkey) and (sent[0][2] == sender), sent
        return sent[0][1].flags

    def learn(self, c):
        self.learn_from(c, CTRL)

    def learn_from(self, c, sender):
        '''Lets the frames c signs as sender verify, as a challenge and its
        response do.'''
        self.receive(c.signed(ping(sender), MESH_KEY))
        sent = self.sent()
        assert sent and isinstance(sent[0][1], msg.Challenge), sent
        self.receive(c.signed(auth(sender, msg.challenge(AuthOp.RESPONSE, ME, sent[0][1].nonce)), MESH_KEY))
        self.sent()

    def pake(self, unit):
        pake = self.engine.start_pake(unit.uid, unit.public, code(), self.now)
        assert pake is not None
        self.engine.take_events()
        return pake

    @classmethod
    def paired(cls, c, mode):
        '''Pairs with the controller and takes epoch 1 in mode, with the member
        list [controller, me, other].'''
        m = cls()
        m.auth(auth(CTRL, msg.pair(ME)))
        pubkey = m.sent()
        assert len(pubkey) == 1 and isinstance(pubkey[0][1], msg.Pubkey) and pubkey[0][2] == CTRL, pubkey
        public = m.public()
        c.code = m.engine.claim_code_held()
        m.auth(c.key(public, 1, MESH_KEY, int(mode), KEY_FLAG_ACTIVATE))
        m.sent()
        entries = [(CTRL, c.keys.public), (ME, public), (OTHER, KeyPair(fill(0x52)).public)]
        for page in c.members(public, entries):
            m.auth(page)
        m.sent()
        assert len(m.engine.rec.members) == 3
        m.engine.take_events()
        return m

def only(sent, kind, to):
    '''The one message sent, of kind and to to.'''
    assert len(sent) == 1 and isinstance(sent[0][1], kind) and (sent[0][2] == to), sent
    return sent[0][1]

# ---- pairing ----

@case
def pairing_pins_the_controller_and_takes_its_key():
    c, m = Controller(), Member()
    m.auth(auth(CTRL, msg.pair(ME)))
    public = m.public()
    assert m.sent() == [(msg.AUTH_OPCODE, msg.Pubkey(CTRL, PairFlags(claim=True), public), CTRL)]

    c.code = m.engine.claim_code_held()
    m.auth(c.key(public, 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    rec = m.engine.rec
    assert rec.pin == Pin(CTRL, c.keys.public, c.pair_key(public))
    assert rec.current == Epoch(1, MESH_KEY)
    assert rec.mode == AuthMode.SIGNING
    assert m.sent() == [(msg.AUTH_OPCODE, msg.KeyAck(CTRL, 1, 1), CTRL)]
    assert m.engine.take_events()[-1] == Changed()

@case
def pair_is_answered_only_from_the_expected_controller():
    '''PAIR counts only from the stored mesh controller or the controller a
    management application was told to pair with, and only while unpinned.'''
    m = Member()
    from_other = auth(OTHER, msg.pair(ME))
    m.auth(from_other)
    assert m.sent() == []

    m.engine.expect_pairing(OTHER)
    m.auth(from_other)
    assert len(m.sent()) == 1

    c = Controller()
    paired = Member.paired(c, AuthMode.OFF)
    paired.auth(auth(CTRL, msg.pair(ME)))
    assert paired.sent() == []

    # A PAIR addressed to another unit is not this one's.
    fresh = Member()
    fresh.auth(auth(CTRL, msg.pair(OTHER)))
    assert fresh.sent() == []

@case
def an_unpinned_unit_takes_a_key_only_from_the_controller_it_answered():
    '''While unpinned, a KEY is taken only from the controller whose PAIR this
    unit answered. Which key pair that controller holds is not checked: the
    claimed pair key tells the controller the installer gave this unit's code.'''
    c, m = Controller(), Member()
    m.auth(auth(CTRL, msg.pair(ME)))
    m.sent()
    public = m.public()
    c.code = m.engine.claim_code_held()
    key = c.key(public, 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE)
    from_other = bytearray(key)
    from_other[4:20] = OTHER
    m.auth(bytes(from_other))
    assert m.engine.rec.pin is None
    assert m.sent() == []
    m.auth(key)
    assert m.engine.rec.pin is not None

    unasked = Member()
    unasked.auth(key)
    assert unasked.engine.rec.pin is None

@case
def a_pinned_unit_refuses_a_key_under_another_public_key():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    imposter = Controller()
    imposter.keys = KeyPair(fill(0x99))
    imposter.seq = c.seq
    m.auth(imposter.key(m.public(), 2, MESH_KEY_2, 1, KEY_FLAG_ACTIVATE))
    assert m.engine.epoch == 1
    assert m.sent() == []

# ---- KEY sequence and epochs ----

@case
def key_sequence_and_epoch_rules():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    public = m.public()

    # Without ACTIVATE a newer epoch is held as next.
    m.auth(c.key(public, 2, MESH_KEY_2, 1, 0))
    assert m.engine.epoch == 1
    assert m.engine.rec.next == Epoch(2, MESH_KEY_2)
    assert only(m.sent(), msg.KeyAck, CTRL).epoch == 2

    # A resend of the last KEY is re-acked and changes nothing.
    resend = c.key(public, 2, MESH_KEY_2, 2, KEY_FLAG_ACTIVATE)
    m.auth(resend)
    m.sent()
    m.auth(resend)
    assert len(m.sent()) == 1
    assert m.engine.epoch == 2
    assert m.engine.rec.mode == AuthMode.ENFORCED
    assert m.engine.rec.next is None

    # An older seq is refused unacked.
    seq = c.seq
    c.seq = seq - 2
    m.auth(c.key(public, 2, MESH_KEY_2, 0, 0))
    assert m.sent() == []
    assert m.engine.rec.mode == AuthMode.ENFORCED
    c.seq = seq

    # An epoch below the current one: the key is ignored, the mode and seq taken.
    m.auth(c.key(public, 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.engine.epoch == 2
    assert m.engine.rec.mode == AuthMode.SIGNING
    assert m.engine.rec.last_key_seq == c.seq
    assert len(m.sent()) == 1

    # A mode this unit does not know is refused unacked.
    m.auth(c.key(public, 2, MESH_KEY_2, 3, 0))
    assert m.sent() == []
    assert m.engine.rec.mode == AuthMode.SIGNING

# ---- MEMBERS ----

def member_list(n):
    return [(uid(i), fill(i)) for i in range(n)]

@case
def members_pages_assemble_in_any_order():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    entries = member_list(40)
    pages = c.members(m.public(), entries)
    assert len(pages) == 2
    m.auth(pages[1])
    assert m.sent() == []
    assert len(m.engine.rec.members) == 3
    m.auth(pages[0])
    assert only(m.sent(), msg.KeyAck, CTRL).seq == c.seq
    assert m.engine.rec.members == entries

    # The same batch again is re-acked; an older one is ignored.
    m.auth(pages[0])
    assert len(m.sent()) == 1

@case
def a_page_of_another_batch_starts_over():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    entries = member_list(30)
    first = c.members(m.public(), entries)
    second = c.members(m.public(), entries[:29])
    m.auth(first[0])
    m.auth(second[1])
    m.auth(first[1])
    assert m.sent() == [], 'first[0] was dropped for second[1]'
    m.auth(second[0])
    assert m.sent() == [], 'second[1] was dropped for first[1]'
    m.auth(second[1])
    assert len(m.sent()) == 1
    assert m.engine.rec.members == entries[:29]

    # The older batch completing now is below what was taken: ignored.
    m.auth(first[0])
    m.auth(first[1])
    assert m.sent() == []
    assert m.engine.rec.members == entries[:29]

# ---- receive rules ----

@case
def an_unknown_session_is_challenged_then_learnt():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert dropped(m.receive(c.signed(ping(CTRL), MESH_KEY)))
    challenge = only(m.sent(), msg.Challenge, CTRL)
    assert challenge.target == CTRL

    # Another frame while the challenge stands is dropped, no second one.
    assert dropped(m.receive(c.signed(ping(CTRL), MESH_KEY)))
    assert m.sent() == []

    response = c.signed(auth(CTRL, msg.challenge(AuthOp.RESPONSE, ME, challenge.nonce)), MESH_KEY)
    assert dropped(m.receive(response))
    assert m.sent() == [(0x01, None, CTRL)]

    assert m.engine.verified_frames == 1, 'the RESPONSE'
    v = m.receive(c.signed(ping(CTRL), MESH_KEY))
    assert passed(v) == (True, True)
    assert m.engine.verified_frames == 2
    assert v.frame == ping(CTRL)

@case
def a_hello_from_an_unknown_session_passes_for_presence():
    '''A hello that verifies under a session still being learnt makes its
    sender known at once, unverified and without authority; nothing else
    passes.'''
    c = Controller()
    m = Member.paired(c, AuthMode.ENFORCED)
    v = m.receive(c.signed(hello(CTRL), MESH_KEY))
    assert passed(v) == (False, False)
    assert v.frame == hello(CTRL)
    only(m.sent(), msg.Challenge, CTRL)
    assert m.engine.verified_frames == 0

    # While the challenge stands: another hello passes, a ping does not.
    assert passed(m.receive(c.signed(hello(CTRL), MESH_KEY))) == (False, False)
    assert dropped(m.receive(c.signed(ping(CTRL), MESH_KEY)))
    assert m.sent() == []

    # A hello whose tag fails is dropped.
    bad = bytearray(c.signed(hello(CTRL), MESH_KEY))
    bad[-1] ^= 1
    assert dropped(m.receive(bytes(bad)))

@case
def a_bad_tag_is_dropped_silently():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    signed = bytearray(c.signed(ping(CTRL), MESH_KEY))
    signed[-1] ^= 1
    assert dropped(m.receive(bytes(signed)))
    assert m.sent() == []

@case
def verification_does_not_depend_on_the_mode():
    '''A bad tag is dropped in mode off too.'''
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    signed = bytearray(c.signed(ping(OTHER), MESH_KEY))
    signed[25] ^= 1
    assert dropped(m.receive(bytes(signed)))
    assert passed(m.receive(ping(OTHER))) == (False, True)

KEY_MANAGEMENT = (AuthOp.CHALLENGE, AuthOp.PUBKEY, AuthOp.KEY, AuthOp.MEMBERS, AuthOp.HANDOVER, AuthOp.PAIR,
                  AuthOp.SUCCESSION)

@case
def a_plain_frame_from_a_keyed_member():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert dropped(m.receive(ping(OTHER)))
    assert dropped(m.receive(hello(OTHER)))
    by_design = [op for op in range(AuthOp.CARRY + 1) if op not in (AuthOp.RESPONSE, AuthOp.KEY_ACK)]
    for op in by_design:
        assert passed(m.receive(auth(OTHER, bytes([op, 0, 0, 0])))) == (False, False), op
    for op in (AuthOp.RESPONSE, AuthOp.KEY_ACK):
        assert dropped(m.receive(auth(OTHER, bytes([op, 0, 0, 0])))), op

    m.later(PRESENCE_AFTER)
    assert passed(m.receive(hello(OTHER))) == (False, False)
    for op in by_design:
        assert passed(m.receive(auth(OTHER, bytes([op, 0, 0, 0])))) == (False, False), op
    assert dropped(m.receive(ping(OTHER)))
    assert m.engine.plain_frames(OTHER, m.now) == (1, 0)

# ---- lost keys ----

def key_controller(mode=AuthMode.SIGNING):
    '''A controller of the keys over the member list [CTRL, ME, OTHER], heard
    nothing from since it started at 0.0.'''
    m = Member.paired(Controller(), mode)
    m.become_key_controller()
    m.engine.take_events()
    return m

def by_design_ops():
    return [op for op in range(AuthOp.CARRY + 1) if op not in (AuthOp.RESPONSE, AuthOp.KEY_ACK)]

@case
def a_keyed_peer_sending_plain_after_a_quiet_minute_lost_its_keys():
    m = key_controller()
    m.receive(ping(OTHER))
    m.receive(hello(OTHER))
    assert m.engine.keys_lost(OTHER) is None, 'the first minute counts from the start'
    m.later(PRESENCE_AFTER)
    for op in by_design_ops():
        m.receive(auth(OTHER, bytes([op, 0, 0, 0])))
    assert m.engine.keys_lost(OTHER) is None, 'plain by design'
    assert m.engine.take_events() == []

    m.receive(hello(OTHER))
    assert m.engine.take_events() == [KeysLost(OTHER)]
    assert m.engine.keys_lost(OTHER) == KeysLostMark(PRESENCE_AFTER, PRESENCE_AFTER)
    m.later(5)
    m.receive(ping(OTHER))
    assert m.engine.take_events() == []
    assert m.engine.keys_lost(OTHER) == KeysLostMark(PRESENCE_AFTER, PRESENCE_AFTER + 5)
    assert m.engine.keys_lost_peers() == [(OTHER, KeysLostMark(PRESENCE_AFTER, PRESENCE_AFTER + 5))]
    assert m.engine.keys_lost(STRANGER) is None
    m.receive(ping(CTRL))
    assert [u for u, _ in m.engine.keys_lost_peers()] == [CTRL, OTHER], 'by uid'
    m.engine.take_events()
    m.later(KEYS_LOST_HOLD)
    m.engine.tick(m.now)
    assert m.engine.take_events() == [KeysFound(CTRL), KeysFound(OTHER)], 'by uid'

@case
def a_foreign_key_id_from_a_keyed_peer_marks_it():
    '''An unsealed frame under a key id this controller does not hold is
    handled as plain.'''
    m = key_controller()
    m.later(PRESENCE_AFTER)
    m.receive(Controller().signed(ping(OTHER), fill(0x77)))
    assert KeysLost(OTHER) in m.engine.take_events()

@case
def only_the_controller_of_the_keys_marks_and_only_while_keyed():
    member = Member.paired(Controller(), AuthMode.SIGNING)
    off = key_controller(AuthMode.OFF)
    for m in (member, off):
        m.later(PRESENCE_AFTER)
        m.receive(hello(OTHER))
        m.receive(ping(OTHER))
        assert m.engine.keys_lost_peers() == []

@case
def a_verified_frame_clears_the_lost_keys_mark():
    m = key_controller()
    m.later(PRESENCE_AFTER)
    m.receive(ping(OTHER))
    m.engine.take_events()
    m.learn_from(Controller(), OTHER)
    assert KeysFound(OTHER) in m.engine.take_events()
    assert m.engine.keys_lost(OTHER) is None

@case
def a_lost_keys_mark_lapses_two_minutes_after_its_last_plain_frame():
    m = key_controller()
    m.later(PRESENCE_AFTER)
    m.receive(ping(OTHER))
    m.later(60)
    m.receive(ping(OTHER))
    m.engine.take_events()
    m.later(KEYS_LOST_HOLD - 1)
    m.engine.tick(m.now)
    assert m.engine.take_events() == []
    m.later(1)
    m.engine.tick(m.now)
    assert m.engine.take_events() == [KeysFound(OTHER)]
    assert m.engine.keys_lost_peers() == []

@case
def a_repaired_or_removed_peer_is_cleared():
    for members in (lambda ms: [(u, fill(0x53) if (u == OTHER) else p) for u, p in ms],
                    lambda ms: [(u, p) for u, p in ms if (u != OTHER)]):
        m = key_controller()
        m.later(PRESENCE_AFTER)
        m.receive(ping(OTHER))
        m.engine.tick(m.now)
        m.engine.take_events()
        rec = copy.deepcopy(m.engine.rec)
        rec.members = members(rec.members)
        m.engine.set_record(rec)
        m.engine.tick(m.now)
        assert KeysFound(OTHER) in m.engine.take_events()
        assert m.engine.keys_lost(OTHER) is None

def unkeyed_member():
    '''An unpinned unit following CTRL, with a frame CTRL signed under a key it
    does not hold.'''
    m = Member()
    m.engine.set_mesh_controller(CTRL)
    return m, Controller().signed(ping(CTRL), MESH_KEY)

@case
def an_unpinned_unit_is_unkeyed_by_its_mesh_controllers_signed_frame():
    m, signed = unkeyed_member()
    m.receive(Controller().signed(ping(STRANGER), MESH_KEY))
    assert m.engine.unkeyed() is None, 'not its mesh controller'
    m.receive(signed)
    assert m.engine.take_events() == [Unkeyed(CTRL)]
    m.later(5)
    m.receive(signed)
    assert m.engine.take_events() == []
    assert m.engine.unkeyed() == KeysLostMark(0.0, 5.0)

    pinned = Member.paired(Controller(), AuthMode.SIGNING)
    pinned.engine.set_mesh_controller(CTRL)
    pinned.receive(Controller().signed(ping(CTRL), fill(0x77)))
    assert pinned.engine.unkeyed() is None, 'pinned'

@case
def the_unkeyed_mark_clears():
    m, signed = unkeyed_member()
    m.receive(signed)
    m.engine.set_mesh_controller(CTRL)
    assert m.engine.unkeyed() is not None, 'the same controller'
    m.engine.set_mesh_controller(OTHER)
    assert m.engine.take_events() == [Unkeyed(CTRL), Keyed()]

    m, signed = unkeyed_member()
    m.receive(signed)
    m.engine.set_mesh_controller(ZERO)
    assert m.engine.take_events() == [Unkeyed(CTRL), Keyed()]

    m, signed = unkeyed_member()
    m.receive(signed)
    m.later(KEYS_LOST_HOLD - 1)
    m.engine.tick(m.now)
    assert m.engine.unkeyed() is not None
    m.later(1)
    m.engine.tick(m.now)
    assert m.engine.take_events() == [Unkeyed(CTRL), Keyed()]

    m, signed = unkeyed_member()
    m.receive(signed)
    rec = copy.deepcopy(m.engine.rec)
    rec.pin = Pin(CTRL, fill(0x51), fill(0x01))
    m.engine.set_record(rec)
    m.engine.tick(m.now)
    assert [e for e in m.engine.take_events() if not isinstance(e, Changed)] == [Unkeyed(CTRL), Keyed()]

def mesh_op(op, target):
    p = bytearray([op, 0, 0, 0]) + target
    return frame(STRANGER, 0x3B, 0x1D, p + bytes(40 - len(p)))

@case
def a_plain_frame_from_a_stranger():
    c = Controller()
    for mode, authority in ((AuthMode.SIGNING, True), (AuthMode.ENFORCED, False)):
        m = Member.paired(c, mode)
        assert passed(m.receive(ping(STRANGER))) == (False, authority)
        for f in (mesh_op(0, ME), mesh_op(1, ME), mesh_op(2, OTHER), mesh_op(5, OTHER)):
            assert dropped(m.receive(f)), mode
        for f in (mesh_op(0, OTHER), mesh_op(1, OTHER), mesh_op(3, ME)):
            assert passed(m.receive(f)) == (False, authority), mode
        short = bytearray(mesh_op(5, OTHER)[:24 + 39])
        short[22] = 39
        assert passed(m.receive(bytes(short))) == (False, authority)

@case
def mode_off_takes_everything_plain():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    for f in (ping(OTHER), hello(OTHER), mesh_op(5, OTHER)):
        assert passed(m.receive(f)) == (False, True)

@case
def a_foreign_key_id():
    '''A signed frame under a key id this unit does not hold is taken as plain
    when it is not sealed, and dropped when it is.'''
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    foreign = fill(0x77)
    assert passed(m.receive(c.signed(ping(STRANGER), foreign))) == (False, True)
    sealed = sign(ping(STRANGER), EpochKeys(foreign), 9, 1, True)
    assert dropped(m.receive(sealed))
    assert m.engine.take_events() == []

    # From a keyed member, it is reported with the key id it named, at most
    # once a minute per key id.
    stale = StaleEpoch(OTHER, auth_key_id(foreign))
    m.receive(c.signed(ping(OTHER), foreign))
    m.receive(c.signed(ping(OTHER), foreign))
    assert m.engine.take_events() == [stale]
    other = fill(0x78)
    m.receive(c.signed(ping(OTHER), other))
    assert m.engine.take_events() == [StaleEpoch(OTHER, auth_key_id(other))]
    m.later(60)
    m.receive(c.signed(ping(OTHER), foreign))
    assert m.engine.take_events() == [stale]

@case
def a_signed_frame_stamped_too_new_or_from_myself_is_dropped():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    assert dropped(m.receive(c.signed(frame(OTHER, 0x4A, CEILING + 1, b'\1'), MESH_KEY)))
    assert dropped(m.receive(c.signed(ping(ME), MESH_KEY)))
    assert dropped(m.receive(c.signed(ping(OTHER), MESH_KEY) + b'\0'))
    assert m.sent() == []

@case
def a_signed_frame_stamped_2_is_dropped():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    assert dropped(m.receive(c.signed(frame(OTHER, 0x4A, 2, b'\1'), MESH_KEY)))
    assert m.sent() == []

@case
def the_other_endpoints_copy_passes():
    '''The other endpoint's copy of a verified frame passes, as verified,
    within 100 ms of the first; later it is a replay.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.learn(c)
    f = c.signed(ping(CTRL), MESH_KEY)
    assert passed(m.receive(f)) == (True, True)
    m.later(0.1)
    assert passed(m.receive(f)) == (True, True)
    m.later(0.001)
    assert dropped(m.receive(f))

@case
def a_forged_copy_is_dropped():
    '''A frame with a verified frame's counter and tag but other bytes is no
    copy of it: its tag is checked, and it is dropped.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.learn(c)
    f = c.signed(mesh_operation(CTRL, 1, OTHER), MESH_KEY)
    assert passed(m.receive(f)) == (True, True)
    forged = bytearray(f)
    forged[24 + 4] ^= 1
    assert dropped(m.receive(bytes(forged)))
    assert passed(m.receive(f)) == (True, True), 'the copy'

# ---- send rules ----

def signed_by(datagram):
    s = Signed.parse(datagram)
    return None if (s is None) else s.key_id

@case
def what_a_unit_signs():
    c = Controller()
    key_id = EpochKeys(MESH_KEY).key_id
    m = Member.paired(c, AuthMode.SIGNING)

    assert [signed_by(d) for d in m.engine.outbound(ping(ME), None)] == [key_id]
    out = m.engine.outbound(hello(ME), None)
    assert [signed_by(d) for d in out] == [key_id, None]
    assert out[1] == hello(ME)

    assert m.engine.outbound(ping(ME), STRANGER) == [ping(ME)]
    assert signed_by(m.engine.outbound(ping(ME), OTHER)[0]) == key_id

    for op in KEY_MANAGEMENT:
        f = auth(ME, bytes([op, 0, 0, 0]))
        assert m.engine.outbound(f, None) == [f], op

@case
def response_and_key_ack_are_signed_in_every_mode():
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    assert m.engine.outbound(ping(ME), None) == [ping(ME)]
    for op in (AuthOp.RESPONSE, AuthOp.KEY_ACK):
        out = m.engine.outbound(auth(ME, bytes([op, 0, 0, 0])), STRANGER)
        assert signed_by(out[0]) is not None, op

    # With no key at all, nothing is signed.
    fresh = Member()
    f = auth(ME, bytes([AuthOp.KEY_ACK, 0, 0, 0]))
    assert fresh.engine.outbound(f, None) == [f]

@case
def counters_run_from_one_and_roll_to_a_new_session():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    def following():
        s = Signed.parse(m.engine.outbound(ping(ME), None)[0])
        assert s is not None
        return (s.session, s.counter)
    session, counter = following()
    assert session != 0
    assert counter == 1
    assert following() == (session, 2)

    m.engine._counter = 0xFFFFFFFE
    assert following() == (session, 0xFFFFFFFF)
    rolled, counter = following()
    assert rolled not in (session, 0)
    assert counter == 1

@case
def a_challenge_is_answered_within_the_limits():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    challenge = auth(CTRL, msg.challenge(AuthOp.CHALLENGE, ME, fill(5, 16)))
    for _ in range(3):
        m.auth(challenge)
    sent = m.sent()
    assert len(sent) == 2
    assert sent[0] == (msg.AUTH_OPCODE, msg.Response(CTRL, fill(5, 16)), CTRL)
    fresh = Member()
    fresh.auth(challenge)
    assert fresh.sent() == []

# ---- HANDOVER and SUCCESSION ----

def new_controller_keys():
    return KeyPair(fill(0x52))

@case
def handover_repins_to_the_new_controller():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    public = m.public()
    new = new_controller_keys()
    c.seq += 1
    h = auth(CTRL, msg.handover(CTRL, ME, OTHER, new.public, c.seq, fill(0x61, 24), c.pair_key(public)))
    m.auth(h)
    pin = m.engine.rec.pin
    assert (pin.uid, pin.public) == (OTHER, new.public)
    assert pin.pair_key == new.pair_key(OTHER, new.public, ME, public)
    assert only(m.sent(), msg.KeyAck, CTRL).seq == c.seq
    # Repeated by the old controller after the re-pin: re-acked.
    m.auth(h)
    assert len(m.sent()) == 1

    # A HANDOVER naming a public key the member list does not hold is refused.
    c2 = Controller()
    m2 = Member.paired(c2, AuthMode.SIGNING)
    c2.seq += 1
    m2.auth(auth(CTRL, msg.handover(CTRL, ME, OTHER, fill(9), c2.seq, fill(0x61, 24), c2.pair_key(m2.public()))))
    assert m2.pinned_to() == CTRL
    assert m2.sent() == []

def successor_frame(m, seq):
    successor = new_controller_keys()
    pk = successor.pair_key(OTHER, successor.public, ME, m.public())
    return auth(OTHER, msg.succession(OTHER, ME, successor.public, seq, fill(0x81, 24), pk))

@case
def succession_waits_for_the_controller_to_go_quiet():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    seq = m.engine.rec.last_key_seq + 65536
    s = successor_frame(m, seq)

    m.auth(s)
    assert m.pinned_to() == CTRL
    assert m.sent() == []

    m.later(SUCCESSION_AFTER)
    m.auth(s)
    assert m.pinned_to() == OTHER
    assert only(m.sent(), msg.KeyAck, OTHER).seq == seq

@case
def a_verified_frame_from_the_controller_holds_off_succession():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.later(SUCCESSION_AFTER - 1)
    # Learn the controller's session, then hear from it.
    m.learn(c)
    m.later(2)
    m.auth(successor_frame(m, m.engine.rec.last_key_seq + 65536))
    assert m.pinned_to() == CTRL

@case
def succession_needs_a_newer_seq():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.later(SUCCESSION_AFTER)
    m.auth(successor_frame(m, m.engine.rec.last_key_seq))
    assert m.pinned_to() == CTRL
    assert m.sent() == []

@case
def forget_signs_nothing_afterwards():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.engine.forget()
    assert m.engine.outbound(ping(ME), None) == [ping(ME)]
    assert m.engine.rec == Record()
    assert passed(m.receive(ping(OTHER))) == (False, True)

@case
def a_restart_keeps_the_record():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    store = MemStore(m.engine.rec.encode())
    again = Engine(store, ME, 0.0, counting)
    assert again.rec == m.engine.rec
    assert again.epoch == 1

@case
def a_members_page_of_29_is_refused():
    '''A MEMBERS page carries at most 28 entries.'''
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    c.seq += 1
    m.auth(auth(CTRL, msg.members(CTRL, ME, 0, 1, c.seq, member_list(29), fill(0x40, 24), c.pair_key(m.public()))))
    assert m.sent() == []
    assert len(m.engine.rec.members) == 3

@case
def a_handover_to_this_unit_is_reported():
    '''A HANDOVER naming this unit pins it to itself and says so.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    public = m.public()
    # The member list must hold this unit's key for the HANDOVER to name it.
    rec = copy.deepcopy(m.engine.rec)
    rec.members = [(u, public if (u == ME) else p) for u, p in rec.members]
    m.engine.set_record(rec)
    m.engine.take_events()
    c.seq += 1
    m.auth(auth(CTRL, msg.handover(CTRL, ME, ME, public, c.seq, fill(0x61, 24), c.pair_key(public))))
    assert m.pinned_to() == ME
    events = m.engine.take_events()
    assert HandedOver(CTRL, c.seq) in events, events
    assert m.engine.last_verified(CTRL) is None

@case
def a_unit_repinned_to_a_new_controller_takes_its_key():
    '''A unit re-pinned to a new controller derives the pair key with it, and
    keeps the keys it holds until then.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    public = m.public()
    new = Controller()
    new.keys = new_controller_keys()
    new.seq = c.seq + 65536
    new_public = new.keys.public

    assert not m.engine.pin_to(OTHER, bytes(32), m.now)
    assert m.pinned_to() == CTRL

    m.engine.take_events()
    assert m.engine.pin_to(OTHER, new_public, m.now)
    assert m.engine.take_events() == [Changed()]
    pin = m.engine.rec.pin
    assert (pin.uid, pin.public) == (OTHER, new_public)
    assert m.engine.controller_heard == m.now, 'succession counts from the re-pin'
    assert m.engine.key_id == auth_key_id(MESH_KEY)

    # A verified KEY_ACK to this unit is still reported: peers ack the
    # HANDOVER it sent to it as the old controller.
    m.engine.take_events()
    m.engine.on_auth(auth(CTRL, msg.key_ack(ME, 1, 99)), True, OTHER, JoinFrom.IGNORED, m.now, m.out)
    assert m.engine.take_events() == [KeyAcked(CTRL, 1, 99)]
    assert m.engine.epoch == 1
    assert len(m.engine.rec.members) == 3

    # The new controller's KEY, from its uid under its pair key, is taken.
    pair_key = new.keys.pair_key(OTHER, new_public, ME, public)
    new.seq += 1
    f = msg.KeyFields(ME, new_public, 2, new.seq, 1, KEY_FLAG_ACTIVATE, MESH_KEY_2)
    m.auth(auth(OTHER, msg.key(OTHER, f, fill(3, 24), pair_key)))
    assert m.engine.epoch == 2
    assert only(m.sent(), msg.KeyAck, OTHER).epoch == 2

# ---- admission ----

CLAIM_ONLY = PairFlags(claim=True)
CLAIM_OPEN = PairFlags(claim=True, open=True)

def pubkey_flags(m):
    '''The flags of the PUBKEY m answers a PAIR with.'''
    m.auth(auth(CTRL, msg.pair(ME)))
    return only(m.sent(), msg.Pubkey, CTRL).flags

@case
def an_unpinned_unit_takes_only_the_claimed_key():
    '''An unpinned unit takes a KEY under the claimed pair key only, and its
    PUBKEY never offers the unclaimed one.'''
    c, m = Controller(), Member()
    assert pubkey_flags(m) == CLAIM_ONLY
    public = m.public()
    m.auth(c.key(public, 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.engine.rec.pin is None
    assert m.sent() == []

    c.code = m.engine.claim_code_held()
    m.auth(c.key(public, 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.engine.rec.pin.pair_key == c.pair_key(public)

@case
def a_key_under_a_wrong_code_is_refused():
    c, m = Controller(), Member()
    pubkey_flags(m)
    c.code = ClaimCode(fill(0x11, 10))
    m.auth(c.key(m.public(), 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.engine.rec.pin is None
    assert m.sent() == []

@case
def a_pinned_unit_keeps_its_code():
    '''Pinning keeps the code, to move. Forgetting the record makes a new key
    pair, and a new code.'''
    fresh = Member()
    assert fresh.engine.claim_code_held() is None, 'no key pair yet'
    code_ = fresh.engine.claim_code()
    assert code_ is not None
    assert fresh.engine.claim_code_held() == code_

    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert c.code is not None
    assert m.engine.claim_code() == c.code, 'kept, to move'
    assert m.engine.claim_code_held() == c.code

    m.become_key_controller()
    assert m.engine.claim_code() is None, 'the controller of the keys'
    assert m.engine.claim_code_held() is None

    before = c.code
    m.engine.forget()
    after = m.engine.claim_code()
    assert (after is not None) and (after != before)

def join(sender, flags, public):
    return auth(sender, msg.join(flags, public, None))

@case
def a_join_is_listed_for_two_minutes():
    '''A mesh controller lists a JOIN for two minutes after the last one, and
    reports it when it is new or changes.'''
    m = Member()
    public = fill(0x77)
    m.auth(join(STRANGER, CLAIM_ONLY, public))
    assert m.joins() == [], 'only a mesh controller takes it'
    assert m.engine.take_events() == []

    def join_events(flags, public):
        return [JoinRequested(STRANGER, flags, public, None), JoinHeard(STRANGER, flags, public, None)]
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    assert m.joins() == [(STRANGER, CLAIM_ONLY, public)]
    assert m.engine.take_events() == join_events(CLAIM_ONLY, public)

    m.later(30)
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    assert m.engine.take_events() == [JoinHeard(STRANGER, CLAIM_ONLY, public, None)], \
        'a repeat is heard, not a new request'
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_OPEN, public))
    assert m.engine.take_events() == join_events(CLAIM_OPEN, public)
    other = fill(0x78)
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_OPEN, other))
    assert m.engine.take_events() == join_events(CLAIM_OPEN, other)
    assert m.joins() == [(STRANGER, CLAIM_OPEN, other)]

    m.later(JOIN_LISTED - 1)
    assert len(m.joins()) == 1
    m.later(1)
    assert m.joins() == []
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_OPEN, other))
    assert m.engine.take_events() == join_events(CLAIM_OPEN, other), 'listed again, so reported again'

@case
def a_join_from_a_keyed_peer_is_heard_not_listed():
    '''A JOIN from a keyed peer is heard, not listed; one from this unit itself
    is ignored.'''
    c = Controller()
    m = Member.paired(c, AuthMode.OFF)
    m.auth_as_mesh_controller(join(OTHER, CLAIM_ONLY, fill(0x77)))
    m.auth_as_mesh_controller(join(ME, CLAIM_ONLY, fill(0x77)))
    assert m.joins() == []
    assert m.engine.take_events() == [JoinHeard(OTHER, CLAIM_ONLY, fill(0x77), None)]

    # A request taken before the unit was keyed is listed no longer.
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, fill(0x77)))
    assert len(m.joins()) == 1
    rec = copy.deepcopy(m.engine.rec)
    rec.members.append((STRANGER, fill(0x77)))
    m.engine.set_record(rec)
    assert m.joins() == []

@case
def a_pinned_join_names_the_other_mesh():
    '''A pinned JOIN is listed and reported with the controller whose keys the
    unit holds; another controller there is a changed request.'''
    m = Member()
    public = fill(0x77)
    pinned = PairFlags.from_wire(0x2D)
    pinned_join = lambda other: auth(STRANGER, msg.join(pinned, public, other))
    m.auth_as_mesh_controller(pinned_join(OTHER))
    listed = m.engine.joins(m.now)
    assert len(listed) == 1
    assert (listed[0][1].flags, listed[0][1].other_mesh) == (pinned, OTHER)
    events = lambda other: [JoinRequested(STRANGER, pinned, public, other), JoinHeard(STRANGER, pinned, public, other)]
    assert m.engine.take_events() == events(OTHER)
    m.auth_as_mesh_controller(pinned_join(OTHER))
    assert len(m.engine.take_events()) == 1, 'heard, not changed'
    m.auth_as_mesh_controller(pinned_join(CTRL))
    assert m.engine.take_events() == events(CTRL)

@case
def a_join_from_a_mesh_member_is_heard_every_time():
    '''A mesh member's JOIN is heard every time it is sent, and never listed.'''
    m = Member()
    flags = PairFlags.from_wire(0x11)
    heard = [JoinHeard(STRANGER, flags, fill(0x77), None)]
    m.auth_joining(join(STRANGER, flags, fill(0x77)), JoinFrom.MEMBER)
    assert m.engine.take_events() == heard
    m.later(30)
    m.auth_joining(join(STRANGER, flags, fill(0x77)), JoinFrom.MEMBER)
    assert m.engine.take_events() == heard
    assert m.joins() == []

@case
def a_seventeenth_join_replaces_the_oldest():
    '''At most 16 requests are held: a new unit takes the place of the one
    heard longest ago.'''
    m = Member()
    for n in range(JOINS_MAX):
        m.auth_as_mesh_controller(join(uid(0x80 + n), CLAIM_ONLY, fill(n)))
        m.later(1)
    m.auth_as_mesh_controller(join(uid(0x80), CLAIM_ONLY, fill(0)))
    m.later(1)
    m.auth_as_mesh_controller(join(uid(0xA0), CLAIM_ONLY, fill(0xA0)))
    listed = [u for u, _, _ in m.joins()]
    assert len(listed) == JOINS_MAX
    assert uid(0xA0) in listed
    assert uid(0x80) in listed, 'refreshed, so not the oldest'
    assert uid(0x81) not in listed

@case
def a_rejected_join_is_ignored_for_an_hour():
    m = Member()
    public = fill(0x77)
    assert not m.engine.reject_join(STRANGER, m.now), 'nothing to reject'
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    m.engine.take_events()
    assert m.engine.reject_join(STRANGER, m.now)
    assert m.joins() == []

    m.later(JOIN_REJECTED - 1)
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    assert m.joins() == []
    assert m.engine.take_events() == []

    m.later(1)
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    assert m.joins() == [(STRANGER, CLAIM_ONLY, public)]

@case
def a_pubkey_must_carry_the_joined_key():
    '''A PUBKEY must carry the key the unit's JOIN did; a verified KEY_ACK from
    the unit clears its request.'''
    m = Member()
    public = fill(0x77)
    m.auth_as_mesh_controller(join(STRANGER, CLAIM_ONLY, public))
    m.engine.take_events()

    m.auth(auth(STRANGER, msg.pubkey(ME, CLAIM_ONLY, fill(0x78))))
    assert m.engine.take_events() == [PubkeyNotJoined(STRANGER)]
    m.auth(auth(STRANGER, msg.pubkey(ME, CLAIM_OPEN, public)))
    assert m.engine.take_events() == [PubkeyReceived(STRANGER, CLAIM_OPEN, public)]

    ack = auth(STRANGER, msg.key_ack(ME, 1, 1))
    m.engine.on_auth(ack, False, CTRL, JoinFrom.STRANGER, m.now, m.out)
    assert len(m.joins()) == 1, 'an unverified ack changes nothing'
    m.engine.on_auth(ack, True, CTRL, JoinFrom.STRANGER, m.now, m.out)
    assert m.joins() == []
    m.auth(auth(STRANGER, msg.pubkey(ME, CLAIM_ONLY, fill(0x78))))
    events = m.engine.take_events()
    assert [type(e) for e in events] == [KeyAcked, PubkeyReceived], events

# ---- pairing codes ----

class OtpUnit:
    '''A unit with pairing codes, played by hand: it answers a PAKE under the
    code it shows.'''

    def __init__(self, uid_, keys=None, flags=0x0D):
        self.uid = uid_
        self.keys = keys or KeyPair(fill(0x61))
        self.flags = flags
        '''The flags byte it binds into the run, as sent.'''

    @property
    def public(self):
        return self.keys.public

    def answer(self, pake, shown, wire_flags):
        '''Its PAKE_REPLY to pake under shown, carrying wire_flags, and the pair
        key it agreed.'''
        p = msg.parse(pake)
        assert isinstance(p, msg.Pake), pake
        assert p.target == self.uid
        scalar = fill(0x62)
        g = cpace.calculate_generator(shown, cpace.pake_ci(ME, self.uid), p.sid)
        yb = cpace.scalar_mult(scalar, g)
        k = cpace.secret_point(scalar, p.share)
        assert k is not None
        isk = cpace.isk(p.sid, k, p.share, p.public, yb, self.public + bytes([self.flags]))
        reply = msg.pake_reply(ME, wire_flags, self.public, yb, p.sid, pake_tag(isk))
        return auth(self.uid, reply), PairKey(self.keys.pake_pair_key(p.public, isk))

def code():
    return PairingCode.parse('042917')

@case
def a_pake_under_the_shown_code_agrees_the_pair_key():
    '''The right code agrees the pair key the unit holds; a resent reply after
    that changes nothing.'''
    m, unit = Member(), OtpUnit(STRANGER)
    reply, key = unit.answer(m.pake(unit), b'042917', unit.flags)
    m.auth(reply)
    assert m.engine.take_events() == [PakeAgreed(STRANGER, PairFlags.from_wire(unit.flags), key)]
    assert m.sent() == [], "the KEY is the application's to send"
    m.auth(reply)
    assert m.engine.take_events() == [], 'the run is over'

@case
def a_pake_reply_binds_flag_bits_this_library_does_not_know():
    m, unit = Member(), OtpUnit(STRANGER, flags=0x8D)
    reply, key = unit.answer(m.pake(unit), b'042917', unit.flags)
    m.auth(reply)
    assert m.engine.take_events() == [PakeAgreed(STRANGER, PairFlags.from_wire(0x8D), key)]

@case
def a_pake_under_another_code_is_a_wrong_code():
    '''A reply under another code ends the run with WrongCode, as does a
    low-order share or flags other than the ones the unit bound.'''
    m, unit = Member(), OtpUnit(STRANGER)
    wrong = [WrongCode(STRANGER)]

    pake = m.pake(unit)
    m.auth(unit.answer(pake, b'042918', unit.flags)[0])
    assert m.engine.take_events() == wrong
    m.auth(unit.answer(pake, b'042917', unit.flags)[0])
    assert m.engine.take_events() == [], 'the run is over'

    reply = bytearray(unit.answer(m.pake(unit), b'042917', unit.flags)[0])
    reply[24 + 52:24 + 84] = bytes(32)
    m.auth(bytes(reply))
    assert m.engine.take_events() == wrong, 'a low-order share'

    m.auth(unit.answer(m.pake(unit), b'042917', 0x0F)[0])
    assert m.engine.take_events() == wrong, 'flags the unit did not bind'

@case
def a_reply_that_is_not_the_runs_leaves_it_waiting():
    '''A reply for another sid, from another key or to another controller is
    not the unit's answer: the run keeps waiting for it.'''
    m, unit = Member(), OtpUnit(STRANGER)
    first = m.pake(unit)
    pake = m.pake(unit)

    m.auth(unit.answer(first, b'042917', unit.flags)[0])
    impostor = OtpUnit(STRANGER, keys=KeyPair(fill(0x63)))
    m.auth(impostor.answer(pake, b'042917', unit.flags)[0])
    to_everyone = bytearray(unit.answer(pake, b'042917', unit.flags)[0])
    to_everyone[24 + 4:24 + 20] = bytes(16)
    m.auth(bytes(to_everyone))
    from_other_uid = bytearray(unit.answer(pake, b'042917', unit.flags)[0])
    from_other_uid[4:20] = OTHER
    m.auth(bytes(from_other_uid))
    assert m.engine.take_events() == []

    reply, key = unit.answer(pake, b'042917', unit.flags)
    m.auth(reply)
    assert m.engine.take_events() == [PakeAgreed(STRANGER, PairFlags.from_wire(unit.flags), key)]

@case
def runs_expire_and_are_bounded():
    '''A run ends unanswered after a minute, and the oldest of too many runs is
    dropped.'''
    unit = OtpUnit(STRANGER)
    for after, answered in ((PAKE_RUN_LIFE - 1, True), (PAKE_RUN_LIFE, False)):
        m = Member()
        reply, _ = unit.answer(m.pake(unit), b'042917', unit.flags)
        m.later(after)
        m.auth(reply)
        assert len(m.engine.take_events()) == int(answered), after

    m = Member()
    units = [OtpUnit(uid(0x80 + n)) for n in range(PAKE_RUNS_MAX + 1)]
    pakes = []
    for u in units:
        m.later(0.001)
        pakes.append(m.pake(u))
    for u, pake in zip(units, pakes):
        m.auth(u.answer(pake, b'042917', u.flags)[0])
    events = m.engine.take_events()
    assert all(isinstance(e, PakeAgreed) for e in events), events
    assert [e.peer for e in events] == [u.uid for u in units[1:]], 'the oldest run was dropped'

    # A new run with a unit already held replaces its run alone.
    m = Member()
    held = units[:PAKE_RUNS_MAX]
    pakes = []
    for u in held:
        m.later(0.001)
        pakes.append(m.pake(u))
    again = m.pake(held[-1])
    m.auth(held[0].answer(pakes[0], b'042917', held[0].flags)[0])
    m.auth(held[-1].answer(again, b'042917', held[0].flags)[0])
    assert len(m.engine.take_events()) == 2

@case
def a_low_order_key_starts_no_run_and_forget_ends_them():
    m = Member()
    assert m.engine.start_pake(STRANGER, bytes(32), code(), m.now) is None

    unit = OtpUnit(STRANGER)
    reply, _ = unit.answer(m.pake(unit), b'042917', unit.flags)
    m.engine.forget()
    m.engine.take_events()
    m.auth(reply)
    assert m.engine.take_events() == []

@case
def a_unit_ignores_pake_and_cancel():
    '''This library shows no pairing codes: a unit built on it ignores PAKE and
    CANCEL.'''
    m = Member()
    m.auth(auth(CTRL, msg.pake(ME, 0, fill(1, 16), KeyPair(fill(0x51)).public, fill(9))))
    m.auth(auth(CTRL, msg.cancel(ME)))
    assert m.sent() == []
    assert m.engine.take_events() == []
    assert not m.engine.pair_flags().otp

# ---- moving to another mesh ----

def mover_keys(sender):
    '''The key pair of the controller sender, which this unit may move to.'''
    return KeyPair(fill(sender[0] ^ 0x01))

def move_key(sender, member_public, claim, seq):
    '''A KEY of sender for this unit, under the pair key claim gives, carrying
    epoch 1 of MESH_KEY_2.'''
    keys = mover_keys(sender)
    pair_key = keys.pair_key(sender, keys.public, ME, member_public, None if (claim is None) else claim.code)
    f = msg.KeyFields(ME, keys.public, 1, seq, int(AuthMode.SIGNING), KEY_FLAG_ACTIVATE, MESH_KEY_2)
    return auth(sender, msg.key(sender, f, fill(seq & 0xFF, 24), pair_key))

def mesh_operation(sender, kind, target):
    '''A 0x3B mesh operation of kind on target.'''
    p = bytearray(40)
    p[0] = kind
    p[4:20] = target
    p[20:36] = sender
    return frame(sender, 0x3B, 0x2A, p)

MOVING = PairFlags(claim=True, pinned=True)

@case
def a_pinned_unit_answers_another_controllers_pair():
    '''A pinned unit answers another controller's PAIR with PINNED, and its own
    controller's only once that has been silent for ten minutes; the
    controller of the keys never moves.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert m.paired_by(NEW) == MOVING
    assert m.paired_by(CTRL) is None, 'its own controller, heard'
    m.later(CONTROLLER_SILENT - 1)
    assert m.paired_by(CTRL) is None
    m.later(1)
    assert m.paired_by(CTRL) == MOVING, 'silent'

    m.become_key_controller()
    assert m.paired_by(NEW) is None

@case
def its_own_controllers_key_keeps_it_heard():
    '''A KEY of its own controller that opens counts as hearing from it.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.later(CONTROLLER_SILENT - 60)
    m.auth(c.key(m.public(), 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    m.sent()
    m.later(120)
    assert m.paired_by(CTRL) is None

@case
def a_move_key_under_the_claim_code_pins_the_new_controller():
    '''A KEY of a controller the unit moves to, under its claimed pair key,
    drops the old mesh's keys and pins that controller.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    secret = m.engine.rec.secret
    claim = m.code()
    m.auth(c.key(m.public(), 2, MESH_KEY, 1, 0))
    m.sent()
    assert m.engine.rec.next.number == 2
    m.paired_by(NEW)
    m.auth(move_key(NEW, m.public(), claim, 1))
    ack = only(m.sent(), msg.KeyAck, NEW)
    assert (ack.epoch, ack.seq) == (1, 1), 'acked'
    rec = m.engine.rec
    assert m.pinned_to() == NEW
    assert rec.secret == secret, 'the same key pair'
    assert rec.members == [], "the old mesh's members are gone"
    assert rec.current == Epoch(1, MESH_KEY_2)
    assert rec.next is None
    assert rec.mode == AuthMode.SIGNING
    assert Changed() in m.engine.take_events()

    m.auth(c.key(m.public(), 9, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.sent() == [], "the old controller's key opens no more"
    assert m.pinned_to() == NEW

@case
def a_move_key_needs_a_pair_and_the_code():
    '''A move KEY needs that controller's PAIR within ten minutes, and the
    claimed pair key: the unclaimed one is never taken.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    claim = m.code()
    m.auth(move_key(NEW, m.public(), claim, 1))
    assert (m.sent(), m.pinned_to()) == ([], CTRL), 'no PAIR'

    m.paired_by(NEW)
    m.auth(move_key(NEW, m.public(), None, 1))
    assert (m.sent(), m.pinned_to()) == ([], CTRL), 'unclaimed'

    m.later(MOVE_LIFE)
    m.auth(move_key(NEW, m.public(), claim, 2))
    assert (m.sent(), m.pinned_to()) == ([], CTRL), 'expired'

@case
def ten_wrong_codes_lock_pairing_with_another_controller():
    '''A wrong code counts once per PAIR, as a controller re-sends its KEY until
    acked; ten lock pairing with another controller for ten minutes.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    claim = m.code()
    attempts = lambda: m.engine.rec.pairing_attempts
    m.paired_by(NEW)
    m.auth(move_key(NEW, m.public(), None, 1))
    m.auth(move_key(NEW, m.public(), None, 1))
    assert attempts() == 1, 'once per PAIR'
    for n in range(2, PAIRING_ATTEMPTS):
        m.paired_by(NEW)
        m.auth(move_key(NEW, m.public(), None, 1))
        assert attempts() == n
        assert m.engine.pairing_lock_left(m.now) is None
    m.paired_by(NEW)
    m.auth(move_key(NEW, m.public(), None, 1))
    assert attempts() == 0
    assert m.engine.rec.pairing_locked
    assert m.engine.pairing_lock_left(m.now) == PAIRING_LOCK

    # A lock survives a restart, and starts over.
    restarted = Engine(MemStore(m.engine.rec.encode()), ME, m.now + 300, counting)
    assert restarted.pairing_lock_left(m.now + 300) == PAIRING_LOCK

    assert m.paired_by(NEW) is None, 'locked'
    m.auth(move_key(NEW, m.public(), claim, 2))
    assert (m.sent(), m.pinned_to()) == ([], CTRL), 'locked'
    m.auth(c.key(m.public(), 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert len(m.sent()) == 1, 'its own mesh keeps working'

    m.later(PAIRING_LOCK)
    assert m.paired_by(NEW) == MOVING
    assert not m.engine.rec.pairing_locked
    m.auth(move_key(NEW, m.public(), claim, 2))
    assert m.pinned_to() == NEW

@case
def unlocking_ends_a_pairing_lock():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    for _ in range(PAIRING_ATTEMPTS):
        m.paired_by(NEW)
        m.auth(move_key(NEW, m.public(), None, 1))
    assert m.paired_by(NEW) is None
    m.engine.unlock_pairing()
    assert m.engine.pairing_lock_left(m.now) is None
    assert not m.engine.rec.pairing_locked
    assert m.paired_by(NEW) == MOVING

@case
def its_own_controllers_key_leaves_the_count():
    '''A KEY of its own controller leaves the wrong codes counted, so a rekey
    gives no fresh guesses.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    for _ in range(4):
        m.paired_by(NEW)
        m.auth(move_key(NEW, m.public(), None, 1))
    m.auth(c.key(m.public(), 2, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert len(m.sent()) == 1, 'taken'
    assert m.engine.rec.pairing_attempts == 4
    for _ in range(4, PAIRING_ATTEMPTS):
        m.paired_by(NEW)
        m.auth(move_key(NEW, m.public(), None, 1))
    assert m.engine.rec.pairing_locked

@case
def a_first_pin_clears_the_count():
    '''Pinning its first controller clears the wrong codes counted and the
    lock.'''
    rec = Record(pairing_attempts=PAIRING_ATTEMPTS - 1, pairing_locked=True)
    m = Member()
    m.engine = Engine(MemStore(rec.encode()), ME, m.now, counting)
    assert m.engine.rec.pairing_attempts == PAIRING_ATTEMPTS - 1
    m.auth(auth(CTRL, msg.pair(ME)))
    m.sent()
    c = Controller()
    c.code = m.engine.claim_code_held()
    m.auth(c.key(m.public(), 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    assert m.pinned_to() == CTRL
    assert m.engine.rec.pairing_attempts == 0
    assert not m.engine.rec.pairing_locked
    assert m.engine.pairing_lock_left(m.now) is None

@case
def a_fifth_mover_replaces_the_oldest():
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    claim = m.code()
    uids = [uid(0x80 + 2 * n) for n in range(5)]
    for u in uids:
        m.paired_by(u)
        m.later(1)
    m.auth(move_key(uids[0], m.public(), claim, 1))
    assert m.pinned_to() == CTRL, 'replaced'
    m.auth(move_key(uids[1], m.public(), claim, 1))
    assert m.pinned_to() == uids[1]

@case
def a_verified_unregister_releases_the_keys():
    '''A verified UNREGISTER from its controller releases the keys once the
    unit follows no mesh controller, within 30 seconds; it keeps its key
    pair.'''
    unregister = lambda c, target: c.signed(mesh_operation(CTRL, 1, target), MESH_KEY)
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.learn(c)
    secret = m.engine.rec.secret

    m.engine.left_mesh(m.now)
    assert m.pinned_to() == CTRL, 'no UNREGISTER'
    assert passed(m.receive(unregister(c, OTHER))) == (True, True)
    m.engine.left_mesh(m.now)
    assert m.pinned_to() == CTRL, "another unit's"

    assert passed(m.receive(unregister(c, ME))) == (True, True)
    m.later(RELEASE_WITHIN)
    m.engine.left_mesh(m.now)
    assert m.pinned_to() == CTRL, 'too late'

    m.receive(unregister(c, ME))
    m.later(RELEASE_WITHIN - 1)
    m.engine.take_events()
    m.engine.left_mesh(m.now)
    assert m.pinned_to() is None
    rec = m.engine.rec
    assert rec.secret == secret, 'the same key pair'
    assert (rec.current is None) and (rec.members == [])
    assert m.engine.take_events() == [Changed()]

@case
def only_its_controllers_verified_unregister_releases():
    '''A plain UNREGISTER, or one from another unit, releases nothing.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert dropped(m.receive(mesh_operation(CTRL, 1, ME)))
    m.engine.left_mesh(m.now)
    assert m.pinned_to() == CTRL, 'plain'

    other = Controller()
    m.learn_from(other, OTHER)
    assert passed(m.receive(other.signed(mesh_operation(OTHER, 1, ME), MESH_KEY))) == (True, True)
    m.engine.left_mesh(m.now)
    assert m.pinned_to() == CTRL, "another unit's"

def join_due(m):
    '''None when no JOIN is due, else the other mesh the due JOIN names.'''
    data = m.engine.join(m.now)
    if (data is None):
        return None
    j = msg.parse(data)
    assert isinstance(j, msg.Join), j
    assert j.flags.pinned == (j.other_mesh is not None)
    return ('join', j.other_mesh)

@case
def a_pinned_join_is_due_after_a_register_or_silence():
    '''A pinned unit asks to join with PINNED for two minutes after it dropped
    a plain REGISTER from outside its mesh, and while its controller is
    silent.'''
    fresh = Member()
    assert join_due(fresh) == ('join', None), 'plain'

    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    assert join_due(m) is None
    assert dropped(m.receive(mesh_operation(NEW, 0, ME)))
    assert join_due(m) == ('join', CTRL)
    m.later(PINNED_JOIN_AFTER_REGISTER)
    assert join_due(m) is None
    m.later(CONTROLLER_SILENT - PINNED_JOIN_AFTER_REGISTER)
    assert join_due(m) == ('join', CTRL), 'silent'

    m.become_key_controller()
    assert join_due(m) is None

@case
def its_own_controller_registering_it_under_another_epoch_is_gone():
    '''A REGISTER of this unit from its own controller under an epoch it does
    not hold means that controller dropped it: it counts as gone at once,
    until it is heard again. A plain one, or one of another unit, does not.'''
    pinned = lambda: join_due(m) == ('join', CTRL)
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.learn_from(c, CTRL)
    foreign = fill(0x77)
    m.receive(mesh_operation(CTRL, 0, ME))
    m.receive(c.signed(mesh_operation(CTRL, 0, OTHER), foreign))
    m.receive(c.signed(mesh_operation(NEW, 0, ME), foreign))
    m.later(PINNED_JOIN_AFTER_REGISTER)
    assert not pinned()
    assert m.paired_by(CTRL) is None

    m.receive(c.signed(mesh_operation(CTRL, 0, ME), foreign))
    assert pinned()
    m.later(PINNED_JOIN_AFTER_REGISTER)
    assert pinned(), 'for as long as it lasts'
    assert m.paired_by(CTRL) == MOVING

    assert passed(m.receive(c.signed(ping(CTRL), MESH_KEY))) == (True, True)
    assert not pinned(), 'heard'
    assert m.paired_by(CTRL) is None

    # Heard at once, it still asks to join for the two minutes.
    m.receive(c.signed(mesh_operation(CTRL, 0, ME), foreign))
    m.receive(c.signed(ping(CTRL), MESH_KEY))
    assert pinned()
    assert m.paired_by(CTRL) is None
    m.later(PINNED_JOIN_AFTER_REGISTER)
    assert not pinned()

    # Forgetting the record ends it too: pinned again, the unit has heard
    # nothing of its controller yet, and does not count it as gone.
    m.receive(c.signed(mesh_operation(CTRL, 0, ME), foreign))
    assert pinned()
    m.engine.forget()
    m.auth(auth(CTRL, msg.pair(ME)))
    m.sent()
    c.code = m.engine.claim_code_held()
    m.auth(c.key(m.public(), 1, MESH_KEY, 1, KEY_FLAG_ACTIVATE))
    m.sent()
    assert m.pinned_to() == CTRL
    assert not pinned(), 'pinned anew'

@case
def a_unit_in_no_mesh_answers_any_pair():
    '''A unit that pinned nothing answers the PAIR of any controller while it
    follows no mesh controller.'''
    m = Member()
    pair = auth(STRANGER, msg.pair(ME))
    m.auth(pair)
    assert m.sent() == [], 'it follows CTRL'
    m.auth_with(pair, ZERO, JoinFrom.IGNORED)
    only(m.sent(), msg.Pubkey, STRANGER)

@case
def a_unit_in_no_mesh_takes_a_strangers_key_only_with_its_code():
    '''A controller a unit in no mesh answers only because it follows none
    pairs it with its claim code.'''
    m = Member()
    claim = m.code()
    public = m.public()
    m.auth_with(auth(STRANGER, msg.pair(ME)), ZERO, JoinFrom.IGNORED)
    assert len(m.sent()) == 1, 'a PUBKEY'
    m.auth_with(move_key(STRANGER, public, None, 1), ZERO, JoinFrom.IGNORED)
    assert (m.sent(), m.pinned_to()) == ([], None), 'unclaimed'
    m.auth_with(move_key(STRANGER, public, claim, 2), ZERO, JoinFrom.IGNORED)
    assert m.pinned_to() == STRANGER

# ---- moving by approval ----

@case
def a_move_request_is_reported_to_the_controller_of_the_keys():
    '''The controller of the keys reports a MOVE_REQUEST for its keyed peer,
    addressed to it; it ignores one for any other unit, one addressed
    elsewhere, and every one while it is not the controller of the keys.'''
    request = lambda to, unit: auth(NEW, msg.move_request(to, unit, fill(0x77)))
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.engine.take_events()
    m.auth(request(ME, OTHER))
    assert m.engine.take_events() == [], 'not the controller of the keys'

    m.become_key_controller()
    m.engine.take_events()
    m.auth(request(ME, OTHER))
    assert m.engine.take_events() == [MoveRequested(NEW, OTHER, fill(0x77))]
    m.auth(request(ME, STRANGER))
    m.auth(request(ME, ME))
    m.auth(request(OTHER, OTHER))
    m.auth(request(ZERO, OTHER))
    assert m.engine.take_events() == []
    assert m.sent() == [], 'nothing answers by itself'

@case
def a_move_reply_counts_only_when_its_grant_names_this_client():
    '''A MOVE_REPLY approving a move counts only when its grant names the
    sender as the old controller and this client, with its key, as the new
    one; a rejection is reported as it stands.'''
    m = Member()
    m.code()
    m.engine.take_events()
    fields = msg.GrantFields(OTHER, CTRL, ME, m.public(), 7)
    g = msg.grant(fields, 42, fill(1, 24), fill(2))
    reply = lambda sender, g: auth(sender, msg.move_reply(ME, True, g))

    m.auth(reply(CTRL, g))
    assert m.engine.take_events() == [MoveReplied(CTRL, OTHER, MoveGrant(g))]

    m.auth(reply(STRANGER, g))
    for f in (replace(fields, new_controller=OTHER), replace(fields, new_controller_public=fill(0x66))):
        m.auth(reply(CTRL, msg.grant(f, 42, fill(1, 24), fill(2))))
    m.auth(auth(CTRL, msg.move_reply(OTHER, True, g)))
    m.auth(auth(CTRL, msg.move_reply(ZERO, True, g)))
    m.auth(auth(CTRL, msg.move_reply(ZERO, False, msg.rejected_grant(OTHER))))
    assert m.engine.take_events() == [], 'addressed to another'

    m.auth(auth(CTRL, msg.move_reply(ME, False, msg.rejected_grant(OTHER))))
    assert m.engine.take_events() == [MoveReplied(CTRL, OTHER, None)]

@case
def a_unit_ignores_a_move_grant():
    '''This library's unit has no PAKE responder, so it moves by code only: a
    MOVE_GRANT changes nothing on it.'''
    c = Controller()
    m = Member.paired(c, AuthMode.SIGNING)
    m.engine.take_events()
    fields = msg.GrantFields(ME, CTRL, NEW, fill(0x77), 9)
    g = msg.grant(fields, 42, fill(1, 24), m.engine.rec.pin.pair_key)
    m.auth(auth(NEW, msg.move_grant(ME, g)))
    assert (m.sent(), m.engine.take_events()) == ([], [])
    assert m.pinned_to() == CTRL

# ---- replay window ----

A, B = uid(1), uid(2)
TAG, NONCE = fill(7, 16), fill(9, 16)

def unreachable():
    raise AssertionError('no challenge goes out')

def learnt(session, highest, t):
    '''A replay state that has learnt A at session with highest highest.'''
    r = Replay()
    assert r.unknown(A, session, 1, None, t, lambda: NONCE) == SendChallenge(NONCE)
    assert r.unknown(A, session, highest, NONCE, t, unreachable) == Learnt()
    return r

def tag(n):
    return fill(n, 16)

@case
def a_learnt_session_takes_only_counters_above_the_response():
    '''The RESPONSE marks the whole window seen, so nothing at or below its
    counter is taken from that session afterwards.'''
    r = learnt(5, 100, 0.0)
    for c in (1, 36, 37, 99, 100):
        assert r.precheck(A, 5, c, TAG, 0.0) == Precheck.REPLAY, c
    assert r.precheck(A, 5, 101, TAG, 0.0) == Precheck.VERIFY
    assert r.precheck(A, 6, 101, TAG, 0.0) == Precheck.UNKNOWN
    assert r.precheck(B, 5, 101, TAG, 0.0) == Precheck.UNKNOWN

@case
def the_window_edge():
    '''Bit 0 is the highest itself: H-63 is the oldest counter still taken,
    once, and H-64 is out.'''
    r = learnt(5, 1, 0.0)
    r.accept(A, 1000, tag(1), 0.0)
    assert r.precheck(A, 5, 1000, TAG, 0.0) == Precheck.REPLAY
    assert r.precheck(A, 5, 937, TAG, 0.0) == Precheck.VERIFY
    assert r.precheck(A, 5, 936, TAG, 0.0) == Precheck.REPLAY
    r.accept(A, 937, tag(2), 0.0)
    assert r.precheck(A, 5, 937, TAG, 0.0) == Precheck.REPLAY
    assert r.precheck(A, 5, 938, TAG, 0.0) == Precheck.VERIFY
    assert r.precheck(A, 5, 999, TAG, 0.0) == Precheck.VERIFY

@case
def the_window_slides():
    '''A counter above the highest slides the window by the difference; a jump
    of 64 or more clears it.'''
    r = learnt(5, 1, 0.0)
    r.accept(A, 10, tag(1), 0.0)
    r.accept(A, 8, tag(2), 0.0)
    r.accept(A, 12, tag(3), 0.0)
    assert r.precheck(A, 5, 8, TAG, 0.0) == Precheck.REPLAY
    assert r.precheck(A, 5, 9, TAG, 0.0) == Precheck.VERIFY
    assert r.precheck(A, 5, 10, TAG, 0.0) == Precheck.REPLAY
    assert r.precheck(A, 5, 11, TAG, 0.0) == Precheck.VERIFY

    r.accept(A, 12 + 64, tag(4), 0.0)
    assert r.precheck(A, 5, 13, TAG, 0.0) == Precheck.VERIFY
    assert r.precheck(A, 5, 12, TAG, 0.0) == Precheck.REPLAY

@case
def the_last_counter_is_taken():
    '''The last counter a session can carry is still taken.'''
    r = learnt(5, 0xFFFFFFFE, 0.0)
    assert r.precheck(A, 5, 0xFFFFFFFF, TAG, 0.0) == Precheck.VERIFY
    r.accept(A, 0xFFFFFFFF, tag(1), 0.0)
    assert r.precheck(A, 5, 0xFFFFFFFF, TAG, 0.0) == Precheck.REPLAY

@case
def the_copy_shortcut():
    '''The other endpoint's copy of a verified frame passes unchecked within
    100 ms of the first, and only with the same tag.'''
    r = learnt(5, 1, 0.0)
    r.accept(A, 2, tag(1), 0.0)
    assert r.precheck(A, 5, 2, tag(1), 0.0) == Precheck.COPY
    assert r.precheck(A, 5, 2, tag(1), COPY_WINDOW) == Precheck.COPY
    assert r.precheck(A, 5, 2, tag(1), COPY_WINDOW + 0.001) == Precheck.REPLAY
    assert r.precheck(A, 5, 2, tag(9), 0.0) == Precheck.REPLAY

@case
def the_copy_shortcut_remembers_four_frames():
    '''Only the last four verified frames qualify for the shortcut.'''
    r = learnt(5, 1, 0.0)
    for c in range(2, 7):
        r.accept(A, c, tag(c), 0.0)
    assert r.precheck(A, 5, 2, tag(2), 0.0) == Precheck.REPLAY
    for c in range(3, 7):
        assert r.precheck(A, 5, c, tag(c), 0.0) == Precheck.COPY, c

@case
def one_challenge_stands_per_sender():
    '''One CHALLENGE stands per sender; another goes out after 2 s, with a new
    nonce, and only the newest is answered.'''
    r = Replay()
    assert r.unknown(A, 5, 1, None, 0.0, lambda: fill(1, 16)) == SendChallenge(fill(1, 16))
    soon = CHALLENGE_RETRY - 0.001
    assert r.unknown(A, 5, 2, None, soon, unreachable) == Dropped()
    assert r.unknown(B, 5, 2, None, soon, lambda: fill(2, 16)) == SendChallenge(fill(2, 16))
    later = CHALLENGE_RETRY
    assert r.unknown(A, 5, 3, None, later, lambda: fill(3, 16)) == SendChallenge(fill(3, 16))
    assert r.unknown(A, 5, 4, fill(1, 16), later, lambda: fill(4, 16)) == Dropped()
    assert r.unknown(A, 5, 4, fill(3, 16), later, unreachable) == Learnt()

@case
def an_unasked_response_is_not_taken():
    '''A RESPONSE with no CHALLENGE standing does not teach a session.'''
    r = Replay()
    assert r.unknown(A, 5, 1, NONCE, 0.0, lambda: fill(1, 16)) == SendChallenge(fill(1, 16))
    assert r.precheck(A, 5, 2, TAG, 0.0) == Precheck.UNKNOWN

@case
def responses_are_limited():
    limit = ResponseLimit()
    assert limit.allow(A, 0.0)
    assert limit.allow(A, 0.0)
    assert not limit.allow(A, 0.0)
    assert limit.allow(A, PER)

    limit = ResponseLimit()
    for i in range(IN_ALL):
        assert limit.allow(uid(i + 10), 0.0), i
    assert not limit.allow(B, 0.0)

# ---- record store ----

@case
def a_record_round_trips():
    full = Record(secret=fill(1), pin=Pin(uid(2), fill(3), fill(4)), current=Epoch(5, fill(6)),
                  next=Epoch(7, fill(8)), mode=AuthMode.ENFORCED, last_key_seq=9, last_members_seq=10,
                  members=[(uid(11), fill(12)), (uid(13), fill(14))], pairing_attempts=15, pairing_locked=True)
    for rec in (Record(), full):
        b = rec.encode()
        assert Record.decode(b) == rec
        assert Record.decode(b[:-1]) is None
        assert Record.decode(b + b'\0') is None

@case
def a_format_1_record_still_reads():
    '''A format 1 record reads as one with no pairing attempts.'''
    rec = Record(secret=fill(1), pairing_attempts=3, pairing_locked=True)
    b = bytearray(rec.encode()[:-2])
    b[0] = 1
    old = Record.decode(bytes(b))
    assert old is not None, 'format 1'
    assert old.secret == rec.secret
    assert (old.pairing_attempts, old.pairing_locked) == (0, False)
    b[0] = 3
    assert Record.decode(bytes(b)) is None, 'a later format'
    bad_lock = bytearray(rec.encode())
    bad_lock[-1] = 2
    assert Record.decode(bytes(bad_lock)) is None

@case
def a_file_store_keeps_the_record():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'auth')
        store = FileAuthStore(path)
        store.clear()
        assert store.load() is None
        store.save(b'abc')
        assert store.load() == b'abc'
        if (os.name == 'posix'):
            mode = os.stat(path).st_mode
            assert (mode & 0o077) == 0, oct(mode)
        store.clear()
        assert store.load() is None

# ---- a PAKE run through the engine ----

def run(start, n):
    return bytes((start + i) & 0xFF for i in range(n))

# The run tests/authwire.py pins byte for byte, between CONTROLLER and MEMBER
# under "042917": the controller's secret run(0x50), sid run(0xA0), its scalar
# run(0xB0); the unit's secret run(0x90), its scalar run(0xD0), its flags 0x0D.
PAKE = bytes.fromhex("0c000000303132333435363738393a3b3c3d3e3fa0a1a2a3a4a5a6a7a8a9aaabacadaeaf"
                     "392d174a38b3b1beafaf1fe824870841c5fa531bc6eafdb6402c124664488c1c"
                     "b3059aab54b6830fd42b918e311d3ec94d622dcf538f917efc8a795eb480b218")
PAKE_REPLY = bytes.fromhex("0d0d0000101112131415161718191a1b1c1d1e1f"
                           "9fd7ad6dcff4298dd3f96d5b1b2af910a0535b1488d7f8fabb349a982880b615"
                           "7c16f3318c9480448b135a53b76f7ec944e7fd3510b0e88f9130b0028c980548"
                           "a0a1a2a3a4a5a6a7a8a9aaabacadaeaf4198ca19860bdac62a30d6dc85c95dff")
PAKE_PAIR_KEY = bytes.fromhex("60e6d48520e7a666b612c30f43f2f9066090fba94c99dbba39a170709ecb364e")

@case
def a_pake_run_agrees_the_pair_key():
    '''The controller side of the pinned run, driven through the engine.'''
    controller, member = run(0x10, 16), run(0x30, 16)
    starts = iter((0x50, 0xA0, 0xB0))
    def scripted(n):
        '''The controller's secret, then the sid, then its scalar; a session
        number is all ones.'''
        return bytes([1]) * 4 if (n == 4) else run(next(starts), n)
    e = Engine(MemStore(), controller, 0.0, scripted)
    unit = KeyPair(run(0x90, 32))
    assert e.start_pake(member, unit.public, code(), 0.0) == PAKE
    e.take_events()
    out = []
    e.on_auth(auth(member, PAKE_REPLY), False, controller, JoinFrom.IGNORED, 0.0, out)
    assert e.take_events() == [PakeAgreed(member, PairFlags.from_wire(0x0D), PairKey(PAKE_PAIR_KEY))]
    assert out == []

# A password run from the firmware: controller run(0x10), its secret run(0x80)
# and scalar run(0x40); unit run(0x20), its secret run(0xA0) and scalar
# run(0x60); sid run(0x30); the unit's flags CLAIM | SCREEN | OTP | PASSWORD;
# the password "correct horse battery staple", salt run(0x00) and 4096
# iterations.
PASSWORD_PRS = bytes.fromhex("c4120a097ae5a3c78f702c4c8a719bc2fc0ede03832cf915ca8d96da09a68f66")
PASSWORD_CI = bytes.fromhex("101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f"
                            "000102030405060708090a0b0c0d0e0f00100000")
PASSWORD_UNIT_PUBLIC = bytes.fromhex("605a725d2a4adfeeb1a29e17edd621c1b7593ee8cdbc44ac6c4ab6e2f805d23c")
PASSWORD_G = bytes.fromhex("e29d2292fe819034c8be84b7f43b7a1976d33b8b0854b3e91fbe34c6949c3e72")
PASSWORD_YA = bytes.fromhex("f1002709f0b255c7488c966aedd901696f8e78242d32d2223e58b36a44f1594e")
PASSWORD_YB = bytes.fromhex("6d0923ea0e36a399d1c535052112037213fd6131a16a5d0199d1d2aeea75d176")
PASSWORD_K = bytes.fromhex("e0ca85942cfd5ea8ad27c595feab13b6696a2dea2a4bc21edf8a553acc63391c")
PASSWORD_ISK = bytes.fromhex("b5ff20e0f2bbfcfd9f5f3d9c65a3d92ec0d3b4a846e3dd5463e1d7aeaef5d5b2"
                             "18aaea43abaca44573c0ec4d92982bedbb042d40d9eba1ff87ff0136d556e76a")
PASSWORD_TB = bytes.fromhex("427527e65e33aab95271aa9cc50a5500")
PASSWORD_PAIR_KEY = bytes.fromhex("56dd0e4c694b597f70f2718f90b4b7a287fefb6958646d767f99969e058a44b2")

@case
def a_password_run_agrees_the_pair_key():
    '''The firmware's password run: the login verifier, the channel
    identifier and every CPace value match, and the engine agrees the same
    pair key.'''
    import hashlib
    from mx_remote.auth.claim import PasswordSalt
    from mx_remote.auth.engine import PakeAgreed
    controller, unit_uid = run(0x10, 16), run(0x20, 16)
    starts = iter((0x80, 0x30, 0x40))
    def scripted(n):
        return bytes([1]) * 4 if (n == 4) else run(next(starts), n)
    unit = KeyPair(run(0xA0, 32))
    assert unit.public == PASSWORD_UNIT_PUBLIC
    prs = hashlib.pbkdf2_hmac('sha256', b'correct horse battery staple', run(0x00, 16), 4096)
    assert prs == PASSWORD_PRS
    salt = PasswordSalt(run(0x00, 16), 4096)
    ci = cpace.pake_ci_password(controller, unit_uid, salt.salt, salt.iterations)
    assert ci == PASSWORD_CI
    e = Engine(MemStore(), controller, 0.0, scripted)
    pake = e.start_pake_password(unit_uid, unit.public, prs, salt, 0.0)
    e.take_events()
    assert pake[:2] == bytes([AuthOp.PAKE, msg.PAKE_FLAG_PASSWORD])
    p = msg.parse(pake)
    assert p.sid == run(0x30, 16) and p.public == KeyPair(run(0x80, 32)).public and p.share == PASSWORD_YA
    g = cpace.calculate_generator(prs, ci, p.sid)
    assert g == PASSWORD_G
    yb = cpace.scalar_mult(run(0x60, 32), g)
    assert yb == PASSWORD_YB
    k = cpace.secret_point(run(0x60, 32), p.share)
    assert k == PASSWORD_K
    flags = PairFlags.from_wire(0x4D)
    isk = cpace.isk(p.sid, k, p.share, p.public, yb, unit.public + bytes([flags.to_wire()]))
    assert isk == PASSWORD_ISK
    tag = pake_tag(isk)
    assert tag == PASSWORD_TB
    unit_key = unit.pake_pair_key(p.public, isk)
    assert unit_key == PASSWORD_PAIR_KEY
    reply = msg.pake_reply(controller, 0x4D, unit.public, yb, p.sid, tag)
    out = []
    e.on_auth(auth(unit_uid, reply), False, controller, JoinFrom.IGNORED, 0.0, out)
    assert e.take_events() == [PakeAgreed(unit_uid, flags, PairKey(unit_key))]

if __name__ == '__main__':
    for f in CASES:
        f()
        print(f'ok  {f.__name__}')
    print(f'ALL OK ({len(CASES)} cases)')
