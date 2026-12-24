######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A client paired with and joined to a OneIP controller's driver proxy.

The fixtures are a dedicated controller's own published vectors for
driver-proxy.md version 2: the inputs, the pairing key, the approval's and both
join proofs, both session keys, and every pairing and join frame plus a sealed
INFO and a sealed driver hello as whole datagrams. A pairing and join driven by
them must send exactly the driver's datagrams in them.

The frames the tests vary are built from the spec with cryptography's own HKDF,
X25519 and ChaCha20-Poly1305, which reproduce the published ones first.

Needs the mx_remote[proxy] extra; the suite says so and stops without it.
'''

import asyncio, hashlib, hmac, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import MxrDeviceUid, ProxyConfig, ProxyStatus, ProxyPairStatus, DeviceFeature
from mx_remote.remote import Proxy
from mx_remote.remote.Proxy import (ProxyKeyPair, ProxyLink, ProxyConnection, ReplayWindow, controller_proof,
                                    driver_proof, pair_key, paired_proof, proxy_available, proxy_fingerprint,
                                    seal, session_keys, unseal)
from mx_remote.proto.FrameProxy import pair_request_payload, proxy_frame
from mx_remote.proto.Factory import create_mxr_frame

if not proxy_available():
    print('mx_remote[proxy] is not installed: pip install .[proxy]')
    sys.exit(1)

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

h = bytes.fromhex
# The controller's vectors: inputs, then what it derived and sent.
SC = h('404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f')
SD = h('606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f')
ND = h('101112131415161718191a1b1c1d1e1f')
NC = h('202122232425262728292a2b2c2d2e2f')
UD = h('d0' * 16)
UC = h('c0' * 16)
MESH = h('c1' * 16)
TEXTS = ('Home Assistant', 'hass-mx-remote', '15.0.0', 'homeassistant')
PC = h('79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a')
PD = h('675dd574ed7789310b3d2e7681f3790b466c773b1521fecf36577958371ea52f')
FINGERPRINTS = ('1678 6d4e 5ef7 4411', '67ca 2ffd 6fe9 efab')      # Pd, Pc
KP = h('afbb529a0d78ea1b3d4bf3225b64e121d190236d09c2b98a52decbb6ee88cee2')
D2C = h('63f953402ea21b8672af5c4979328b5e5e93cf596bc0fbbe2275282224434cf7')
C2D = h('8f9a8e09b113905f56692a629e4843af82274f9eb7c1a42e25d632d9521d31e3')
ANNOUNCE = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0590022000002'
             '79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a')
PAIR_REQUEST = h('50383600d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0590055000802'
                 '675dd574ed7789310b3d2e7681f3790b466c773b1521fecf36577958371ea52f'
                 '0e486f6d6520417373697374616e740e686173732d6d782d72656d6f74650631352e302e30'
                 '0d686f6d65617373697374616e74')
WAITING = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0590002000901')
APPROVED = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0590042000900'
             '79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a'
             'c276527dbfc9b4a6056d0fee05861570ee813946b50bc1826ab97c9e47ea0292')
JOIN = h('50383600d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0590012000102101112131415161718191a1b1c1d1e1f')
CHALLENGE = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c05900210002101112131415161718191a1b1c1d1e1f'
              '202122232425262728292a2b2c2d2e2f')
PROOF = h('50383600d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d05900410003101112131415161718191a1b1c1d1e1f'
          '202122232425262728292a2b2c2d2e2fc741ea4219e28b61acf6d769170f85e4bbb917cc6037e4b143cacfdb79498964')
RESULT0 = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0590044000400003c101112131415161718191a1b1c1d1e1f'
            '202122232425262728292a2b2c2d2e2f5cc199dda79a3c1fe4f4035d99fb0750a80af5ff0c23b0700e562c1838d62c96')
INFO_DATA = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c059004300060000000000000001ee171a7131fa91deab463785cf56520c'
              'df24ead97a627562a2ee17a44e23e794a5e4bc81e2d8e803e47a73faa8fcebee40934e268401b35af8ff')
INFO_INNER = h('50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0590012000702c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1c1')
HELLO_DATA = h('50383600d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0590067000600000000000000016aa101b4db47405bf52fb011548644'
               '769dacb26a56a082128daf9fdcad7931139f56a11e13f1afc877952d9d0c310bd9d6db2f5709a196abb9f89a63dde8902d'
               '892336b6088618b33e4e51a1504efba4591d070f75ae3b1b9aa14c45bf17')
HELLO_INNER = h('50380100d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d00000360000000000486f6d6520417373697374616e74000000000000'
                '000000000000000000000000000000000000000000000000000000000000')
CTRL = '192.0.2.40'

# ---- the spec's controller side, for the frames the tests vary
def raw_public(private):
    return X25519PrivateKey.from_private_bytes(private).public_key().public_bytes_raw()
def hkdf(ikm, salt, info):
    return HKDF(hashes.SHA256(), 32, salt, info).derive(ikm)
def mac(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()
def frame(uid, payload):
    return b'P8\x36\x00' + uid + struct.pack('<HH', 0x59, len(payload)) + payload
def ctl(payload):
    return frame(UC, payload)
def ctl_seal(key, counter, inner, uid=UC):
    ctr = counter.to_bytes(8, 'big')
    prefix = frame(uid, bytes(1 + 8 + len(inner) + 16))[:24] + b'\x06' + ctr
    return prefix + ChaCha20Poly1305(key).encrypt(bytes(4) + ctr, inner, prefix)

LEASE = b'\x00\x3c'
assert (raw_public(SD), raw_public(SC)) == (PD, PC)
assert hkdf(X25519PrivateKey.from_private_bytes(SC).exchange(X25519PublicKey.from_public_bytes(PD)),
            PD + PC, b'mxr-proxy-pair' + UD + UC) == KP
assert (hkdf(KP, ND + NC, b'mxr-proxy' + UD + UC + b'd2c'), hkdf(KP, ND + NC, b'mxr-proxy' + UD + UC + b'c2d')) \
    == (D2C, C2D)
assert ctl(b'\x00\x02' + PC) == ANNOUNCE and ctl(b'\x09\x01') == WAITING
assert ctl(b'\x09\x00' + PC + mac(KP, b'paired' + UD + UC)) == APPROVED
assert frame(UD, b'\x01\x02' + ND) == JOIN and ctl(b'\x02' + ND + NC) == CHALLENGE
assert frame(UD, b'\x03' + ND + NC + mac(KP, b'drv' + ND + NC + UD + UC)) == PROOF
assert ctl(b'\x04\x00' + LEASE + ND + NC + mac(KP, b'ctl' + ND + NC + UD + UC + LEASE)) == RESULT0
assert ctl(b'\x07\x02' + MESH) == INFO_INNER and ctl_seal(C2D, 1, INFO_INNER) == INFO_DATA
assert ctl_seal(D2C, 1, HELLO_INNER, uid=UD) == HELLO_DATA
KEYS = ProxyKeyPair(SD)
CFG = ProxyConfig(controller=CTRL, uplink_uid=UC, key_pair=SD.hex(), controller_key=PC.hex(), name=TEXTS[0],
                  application=TEXTS[1], version=TEXTS[2], host=TEXTS[3])

def pair_status(status):
    return ctl(bytes([9, status]))
def result(status):
    return ctl(bytes([4, status, 0, 0]))

# ---- the derivations reproduce the controller's vectors
assert KEYS.public == PD and CFG.key_pair == KEYS
assert pair_key(KEYS, PC, UD, UC) == KP, 'Kp differs from the controller\'s'
assert paired_proof(KP, UD, UC) == APPROVED[24 + 2 + 32:]
assert driver_proof(KP, ND, NC, UD, UC) == PROOF[24 + 33:]
assert controller_proof(KP, ND, NC, UD, UC, 60) == RESULT0[24 + 36:]
assert session_keys(KP, ND, NC, UD, UC) == (D2C, C2D)
assert seal(C2D, UC, 1, INFO_INNER) == INFO_DATA, 'INFO does not seal to the published datagram'
assert seal(D2C, UD, 1, HELLO_INNER) == HELLO_DATA, 'the hello does not seal to the published datagram'
assert unseal(C2D, INFO_DATA) == (1, INFO_INNER) and unseal(D2C, HELLO_DATA) == (1, HELLO_INNER)
for at in (0, 22, 24, 25, 32, 40, len(INFO_DATA) - 1):
    bad = bytearray(INFO_DATA)
    bad[at] ^= 1
    assert unseal(C2D, bytes(bad)) is None, f'a flipped byte at {at} still opens'
assert unseal(D2C, INFO_DATA) is None, 'opened with the other direction'
print('derivation  : Kp, the approval, both proofs, keys and both DATA match the published vectors')

# ---- mx-remote-rust's fixtures, from its own pure-Python X25519 and
# ChaCha20-Poly1305 checked against RFC 7748 and RFC 8439: the two libraries
# derive the same bytes.
R = ProxyKeyPair(bytes(range(0xA0, 0xC0)))
RC = ProxyKeyPair(bytes(range(0x40, 0x60)))
RKP = pair_key(R, RC.public, UD, UC)
assert R.public == h('605a725d2a4adfeeb1a29e17edd621c1b7593ee8cdbc44ac6c4ab6e2f805d23c')
assert RC.public == h('79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a')
assert RKP == h('842e2b46085dbd3af1b7be4a8422d966f7c2a65e2a7fc0673a34e985bec4cf9b')
assert (R.fingerprint, RC.fingerprint) == ('6636 bbd9 7ffc 80ee', '67ca 2ffd 6fe9 efab')
assert paired_proof(RKP, UD, UC) == h('308beab93abd991a99c6513a7593c43a17a2e1126c9e4f4777acdb906b9bb87b')
assert driver_proof(RKP, ND, NC, UD, UC) == h('b810ae97ada237b49e58c523a0874b89356a8a05b0fe8cd7d4c96a2aa563ee86')
assert controller_proof(RKP, ND, NC, UD, UC, 60) == \
    h('89904a5534535bc7a682a7ec7cc01b04ee2e54d5f741dfc39ec7d8425a41352b')
assert session_keys(RKP, ND, NC, UD, UC) == (h('2d85c0dfb0881df0b4c9809c54ec4d62e6d0276eaa715279e364f5f8f9c5beda'),
                                              h('719558b1b72e0d46cd2eea715ef5c9738668646f11a08d7996f9462244569082'))
assert seal(session_keys(RKP, ND, NC, UD, UC)[1], UC, 1, INFO_INNER) == h(
    '50383600c0c0c0c0c0c0c0c0c0c0c0c0c0c0c0c059004300060000000000000001c31d9be756b3941d6f41b8baa079bcf5ccf880f2c5'
    '6417aa07e85f92f51e7a3bd1f524355f757e4bfb7101938959c3b2825074874113d741afea')
print('rust        : every value matches mx-remote-rust\'s fixtures')

# ---- fingerprints: SHA-256's first 8 bytes, four groups of four lowercase digits
digits = hashlib.sha256(PD).digest()[:8].hex()
assert proxy_fingerprint(PD) == f'{digits[0:4]} {digits[4:8]} {digits[8:12]} {digits[12:16]}'
assert KEYS.fingerprint == CFG.fingerprint == proxy_fingerprint(PD)
assert (KEYS.fingerprint, CFG.controller_fingerprint) == FINGERPRINTS, 'the fingerprints differ from the published'

assert CFG.controller_fingerprint == proxy_fingerprint(PC) != CFG.fingerprint
assert 'private' not in repr(KEYS) and SD.hex() not in repr(CFG) and SD.hex() not in repr(KEYS)
print('fingerprint : 16 lowercase hex digits in four groups; no private key in a repr')

# ---- a controller key whose agreement is all zeros is refused
for low in (bytes(32), b'\x01' + bytes(31)):
    try:
        pair_key(KEYS, low, UD, UC)
    except ValueError:
        continue
    raise AssertionError(f'Kp derived from the low-order key {low.hex()}')
try:
    ProxyLink(ProxyConfig(controller=CTRL, uplink_uid=UC, key_pair=SD, controller_key=bytes(32), name='x'),
              UD, *([lambda *a: 0] * 4))
except ValueError:
    pass
else:
    raise AssertionError('a link was made with a low-order controller key')
print('low order   : an all-zero agreement is refused')

# ---- PAIR_REQUEST: the four fields, each a byte count and Latin-1
assert proxy_frame(UD, pair_request_payload(PD, *TEXTS)) == PAIR_REQUEST
assert pair_request_payload(PD, 'é' * 32, '', '', '\xa0\xff')[34:] == b'\x20' + b'\xe9' * 32 + bytes(2) \
    + b'\x02\xa0\xff', 'a field is one byte per character'
for bad in ({'name': ''}, {'name': 'x' * 33}, {'name': 'é' * 33}, {'application': 'x' * 33},
            {'version': 'x' * 17}, {'host': 'x' * 33}, {'name': 'a\nb'}, {'host': 'a\x7fb'}, {'name': 'a\x85b'},
            {'name': 'caf\u00e9 \u20ac'}, {'version': '\u0101'}):
    try:
        ProxyConfig(**{'controller': CTRL, 'uplink_uid': UC, 'key_pair': SD, 'controller_key': PC, 'name': 'x',
                       **bad})
    except ValueError:
        continue
    raise AssertionError(f'{bad} was taken')
for good in ({'name': 'x' * 32}, {'name': 'é' * 32}, {'version': 'x' * 16}, {'host': 'x' * 32},
             {'application': '"\\~ \xa0\xff'}):
    ProxyConfig(**{'controller': CTRL, 'uplink_uid': UC, 'key_pair': SD, 'controller_key': PC, 'name': 'x', **good})
for bad in ({'key_pair': SD[:31]}, {'key_pair': 'zz' * 32}, {'controller_key': PC[:31]}, {'uplink_uid': bytes(16)}):
    try:
        ProxyConfig(**{'controller': CTRL, 'uplink_uid': UC, 'key_pair': SD, 'controller_key': PC, 'name': 'x',
                       **bad})
    except ValueError:
        continue
    raise AssertionError(f'{bad} was taken')
print('request     : fields counted in bytes, sizes and control characters refused')

# ---- the replay window
w = ReplayWindow()
assert [w.accept(c) for c in (1, 3, 2, 3, 0)] == [True, True, True, False, False]
assert w.accept(100) and not w.accept(100 - 64) and w.accept(100 - 63) and not w.accept(100 - 63)
print('replay      : each counter once, none 64 or more behind')

# ---- a link on a wire
class Wire:
    def __init__(self):
        self.sent, self.delivered, self.status, self.pair, self.joins = [], [], [], [], 0
    def send(self, datagram, address):
        self.sent.append((datagram, address))
        return len(datagram)
    def deliver(self, frame, address):
        self.delivered.append((frame, address))
    def report(self, status, lease):
        self.status.append((status, lease))
    def joined(self):
        self.joins += 1
    def paired(self, status):
        self.pair.append(status)

nonces = []
Proxy.secrets.token_bytes = lambda n: nonces.pop(0)

def link(cfg=CFG):
    w = Wire()
    return ProxyLink(cfg, UD, w.send, w.deliver, w.report, w.joined, w.paired), w

def joined_link(now=0.0):
    l, w = link()
    nonces.append(ND)
    l.tick(now)
    l.on_datagram(CHALLENGE, CTRL, now)
    l.on_datagram(RESULT0, CTRL, now)
    assert l.joined
    return l, w

def pairing_link(now=0.0):
    l, w = link()
    nonces.append(ND)
    l.tick(now)
    l.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, now)
    assert l.pairing
    return l, w

# ---- not paired: the join is answered NOT_PAIRED, and the client pairs
l, w = link()
assert l.transmit(HELLO_INNER) == 0 and w.sent == [], 'sent before a join'
nonces.append(ND)
l.tick(0.0)
assert w.sent == [(JOIN, CTRL)], 'a client joins first'
l.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, 0.1)
assert w.status == [(ProxyStatus.NOT_PAIRED, None)] and l.pairing
assert w.sent[-1] == (PAIR_REQUEST, CTRL), 'no PAIR_REQUEST at once after NOT_PAIRED'
l.on_datagram(WAITING, CTRL, 0.2)
l.on_datagram(WAITING, CTRL, 0.3)
assert w.pair == [ProxyPairStatus.WAITING], 'WAITING not reported, or reported on every answer'
count = len(w.sent)
l.tick(5.0)
assert len(w.sent) == count, 'asked again before 5 s'
l.tick(5.1)
assert w.sent[-1] == (PAIR_REQUEST, CTRL) and len(w.sent) == count + 1, 'not asked again after 5 s'
# The approval is taken only with the pinned key and the controller's proof.
other = raw_public(bytes(range(0x81, 0xA1)))
l.on_datagram(ctl(b'\x09\x00' + other + mac(KP, b'paired' + UD + UC)), CTRL, 6.0)
assert l.pairing and w.status[-1] == (ProxyStatus.KEY_MISMATCH, None), 'another controller key was not reported'
l.on_datagram(ctl(b'\x09\x00' + PC[:16]), CTRL, 6.0)
assert w.status[-1] == (ProxyStatus.KEY_MISMATCH, None) and len(w.status) == 2, \
    'a truncated approval was reported as another key'
l.on_datagram(APPROVED[:-1] + bytes([APPROVED[-1] ^ 1]), CTRL, 6.1)
l.on_datagram(APPROVED[:-1], CTRL, 6.1)
l.on_datagram(ctl(APPROVED[24:] + b'\x00'), CTRL, 6.1)
l.on_datagram(APPROVED, '192.0.2.99', 6.1)
assert l.pairing and w.pair == [ProxyPairStatus.WAITING], 'an unproven approval was taken'
nonces.append(ND)
l.on_datagram(APPROVED, CTRL, 6.2)
assert not l.pairing and w.pair[-1] == ProxyPairStatus.APPROVED and w.sent[-1] == (JOIN, CTRL), \
    'no join right after the approval'
l.on_datagram(CHALLENGE, CTRL, 6.3)
assert w.sent[-1] == (PROOF, CTRL), 'the PROOF differs from the controller\'s'
l.on_datagram(RESULT0, CTRL, 6.4)
assert l.joined and l.lease == 60 and w.status[-1] == (ProxyStatus.JOINED, 60) and w.joins == 1
assert l.transmit(HELLO_INNER) == len(HELLO_INNER)
assert w.sent[-1] == (HELLO_DATA, CTRL), 'the first DATA differs from the published one'
l.on_datagram(INFO_DATA, CTRL, 7.0)
assert l.mesh_uid == MxrDeviceUid(MESH) and w.delivered == [], 'INFO is the session\'s, not a mesh frame'
l.mesh_uid = None
l.on_datagram(ctl_seal(C2D, 8, ctl(b'\x07\x01' + h('c2' * 16))), CTRL, 7.0)
assert l.mesh_uid is None, 'an INFO of another version was taken'
print('pairing     : the published PAIR_REQUEST, JOIN, PROOF and first DATA, approved only with the pinned key')

# ---- REJECTED, PROXY_OFF and FULL slow the asking to every 60 s
for status in (ProxyPairStatus.REJECTED, ProxyPairStatus.PROXY_OFF, ProxyPairStatus.FULL):
    l, w = pairing_link()
    l.on_datagram(pair_status(status), CTRL, 1.0)
    assert w.pair == [status], f'{status.name} was not reported'
    count = len(w.sent)
    l.tick(60.9)
    assert len(w.sent) == count, f'asked again within 60 s of {status.name}'
    l.tick(61.0)
    assert len(w.sent) == count + 1 and w.sent[-1][0] == PAIR_REQUEST, f'not asked again 60 s after {status.name}'
    l.on_datagram(pair_status(ProxyPairStatus.WAITING), CTRL, 61.1)
    l.tick(66.1)
    assert len(w.sent) == count + 2, f'still asking slowly once {status.name} cleared'
l, w = pairing_link()
l.on_datagram(pair_status(0x0A), CTRL, 1.0)
assert w.pair == [], 'an unknown pairing status was reported'
print('pairing     : REJECTED, PROXY_OFF and FULL reported, asked again after 60 s')

# ---- UNKNOWN_VERSION stops the asking; a late approval is still taken
l, w = pairing_link()
l.on_datagram(pair_status(ProxyPairStatus.UNKNOWN_VERSION), CTRL, 1.0)
assert w.pair == [ProxyPairStatus.UNKNOWN_VERSION] and not l.pairing
count = len(w.sent)
l.tick(1000.0)
assert len(w.sent) == count, 'asked again after UNKNOWN_VERSION'
l.on_datagram(pair_status(ProxyPairStatus.WAITING), CTRL, 1001.0)
l.tick(1010.0)
assert len(w.sent) == count and w.pair == [ProxyPairStatus.UNKNOWN_VERSION], 'a stopped pairing took an answer'
l.on_datagram(APPROVED, CTRL, 1011.0)
assert w.pair[-1] == ProxyPairStatus.UNKNOWN_VERSION and w.sent[-1][0] == PAIR_REQUEST, \
    'an approval was taken after pairing stopped'
print('pairing     : UNKNOWN_VERSION stops asking and listening')

# ---- no answer to the requests within 10 s: reported once, asking goes on
l, w = pairing_link()
l.tick(5.0)
l.tick(9.9)
assert w.pair == []
l.tick(10.0)
l.tick(15.0)
assert w.pair == [ProxyPairStatus.NO_ANSWER] and l.pairing and w.sent[-1][0] == PAIR_REQUEST
l, w = pairing_link()
l.on_datagram(pair_status(ProxyPairStatus.WAITING), CTRL, 1.0)
l.tick(10.0)
assert w.pair == [ProxyPairStatus.WAITING], 'NO_ANSWER although the controller answered'
print('pairing     : NO_ANSWER once after 10 s without an answer')

# ---- 10 minutes unapproved: EXPIRED, then nothing until pair()
l, w = pairing_link()
for t in range(5, 600, 5):
    l.tick(float(t))
    l.on_datagram(pair_status(ProxyPairStatus.REJECTED if t == 300 else ProxyPairStatus.WAITING), CTRL, float(t))
l.tick(599.9)
assert ProxyPairStatus.EXPIRED not in w.pair and l.pairing
l.tick(600.0)
assert w.pair[-1] == ProxyPairStatus.EXPIRED and not l.pairing, 'no EXPIRED after 10 minutes'
count = len(w.sent)
l.tick(2000.0)
assert len(w.sent) == count and w.pair.count(ProxyPairStatus.EXPIRED) == 1, 'asked again after EXPIRED'
assert l.pair(2001.0) and l.pairing and w.sent[-1] == (PAIR_REQUEST, CTRL) and len(w.sent) == count + 1, \
    'pair() does not ask again at once'
l.tick(2006.0)
assert len(w.sent) == count + 2, 'pair() does not ask every 5 s'
assert not l.pair(2500.0) and len(w.sent) == count + 2, 'pair() was taken while still asking'
l.tick(2600.9)
assert w.pair.count(ProxyPairStatus.EXPIRED) == 1 and l.pairing, 'pair() did not start a new 10 minutes'
l.tick(2601.0)
assert w.pair[-1] == ProxyPairStatus.EXPIRED and w.pair.count(ProxyPairStatus.EXPIRED) == 2
l, w = joined_link()
assert not l.pair(1.0) and l.joined, 'pair() was taken while joined'
print('pairing     : EXPIRED after 10 minutes, then nothing until pair()')

# ---- NOT_PAIRED while joined: the pairing was revoked; pair again
l, w = joined_link(0.0)
l.on_datagram(result(ProxyStatus.NOT_PAIRED), '192.0.2.99', 5.0)
assert l.joined and not l.pairing, 'a NOT_PAIRED from another host ended the session'
seen = []
l._report = lambda status, lease: seen.append((status, l.pairing, l.pair_status))
assert l.pair_status is None
l.pair_status = ProxyPairStatus.APPROVED        # as an earlier pairing left it
l.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, 5.0)
assert seen == [(ProxyStatus.NOT_PAIRED, True, None)], f'NOT_PAIRED reported before pairing started: {seen}'
assert not l.joined and l.pairing and w.sent[-1] == (PAIR_REQUEST, CTRL), 'a revoked client does not pair again'
nonces.append(ND)
l.on_datagram(APPROVED, CTRL, 5.1)
assert not l.pairing and w.sent[-1] == (JOIN, CTRL), 'the same key pair is not approved again'
l.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, 5.2)
assert l.pairing
l.leave()
assert not l.pairing and not l.joined, 'still pairing after leave()'
# NOT_PAIRED can also answer the PROOF.
l, w = link()
nonces.append(ND)
l.tick(0.0)
l.on_datagram(CHALLENGE, CTRL, 0.1)
assert w.sent[-1] == (PROOF, CTRL)
l.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, 0.2)
assert l.pairing and w.sent[-1] == (PAIR_REQUEST, CTRL), 'a NOT_PAIRED answering the PROOF does not pair'
print('revoked     : NOT_PAIRED while joined or at PROOF pairs again with the same key pair')


# ---- a join answered FULL is tried again after 60 s
l, w = link()
nonces.append(ND)
l.tick(0.0)
l.on_datagram(CHALLENGE, CTRL, 0.0)
l.on_datagram(result(ProxyStatus.FULL), CTRL, 0.1)
assert w.status == [(ProxyStatus.FULL, None)] and not l.joined
count = len(w.sent)
l.tick(60.0)
assert len(w.sent) == count, 'joined again within 60 s of FULL'
nonces.append(ND)
l.tick(60.1)
assert w.sent[-1] == (JOIN, CTRL), 'no join 60 s after FULL'
# Backing off longer than 60 s, FULL waits for the backoff.
l._retry[CTRL] = (60.1, 80.0)
l.on_datagram(result(ProxyStatus.FULL), CTRL, 60.2)
count = len(w.sent)
l.tick(140.1)
assert len(w.sent) == count, 'FULL cut the backoff short'
nonces.append(ND)
l.tick(140.2)
assert w.sent[-1] == (JOIN, CTRL)
print('full        : a join answered FULL is tried again after 60 s, or the longer backoff')

# ---- the controller's ANNOUNCE: another version or key is reported, once
def announce(payload):
    return ctl(payload)
l, w = joined_link(0.0)
l.on_passive(ANNOUNCE, CTRL, 1.0)
assert w.status == [(ProxyStatus.JOINED, 60)], 'the pinned key was reported'
l.on_passive(announce(b'\x00\x02' + other), CTRL, 2.0)
l.on_passive(announce(b'\x00\x02' + other), CTRL, 12.0)
assert w.status[1:] == [(ProxyStatus.KEY_MISMATCH, None)] and l.joined, \
    'another key not reported once, or it ended the session'
l.on_passive(announce(b'\x00\x02' + PC), CTRL, 22.0)
l.on_passive(announce(b'\x00\x02' + other), CTRL, 32.0)
assert w.status[-1] == (ProxyStatus.KEY_MISMATCH, None) and len(w.status) == 3, \
    'a mismatch after the pinned key came again was not reported'
l.on_passive(announce(b'\x00\x01'), CTRL, 42.0)
assert w.status[-1] == (ProxyStatus.CONTROLLER_TOO_OLD, None)
l.on_passive(frame(h('a5' * 16), b'\x00\x02' + other), CTRL, 52.0)
assert len(w.status) == 4, 'an ANNOUNCE under another uid was taken'
l.on_passive(announce(b'\x00\x02' + PC), CTRL, 62.0)
l.on_passive(announce(b'\x00\x02' + other), '192.0.2.99', 72.0)
l.on_passive(announce(b'\x00\x01'), '192.0.2.99', 72.0)
assert len(w.status) == 4, 'an ANNOUNCE from another address was taken'
print('announce    : another version or key reported once, the session untouched')

# ---- the controller relays a payload of at most 1420 bytes
l, w = joined_link()
sent = len(w.sent)
assert l.transmit(create_mxr_frame(bytes(16), 0x38, bytes(1421))) == 0, 'a payload over 1420 bytes was sent'
assert len(w.sent) == sent
assert l.transmit(HELLO_INNER) == len(HELLO_INNER) and unseal(D2C, w.sent[-1][0])[0] == 1, \
    'the refused frame took a counter'
sent = len(w.sent)
fits = create_mxr_frame(bytes(16), 0x38, bytes(1420))
assert l.transmit(fits) == len(fits) and len(w.sent) == sent + 1, 'a payload of 1420 bytes was refused'
print('relay limit : a payload over 1420 bytes is refused')

# ---- relayed mesh frames: delivered once, in any order, never replayed or forged
unit = h('a5' * 16)
def relayed(counter, uid=unit, key=C2D, sender=UC):
    return ctl_seal(key, counter, create_mxr_frame(uid, 0x4A, b''), uid=sender)
l.on_datagram(relayed(3), CTRL, 3.0)
l.on_datagram(relayed(2), CTRL, 3.0)
l.on_datagram(relayed(3), CTRL, 3.0)
assert [f[4:20] for f, _ in w.delivered] == [unit, unit] and all(a == CTRL for _, a in w.delivered)
for what, dg, src in (('under another uid', relayed(4, sender=unit), CTRL), ('from another host', relayed(5), '192.0.2.99'),
                      ('sealed d2c', relayed(6, key=D2C), CTRL)):
    l.on_datagram(dg, src, 3.0)
    assert len(w.delivered) == 2, f'a DATA {what} was delivered'
l.on_datagram(ctl_seal(C2D, 7, ctl(bytes([6]))), CTRL, 3.0)
assert len(w.delivered) == 2, 'a PROXY frame inside DATA was delivered as mesh traffic'
print('data        : relayed once each, replays and forgeries dropped')

# ---- the controller must prove the key; an unproven RESULT 0 moves nothing
for what, change in (('a bad proof', lambda r: r[:-1] + bytes([r[-1] ^ 1])),
                     ('another lease', lambda r: r[:26] + b'\x00\x3d' + r[28:]),
                     ('another Nd', lambda r: r[:28] + bytes([r[28] ^ 1]) + r[29:])):
    l2, w2 = link()
    nonces.append(ND)
    l2.tick(0.0)
    l2.on_datagram(CHALLENGE, CTRL, 0.0)
    l2.on_datagram(change(RESULT0), CTRL, 0.0)
    assert not l2.joined and w2.status == [], f'joined on {what}'
l2, w2 = link()
nonces.append(ND)
l2.tick(0.0)
l2.on_datagram(RESULT0, CTRL, 0.0)
assert not l2.joined, 'joined without having answered a CHALLENGE'
ND2 = bytes(range(0x60, 0x70))
l3, w3 = link()
nonces.append(ND2)
l3.tick(0.0)
l3.on_datagram(ctl(bytes([2]) + ND2 + NC), CTRL, 0.0)
assert w3.sent[-1][0][24] == 3, 'no PROOF for the second join'
l3.on_datagram(RESULT0, CTRL, 0.0)
assert not l3.joined, 'a replayed RESULT 0 of another join was taken'
bad = bytearray(CHALLENGE)
bad[25] ^= 1
l2.on_datagram(bytes(bad), CTRL, 0.0)
l2.on_datagram(CHALLENGE, '192.0.2.99', 0.0)
assert len(w2.sent) == 1, 'answered a CHALLENGE for another Nd, or from another host'
# Another controller key: neither proof checks out.
l4, w4 = link(ProxyConfig(controller=CTRL, uplink_uid=UC, key_pair=SD, controller_key=other, name='x'))
nonces.append(ND)
l4.tick(0.0)
l4.on_datagram(CHALLENGE, CTRL, 0.0)
assert w4.sent[-1][0] != PROOF, 'the same PROOF under another controller key'
l4.on_datagram(RESULT0, CTRL, 0.0)
assert not l4.joined, 'joined under another controller key'
print('proof       : RESULT 0 taken only with the controller\'s proof of this join and pairing')

# ---- a refused join is reported and retried after 10, 20, 40, then 60 s
l, w = link()
for i, wait in enumerate((10.0, 20.0, 40.0, 60.0, 60.0)):
    nonces.append(ND)
    start = sum((10.0, 20.0, 40.0, 60.0, 60.0)[:i])
    l.tick(start)
    assert w.sent[-1][0][24] == 1, 'no JOIN sent when due'
    l.on_datagram(result(ProxyStatus.BAD_PROOF), CTRL, start)
    assert w.status[-1] == (ProxyStatus.BAD_PROOF, None)
    count = len(w.sent)
    l.tick(start + wait - 0.1)
    assert len(w.sent) == count, f'joined again before {wait} s'
print('refused     : reported, retried after 10, 20, 40, then 60 s')

# ---- no answer within 10 s is reported too
l, w = link()
nonces.append(ND)
l.tick(0.0)
l.tick(9.9)
assert w.status == []
l.tick(10.0)
assert w.status == [(ProxyStatus.NO_ANSWER, None)]
print('no answer   : a join unanswered for 10 s')

# ---- the lease lapses without a valid DATA from the controller; then a new join
l, w = joined_link(0.0)
l.on_datagram(relayed(2), CTRL, 50.0)
l.tick(109.9)
assert l.joined, 'expired although a DATA came within the lease'
nonces.append(ND)
l.tick(110.0)
assert not l.joined and w.status[-1] == (ProxyStatus.LEASE_EXPIRED, None)
assert w.sent[-1] == (JOIN, CTRL), 'no new join after the lease lapsed'
print('lease       : lapses 60 s after the last valid DATA, then joins again')

# ---- RESULT 4 while joined: the controller restarted; join again at once
l, w = joined_link(0.0)
nonces.append(ND)
l.on_datagram(result(ProxyStatus.NOT_JOINED), CTRL, 5.0)
assert not l.joined and w.status[-1] == (ProxyStatus.NOT_JOINED, None) and w.sent[-1] == (JOIN, CTRL)
l, w = joined_link(0.0)
l.on_datagram(result(ProxyStatus.NOT_JOINED), '192.0.2.99', 5.0)
assert l.joined, 'a RESULT 4 from another host ended the session'
l, w = joined_link(0.0)
nonces.append(ND)
l.on_datagram(result(ProxyStatus.PROXY_OFF), CTRL, 5.0)
assert not l.joined and w.status[-1] == (ProxyStatus.PROXY_OFF, None) and w.sent[-1] == (JOIN, CTRL)
l.on_datagram(result(ProxyStatus.PROXY_OFF), CTRL, 5.5)       # the new join refused: back off 10 s
nonces.append(ND)
l.tick(15.5)
l.on_datagram(CHALLENGE, CTRL, 15.6)
l.on_datagram(RESULT0, CTRL, 15.7)
assert l.joined
l._retry[CTRL] = (100.0, 20.0)       # as if refused again since
count = len(w.sent)
l.on_datagram(result(ProxyStatus.NOT_JOINED), CTRL, 20.0)
assert not l.joined and len(w.sent) == count, 'joined again at once while backing off'
nonces.append(ND)
l.tick(100.0)
assert w.sent[-1] == (JOIN, CTRL), 'no join once the backoff ran out'
print('result      : any refusal ends a session, which joins again unless backing off')

# ---- LEAVE either way, inside DATA
l, w = joined_link(0.0)
nonces.append(ND)
l.on_datagram(ctl_seal(C2D, 2, ctl(bytes([5]))), CTRL, 1.0)
assert not l.joined and w.status[-1] == (ProxyStatus.LEFT, None) and w.sent[-1] == (JOIN, CTRL), \
    'a LEAVE from the controller does not end the session and join again'
l, w = joined_link(0.0)
count = len(w.sent)
l.leave()
assert not l.joined and len(w.sent) == count + 1
assert unseal(D2C, w.sent[-1][0]) == (1, frame(UD, bytes([5]))), 'LEAVE is not sealed d2c'
assert l.transmit(HELLO_INNER) == 0
print('leave       : taken from the controller, and sent sealed on stop')

# ---- a new controller address: joined there only once the key is proven there
NEW = '192.0.2.41'
def uplink_hello(name='OneIP Controller'):
    pad = lambda s: s.encode('latin-1') + bytes(16 - len(s))
    return create_mxr_frame(UC, 0x00, struct.pack('<H', 0x36) + pad(name) + pad('P8SN00001234') + pad('1.1.0')
                            + struct.pack('<I', int(DeviceFeature.MESH_MEMBER)))
l, w = joined_link(0.0)
l.on_passive(uplink_hello(), CTRL, 1.0)
assert (l.name, l.serial, l.version) == ('OneIP Controller', 'P8SN00001234', '1.1.0')
l.on_passive(uplink_hello('Contr\u00f4leur'), CTRL, 1.0)
assert l.name == 'Contr\u00f4leur', 'a name is Latin-1'
l.on_passive(uplink_hello(), CTRL, 1.0)
assert len(w.sent) == 2, 'the hello at the current address started a join'
l.on_passive(create_mxr_frame(h('a5' * 16), 0x00, uplink_hello()[24:]), NEW, 1.0)
assert len(w.sent) == 2, 'a hello under another uid started a join'
nonces.append(ND)
l.on_passive(uplink_hello(), NEW, 1.0)
assert w.sent[-1] == (JOIN, NEW), 'no join at the new address'
l.on_datagram(result(ProxyStatus.BAD_PROOF), NEW, 1.5)
assert l.joined and l.address == CTRL and w.status == [(ProxyStatus.JOINED, 60)], \
    'a refusal at an unproven address was reported or moved the session'
l.on_passive(uplink_hello(), NEW, 5.0)
assert w.sent[-1][1] != NEW or len(w.sent) == 3, 'joined the new address again inside its backoff'
nonces.append(ND)
l.on_passive(uplink_hello(), NEW, 11.5)
l.on_datagram(CHALLENGE, NEW, 11.6)
l.on_datagram(RESULT0, NEW, 11.7)
assert l.joined and l.address == NEW and w.status[-1] == (ProxyStatus.JOINED, 60)
assert l.transmit(HELLO_INNER) and w.sent[-1][1] == NEW, 'frames still go to the old address'
# A quiet join at a new address answered NOT_PAIRED does not start pairing.
l, w = joined_link(0.0)
nonces.append(ND)
l.on_passive(uplink_hello(), NEW, 1.0)
l.on_datagram(result(ProxyStatus.NOT_PAIRED), NEW, 1.5)
assert l.joined and not l.pairing and l.address == CTRL, 'an unproven NOT_PAIRED at a new address moved the session'
print('address     : a new one is joined, and used only once proven')

# ---- not joined: the refusal at a new address is reported
l, w = link()
nonces.append(ND)
l.tick(0.0)
l.tick(10.0)
assert w.status == [(ProxyStatus.NO_ANSWER, None)]
nonces.append(ND)
l.on_passive(uplink_hello(), NEW, 11.0)
assert w.sent[-1] == (JOIN, NEW), 'no join at the address the hello came from'
l.on_datagram(result(ProxyStatus.BAD_PROOF), NEW, 11.5)
assert w.status[-1] == (ProxyStatus.BAD_PROOF, None), 'a refusal at the new address was not reported'
# Pairing follows the controller's hello to a new address.
l, w = pairing_link()
l.on_passive(uplink_hello(), NEW, 1.0)
l.tick(5.0)
assert w.sent[-1] == (PAIR_REQUEST, NEW), 'the requests did not follow the controller'
nonces.append(ND)
l.on_datagram(APPROVED, NEW, 5.1)
assert w.sent[-1] == (JOIN, NEW)
print('address     : while not joined, a refusal at a new address is reported; pairing follows')

# ---- no controller key given: pair at once, show the announced key, and pin
# the key of the first approval whose proof checks out
UNPINNED = ProxyConfig(controller=CTRL, uplink_uid=UC, key_pair=SD, name=TEXTS[0], application=TEXTS[1],
                       version=TEXTS[2], host=TEXTS[3])
assert UNPINNED.controller_key is None and UNPINNED.controller_fingerprint is None
l, w = link(UNPINNED)
assert not l.pinned and l.controller_key is None and l.controller_fingerprint is None
l.on_passive(uplink_hello(), NEW, 0.0)
assert w.sent == [], 'joined without a key'
l.address = CTRL
l.tick(0.0)
assert w.sent == [(PAIR_REQUEST, CTRL)], 'no PAIR_REQUEST first without a key'
l.on_passive(ANNOUNCE, CTRL, 0.5)
assert l.controller_key == PC and l.controller_fingerprint == FINGERPRINTS[1] and not l.pinned, \
    'the announced key is not shown'
l.on_passive(announce(b'\x00\x02' + other), CTRL, 0.6)
assert l.controller_key == other and w.status == [], 'an unpinned client reported another announced key'
l.on_datagram(WAITING, CTRL, 1.0)
l.on_datagram(ctl(b'\x09\x00' + other + mac(KP, b'paired' + UD + UC)), CTRL, 1.1)
# A low-order key makes the agreement all zeros, so anyone could prove it.
ZERO_KP = hkdf(bytes(32), PD + bytes(32), b'mxr-proxy-pair' + UD + UC)
l.on_datagram(ctl(b'\x09\x00' + bytes(32) + mac(ZERO_KP, b'paired' + UD + UC)), CTRL, 1.1)
l.on_datagram(APPROVED[:-1] + bytes([APPROVED[-1] ^ 1]), CTRL, 1.1)
assert l.pairing and not l.pinned and w.pair == [ProxyPairStatus.WAITING], 'an unproven approval was taken'
nonces.append(ND)
l.on_datagram(APPROVED, CTRL, 1.2)
assert l.pinned and l.controller_key == PC and w.pair[-1] == ProxyPairStatus.APPROVED and w.sent[-1] == (JOIN, CTRL)
l.on_datagram(CHALLENGE, CTRL, 1.3)
assert w.sent[-1] == (PROOF, CTRL)
l.on_datagram(RESULT0, CTRL, 1.4)
assert l.joined
l.on_passive(announce(b'\x00\x02' + other), CTRL, 2.0)
assert w.status[-1] == (ProxyStatus.KEY_MISMATCH, None) and l.controller_key == PC, 'the pin did not hold'
print('unpinned    : pairs at once, shows the announced key, pins the proven approval\'s')

# ---- a Remote behind the proxy: relayed units carry the controller's address
class Calls(mx_remote.MxrCallbacks):
    def __init__(self):
        self.status, self.pair = [], []
    def on_proxy_join_status(self, status, lease):
        self.status.append((status, lease))
    def on_proxy_pair_status(self, status, fingerprint, controller_fingerprint):
        self.pair.append((status, fingerprint, controller_fingerprint))
calls = Calls()
mx = mx_remote.Remote(open_connection=False, callbacks=calls, proxy=CFG)
mx._uid = UD
wire = Wire()
conn = ProxyConnection(callbacks=mx, config=CFG, local_ip='192.0.2.1')
conn.link = ProxyLink(CFG, UD, wire.send, conn._deliver, mx.on_proxy_status, mx.on_proxy_joined,
                      mx.on_proxy_pair_status)
conn._closed = False
mx.conn = conn
nonces.append(ND)
conn.link.tick(0.0)
conn.link.on_datagram(result(ProxyStatus.NOT_PAIRED), CTRL, 0.0)
conn.link.on_datagram(pair_status(ProxyPairStatus.WAITING), CTRL, 0.0)
assert calls.pair == [(ProxyPairStatus.WAITING, KEYS.fingerprint, proxy_fingerprint(PC))], calls.pair
nonces.append(ND)
conn.link.on_datagram(APPROVED, CTRL, 0.0)
conn.link.on_datagram(CHALLENGE, CTRL, 0.0)
conn.link.on_datagram(RESULT0, CTRL, 0.0)
assert calls.status == [(ProxyStatus.NOT_PAIRED, None), (ProxyStatus.JOINED, 60)] and mx.proxy is conn.link
ops = [unseal(D2C, d)[1][20] for d, _ in wire.sent if d[20] == 0x59 and d[24] == 6]
assert ops == [0x00, 0x01], f'a join is not followed by a hello and a discover: {ops}'
pad = lambda s: s.encode() + bytes(16 - len(s))
unit_hello = create_mxr_frame(unit, 0x00, struct.pack('<H', 0x36) + pad('OneIP') + pad('P8SN00000001') + pad('5.0.0')
                              + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
conn.link.on_datagram(ctl_seal(C2D, 2, unit_hello), CTRL, 1.0)
dev = mx.get_by_uid(MxrDeviceUid(unit))
assert dev is not None and dev.address == CTRL, 'a relayed unit is not registered at the controller\'s address'
assert not mx.proxy_pair(), 'proxy_pair() was taken while joined'
assert not mx_remote.Remote(open_connection=False).proxy_pair()
# On a OneIP mesh controller the proxy uid is the OneIP's own, and its hello
# inside DATA describes a unit with bays: registered and offered like any
# other, not marked a driver proxy, even with its ANNOUNCE heard on the uplink.
oneip_hello = create_mxr_frame(UC, 0x00, struct.pack('<H', 0x36) + pad('OneIP') + pad('P8SN00000002') + pad('10.13.62')
                               + struct.pack('<I', int(DeviceFeature.ONEIP_SINK | DeviceFeature.MESH_MASTER)))
conn.link.on_datagram(ctl_seal(C2D, 3, oneip_hello), CTRL, 2.0)
for _ in range(2):      # the registry drops a first ANNOUNCE from a sender it heard no hello from
    conn._received(ANNOUNCE, (CTRL, 8813), None)
assert conn.link.controller_key == PC
own = mx.get_by_uid(MxrDeviceUid(UC))
assert own is not None and own.address == CTRL, 'the OneIP controller\'s own hello was not registered'
assert not own.proxy_controller and own.proxy_public_key is None, 'the OneIP controller was marked a driver proxy'
assert not own.configuration_complete, 'the OneIP controller counts as configured before its bays'
print('remote      : paired, joined, announced, and relayed units registered, the OneIP controller among them')

# ---- what does not pass the proxy is refused, not sent
before = len(wire.sent)
async def refused():
    content = mx_remote.OsdSyncContent(what=mx_remote.OsdSyncWhat.CAPTIONS)
    assert await mx.send_osd_sync(content) is None
    assert await mx.keep_osd_sync(content) is False
    assert await mx.request_osd_sync(mx_remote.OsdSyncWhat.CAPTIONS) is False
    assert await mx.send_osd_preview(dev, content, 1) is None
    assert await mx.commit_osd_preview(dev, 1) is False
    assert await mx.clear_osd_sync() is None
    # get_api() and get_log() swallow every error, so record the attempt.
    attempts = []
    def no_http(url, *a, **k):
        attempts.append(url)
        raise OSError('no HTTP here')
    mx.http_session.get = no_http
    assert await dev.get_api('x') is None and await dev.get_log() is None
    assert attempts == [], f'HTTP was attempted: {attempts}'
asyncio.run(refused())
assert len(wire.sent) == before, 'a refused call sent something'
for clash in ({'target_ip': '1.2.3.4'}, {'mesh_device': True}, {'dedicated_controller': True}, {'osd_sync': True},
              {'announce_interfaces': ['eth1']}, {'capture_hello_mac': True}):
    try:
        mx_remote.Remote(open_connection=False, proxy=CFG, **clash)
    except ValueError:
        continue
    raise AssertionError(f'{clash} was taken with a proxy')
import netifaces
loop = next((n for n in netifaces.interfaces()
             if any(e.get('addr') == '127.0.0.1' for e in netifaces.ifaddresses(n).get(netifaces.AF_INET, []))), None)
if (loop is not None):
    named = mx_remote.Remote(open_connection=False, proxy=CFG, interface=loop)
    named._use_interface()
    assert isinstance(named.conn, ProxyConnection) and named.conn.local_ip == '127.0.0.1', 'an interface by name'
try:
    ProxyLink(CFG, UC, *([lambda *a: 0] * 4))
except ValueError:
    pass
else:
    raise AssertionError('a client whose uid is the proxy uid was taken')
assert mx_remote.Remote(open_connection=False).proxy is None
# The uplink uid as a dedicated controller keeps it: 32 hex characters, its wire bytes.
def cfg_uid(uid):
    return ProxyConfig(controller=CTRL, uplink_uid=uid, key_pair=SD, controller_key=PC, name='x').uplink_uid
assert cfg_uid(UC.hex() + '\n') == MxrDeviceUid(UC) and cfg_uid(str(MxrDeviceUid(UC))) == MxrDeviceUid(UC)
# A live pair from a 1.0.12 controller: its uplink-uid file, and the uid its
# hello carried, as this library writes it.
LIVE = 'e8cd652b23e8635a3b715073efc8e055'
assert cfg_uid(LIVE) == MxrDeviceUid('2b65cde8.5a63e823.7350713b.55e0c8ef')
for bad in (LIVE[:31], LIVE + '0', LIVE + '00', LIVE[:31] + 'g', '+' + LIVE[1:], ' '.join(LIVE[i:i + 2] for i in range(0, 32, 2)),
            '2b65cde8.5a63e823'):
    try:
        cfg_uid(bad)
    except ValueError:
        continue
    raise AssertionError(f'uplink uid {bad!r} was taken')
print('refused     : overlay syncs, HTTP and the options a proxy rules out')

# The probe loop runs the session's clock: this one was last heard at 1.0.
nonces.append(ND)
mx._probe_once()
assert calls.status[-1] == (ProxyStatus.LEASE_EXPIRED, None), 'the probe loop does not expire the lease'
count = len(wire.sent)
assert mx.proxy_pair() and wire.sent[-1][0] == PAIR_REQUEST and len(wire.sent) == count + 1, \
    'proxy_pair() does not ask once the session ended'
conn._closed = True
assert not mx.proxy_pair(), 'proxy_pair() was taken on a closed connection'
conn._closed = False
print('probe       : the probe loop expires a silent session')

# ---- over real sockets: the socket on the proxy port takes the answers to
# what it sends. Controllers on 127.0.0.2 to .5 answer each to its client's
# proxy port as a controller does; four clients in one process each join
# their own.
import socket
async def loopback(ctrl_ip):
    port = 18813
    ctrl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctrl.bind((ctrl_ip, port))
    ctrl.settimeout(5)
    cfg = ProxyConfig(controller=ctrl_ip, uplink_uid=UC, key_pair=SD, controller_key=PC, name='x', port=port)
    mx = mx_remote.Remote(open_connection=False, proxy=cfg)
    mx._uid = UD
    conn = ProxyConnection(callbacks=mx, config=cfg, local_ip='127.0.0.1')
    mx.conn = conn
    nonces.append(ND)
    await conn.start_srv()
    loop = asyncio.get_running_loop()
    def take():
        while True:
            data, addr = ctrl.recvfrom(2048)
            if data[20] == 0x59 and data[24] in (1, 3, 6):
                return data, addr
    data, addr = await loop.run_in_executor(None, take)
    assert data == JOIN and addr == ('127.0.0.1', port), (data.hex(), addr)
    ctrl.sendto(CHALLENGE, addr)
    data, _ = await loop.run_in_executor(None, take)
    assert data == PROOF, 'the PROOF over the socket differs'
    ctrl.sendto(RESULT0, addr)
    data, _ = await loop.run_in_executor(None, take)
    assert unseal(D2C, data)[1][20] == 0x00, 'no sealed hello after the join'
    ctrl.sendto(INFO_DATA, addr)
    for _ in range(50):
        if mx.proxy.mesh_uid is not None:
            break
        await asyncio.sleep(0.02)
    assert mx.proxy.joined and mx.proxy.mesh_uid == MxrDeviceUid(MESH)
    conn.close()
    while True:
        data, _ = await loop.run_in_executor(None, take)
        opened = unseal(D2C, data)
        if opened[1][20:22] == b'\x59\x00':
            break
    assert opened[1][24] == 5, 'no LEAVE on close'
    ctrl.close()
async def side_by_side():
    await asyncio.gather(*(loopback(f'127.0.0.{n}') for n in range(2, 6)))
async def another_address():
    cfg = ProxyConfig(controller='127.0.0.2', uplink_uid=UC, key_pair=SD, controller_key=PC, name='x', port=18813)
    def client(local_ip):
        mx = mx_remote.Remote(open_connection=False, proxy=cfg)
        mx._uid = UD
        mx.conn = ProxyConnection(callbacks=mx, config=cfg, local_ip=local_ip)
        nonces.append(ND)
        return mx.conn
    first = client('127.0.0.1')
    await first.start_srv()
    second = client('127.0.0.3')
    try:
        await second.start_srv()
        raise AssertionError('a second local address on the proxy port was taken')
    except OSError as e:
        assert 'one local address' in str(e), e
    first.close()
    # Closed, the socket takes another address.
    from mx_remote.remote.Proxy import _ProxySocket
    owner = object()
    third = await _ProxySocket.acquire(owner, ('127.0.0.3', 18813))
    assert third.transport.get_extra_info('sockname') == ('127.0.0.3', 18813), third.transport.get_extra_info('sockname')
    third.release(owner)
    # A bind that failed leaves nothing behind.
    try:
        await _ProxySocket.acquire(object(), ('192.0.2.1', 18813))
        raise AssertionError('bound an address no interface holds')
    except OSError as e:
        assert 'one local address' not in str(e), e
    # Nor does it leave a socket to a client that waited on it.
    tried = await asyncio.gather(*(_ProxySocket.acquire(object(), ('unresolvable.invalid', 18813)) for _ in range(2)),
                                 return_exceptions=True)
    assert all(isinstance(t, OSError) for t in tried), tried
    # One client closing leaves the socket to the others.
    ctrl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctrl.bind(('127.0.0.2', 18813))
    ctrl.settimeout(5)
    a, b = client('127.0.0.1'), client('127.0.0.1')
    await a.start_srv()
    await b.start_srv()
    a.close()
    await asyncio.sleep(0.05)
    ctrl.sendto(CHALLENGE, ('127.0.0.1', 18813))
    loop = asyncio.get_running_loop()
    def proof():
        while True:
            data, _ = ctrl.recvfrom(2048)
            if data == PROOF:
                return
    await loop.run_in_executor(None, proof)
    b.close()
    ctrl.close()
asyncio.run(asyncio.wait_for(another_address(), 15))
print('sockets     : one local address per process, and the socket outlives a closed client')
asyncio.run(asyncio.wait_for(side_by_side(), 30))
print('sockets     : four joined side by side over loopback, INFO taken, LEAVE on close')

print('ALL OK')
