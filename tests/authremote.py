#!/usr/bin/env python3
######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Frame authentication on running clients: a controller of the keys and a
member, each frame one writes handed to the other's receive entry point.

Each case follows one of the Rust crate's runtime cases of the same name, so
both libraries are held to the same behaviour. Two cases there have no
counterpart here: this library has no mesh tap and signs no driver's frames.'''

import asyncio, datetime, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import MxrDeviceUid
from mx_remote.Interface import MeshOperationMessage, MeshSetting
from mx_remote.auth import cpace, msg
from mx_remote.auth.claim import ClaimCode, PairFlags, PairingCode, PairingKind, PairKey
from mx_remote.auth.crypto import KeyPair, auth_key_id, pake_tag
from mx_remote.auth.engine import (CarryReceived, PasswordSaltReceived, SALTS_MAX, JoinHeard, JoinRequested, KeyAcked, MoveReplied, MoveRequested, PakeAgreed,
                                   PeerHeard, PubkeyReceived, SessionLearnt, WrongCode, Changed, Keyed, KeysLost, Unkeyed,
                                   PRESENCE_AFTER)
from mx_remote.auth.crypto import EpochKeys
from mx_remote.auth.frame import Signed, sign
from mx_remote.auth.msg import AUTH_OPCODE, AUTH_PROTOCOL, AuthOp
from mx_remote.auth.store import AuthMode, AuthStore
from mx_remote.proto.Constants import DeviceFeature, Endpoints
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.proto.FrameMeshConfig import FrameMeshConfig, KIND_SET
from mx_remote.remote.Auth import AuthFrame, AuthNotConfigured, KeyControllerState

ADDR = ('10.8.8.9', 8812)
HEADER_LEN = 24

class MemStore(AuthStore):
    def __init__(self):
        self.record = None
    def load(self):
        return self.record
    def save(self, record):
        self.record = bytes(record)
    def clear(self):
        self.record = None

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.auth = []
        self.config_sets = 0
    def on_auth(self, event):
        self.auth.append(event)
    def on_mesh_config_set_requested(self, dev, settings):
        self.config_sets += 1
    def take(self):
        '''What was reported since the last take, less Changed, which follows
        every save of the record.'''
        events, self.auth = self.auth, []
        return [e for e in events if not isinstance(e, Changed)]

class Conn:
    '''The endpoints, as a tap: every datagram written is kept.'''
    is_dual = False
    def __init__(self):
        self.frames = []
        self.sent_on = []
    def transmit(self, data, endpoints=None):
        self.frames.append(bytes(data))
        self.sent_on.append(endpoints)
        return len(data)
    def take(self):
        frames, self.frames = self.frames, []
        return frames

def uid_n(n):
    return bytes([n]) * 16

def U(n):
    return MxrDeviceUid(uid_n(n))

class Unit:
    def __init__(self, n, store=None):
        self.store = store if (store is not None) else MemStore()
        self.events = Events()
        self.remote = mx_remote.Remote(open_connection=False, callbacks=self.events, auth=self.store)
        self.remote._uid = uid_n(n)
        self.conn = Conn()
        self.remote.conn = self.conn
        self.n = n

    @property
    def uid(self):
        return U(self.n)

    @property
    def raw(self):
        return uid_n(self.n)

    def hear(self, other):
        '''Hand every datagram other wrote since the last call to this unit.'''
        frames = other.conn.take()
        for f in frames:
            self.remote.on_datagram_received(f, ADDR)
        return frames

    def feed(self, datagram, path=None):
        self.remote.on_datagram_received(datagram, ADDR, path)

    def knows(self, other, features=0):
        '''Know other from a hello announcing the version that pairs, and the
        status bits features.'''
        def name(s):
            return s.encode() + bytes(16 - len(s))
        payload = struct.pack('<H', AUTH_PROTOCOL) + name('Unit') + name('P9SN12345678') + name('1.0') \
            + struct.pack('<I', features)
        self.feed(create_mxr_frame(other.raw, 0x00, payload))
        # Hearing a new device asks it for its state; that is not under test.
        self.conn.take()

def auth_op_of(frame):
    stamp = struct.unpack_from('<H', frame, 2)[0] & 0x3FFF
    opcode = struct.unpack_from('<H', frame, 20)[0]
    if (opcode == AUTH_OPCODE) and (stamp == AUTH_PROTOCOL):
        return (frame[HEADER_LEN], Signed.parse(frame) is not None)
    return None

def auth_ops(frames):
    return [op for op in (auth_op_of(f) for f in frames) if op is not None]

def plain_datagram(sender, payload):
    return msg.plain_header(sender, len(payload)) + payload

def claimed(ctrl, member):
    code = member.remote.auth_claim_code()
    if (code is None):
        return None
    public = member.remote.auth_public_key()
    return ctrl.remote.auth_claimed_pair_key(member.uid, public, code)

MESH_KEY = bytes([0xC0]) * 32

cases = 0
def case(fn):
    global cases
    fn()
    cases += 1
    print(f'{fn.__name__:<70} ok')
    return fn

@case
def a_member_pairs_with_a_controller_of_the_keys():
    ctrl, member = Unit(10), Unit(30)
    ctrl.knows(member)
    member.knows(ctrl)
    member.remote.set_mesh_controller(ctrl.uid)
    ctrl_public = ctrl.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState((1, MESH_KEY), AuthMode.OFF, [(ctrl.uid, ctrl_public)]))
    ctrl.events.take()
    member.conn.take()

    # PAIR, answered with PUBKEY.
    ctrl.remote.auth_send_pair(member.uid)
    assert auth_op_of(ctrl.conn.frames[0]) == (AuthOp.PAIR, False)
    assert len(member.hear(ctrl)) == 1
    ctrl.hear(member)
    events = ctrl.events.take()
    assert events and isinstance(events[0], PubkeyReceived), events
    assert events[0].peer == member.uid and isinstance(events[0].peer, MxrDeviceUid)
    public = events[0].public

    # KEY, answered with a signed KEY_ACK, which the controller cannot yet
    # verify: an unknown session is challenged first.
    key = ctrl.remote.auth_build_key(member.uid, public, claimed(ctrl, member), 1, MESH_KEY, AuthMode.SIGNING,
                                     True, 1)
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    assert auth_ops(member.conn.frames) == [(AuthOp.KEY_ACK, True)], auth_ops(member.conn.frames)
    status = member.remote.auth_status()
    assert (status.epoch, status.mode) == (1, AuthMode.SIGNING)
    assert status.key_id == auth_key_id(MESH_KEY)
    assert status.controller is not None and status.controller.uid == ctrl.uid

    ctrl.hear(member)
    assert ctrl.events.take() == []
    assert auth_op_of(ctrl.conn.frames[0]) == (AuthOp.CHALLENGE, False)

    # The member answers the challenge; the controller learns its session and
    # asks for its state with a discover naming it.
    member.hear(ctrl)
    assert auth_ops(member.conn.frames) == [(AuthOp.RESPONSE, True)]
    ctrl.hear(member)
    discover = ctrl.conn.frames
    assert struct.unpack_from('<H', discover[0], 20)[0] == 0x01
    assert discover[0][HEADER_LEN:] == member.raw
    assert ctrl.events.take() == [SessionLearnt(member.uid)]
    ctrl.conn.take()

    # The KEY again, byte for byte: re-acked, and this ack verifies.
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    ctrl.hear(member)
    assert ctrl.events.take() == [KeyAcked(member.uid, 1, 1)]

@case
def a_keyed_client_announces_the_pairing_version_and_signs_its_hello():
    ctrl, member = Unit(10), Unit(30)
    member.knows(ctrl)
    ctrl_public = ctrl.remote.auth_public_key()
    member_public = member.remote.auth_public_key()

    member.remote.tx_hello()
    hello = member.conn.take()
    assert len(hello) == 1
    assert struct.unpack_from('<H', hello[0], 24)[0] == AUTH_PROTOCOL

    # Keyed by hand: the controller pins itself, and the member is told it.
    ctrl.remote.auth_set_key_controller(KeyControllerState(
        (1, MESH_KEY), AuthMode.SIGNING, [(ctrl.uid, ctrl_public), (member.uid, member_public)]))
    member.remote.set_mesh_controller(ctrl.uid)
    ctrl.knows(member)
    ctrl.remote.auth_send_pair(member.uid)
    member.hear(ctrl)
    member.conn.take()
    key = ctrl.remote.auth_build_key(member.uid, member_public, claimed(ctrl, member), 1, MESH_KEY,
                                     AuthMode.SIGNING, True, 1)
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    member.conn.take()

    member.remote.tx_hello()
    hello = member.conn.take()
    assert len(hello) == 2, 'a signed hello and its plain copy'
    assert Signed.parse(hello[0]) is not None
    assert Signed.parse(hello[1]) is None
    assert hello[0][:2] == b'P8'

@case
def a_payload_too_long_to_sign_is_refused():
    unit = Unit(10)
    assert unit.remote.transmit(create_mxr_frame(unit.raw, 0x3E, bytes(1421))) == 0
    assert unit.conn.frames == []
    unit.remote.transmit(create_mxr_frame(unit.raw, 0x3E, bytes(1420)))
    assert len(unit.conn.frames) == 1

@case
def enforced_mode_withholds_authority_from_a_plain_frame():
    # In enforced mode a plain frame carries no management or controller
    # authority: the mesh controller's plain kept-settings write to this client
    # is not taken. In signing mode it is, as it always was.
    for mode, taken in ((AuthMode.SIGNING, 1), (AuthMode.ENFORCED, 0)):
        ctrl, member, stranger = Unit(10), Unit(30), Unit(50)
        member.knows(ctrl)
        member.knows(stranger)
        ctrl.knows(member)
        member.remote.set_mesh_controller(ctrl.uid)
        member_public = member.remote.auth_public_key()
        ctrl.remote.auth_set_key_controller(KeyControllerState((1, MESH_KEY), mode, []))
        ctrl.remote.auth_send_pair(member.uid)
        member.hear(ctrl)
        key = ctrl.remote.auth_build_key(member.uid, member_public, claimed(ctrl, member), 1, MESH_KEY, mode,
                                         True, 1)
        ctrl.remote.auth_send(key)
        member.hear(ctrl)
        assert member.remote.auth_status().mode == mode

        # The stranger, not keyed, is the mesh controller this client follows.
        member.remote.set_mesh_controller(stranger.uid)
        encoded = stranger.remote._encoded_settings([MeshSetting('led.status', 'off')], 'test')
        for f in FrameMeshConfig.construct_pages(mxr=stranger.remote, kind=KIND_SET, flags=0, subject=member.uid,
                                                 encoded=encoded):
            stranger.remote.transmit(f.frame)
        member.hear(stranger)
        assert member.events.config_sets == taken, mode

@case
def a_restarted_controller_is_reacked_before_it_hears_the_members_hello():
    store = MemStore()
    ctrl, member = Unit(10, store), Unit(30)
    ctrl.knows(member)
    member.knows(ctrl)
    member.remote.set_mesh_controller(ctrl.uid)
    ctrl_public = ctrl.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState((1, MESH_KEY), AuthMode.SIGNING, [(ctrl.uid, ctrl_public)]))
    ctrl.remote.auth_send_pair(member.uid)
    member.hear(ctrl)
    ctrl.hear(member)
    public = [e for e in ctrl.events.take() if isinstance(e, PubkeyReceived)][-1].public
    key = ctrl.remote.auth_build_key(member.uid, public, claimed(ctrl, member), 1, MESH_KEY, AuthMode.SIGNING,
                                     True, 1)
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    assert member.remote.auth_status().epoch == 1
    member.conn.take()

    # The restart: the same record, no device known.
    ctrl = Unit(10, store)
    assert ctrl.remote.auth_status().epoch == 1

    # The KEY again: acked under the member's session, which is challenged.
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    ctrl.hear(member)
    assert auth_ops(ctrl.conn.frames) == [(AuthOp.CHALLENGE, False)], auth_ops(ctrl.conn.frames)
    member.hear(ctrl)
    assert auth_ops(member.conn.frames) == [(AuthOp.RESPONSE, True)], auth_ops(member.conn.frames)
    ctrl.hear(member)
    assert ctrl.events.take() == [SessionLearnt(member.uid)]

    # Its signed discover is from a session the member has not learnt: the
    # member challenges, and the controller, which holds no hello of it,
    # answers.
    member.hear(ctrl)
    assert auth_ops(member.conn.frames) == [(AuthOp.CHALLENGE, False)], auth_ops(member.conn.frames)
    ctrl.hear(member)
    assert auth_ops(ctrl.conn.frames) == [(AuthOp.RESPONSE, True)]
    member.hear(ctrl)
    assert member.events.take()[-1] == SessionLearnt(ctrl.uid)
    member.conn.take()

    # The next resend is acked, and the ack counts.
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    ctrl.hear(member)
    assert ctrl.events.take() == [KeyAcked(member.uid, 1, 1)]
    assert ctrl.remote.get_by_uid(member.uid) is None, 'no hello yet'

@case
def a_peers_hello_is_reported_when_it_is_first_heard():
    ctrl, member = Unit(10), Unit(30)
    ctrl.knows(member)
    assert ctrl.events.take() == [PeerHeard(member.uid)]
    ctrl.knows(member)
    assert ctrl.events.take() == []
    device = ctrl.remote.get_by_uid(member.uid)
    device._last_ping -= datetime.timedelta(seconds=3600)
    ctrl.knows(member)
    assert ctrl.events.take() == [PeerHeard(member.uid)]

# ---- admission ----

def admission():
    '''A controller of the keys and an unpinned member it knows, ready for a
    PAIR.'''
    ctrl, member = Unit(10), Unit(30)
    member.knows(ctrl)
    ctrl.knows(member)
    member.remote.set_mesh_controller(ctrl.uid)
    ctrl_public = ctrl.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState((1, MESH_KEY), AuthMode.SIGNING, [(ctrl.uid, ctrl_public)]))
    ctrl.events.take()
    return ctrl, member, MESH_KEY

def pubkey(ctrl, member):
    '''The PUBKEY member answers the controller's PAIR with.'''
    ctrl.remote.auth_send_pair(member.uid)
    member.hear(ctrl)
    ctrl.hear(member)
    events = ctrl.events.take()
    assert len(events) == 1 and isinstance(events[0], PubkeyReceived), events
    return events[0].flags, events[0].public

@case
def a_key_heard_on_both_endpoints_is_acked_once():
    '''A KEY heard on both endpoints reaches the member's engine once: the
    copy is dropped before it is handled, so it is acked once.'''
    ctrl, member, mesh_key = admission()
    code = member.remote.auth_claim_code()
    _, public = pubkey(ctrl, member)
    pair_key = ctrl.remote.auth_claimed_pair_key(member.uid, public, code)
    key = ctrl.remote.auth_build_key(member.uid, public, pair_key, 1, mesh_key, AuthMode.SIGNING, True, 1)
    ctrl.remote.auth_send(key)
    frames = ctrl.conn.take()
    for path in (Endpoints.MULTICAST, Endpoints.BROADCAST):
        for f in frames:
            member.feed(f, path)
    acks = [op for op in auth_ops(member.conn.take()) if op == (AuthOp.KEY_ACK, True)]
    assert len(acks) == 1, acks

@case
def an_auth_frame_to_a_multicast_fault_goes_both_ways():
    '''A 0x5A frame to a unit whose hello reports a multicast fault goes by
    both endpoints, as every frame for one unit alone does.'''
    ctrl, member, _ = admission()
    def sent_on():
        ctrl.remote.auth_send(ctrl.remote.auth_build_move_request(member.uid, U(31)))
        return ctrl.conn.sent_on[-1]
    assert sent_on() == Endpoints.BROADCAST
    ctrl.knows(member, int(DeviceFeature.STATUS_MCAST_FAULT))
    assert sent_on() == Endpoints.BOTH

def keyed(ctrl, member, public, mesh_key, pairing):
    '''A KEY under the pair key pairing gives, sent to member; whether it was
    acked.'''
    pair_key = None
    if (pairing.code is not None):
        pair_key = ctrl.remote.auth_claimed_pair_key(member.uid, public, pairing.code)
    key = ctrl.remote.auth_build_key(member.uid, public, pair_key, 1, mesh_key, AuthMode.SIGNING, True, 1)
    ctrl.remote.auth_send(key)
    member.hear(ctrl)
    return (AuthOp.KEY_ACK, True) in auth_ops(member.conn.frames)

@case
def a_member_pairs_with_its_claim_code():
    ctrl, member, mesh_key = admission()
    code = member.remote.auth_claim_code()
    assert code is not None
    assert member.remote.auth_status().claim_code == code
    flags, public = pubkey(ctrl, member)
    assert flags.claim and not flags.open
    assert flags.pairing(None).kind == PairingKind.NEEDS_CODE

    wrong = ClaimCode.parse('0000-0000-0000-0000')
    assert not keyed(ctrl, member, public, mesh_key, flags.pairing(wrong))
    assert not keyed(ctrl, member, public, mesh_key, flags.pairing(None).__class__(PairingKind.UNCLAIMED))
    assert keyed(ctrl, member, public, mesh_key, flags.pairing(code))
    assert member.remote.auth_status().epoch == 1

    # MEMBERS and HANDOVER go under the same claimed key, stored.
    stored = PairKey(ctrl.remote.auth_claimed_pair_key(member.uid, public, code).key)
    successor = Unit(50)
    successor_public = successor.remote.auth_public_key()
    ctrl_public = ctrl.remote.auth_public_key()
    members = [(ctrl.uid, ctrl_public), (member.uid, public), (successor.uid, successor_public)]
    for page in ctrl.remote.auth_build_members(member.uid, public, stored, 2, members):
        ctrl.remote.auth_send(page)
    member.hear(ctrl)
    assert len(member.remote.auth_status().peers) == 3
    handover = ctrl.remote.auth_build_handover(member.uid, public, stored, successor.uid, successor_public, 3)
    ctrl.remote.auth_send(handover)
    member.hear(ctrl)
    status = member.remote.auth_status()
    assert status.controller is not None and status.controller.uid == successor.uid
    assert status.claim_code is not None, 'kept, to move'
    assert member.remote.auth_send_join() is False

@case
def a_mesh_controller_lists_join_requests():
    ctrl, member, _ = admission()
    member.remote.auth_send_join()
    ctrl.hear(member)
    assert ctrl.remote.auth_joins() == [], 'not yet a mesh controller'

    ctrl.remote.set_mesh_controller(ctrl.uid)
    ctrl.conn.take()
    member.remote.auth_send_join()
    assert auth_ops(member.conn.frames) == [(AuthOp.JOIN, False)]
    ctrl.hear(member)
    public = member.remote.auth_public_key()
    joins = ctrl.remote.auth_joins()
    assert len(joins) == 1
    assert (joins[0].uid, joins[0].public) == (member.uid, public)
    assert joins[0].flags.claim
    assert ctrl.events.take() == [JoinRequested(member.uid, joins[0].flags, public, None),
                                  JoinHeard(member.uid, joins[0].flags, public, None)]

    # A mesh member's request is not listed, nor taken.
    ctrl.remote.get_by_uid(member.uid)._mesh_master_uid = ctrl.uid
    assert ctrl.remote.auth_joins() == []
    ctrl.remote.auth_reject_join(member.uid)
    ctrl.remote.auth_send_show_code(member.uid)
    assert auth_ops(ctrl.conn.frames) == [(AuthOp.SHOW_CODE, False)]
    assert ctrl.remote.auth_reject_join(U(99)) is False

@case
def a_pinned_join_names_the_other_mesh():
    ctrl, member, _ = admission()
    ctrl.remote.set_mesh_controller(ctrl.uid)
    public = member.remote.auth_public_key()
    ctrl.feed(plain_datagram(member.raw, msg.join(PairFlags.from_wire(0x0D), public, uid_n(42))))
    joins = ctrl.remote.auth_joins()
    assert len(joins) == 1
    assert joins[0].other_mesh == U(42)
    assert joins[0].flags.pinned
    events = ctrl.events.take()
    assert [type(e) for e in events] == [JoinRequested, JoinHeard], events
    assert all(e.other_mesh == U(42) for e in events)

@case
def a_join_from_a_mesh_member_is_heard_not_listed():
    ctrl, member, _ = admission()
    ctrl.remote.set_mesh_controller(ctrl.uid)
    device = ctrl.remote.get_by_uid(member.uid)
    device._mesh_master_uid = ctrl.uid
    member.remote.auth_send_join()
    ctrl.hear(member)
    events = ctrl.events.take()
    assert len(events) == 1 and isinstance(events[0], JoinHeard) and events[0].peer == member.uid, events
    assert ctrl.remote.auth_joins() == []
    device._mesh_master_uid = U(99)
    assert ctrl.remote.auth_joins() == []

def otp_answer(ctrl, unit_uid, unit, pake, shown):
    '''A unit showing pairing codes, played by hand: its answer to pake under
    the code it shows, as the datagram it sends, and the pair key it agreed.'''
    return pake_answer(ctrl, unit_uid, unit, pake, shown, cpace.pake_ci(ctrl.raw, unit_uid), 0x0D)

def pake_answer(ctrl, unit_uid, unit, pake, prs, ci, wire_flags):
    '''A unit's answer to pake under the run's prs and ci, with its
    wire_flags, as the datagram it sends, and the pair key it agreed.'''
    m = msg.parse(pake)
    assert isinstance(m, msg.Pake)
    flags = PairFlags.from_wire(wire_flags)
    scalar = bytes([0x62]) * 32
    g = cpace.calculate_generator(prs, ci, m.sid)
    yb = cpace.scalar_mult(scalar, g)
    k = cpace.secret_point(scalar, m.share)
    assert k is not None
    isk = cpace.isk(m.sid, k, m.share, m.public, yb, unit.public + bytes([flags.to_wire()]))
    reply = msg.pake_reply(ctrl.raw, flags.to_wire(), unit.public, yb, m.sid, pake_tag(isk))
    return plain_datagram(unit_uid, reply), unit.pake_pair_key(m.public, isk)

@case
def a_unit_pairs_by_its_pairing_code():
    ctrl, member, _ = admission()
    unit = KeyPair(bytes([0x61]) * 32)
    typed = PairingCode.parse('042917')

    pake = ctrl.remote.auth_build_pake(member.uid, unit.public, typed)
    assert pake.to == member.uid
    ctrl.remote.auth_send(pake)
    assert auth_ops(ctrl.conn.take()) == [(AuthOp.PAKE, False)]

    reply, unit_key = otp_answer(ctrl, member.raw, unit, pake.payload, b'042917')
    ctrl.feed(reply)
    events = ctrl.events.take()
    assert len(events) == 1 and isinstance(events[0], PakeAgreed), events
    assert events[0].peer == member.uid
    assert events[0].flags.otp and events[0].flags.claim and events[0].flags.screen
    key = events[0].key
    assert key.key == unit_key

    frame = ctrl.remote.auth_build_key(member.uid, unit.public, key, 1, MESH_KEY, AuthMode.SIGNING, True, 1)
    k = msg.parse(frame.payload)
    assert isinstance(k, msg.LockedKey)
    assert k.unlock(msg.plain_header(ctrl.raw, len(frame.payload)), unit_key) == MESH_KEY

    pake = ctrl.remote.auth_build_pake(member.uid, unit.public, typed)
    reply, _ = otp_answer(ctrl, member.raw, unit, pake.payload, b'042918')
    ctrl.feed(reply)
    assert ctrl.events.take() == [WrongCode(member.uid)]

    try:
        ctrl.remote.auth_build_pake(member.uid, bytes(32), typed)
        assert False, 'a low-order key starts no run'
    except ValueError:
        pass
    ctrl.conn.take()
    ctrl.remote.auth_send_cancel(member.uid)
    assert auth_ops(ctrl.conn.frames) == [(AuthOp.CANCEL, False)]

def moving():
    '''A paired member and the controller of another mesh, which knows it.'''
    ctrl, member, mesh_key = admission()
    code = member.remote.auth_claim_code()
    flags, public = pubkey(ctrl, member)
    assert keyed(ctrl, member, public, mesh_key, flags.pairing(code))
    other = Unit(60)
    other.knows(member)
    member.knows(other)
    other_public = other.remote.auth_public_key()
    other.remote.auth_set_key_controller(KeyControllerState((1, bytes([0xD0]) * 32), AuthMode.SIGNING,
                                                            [(other.uid, other_public)]))
    other.events.take()
    member.events.take()
    return ctrl, member, other, code

UNCLAIMED = PairFlags().pairing(None)

@case
def a_pinned_unit_moves_with_its_claim_code():
    ctrl, member, other, code = moving()
    flags, public = pubkey(other, member)
    assert flags.pinned and flags.claim
    assert flags.pairing(None).kind == PairingKind.NEEDS_CODE
    assert UNCLAIMED.kind == PairingKind.UNCLAIMED
    assert not keyed(other, member, public, bytes([0xD0]) * 32, UNCLAIMED)
    assert keyed(other, member, public, bytes([0xD0]) * 32, flags.pairing(code))
    pinned = member.remote.auth_status().controller.uid
    assert pinned == other.uid and pinned != ctrl.uid

@case
def wrong_codes_lock_moving_until_unlocked():
    _ctrl, member, other, code = moving()
    wrong = ClaimCode.parse('0000-0000-0000-0000')
    for _ in range(10):
        flags, public = pubkey(other, member)
        assert not keyed(other, member, public, bytes([0xD0]) * 32, flags.pairing(wrong))
    lock = member.remote.auth_status().pairing_lock_left
    assert (lock is not None) and (lock > 590), lock
    member.conn.take()
    other.remote.auth_send_pair(member.uid)
    member.hear(other)
    assert member.conn.frames == [], 'locked: no PUBKEY'

    member.remote.auth_unlock_pairing()
    assert member.remote.auth_status().pairing_lock_left is None
    flags, public = pubkey(other, member)
    assert keyed(other, member, public, bytes([0xD0]) * 32, flags.pairing(code))

@case
def an_unregistered_member_releases_its_keys():
    ctrl, member, _other, _code = moving()
    member.remote.set_mesh_controller(None)
    assert member.remote.auth_status().controller is not None, 'no UNREGISTER'
    member.remote.set_mesh_controller(ctrl.uid)

    unregister = MeshOperationMessage.unregister(member.uid, ctrl.uid)
    for _ in range(3):
        asyncio.run(ctrl.remote.send_mesh_operation(unregister))
        member.hear(ctrl)
        ctrl.hear(member)
    member.remote.set_mesh_controller(None)
    status = member.remote.auth_status()
    assert status.controller is None
    assert status.epoch == 0
    member.conn.take()
    member.remote.auth_send_join()
    join = member.conn.frames
    assert auth_ops(join) == [(AuthOp.JOIN, False)], 'a plain JOIN'
    assert len(join[0]) == HEADER_LEN + 52

@case
def the_controller_of_the_keys_reports_a_peer_that_lost_its_keys():
    ctrl, member = Unit(1), Unit(2)
    ctrl.remote.auth_set_key_controller(KeyControllerState((1, MESH_KEY), AuthMode.SIGNING, [
        (ctrl.uid, ctrl.remote.auth_public_key()), (member.uid, member.remote.auth_public_key())]))
    ctrl.knows(member)
    ctrl.events.take()
    # A minute since this client started, and nothing verified from member.
    ctrl.remote.auth._started -= PRESENCE_AFTER
    ctrl.feed(create_mxr_frame(member.raw, 0x4A, b'\1\2\3'))
    assert ctrl.events.take() == [KeysLost(member.uid)]
    mark = ctrl.remote.auth_keys_lost(member.uid)
    assert mark is not None
    assert ctrl.remote.auth_keys_lost_peers() == [(member.uid, mark)]
    assert isinstance(ctrl.remote.auth_keys_lost_peers()[0][0], MxrDeviceUid)

@case
def a_client_is_unkeyed_by_its_mesh_controller_until_it_pins():
    ctrl, member = Unit(1), Unit(2)
    # Followed before the uid loads, and so before the engine exists.
    member.remote._uid = None
    member.remote.set_mesh_controller(ctrl.uid)
    member.remote._uid = uid_n(2)
    member.knows(ctrl)
    member.events.take()
    signed = sign(create_mxr_frame(ctrl.raw, 0x4A, b'\1\2\3'), EpochKeys(MESH_KEY), 7, 1, False)
    member.feed(signed)
    assert member.events.take() == [Unkeyed(ctrl.uid)]
    assert member.remote.auth_unkeyed() is not None

    member.remote.set_mesh_controller(None)
    assert member.events.take() == [Keyed()]
    member.remote.set_mesh_controller(ctrl.uid)
    member.feed(signed)
    assert member.events.take() == [Unkeyed(ctrl.uid)]

    member.remote.auth_pin_to(ctrl.uid, ctrl.remote.auth_public_key())
    member.remote._probe_once()
    assert member.events.take() == [Keyed()]
    assert member.remote.auth_unkeyed() is None

@case
def a_move_is_approved_on_the_old_controller():
    ctrl, member, other, code = moving()
    member_public = member.remote.auth_public_key()
    ctrl_public = ctrl.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState(
        (1, MESH_KEY), AuthMode.SIGNING, [(ctrl.uid, ctrl_public), (member.uid, member_public)]))
    ctrl.knows(other)
    other.knows(ctrl)
    ctrl.events.take()

    request = other.remote.auth_build_move_request(ctrl.uid, member.uid)
    other.remote.auth_send(request)
    ctrl.hear(other)
    other_public = other.remote.auth_public_key()
    assert ctrl.events.take() == [MoveRequested(other.uid, member.uid, other_public)]

    pair_key = ctrl.remote.auth_claimed_pair_key(member.uid, member_public, code)
    move_code = ctrl.remote.auth_new_move_code()
    approval = ctrl.remote.auth_build_move_approval(member.uid, member_public, pair_key, other.uid, other_public, 5,
                                                    move_code)
    assert (approval.to, approval.seq) == (other.uid, 5)
    ctrl.remote.auth_send(approval)
    other.hear(ctrl)
    replies = [e for e in other.events.take() if not isinstance(e, PeerHeard)]
    assert len(replies) == 1 and isinstance(replies[0], MoveReplied), replies
    assert (replies[0].peer, replies[0].unit) == (ctrl.uid, member.uid)
    grant = replies[0].grant
    assert grant is not None
    assert (grant.unit, grant.seq) == (member.raw, 5)
    assert msg.grant_code(grant.grant, pair_key.key) == move_code.number

    forward = other.remote.auth_build_move_grant(grant)
    assert forward.to == member.uid
    assert forward.payload[20:] == grant.grant
    member.conn.take()
    other.remote.auth_send(forward)
    member.hear(other)
    assert member.conn.frames == [], 'no PAKE responder here'

    rejection = ctrl.remote.auth_build_move_rejection(other.uid, member.uid)
    ctrl.remote.auth_send(rejection)
    other.hear(ctrl)
    assert other.events.take() == [MoveReplied(ctrl.uid, member.uid, None)]

@case
def auth_frames_go_only_to_a_unit_announcing_the_pairing_version():
    ctrl, old = Unit(10), Unit(70)
    def name(s):
        return s.encode() + bytes(16 - len(s))
    # A unit at 0x36 drops a frame stamped 0x37: nothing goes to it.
    ctrl.feed(create_mxr_frame(old.raw, 0x00, struct.pack('<H', 0x36) + name('Old') + name('P9SN00000070')
                               + name('1.0') + bytes(4)))
    ctrl.conn.take()
    assert ctrl.remote.auth_send_pair(old.uid) is False
    assert ctrl.conn.frames == []
    # Every unit is asked when the one named is not known.
    assert ctrl.remote.auth_send_pair(U(71)) is True
    assert auth_ops(ctrl.conn.take()) == [(AuthOp.PAIR, False)]

@case
def a_frame_for_one_unit_alone_is_signed_only_for_a_keyed_peer():
    ctrl, member, stranger = Unit(10), Unit(30), Unit(50)
    ctrl_public, member_public = ctrl.remote.auth_public_key(), member.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState(
        (1, MESH_KEY), AuthMode.SIGNING, [(ctrl.uid, ctrl_public), (member.uid, member_public)]))
    ctrl.knows(member)
    ctrl.knows(stranger)
    ping = create_mxr_frame(ctrl.raw, 0x1D, bytes(4))
    ctrl.remote.transmit(ping, ctrl.remote.get_by_uid(member.uid))
    ctrl.remote.transmit(ping, ctrl.remote.get_by_uid(stranger.uid))
    ctrl.remote.transmit(ping)
    sent = ctrl.conn.take()
    assert [Signed.parse(f) is not None for f in sent] == [True, False, True], sent

@case
def a_client_without_auth_runs_none():
    plain = mx_remote.Remote(open_connection=False)
    plain._uid = uid_n(1)
    assert plain.auth_status() is None and plain.announced_protocol == 0x36
    try:
        plain.auth_public_key()
        assert False, 'refused'
    except AuthNotConfigured:
        pass

@case
def a_client_without_auth_reads_unsealed_signed_frames():
    """A client without auth reads the mesh as a unit holding no mesh key: a
    signed frame that is not sealed is taken as if unsigned, a sealed one or
    one whose length does not match its trailer is dropped."""
    from mx_remote.auth.crypto import EpochKeys
    from mx_remote.auth.frame import sign
    plain = mx_remote.Remote(open_connection=False)
    plain._uid = uid_n(1)
    keys = EpochKeys(bytes([0x42]) * 32)
    def hello(n):
        name = lambda t: t.encode() + bytes(16 - len(t))
        frame = bytearray(create_mxr_frame(uid_n(n), 0x00, struct.pack('<H', 0x2B) + name('ONEIP') + name('P8SN1234')
                                           + name('5.1.2') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK))))
        frame[2:4] = struct.pack('<H', 0x2B)
        return bytes(frame)
    plain.process_frame(1.0, sign(hello(20), keys, 7, 1, seal=False), ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(20))) is not None, 'a signed hello was not read'
    plain.process_frame(1.0, sign(hello(21), keys, 7, 2, seal=True), ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(21))) is None, 'a sealed hello was read'
    plain.process_frame(1.0, sign(hello(22), keys, 7, 3, seal=False)[:-1], ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(22))) is None, 'a signed hello of the wrong length was read'
    plain.process_frame(1.0, hello(23), ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(23))) is not None, 'a plain hello was not read'
    sealed_only = bytearray(hello(24))
    sealed_only[2:4] = struct.pack('<H', 0x2B | 0x4000)
    plain.process_frame(1.0, bytes(sealed_only), ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(24))) is None, 'a sealed flag without the signed flag was read'
    flagged = sign(hello(25), keys, 7, 4, seal=False)
    for n in range(4, 24 + 28):
        plain.process_frame(1.0, flagged[:n], ADDR)
    assert plain.get_by_uid(MxrDeviceUid(uid_n(25))) is None, 'a short signed frame was read'

def carry(sender, to, shape, entries, pair_key):
    """One CARRY page from sender to to, locked under pair_key."""
    page, pages, seq = shape
    return AuthFrame(to.uid, seq, msg.paged(AuthOp.CARRY, sender.raw, to.raw, page, pages, seq,
                                            [(e.byte_value if isinstance(e, MxrDeviceUid) else e, p) for e, p in entries],
                                            bytes([0x5C]) * 24, pair_key))

@case
def a_carried_list_opens_under_the_movers_pair_key():
    """A controller moving here with its units lists them in CARRY pages: each
    well-formed page is reported locked, opens under the pair key the
    controller was paired with, and is acked under this client's epoch."""
    ctrl, mover, _ = admission()
    mover.knows(ctrl)
    code = mover.remote.auth_claim_code()
    _, public = pubkey(ctrl, mover)
    pair_key = ctrl.remote.auth_claimed_pair_key(mover.uid, public, code)
    units = [(uid_n(n), bytes([n]) * 32) for n in (40, 41)]
    def sent(frame):
        mover.remote.auth_send(frame)
        ctrl.hear(mover)
        return [e for e in ctrl.events.take() if not isinstance(e, Changed)]
    events = sent(carry(mover, ctrl, (1, 2, 2), units, pair_key.key))
    assert len(events) == 1 and isinstance(events[0], CarryReceived) and events[0].peer == mover.uid, events
    frame = events[0].frame
    assert frame.seq == 2
    opened = ctrl.remote.auth_open_carry(frame, public, pair_key)
    assert (opened.page, opened.pages, opened.seq) == (1, 2, 2)
    assert opened.entries == [(MxrDeviceUid(u), p) for u, p in units]
    try:
        ctrl.remote.auth_open_carry(frame, public, None)
        assert False, 'opened under the unclaimed key'
    except ValueError:
        pass
    ack = ctrl.remote.auth_build_key_ack(mover.uid, opened.seq)
    assert ack.payload == msg.key_ack(mover.raw, 1, 2)
    for misshaped in ((0, 2, 2), (2, 2, 3), (4, 5, 5), (0, 0, 1)):
        assert sent(carry(mover, ctrl, misshaped, units, pair_key.key)) == [], misshaped
    full = [(uid_n(100 + n), bytes([n]) * 32) for n in range(29)]
    page = carry(mover, ctrl, (0, 1, 1), full, pair_key.key).payload
    ctrl.feed(plain_datagram(mover.raw, page))
    assert [e for e in ctrl.events.take() if not isinstance(e, Changed)] == []
    for target in (uid_n(50), bytes(16)):
        page = bytearray(carry(mover, ctrl, (0, 1, 1), units, pair_key.key).payload)
        page[4:20] = target
        assert sent(AuthFrame(ctrl.uid, 1, bytes(page))) == [], target


@case
def a_carry_from_a_keyed_peer_is_reported():
    """The controller that carries its units is a keyed peer by then, as this
    client just paired it; CARRY goes unsigned by design, so it is reported
    all the same."""
    ctrl, mover, _ = admission()
    ctrl_public = ctrl.remote.auth_public_key()
    mover_public = mover.remote.auth_public_key()
    ctrl.remote.auth_set_key_controller(KeyControllerState(
        (1, bytes([0xC0]) * 32), AuthMode.ENFORCED, [(ctrl.uid, ctrl_public), (mover.uid, mover_public)]))
    ctrl.events.take()
    mover.remote.auth_send(carry(mover, ctrl, (0, 1, 1), [], bytes([0x11]) * 32))
    ctrl.hear(mover)
    events = ctrl.events.take()
    assert len(events) == 1 and isinstance(events[0], CarryReceived) and events[0].peer == mover.uid, events


def knows_uid(unit, other, features=0):
    """unit knows other, a uid alone, from a hello announcing the version that
    pairs."""
    def name(t):
        return t.encode() + bytes(16 - len(t))
    payload = struct.pack('<H', AUTH_PROTOCOL) + name('Unit') + name('P9SN12345678') + name('1.0') \
        + struct.pack('<I', features)
    unit.feed(create_mxr_frame(other, 0x00, payload))
    unit.conn.take()

def salt_from(unit, to, salt, iterations):
    """A unit's SALT, to to or to every unit, as the datagram it sends."""
    return plain_datagram(unit, msg.salt(to, salt, iterations))

@case
def a_units_salt_is_kept_from_its_pubkey_or_join():
    """A unit's SALT is kept: one to this client always, one to every unit only
    after a JOIN this mesh controller lists, and neither with an iteration
    count outside the bounds."""
    from mx_remote.auth.claim import PasswordSalt
    ctrl, member, _ = admission()
    ctrl.remote.set_mesh_controller(ctrl.uid)
    unit = member.raw
    salt = PasswordSalt(bytes([0x5A]) * 16, 10_000)
    def heard(datagram):
        ctrl.feed(datagram)
        return ctrl.events.take()
    def event(peer, salt):
        return [PasswordSaltReceived(MxrDeviceUid(peer), salt)]
    for iterations in (4095, 65537):
        assert heard(salt_from(unit, ctrl.raw, bytes([0x5A]) * 16, iterations)) == [], iterations
    assert heard(salt_from(unit, bytes(16), bytes([0x5A]) * 16, 10_000)) == []
    assert ctrl.remote.auth_password_salt(member.uid) is None
    for _ in range(2):
        assert heard(salt_from(unit, ctrl.raw, bytes([0x5A]) * 16, 10_000)) == event(unit, salt)
    assert ctrl.remote.auth_password_salt(member.uid) == salt

    joining = Unit(31)
    ctrl.knows(joining)
    joining.remote.auth_send_join()
    ctrl.hear(joining)
    ctrl.events.take()
    for iterations in (4096, 65536):
        nxt = PasswordSalt(bytes([0x5B]) * 16, iterations)
        assert heard(salt_from(joining.raw, bytes(16), bytes([0x5B]) * 16, iterations)) == event(joining.raw, nxt), \
            iterations
    again = salt_from(joining.raw, bytes(16), bytes([0x5B]) * 16, 65536)
    assert heard(again) == [], 'an unchanged SALT after a JOIN'
    listed = ctrl.remote.auth_joins()
    assert len(listed) == 1 and listed[0].salt.iterations == 65536

    # The oldest goes once SALTS_MAX units are held.
    for n in range(SALTS_MAX):
        knows_uid(ctrl, uid_n(100 + n))
        ctrl.feed(salt_from(uid_n(100 + n), ctrl.raw, bytes([n]) * 16, 10_000))
        ctrl.events.take()
    assert ctrl.remote.auth_password_salt(member.uid) is None
    assert ctrl.remote.auth_password_salt(U(100)) is not None

@case
def a_unit_pairs_by_its_password():
    """The installer types the unit's login password: the controller's PAKE
    under the verifier agrees the pair key. A wrong password, or an answer as
    a code run, is a wrong code."""
    from mx_remote.auth.claim import PasswordSalt
    ctrl, member, _ = admission()
    unit = KeyPair(bytes([0x61]) * 32)
    salt = PasswordSalt(bytes([0x5A]) * 16, 10_000)
    verifier = bytes([0x77]) * 32
    def run(answer, ci):
        pake = ctrl.remote.auth_build_pake_password(member.uid, unit.public, verifier, salt)
        assert pake.payload[:2] == bytes([AuthOp.PAKE, 1])
        reply, key = pake_answer(ctrl, member.raw, unit, pake.payload, answer, ci, 0x49)
        ctrl.feed(reply)
        return ctrl.events.take(), key
    ci = cpace.pake_ci_password(ctrl.raw, member.raw, salt.salt, salt.iterations)
    events, unit_key = run(verifier, ci)
    assert len(events) == 1 and isinstance(events[0], PakeAgreed), events
    assert events[0].peer == member.uid and events[0].key.key == unit_key
    assert events[0].flags.password and events[0].flags.claim and events[0].flags.otp
    wrong = [WrongCode(member.uid)]
    assert run(bytes([0x78]) * 32, ci)[0] == wrong
    assert run(verifier, cpace.pake_ci(ctrl.raw, member.raw))[0] == wrong
    other = PasswordSalt(bytes([0x5A]) * 16, 10_001)
    assert run(verifier, cpace.pake_ci_password(ctrl.raw, member.raw, other.salt, other.iterations))[0] == wrong

@case
def a_mesh_login_is_under_the_units_pair_key():
    """A mesh login is under the claimed pair key the controller stored, and
    without one under the unclaimed key both ends derive."""
    from mx_remote.auth.login import MeshLogin
    ctrl, member, _ = admission()
    code = member.remote.auth_claim_code()
    _, public = pubkey(ctrl, member)
    claimed = ctrl.remote.auth_claimed_pair_key(member.uid, public, code)
    nonce, cnonce = bytes([0x40]) * 16, bytes([0x80]) * 16
    def proof(claimed):
        return ctrl.remote.auth_mesh_login(member.uid, public, claimed).proof(nonce, cnonce)
    def under(key):
        return MeshLogin(key).proof(nonce, cnonce)
    assert proof(claimed) == under(claimed.key)
    keys = member.remote.auth.key_pair()
    unclaimed = keys.pair_key(ctrl.raw, ctrl.remote.auth_public_key(), member.raw, keys.public, None)
    assert proof(None) == under(unclaimed), "the member's own derivation"
    assert proof(None) != proof(claimed)
    try:
        ctrl.remote.auth_mesh_login(member.uid, bytes(32), None)
        raise AssertionError('a low-order key was taken')
    except ValueError:
        pass

def privacy_report(unit, preview):
    """A privacy report from unit with three streams in the clear, then
    preview as its fourth entry."""
    entry = bytes([239, 1, 2, 3]) + struct.pack('<H', preview.port) + bytes([preview.version, 0, int(preview.on)])
    entry += bytes([preview.full_id, preview.short_id]) + preview.iv + preview.key_generator + preview.key_id
    entry += struct.pack('<I', preview.key_version) + bytes(1)
    frame = bytearray(create_mxr_frame(unit, 0x54, unit + bytes([0, 4, 0, 0]) + bytes(3 * 48) + entry))
    frame[2] = 0x30
    return bytes(frame)

@case
def a_preview_decrypts_under_the_mesh_key_it_names():
    """A preview decrypts under the held mesh key whose content key id the
    unit names, current or next, and under no other."""
    from dataclasses import replace
    from mx_remote import OneIPPrivacyStream
    ctrl = Unit(10)
    unit = Unit(31)
    ctrl.knows(unit)
    mesh, other = bytes(range(32)), bytes([0x77]) * 32
    preview = OneIPPrivacyStream(group='239.1.2.3', port=50024, version=1, on=True, full_id=5, short_id=6,
                                 iv=bytes(range(0xA0, 0xA8)), key_generator=bytes(range(0x10, 0x20)),
                                 key_id=bytes.fromhex('7b40dda54fa16809'), key_version=0x01020304)
    ciphertext = bytes.fromhex('a88d8d6d6bd1e5d569b5ce89b8dd12144f166378af5ff40827d00b2434686ee181432e01b9')
    plaintext = bytes((i * 7 + 3) & 0xFF for i in range(37))
    def hold(current, next=None):
        ctrl.remote.auth_set_key_controller(KeyControllerState((2, current), AuthMode.SIGNING, [],
                                                               next=(3, next) if (next is not None) else None))
    def decrypts():
        cipher = ctrl.remote.auth_preview_cipher(unit.uid)
        return (cipher is not None) and (cipher.decrypt(0x1234, ciphertext) == plaintext)

    hold(mesh)
    assert ctrl.remote.auth_preview_cipher(unit.uid) is None, 'before the unit reported'
    ctrl.feed(privacy_report(unit.raw, preview))
    assert decrypts(), 'under the current epoch'
    hold(other, mesh)
    assert decrypts(), 'under the next epoch'
    hold(other)
    assert ctrl.remote.auth_preview_cipher(unit.uid) is None, 'no held key matches'
    hold(mesh)
    ctrl.feed(privacy_report(unit.raw, replace(preview, on=False)))
    assert ctrl.remote.auth_preview_cipher(unit.uid) is None, 'a preview in the clear'

@case
def a_stream_key_is_derived_under_the_mesh_key_it_names():
    """A reported stream's key comes from the held mesh key its key id names,
    current or next; a stream this client sends takes the current one."""
    from dataclasses import replace
    from mx_remote import OneIPPrivacyStream, StreamKey
    from mx_remote.auth.crypto import content_key, content_key_id
    from mx_remote.remote.Auth import AuthNotConfigured
    mesh, other = bytes(range(32)), bytes([0x77]) * 32
    gen, version = bytes(range(0x10, 0x20)), 0x01020304
    assert content_key(mesh) == bytes.fromhex('190ecb24055b159a6db989ab8f411770')
    assert content_key_id(mesh) == bytes.fromhex('7b40dda54fa16809')
    expected = StreamKey(bytes.fromhex('7b40dda54fa16809'), bytes.fromhex('d76ef40ec94ffc2ca9ed991aad71c1dc'))
    stream = OneIPPrivacyStream(group='239.1.2.3', port=50000, version=1, on=True, full_id=5, short_id=6,
                                iv=bytes(8), key_generator=gen, key_id=expected.key_id, key_version=version)
    ctrl = Unit(10)
    def hold(current, next=None):
        ctrl.remote.auth_set_key_controller(KeyControllerState((2, current), AuthMode.SIGNING, [],
                                                               next=(3, next) if (next is not None) else None))
    assert ctrl.remote.auth_own_stream_key(gen, version) is None, 'a key while no mesh key is held'
    hold(mesh)
    assert ctrl.remote.auth_stream_key(stream) == expected, 'under the current epoch'
    assert ctrl.remote.auth_own_stream_key(gen, version) == expected
    assert repr(expected.key) not in repr(expected), 'the key shows in its repr'
    hold(other, mesh)
    assert ctrl.remote.auth_stream_key(stream) == expected, 'under the next epoch'
    assert ctrl.remote.auth_own_stream_key(gen, version).key_id == content_key_id(other), \
        'an own stream not under the current epoch'
    hold(other)
    assert ctrl.remote.auth_stream_key(stream) is None, 'no held key matches'
    hold(mesh)
    assert ctrl.remote.auth_stream_key(replace(stream, on=False)) is None, 'a stream in the clear'
    for bad in ((gen[:15], version), (gen, -1), (gen, 1 << 32)):
        try:
            ctrl.remote.auth_own_stream_key(*bad)
            raise AssertionError(f'{bad} taken')
        except ValueError:
            pass
    plain = mx_remote.Remote(open_connection=False)
    for call in (lambda: plain.auth_stream_key(stream), lambda: plain.auth_own_stream_key(gen, version)):
        try:
            call()
            raise AssertionError('a key without frame authentication')
        except AuthNotConfigured:
            pass

print(f'ALL OK ({cases} cases)')
