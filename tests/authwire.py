#!/usr/bin/env python3
######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Frame authentication's wire format, byte for byte: epoch keys, the signed
frame, the pair keys, every opcode 0x5A payload, claim and pairing codes, and
CPace.

The expected bytes are the Rust crate's vectors. They come from a reference
peer that has paired with units on the wire, rebuilt independently from the
specification; HANDOVER, SUCCESSION, JOIN, SHOW_CODE, CANCEL and the move ops
rest on the specification's layout alone, and the move grant on the firmware's
own vector. CPace is checked against draft-irtf-cfrg-cpace-21's appendices.

Every input is a run of consecutive bytes from a distinct start, so a field
read from the wrong offset lands on a visibly different value.'''

import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mx_remote.auth import cpace, msg
from mx_remote.auth.claim import ClaimCode, PairFlags, Pairing, PairingCode, PairingKind
from mx_remote.auth.crypto import EpochKeys, KeyPair, auth_key_id, fingerprint, grant_key, pake_tag
from mx_remote.auth.frame import Signed, sign
from mx_remote.auth.msg import AuthOp

def run(start, n):
    return bytes((start + i) & 0xFF for i in range(n))

def unhex(s):
    return bytes.fromhex(''.join(s.split()))

CONTROLLER, MEMBER = run(0x10, 16), run(0x30, 16)
C_KEYS, M_KEYS = KeyPair(run(0x50, 32)), KeyPair(run(0x90, 32))
MESH_KEY_1 = run(0xC0, 32)
E1 = EpochKeys(MESH_KEY_1)

def frame(protocol, sender, opcode, payload):
    return b'P8' + protocol.to_bytes(2, 'little') + sender + opcode.to_bytes(2, 'little') \
        + len(payload).to_bytes(2, 'little') + payload

def auth_frame(sender, payload):
    return frame(msg.AUTH_PROTOCOL, sender, msg.AUTH_OPCODE, payload)

CONTROLLER_PUBLIC = "392d174a38b3b1beafaf1fe824870841c5fa531bc6eafdb6402c124664488c1c"
MEMBER_PUBLIC = "9fd7ad6dcff4298dd3f96d5b1b2af910a0535b1488d7f8fabb349a982880b615"
PAIR_KEY = unhex("48f054802caa48d2806ac97fd0c006d45a7f8559e1cd4d5a5fd80297434a9525")

PING_UNSIGNED = "50382f00303132333435363738393a3b3c3d3e3f4a0008000001020304050607"
PING_C1 = "50382f80303132333435363738393a3b3c3d3e3f4a0008000001020304050607bf00693a4433221101000000e6b57223ffce402b5ef5fe558f866138"
PING_C2 = "50382f80303132333435363738393a3b3c3d3e3f4a0008000001020304050607bf00693a4433221102000000cedd5ced529884c11f1c8ff87beb8758"
PING_SEALED_C3 = "50382fc0303132333435363738393a3b3c3d3e3f4a0008005c613f7a0cccec61bf00693a443322110300000006105ca5f94bca60daac2ed1c1efcd96"
PING_CMAX = "50382f80303132333435363738393a3b3c3d3e3f4a0008000001020304050607bf00693a44332211ffffffff0fe58ca592218946275624e6a0cfb5fe"

CHALLENGE = "50383700101112131415161718191a1b1c1d1e1f5a00240000000000303132333435363738393a3b3c3d3e3fa0a1a2a3a4a5a6a7a8a9aaabacadaeaf"
RESPONSE = "50383780303132333435363738393a3b3c3d3e3f5a00240001000000101112131415161718191a1b1c1d1e1fa0a1a2a3a4a5a6a7a8a9aaabacadaeafbf00693a8877665501000000b88a2ceadb4bc2cef6a7bf42e1373ff0"
PUBKEY = "50383700303132333435363738393a3b3c3d3e3f5a00340002000000101112131415161718191a1b1c1d1e1f9fd7ad6dcff4298dd3f96d5b1b2af910a0535b1488d7f8fabb349a982880b615"
PAIR = "50383700101112131415161718191a1b1c1d1e1f5a00140008000000303132333435363738393a3b3c3d3e3f"
KEY_ACK = "50383780303132333435363738393a3b3c3d3e3f5a001c0004000000101112131415161718191a1b1c1d1e1f0100000007000000bf00693a88776655020000006ebe0c76a888a0f1bd245b0094067fdb"
KEY = "50383700101112131415161718191a1b1c1d1e1f5a00880003000000303132333435363738393a3b3c3d3e3f392d174a38b3b1beafaf1fe824870841c5fa531bc6eafdb6402c124664488c1c0100000007000000010100000102030405060708090a0b0c0d0e0f101112131415161718412e2501f15ea8240d27760145012c33e30e57990b1c585abb4c17014cd65d96caae91834e59d79c207ed670baf25a00"
MEMBERS = "50383700101112131415161718191a1b1c1d1e1f5a00a80005000000303132333435363738393a3b3c3d3e3f0001020008000000000000004142434445464748494a4b4c4d4e4f50515253545556575848c929ae25a95e1497dd7976bba7b383da91ca124d04f0bf2d16268a3962f2f682b23a644cf3ef47f03afc0a809ae5a4267ec70f6ea6da10bd25350c29a50a78f0d0387b83a7f2e34c328e7d3e64363a8acfd91ab4d057f09c2c51a6daf096fa6ddb70076568279141032dbb92a73550"
HANDOVER = "50383700101112131415161718191a1b1c1d1e1f5a00780006000000303132333435363738393a3b3c3d3e3f707172737475767778797a7b7c7d7e7f493e82fc74464a59268817623d2053c5eb8e2cc4a988b4fee179ec6b010d531d0900000000000000000000006162636465666768696a6b6c6d6e6f7071727374757677783753d33f2346cbf31c176ad6a5ba406f"
SUCCESSION = "50383700101112131415161718191a1b1c1d1e1f5a006c0009000000303132333435363738393a3b3c3d3e3f392d174a38b3b1beafaf1fe824870841c5fa531bc6eafdb6402c124664488c1c0a0000000000000000000000000000008182838485868788898a8b8c8d8e8f909192939495969798745968a41e5e94093f62ac427bcc6120"

# ============================================================== keys
assert C_KEYS.public == unhex(CONTROLLER_PUBLIC) and M_KEYS.public == unhex(MEMBER_PUBLIC)
assert fingerprint(C_KEYS.public) == "c48949995e535be0" and fingerprint(M_KEYS.public) == "4edf675a405941ea"
assert C_KEYS.pair_key(CONTROLLER, C_KEYS.public, MEMBER, M_KEYS.public) == PAIR_KEY
assert M_KEYS.pair_key(CONTROLLER, C_KEYS.public, MEMBER, M_KEYS.public) == PAIR_KEY
assert C_KEYS.pair_key(CONTROLLER, C_KEYS.public, MEMBER, bytes(32)) is None, 'a low-order key pairs'
print('pair key    : public keys, fingerprints and the unclaimed pair key, both sides')

# The claim code and both pair keys, from the reference peer's own inputs.
m_keys, c_keys = KeyPair(run(0x00, 32)), KeyPair(run(0x40, 32))
controller, member = run(0x10, 16), run(0x20, 16)
code = ClaimCode(m_keys.claim_code())
assert code.code == unhex("90e4f59c5400d14b5ae3") and str(code) == "J3JF-B72M-038M-PPQ3"
assert m_keys.public == unhex("8f40c5adb68f25624ae5b214ea767a6ec94d829d3d7b5e1ad1ba6f3e2138285f")
assert c_keys.public == unhex("79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a")
claimed = unhex("39fe7f485c2211409bc2797242ece6e0b4d30ea3a63a8a7f7dcc46d6be40d80b")
unclaimed = unhex("8c66b563eaca7fa5d06d2f95acc8c511020329f984f5a0524975404f8ee2a4b3")
assert c_keys.pair_key(controller, c_keys.public, member, m_keys.public, code.code) == claimed
assert c_keys.pair_key(controller, c_keys.public, member, m_keys.public) == unclaimed
assert m_keys.member_pair_keys(controller, c_keys.public, member) == (claimed, unclaimed)
print('claim code  : the claim code and the claimed pair key')

assert E1.mac == unhex("b0be1f5f6f27a9688c9127e2100f5c28af6b9d4c5939edc717feb323951ae493")
assert E1.seal == unhex("c8e20e2c9eadf90d8c1780f61479f4af2332f8d2abde2215a7e62f8fdf36880b")
assert E1.key_id == 0x3a6900bf and auth_key_id(MESH_KEY_1) == 0x3a6900bf
e2 = EpochKeys(run(0xE0, 32))
assert e2.mac == unhex("06a029810d7bc3ed4f620569ab9ac971c08f509cc03c809791edbb7119a6df8e")
assert e2.seal == unhex("402bd11127ec1ba75f18225e67384b43985cb59e57d0eecc98789ed3c5f04cf6")
assert e2.key_id == 4_242_071_166
print('epoch keys  : mac, seal and key id')

# ============================================================== signed frames
plain = unhex(PING_UNSIGNED)
assert plain == frame(0x2F, MEMBER, 0x4A, run(0, 8))
assert sign(plain, E1, 0x11223344, 1, False) == unhex(PING_C1)
assert sign(plain, E1, 0x11223344, 2, False) == unhex(PING_C2)
assert sign(plain, E1, 0x11223344, 3, True) == unhex(PING_SEALED_C3)
assert sign(plain, E1, 0x11223344, 0xFFFFFFFF, False) == unhex(PING_CMAX)
for hex_, counter, sealed in ((PING_C1, 1, False), (PING_SEALED_C3, 3, True)):
    s = Signed.parse(unhex(hex_))
    assert (s.sealed, s.stamp, s.sender, s.key_id, s.session, s.counter) == \
        (sealed, 0x2F, MEMBER, E1.key_id, 0x11223344, counter)
    assert s.verify(E1) and s.strip(E1) == plain
assert Signed.parse(unhex(PING_C1)).strip_unsealed() == plain
assert Signed.parse(unhex(PING_SEALED_C3)).strip_unsealed() is None
assert Signed.parse(plain) is None, 'an unflagged frame'
assert Signed.parse(unhex(PING_C1)[:-1]) is None and Signed.parse(unhex(PING_C1) + b'\0') is None
print('signed      : signed and sealed frames, read back and stripped')

# ============================================================== 0x5A
nonce = run(0xA0, 16)
assert auth_frame(CONTROLLER, msg.challenge(AuthOp.CHALLENGE, MEMBER, nonce)) == unhex(CHALLENGE)
assert auth_frame(MEMBER, msg.pubkey(CONTROLLER, PairFlags(), M_KEYS.public)) == unhex(PUBKEY)
assert auth_frame(CONTROLLER, msg.pair(MEMBER)) == unhex(PAIR)
response = auth_frame(MEMBER, msg.challenge(AuthOp.RESPONSE, CONTROLLER, nonce))
assert sign(response, E1, 0x55667788, 1, False) == unhex(RESPONSE)
ack = auth_frame(MEMBER, msg.key_ack(CONTROLLER, 1, 7))
assert sign(ack, E1, 0x55667788, 2, False) == unhex(KEY_ACK)

payload = lambda h: unhex(h)[24:]
unsigned = lambda h: Signed.parse(unhex(h)).strip(E1)[24:]
assert msg.parse(payload(CHALLENGE)) == msg.Challenge(MEMBER, nonce)
assert msg.parse(unsigned(RESPONSE)) == msg.Response(CONTROLLER, nonce)
assert msg.parse(payload(PUBKEY)) == msg.Pubkey(CONTROLLER, PairFlags(), M_KEYS.public)
assert msg.parse(payload(PAIR)) == msg.Pair(MEMBER)
assert msg.parse(unsigned(KEY_ACK)) == msg.KeyAck(CONTROLLER, 1, 7)
for h in (CHALLENGE, PUBKEY, PAIR, KEY, MEMBERS, HANDOVER, SUCCESSION):
    p = payload(h)
    assert msg.parse(p) is not None, h
    assert msg.parse(p + b'\0') is None and msg.parse(p[:-1]) is None, h
print('0x5a        : the ops the reference peer sends, each at its exact length')

fields = msg.KeyFields(MEMBER, C_KEYS.public, 1, 7, 1, msg.KEY_FLAG_ACTIVATE, MESH_KEY_1)
built = auth_frame(CONTROLLER, msg.key(CONTROLLER, fields, run(0x01, 24), PAIR_KEY))
assert built == unhex(KEY)
k = msg.parse(built[24:])
assert (k.target, k.controller_public, k.epoch, k.seq, k.mode, k.activate) == (MEMBER, C_KEYS.public, 1, 7, 1, True)
assert k.unlock(built[:24], PAIR_KEY) == MESH_KEY_1

entries = [(CONTROLLER, C_KEYS.public), (MEMBER, M_KEYS.public)]
built = auth_frame(CONTROLLER, msg.members(CONTROLLER, MEMBER, 0, 1, 8, entries, run(0x41, 24), PAIR_KEY))
assert built == unhex(MEMBERS)
m = msg.parse(built[24:])
assert (m.target, m.page, m.pages, m.count, m.seq) == (MEMBER, 0, 1, 2, 8)
assert m.unlock(built[:24], PAIR_KEY) == entries

new_controller, new_public = run(0x70, 16), KeyPair(run(0x80, 32)).public
built = auth_frame(CONTROLLER, msg.handover(CONTROLLER, MEMBER, new_controller, new_public, 9, run(0x61, 24), PAIR_KEY))
assert built == unhex(HANDOVER)
h = msg.parse(built[24:])
assert (h.controller, h.controller_public, h.seq) == (new_controller, new_public, 9) and h.verify(built[:24], PAIR_KEY)
built = auth_frame(CONTROLLER, msg.succession(CONTROLLER, MEMBER, C_KEYS.public, 10, run(0x81, 24), PAIR_KEY))
assert built == unhex(SUCCESSION)
s = msg.parse(built[24:])
assert (s.controller_public, s.seq) == (C_KEYS.public, 10) and s.verify(built[:24], PAIR_KEY)
print('locked      : KEY, MEMBERS, HANDOVER and SUCCESSION lock and unlock')

# The firmware's CARRY: one page of two units, from a0.. to b0...
CARRY = ("50383700a0a1a2a3a4a5a6a7a8a9aaabacadaeaf5a00a80012000000b0b1b2b3b4b5b6b7b8b9babbbcbdbebf00010200010000000000"
         "0000404142434445464748494a4b4c4d4e4f505152535455565714f8c7b31425bfd1473d4d756351ab5df2dbcfa7773c35fd0258972e"
         "65694dff6688701d21e7f26787cb8e3776a7a48e4bbaaf3bbb50624b6e25d22fcf6f928bdaaa7af19036c34f0d8a3a7450f412606656"
         "94b8bca8f2e0c83a9d0f59f8adbaad7a706be73cdbc0211e6445a2010a4b")
sender, target = run(0xA0, 16), run(0xB0, 16)
carried = [(run(0xC0, 16), run(0x60, 32)), (run(0xD0, 16), run(0x80, 32))]
built = auth_frame(sender, msg.paged(AuthOp.CARRY, sender, target, 0, 1, 1, carried, run(0x40, 24), run(0x00, 32)))
assert built == unhex(CARRY)
c = msg.parse(built[24:])
assert isinstance(c, msg.LockedCarry) and not isinstance(c, msg.LockedMembers)
assert (c.target, c.page, c.pages, c.count, c.seq) == (target, 0, 1, 2, 1)
assert c.unlock(built[:24], run(0x00, 32)) == carried
assert isinstance(msg.parse(unhex(MEMBERS)[24:]), msg.LockedMembers)
print("carry       : the firmware's CARRY locks, parses and unlocks")

# A flipped bit anywhere the tag or mac covers fails verification.
signed = unhex(PING_SEALED_C3)
for at in (2, 4, 20, 22, 24, 31, 32, 36, 40, 44, 59):
    bad = bytearray(signed); bad[at] ^= 1
    s = Signed.parse(bytes(bad))
    assert (s is None) or not s.verify(E1), at
key_bytes = unhex(KEY)
for at in (2, 4, 22, 24 + 20, 24 + 52, 24 + 60, 24 + 64, 24 + 88, 24 + 120):
    bad = bytearray(key_bytes); bad[at] ^= 1
    k = msg.parse(bytes(bad[24:]))
    assert not isinstance(k, msg.LockedKey) or k.unlock(bytes(bad[:24]), PAIR_KEY) is None, at
for h in (HANDOVER, SUCCESSION):
    bad = bytearray(unhex(h)); bad[-1] ^= 1
    assert not msg.parse(bytes(bad[24:])).verify(bytes(bad[:24]), PAIR_KEY), h
print('flipped bit : fails every tag and mac')

# JOIN and SHOW_CODE, and the flags byte PUBKEY and JOIN carry.
public = M_KEYS.public
flags = PairFlags(claim=True, open=True, screen=True, otp=True, upgrade=True)
join = msg.join(flags, public, None)
assert len(join) == 52 and join[:4] == bytes([AuthOp.JOIN, 0x1F, 0, 0]) and join[4:20] == bytes(16)
assert join[20:] == public and msg.parse(join) == msg.Join(flags, public, None)
assert msg.parse(join[:4] + b'\1' + join[5:]) is None, 'a JOIN goes to every unit'
assert msg.parse(join[:51]) is None
pinned = msg.join(flags, public, CONTROLLER)
assert len(pinned) == 68 and pinned[:4] == bytes([AuthOp.JOIN, 0x3F, 0, 0])
assert pinned[:52] == join[:1] + b'\x3f' + join[2:] and pinned[52:] == CONTROLLER
assert msg.parse(pinned) == msg.Join(PairFlags.from_wire(0x3F), public, CONTROLLER)
assert msg.parse(pinned[:52]) == msg.Join(flags, public, None), 'a plain JOIN with PINNED is taken unpinned'
assert msg.parse(pinned[:1] + b'\x1f' + pinned[2:]) is None, 'a uid needs PINNED'
assert msg.parse(pinned[:67]) is None and msg.parse(pinned + b'\0') is None
assert msg.pubkey(CONTROLLER, PairFlags.from_wire(1), public)[:4] == bytes([AuthOp.PUBKEY, 1, 0, 0])
pubkey = msg.pubkey(CONTROLLER, PairFlags.from_wire(0x3D), public)
assert pubkey[:4] == bytes([AuthOp.PUBKEY, 0x3D, 0, 0])
assert msg.parse(pubkey) == msg.Pubkey(CONTROLLER, PairFlags.from_wire(0x3D), public)
show = msg.show_code(MEMBER)
assert show == bytes([AuthOp.SHOW_CODE, 0, 0, 0]) + MEMBER and msg.parse(show) == msg.ShowCode(MEMBER)
cancel = msg.cancel(MEMBER)
assert cancel == bytes([AuthOp.CANCEL, 0, 0, 0]) + MEMBER and msg.parse(cancel) == msg.Cancel(MEMBER)
print('join        : JOIN, pinned JOIN, SHOW_CODE, CANCEL and the flags byte')

# MOVE_REQUEST, MOVE_REPLY, MOVE_GRANT and the grant they carry.
new_public, new_controller = bytes([0x77]) * 32, bytes([0x60]) * 16
request = msg.move_request(CONTROLLER, MEMBER, new_public)
assert request == bytes([AuthOp.MOVE_REQUEST, 0, 0, 0]) + CONTROLLER + MEMBER + new_public
assert msg.parse(request) == msg.MoveRequest(CONTROLLER, MEMBER, new_public)
gf = msg.GrantFields(MEMBER, CONTROLLER, new_controller, new_public, 0x01020304)
gnonce = run(0xA0, 24)
g = msg.grant(gf, 123_456, gnonce, PAIR_KEY)
assert g[0:16] == MEMBER and g[16:32] == CONTROLLER and g[32:48] == new_controller and g[48:80] == new_public
assert g[80:84] == bytes([4, 3, 2, 1]) and g[84:108] == gnonce
assert g[108:112] != (123_456).to_bytes(4, 'little'), 'the code is locked'
assert msg.grant_fields(g) == gf and msg.grant_code(g, PAIR_KEY) == 123_456
assert msg.grant_code(g, bytes([0x55]) * 32) is None, 'another pair key'
for at in (0, 47, 80, 83, 84, 108, 127):
    bad = bytearray(g); bad[at] ^= 1
    assert msg.grant_code(bytes(bad), PAIR_KEY) is None, at
assert msg.grant_code(msg.grant(gf, msg.GRANT_CODE_MAX + 1, gnonce, PAIR_KEY), PAIR_KEY) is None
reply = msg.move_reply(new_controller, True, g)
assert len(reply) == 148 and reply[:4] == bytes([AuthOp.MOVE_REPLY, 1, 0, 0]) and reply[4:20] == new_controller
assert reply[20:] == g and msg.parse(reply) == msg.MoveReply(new_controller, 1, g)
rejected = msg.move_reply(new_controller, False, msg.rejected_grant(MEMBER))
assert rejected[1] == 0 and rejected[20:36] == MEMBER and not any(rejected[36:])
forward = msg.move_grant(MEMBER, g)
assert len(forward) == 148 and forward[:4] == bytes([AuthOp.MOVE_GRANT, 0, 0, 0]) and forward[20:] == g
assert msg.parse(forward) == msg.MoveGrant(MEMBER, g)
for b in (request, reply, forward):
    assert msg.parse(b[:-1]) is None and msg.parse(b + b'\0') is None
# The grant as the firmware's reference build locks it.
assert grant_key(run(0, 32)) == unhex("dec2baff5e710a621f44a28832d174f0e166553a9edeb553b0147e1a6c60b74b")
fw = msg.GrantFields(run(0x10, 16), run(0x20, 16), run(0x30, 16), run(0x40, 32), 0x01020304)
g = msg.grant(fw, 123_456, run(0x80, 24), run(0, 32))
assert g == unhex("101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f"
                  "404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f04030201808182838485868788898a"
                  "8b8c8d8e8f909192939495969789dd21d6f604fd12e2696fd65216dffbb01194b2")
assert msg.grant_code(g, run(0, 32)) == 123_456
print('move        : MOVE_REQUEST, MOVE_REPLY, MOVE_GRANT and the firmware\'s grant')

# ============================================================== codes
CODE = bytes([0x90, 0xe4, 0xf5, 0x9c, 0x54, 0x00, 0xd1, 0x4b, 0x5a, 0xe3])
assert str(ClaimCode(CODE)) == "J3JF-B72M-038M-PPQ3" and str(ClaimCode(b'\xff' * 10)) == "ZZZZ-ZZZZ-ZZZZ-ZZZZ"
assert ClaimCode.parse(" j3jf b72m 038m ppq3 ").code == CODE
assert ClaimCode.parse("oil0-OIL1-0000-0000").code == bytes([0x00, 0x42, 0x00, 0x04, 0x21, 0, 0, 0, 0, 0])
assert repr(ClaimCode(CODE)) == 'ClaimCode(..)'
for text in ("J3JF-B72M-038M-PPQ", "J3JF-B72M-038M-PPQ33", "J3JF-B72M-038M-PPQU", "J3JF-B72M-038M-PPQ_", ""):
    try:
        ClaimCode.parse(text)
        raise AssertionError(text)
    except ValueError:
        pass
for b in range(64):
    assert PairFlags.from_wire(b).to_wire() == b
assert PairFlags.from_wire(2) == PairFlags(open=True) and PairFlags.from_wire(8) == PairFlags(otp=True)
assert PairFlags.from_wire(0x10) == PairFlags(upgrade=True)
code = PairingCode.parse(" 042-917 ")
assert code.ascii == b"042917" and str(code) == "042917" and repr(code) == "PairingCode(..)"
for text in ("04291", "0429170", "04291a", "", "０42917"):
    try:
        PairingCode.parse(text)
        raise AssertionError(text)
    except ValueError:
        pass
for n, text in ((0, "000000"), (42, "000042"), (999_999, "999999")):
    assert str(PairingCode.from_number(n)) == text and PairingCode.from_number(n).number == n
    assert PairingCode.parse(text) == PairingCode.from_number(n)
drawn = {PairingCode.random().number for _ in range(64)}
assert all(n <= 999_999 for n in drawn) and len(drawn) > 60
code = ClaimCode(CODE)
claim, open_, old = PairFlags(claim=True), PairFlags(claim=True, open=True), PairFlags()
assert claim.pairing(None) == Pairing(PairingKind.NEEDS_CODE) and claim.pairing(code) == Pairing(PairingKind.CLAIMED, code)
assert open_.pairing(None) == Pairing(PairingKind.UNCLAIMED) and open_.pairing(code) == Pairing(PairingKind.CLAIMED, code)
assert old.pairing(None) == Pairing(PairingKind.UNCLAIMED) and old.pairing(code) == Pairing(PairingKind.UNCLAIMED)
for b in (0x20, 0x3F):
    assert PairFlags.from_wire(b).pairing(None).kind == PairingKind.NEEDS_CODE, b
    assert PairFlags.from_wire(b).pairing(code) == Pairing(PairingKind.CLAIMED, code), b
print('codes       : claim codes, pairing codes and how flags pair a unit')

# ============================================================== CPace
PRS, CI = b"Password", b"\x0bA_initiator\x0bB_responder"
SID = unhex("7e4b4791d6a8ef019b936c79fb7f2c57")
YA_S = unhex("21b4f4bd9e64ed355c3eb676a28ebedaf6d8f17bdc365995b319097153044080")
YB_S = unhex("848b0779ff415f0af4ea14df9dd1d3c29ac41d836c7808896c4eba19c51ac40a")
assert cpace.lv_cat(b"1234", b"5", b"", b"678") == unhex("043132333401350003363738")
assert cpace.lv_cat(bytes(300))[:2] == bytes([0xac, 0x02])
gs = cpace.generator_string(PRS, CI, SID)
assert len(gs) == 170 and gs[:20] == unhex("0843506163653235350850617373776f72646d00")
assert gs[127:] == unhex("00180b415f696e69746961746f720b425f726573706f6e646572107e4b4791d6a8ef019b936c79fb7f2c57")
g = cpace.calculate_generator(PRS, CI, SID)
assert g == unhex("d04bf6d41f6a289632a2e929fa29bebd51092512a7829fdde7d314b62f05a73f")
ya, yb = cpace.scalar_mult(YA_S, g), cpace.scalar_mult(YB_S, g)
assert ya == unhex("1d13c89278cdadd826f6d8d7f887701430f8380ddc17611cdd6dc989ce0c9f32")
assert yb == unhex("248cccf6d5cdc3646f0ad593f9e6cef4e69d4945f8372e623512ecea32185623")
K = unhex("5b067effbdc0b2a0e1d907b21ebb25cfedb96a852179a847c37e43ee71322c6b")
assert cpace.secret_point(YA_S, yb) == K and cpace.secret_point(YB_S, ya) == K
assert cpace.isk(SID, K, ya, b"ADa", yb, b"ADb") == unhex(
    "6e19b875f7a561d6b3ca3dbb9ef42ac55de3e717881018204b8922b4d5e53bb2"
    "aa82c300bea7b65d2b671da71922ddf6472301b79bc270adfa8bf413285f2263")
s = unhex("af46e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449aff")
for u in ("0000000000000000000000000000000000000000000000000000000000000000",
          "0100000000000000000000000000000000000000000000000000000000000000",
          "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
          "e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800",
          "5f9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f1157",
          "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
          "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f"):
    assert cpace.secret_point(s, unhex(u)) is None, u
for u, q in (("daffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
              "d8e2c776bbacd510d09fd9278b7edcd25fc5ae9adfba3b6e040e8d3b71b21806"),
             ("dbffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
              "c85c655ebe8be44ba9c0ffde69f2fe10194458d137f09bbff725ce58803cdb38"),
             ("d9ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
              "db64dafa9b8fdd136914e61461935fe92aa372cb056314e1231bc4ec12417456"),
             ("cdeb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b880",
              "e062dcd5376d58297be2618c7498f55baa07d7e03184e8aada20bca28888bf7a"),
             ("4c9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f11d7",
              "993c6ad11c4c29da9a56f7691fd0ff8d732e49de6250b6c2e80003ff4629a175")):
    assert cpace.secret_point(s, unhex(u)) == unhex(q), u
# Both branches of the map: u = 0 takes x2 = 0, u = 1 takes x1 = -J / 3.
assert cpace.elligator2(0) == 0
assert cpace.elligator2(1) == (-cpace.J * pow(3, cpace.P - 2, cpace.P)) % cpace.P
print('cpace       : the draft\'s generator, shares, ISK and low-order aborts')

# A run between CONTROLLER and MEMBER under "042917", as the reference peer
# paired with a controller: sid run(0xA0), the controller's scalar run(0xB0),
# the unit's run(0xD0), the unit's flags CLAIM | SCREEN | OTP.
PAKE = unhex("0c000000303132333435363738393a3b3c3d3e3fa0a1a2a3a4a5a6a7a8a9aaabacadaeaf"
             "392d174a38b3b1beafaf1fe824870841c5fa531bc6eafdb6402c124664488c1c"
             "b3059aab54b6830fd42b918e311d3ec94d622dcf538f917efc8a795eb480b218")
PAKE_REPLY = unhex("0d0d0000101112131415161718191a1b1c1d1e1f"
                   "9fd7ad6dcff4298dd3f96d5b1b2af910a0535b1488d7f8fabb349a982880b615"
                   "7c16f3318c9480448b135a53b76f7ec944e7fd3510b0e88f9130b0028c980548"
                   "a0a1a2a3a4a5a6a7a8a9aaabacadaeaf4198ca19860bdac62a30d6dc85c95dff")
sid = run(0xA0, 16)
ci = cpace.pake_ci(CONTROLLER, MEMBER)
g = cpace.calculate_generator(b"042917", ci, sid)
assert g == unhex("90c1d640f325d4c749d97c303d8a4d73d6bb5ce8b0e63e1aff04c7e92df6a66a")
ya = cpace.scalar_mult(run(0xB0, 32), g)
assert msg.pake(MEMBER, 0, sid, C_KEYS.public, ya) == PAKE
yb = cpace.scalar_mult(run(0xD0, 32), g)
k = cpace.secret_point(run(0xD0, 32), ya)
assert k == unhex("301d913aa4e8215eab8f06efe24aed0ccc83b6060cdf0827ae2ccd7c6da0684c")
isk = cpace.isk(sid, k, ya, C_KEYS.public, yb, M_KEYS.public + b'\x0d')
assert isk == unhex("32cc708ef7fe1743a84950b3cf6cd8b8e027c4b4c3360cf3c5b92cce1d014ff0"
                    "28767be049975082e7130e639de249d348c8b6877c57d13f57a5cbca1af9b819")
assert msg.pake_reply(CONTROLLER, 0x0D, M_KEYS.public, yb, sid, pake_tag(isk)) == PAKE_REPLY
assert M_KEYS.pake_pair_key(C_KEYS.public, isk) == unhex("60e6d48520e7a666b612c30f43f2f9066090fba94c99dbba39a170709ecb364e")
assert C_KEYS.pake_pair_key(M_KEYS.public, isk) == M_KEYS.pake_pair_key(C_KEYS.public, isk)
assert msg.parse(PAKE) == msg.Pake(MEMBER, sid, C_KEYS.public, ya)
assert msg.parse(PAKE_REPLY) == msg.PakeReply(CONTROLLER, 0x0D, M_KEYS.public, yb, sid, pake_tag(isk))
for b in (PAKE, PAKE_REPLY):
    assert msg.parse(b[:-1]) is None and msg.parse(b + b'\0') is None
print('pake        : PAKE, PAKE_REPLY and the pair key they agree')

# SALT and the PASSWORD flag, on the specification's layout alone.
salt = run(0x90, 16)
p = msg.salt(CONTROLLER, salt, 0x00012345)
assert len(p) == 40 and p[:4] == bytes([AuthOp.SALT, 0, 0, 0]) and p[4:20] == CONTROLLER
assert p[20:36] == salt and p[36:] == bytes([0x45, 0x23, 0x01, 0x00])
assert msg.parse(p) == msg.Salt(CONTROLLER, salt, 0x00012345)
assert msg.parse(p[:39]) is None
password = PairFlags.from_wire(0x40)
assert password.password and not password.claim and (password.to_wire() == 0x40)
print('salt        : SALT and the PASSWORD flag')

# The mesh login to a unit's HTTP API, from the documented formula.
from mx_remote.auth.crypto import login_key
from mx_remote.auth.login import MeshLogin
pair_key, nonce, cnonce = run(0x00, 32), run(0x40, 16), run(0x80, 16)
assert login_key(pair_key) == unhex('8a1e9e6ec74a06e81942a8492dbf92a89583a2ae40edb9fff9421820c20e5be4')
login = MeshLogin(pair_key)
assert login.proof(nonce, cnonce) == unhex('07fec424a65b0f30c14dd41d7b9d5eea27bdaaac9f30373bd4189008766ec974')
server = unhex('0734911f128d55cabf98d58d784b81ff22a749342a3e370e75a6ed8d630698c4')
assert login.verify(nonce, cnonce, server)
assert not login.verify(cnonce, nonce, server), 'nonces swapped'
assert not login.verify(nonce, cnonce, login.proof(nonce, cnonce)), "the controller's own proof"
assert repr(login) == 'MeshLogin(..)'
try:
    login.proof(nonce[:15], cnonce)
    raise AssertionError('a short nonce was taken')
except ValueError:
    pass
print('mesh login  : the login key and both proofs')

# The content key and its id, from Python's hmac.
from mx_remote import OneIPPrivacyStream
from mx_remote.auth.crypto import content_key, content_key_id
from mx_remote.auth.preview import PreviewCipher
assert content_key(run(0x00, 32)) == unhex('190ecb24055b159a6db989ab8f411770')
assert content_key_id(run(0x00, 32)) == unhex('7b40dda54fa16809')

# The preview stream an entry with key generator 10..1f, key version
# 0x01020304, IV a0..a7 and full id 5 names; 37 bytes (i * 7 + 3) & 0xff under
# it at counter 0x1234, from OpenSSL: its CMAC gives the stream key, and its
# AES-128-CTR with IV iv || counter the ciphertext.
PREVIEW = OneIPPrivacyStream(group='239.1.2.3', port=50024, version=1, on=True, full_id=5, short_id=6,
                             iv=run(0xA0, 8), key_generator=run(0x10, 16), key_id=unhex('7b40dda54fa16809'),
                             key_version=0x01020304)
PREVIEW_CIPHERTEXT = unhex('a88d8d6d6bd1e5d569b5ce89b8dd12144f166378af5ff40827d00b2434686ee181432e01b9')
PREVIEW_PLAINTEXT = bytes((i * 7 + 3) & 0xFF for i in range(37))
cipher = PreviewCipher(content_key(run(0x00, 32)), PREVIEW)
assert cipher.decrypt(0x1234, PREVIEW_CIPHERTEXT) == PREVIEW_PLAINTEXT
# A counter that wraps stays within its 8 bytes rather than carrying into the IV.
# This pins the reading of the formula, (counter + n) as u64; no unit has been
# seen to wrap, so the firmware's own behaviour there is unconfirmed.
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.cmac import CMAC
mac = CMAC(algorithms.AES(content_key(run(0x00, 32))))
mac.update(bytes([0xAB]) + run(0x10, 16) + bytes([1, 2, 3, 4]))
ecb = Cipher(algorithms.AES(mac.finalize()), modes.ECB()).encryptor()
wrapped = ecb.update(run(0xA0, 8) + bytes(8)) + ecb.finalize()
assert cipher.decrypt(0xFFFFFFFFFFFFFFFF, bytes(32))[16:] == wrapped, 'the counter carried into the IV'
print('preview     : the content key, its id and a scan')

# An RTP packet: CSRC count 1, padding of 3, and a one-byte extension of a
# padding byte, an element under another id, then the full IV counter.
packet = bytes([0x80 | 0x20 | 0x10 | 1, 26]) + run(0x30, 10) + bytes([9, 9, 9, 9]) + bytes([0xBE, 0xDE, 0, 5])
packet += bytes([0x00, 0x31, 0xEE, 0xEE]) + bytes([0x5E]) + bytes([0xCC]) * 7 + (0x1234).to_bytes(8, 'big')
header_len = len(packet)
packet += bytes([1, 2, 3, 4, 0, 80, 60, 40]) + PREVIEW_CIPHERTEXT + bytes([0, 0, 3])
clear = cipher.decrypt_packet(packet)
assert clear is not None
assert clear[:header_len + 8] == packet[:header_len + 8], 'the headers'
assert clear[header_len + 8:-3] == PREVIEW_PLAINTEXT
assert clear[-3:] == bytes([0, 0, 3]), 'the padding'
from dataclasses import replace
assert PreviewCipher(content_key(run(0x00, 32)), replace(PREVIEW, full_id=3)).decrypt_packet(packet) is None, \
    'id 3 holds no counter'
for what, at, value in (('two-byte profile', header_len - 24, 0x10), ('no extension bit', 0, 0x80 | 0x20 | 1),
                        ('version 1', 0, 0x40 | 0x20 | 0x10 | 1)):
    bad = bytearray(packet)
    bad[at] = value
    assert cipher.decrypt_packet(bytes(bad)) is None, what
ended = bytearray(packet)
ended[header_len - 20:header_len] = bytes([0xF0, 0x00, 0x5E]) + bytes([0xCC]) * 7 + (0x1234).to_bytes(8, 'big') + bytes(2)
assert cipher.decrypt_packet(bytes(ended)) is None, 'a counter after id 15, which ends the elements'
assert cipher.decrypt_packet(packet[:header_len - 3]) is None, 'cut short'
assert cipher.decrypt_packet(packet[:-1] + bytes([48])) is None, 'padding that reaches into the JPEG header'
assert cipher.full_id == 5 and repr(cipher).startswith('PreviewCipher(full_id=5')
print('preview rtp : only the scan decrypts, under the full IV counter')

print('ALL OK')
