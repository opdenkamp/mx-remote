######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A client paired with and joined to a OneIP controller's driver proxy.

The controller relays its mesh to its clients on its uplink, by unicast on
PROXY_PORT, so that no mx_remote multicast or broadcast reaches the uplink. A
dedicated controller and a OneIP mesh controller run the same proxy.

- The client holds an X25519 key pair, ProxyKeyPair, which the application
  makes once and keeps.
- It pairs once: PAIR_REQUEST, which the user approves on the controller's
  Drivers tab after comparing both fingerprints, and PAIR_STATUS.
  - The pairing key Kp is HKDF-SHA256 of both keys' X25519 agreement.
  - The controller proves Kp in its approval, and the client takes one only
    for the controller public key it pinned.
- It joins with Kp: JOIN, CHALLENGE, PROOF, RESULT.
  - Both sides prove Kp.
  - A client takes RESULT 0 only with a valid controller proof, so a host
    posing as the controller gets nothing from it.
- After the join, every frame between the two goes in DATA, sealed with
  ChaCha20-Poly1305 (RFC 8439) under a key per direction.
  - The keys are HKDF-SHA256 of Kp, salted with both nonces.
  - Each direction counts its frames from 1, and a receiver takes each counter
    once, within a 64-frame window.
- The controller relays every mesh frame to the client unchanged. It relays the
  client's frames onto the mesh as far as its allow-list permits.

ProxyLink keeps the pairing and session and touches no socket, so it runs on
any clock and any transport. ProxyConnection puts it on the network:
- the session, on PROXY_PORT, from a socket every connection in the process
  shares;
- a receive-only listen on the mesh endpoints, which hears the controller's
  uplink hello when its address changes, and its ANNOUNCE.

Layout and rules per driver-proxy.md, version 2.
'''

from __future__ import annotations
import asyncio
import hashlib
import hmac
import logging
import secrets
import struct
from dataclasses import dataclass, field
from typing import Callable
from ..const import MX_BCAST_UDP_PORT, MX_MCAST_UDP_IP, MX_MCAST_UDP_PORT
from ..proto.Constants import (PROXY_OPCODE, PROXY_PORT, PROXY_PRESET_WAIT, PROXY_VERSION, Endpoints, OneIPMeshPreset,
                               ProxyPairStatus, ProxyStatus, ProxySubOp)
from ..proto.Text import wire_text
from ..proto.FrameProxy import (COUNTER_SIZE, HEADER_SIZE, NONCE_SIZE, PAIR_FIELD_LIMITS, PROOF_SIZE,
                                PUBLIC_KEY_SIZE, TAG_SIZE, ProxyAes67Output, ProxyMeshPreset, ProxyPresetResult,
                                ProxyPreviewKey, join_payload, leave_payload, pair_request_payload, pair_text_error,
                                preset_set_payload, preview_close_payload, preview_open_payload, proof_payload,
                                proxy_frame)
from ..Uid import MxrDeviceUid

try:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
except ImportError:     # the optional extra mx_remote[proxy]
    ChaCha20Poly1305 = None     # type: ignore[assignment,misc]

_LOGGER = logging.getLogger(__name__)

KEY_SIZE = 32
JOIN_TIMEOUT = 10.0
'''How long a join waits for CHALLENGE, and then for RESULT, in seconds: the
life of a controller's nonce.'''
BACKOFF_MIN = 10.0
BACKOFF_MAX = 60.0
'''A join that failed is tried again after 10 s, doubling up to 60 s, per
address; a join that succeeds resets it.'''
FULL_RETRY = 60.0
'''A join the controller answered FULL is tried again after at least this many
seconds, or after the backoff where that is longer.'''
PAIR_ANSWER_TIMEOUT = 10.0
'''Pairing that heard no answer this long after it started reports
NO_ANSWER, once.'''
PAIR_INTERVAL = 5.0
PAIR_PERIOD = 600.0
PAIR_SLOW_INTERVAL = 60.0
'''A client pairing asks every 5 s, and every 60 s while the controller
answers REJECTED, PROXY_OFF or FULL. It stops at UNKNOWN_VERSION, and when 10
minutes went without an approval.'''
RELAY_PAYLOAD_MAX = 1420
'''The largest mx_remote payload the controller relays to its mesh; it drops a
frame carrying more.'''
_MXR_HEADER_LEN = 24
REPLAY_WINDOW = 64
_SLOW_ANSWERS = (ProxyPairStatus.REJECTED, ProxyPairStatus.PROXY_OFF, ProxyPairStatus.FULL)

def proxy_available() -> bool:
    '''Whether the optional extra mx_remote[proxy], which pairs and seals,
    is installed.'''
    return (ChaCha20Poly1305 is not None)

def proxy_fingerprint(public_key:bytes) -> str:
    '''The fingerprint of a public key as the controller's Drivers tab shows
    it: the first 8 bytes of its SHA-256, as 16 lowercase hex digits in four
    groups of four, separated by spaces.'''
    digits = hashlib.sha256(bytes(public_key)).digest()[:8].hex()
    return ' '.join(digits[i:i + 4] for i in range(0, 16, 4))

def _key_bytes(value:bytes|str, what:str) -> bytes:
    '''32 bytes, given as such or as 64 hex characters.'''
    try:
        raw = bytes.fromhex(value.strip()) if isinstance(value, str) else bytes(value)
    except ValueError:
        raw = b''
    if (len(raw) != KEY_SIZE):
        raise ValueError(f'{what} is {KEY_SIZE} bytes, or {2 * KEY_SIZE} hex characters')
    return raw

class ProxyKeyPair:
    '''A driver's X25519 key pair. The application makes one with generate()
    once, stores private (or private.hex()), and builds it again from that on
    every start: the controller pairs this key pair with the client's uid, so
    a new one has to be approved again. Keep it whatever a controller answers;
    no unauthenticated answer is a reason to drop it.'''

    def __init__(self, private:bytes|str) -> None:
        assert proxy_available(), 'mx_remote[proxy] is not installed'
        self._private = _key_bytes(private, 'a driver private key')
        self.public:bytes = X25519PrivateKey.from_private_bytes(self._private).public_key().public_bytes_raw()
        '''Pd, the public key the controller's Drivers tab lists.'''

    @classmethod
    def generate(cls) -> 'ProxyKeyPair':
        return cls(X25519PrivateKey.generate().private_bytes_raw())

    @property
    def private(self) -> bytes:
        '''The private key, to store and build this pair again from.'''
        return self._private

    @property
    def fingerprint(self) -> str:
        return proxy_fingerprint(self.public)

    def agree(self, peer_public:bytes) -> bytes:
        '''X25519 with peer_public. Raises ValueError for a peer key whose
        agreement is all zeros, which a controller's never is.'''
        try:
            shared = X25519PrivateKey.from_private_bytes(self._private).exchange(
                X25519PublicKey.from_public_bytes(bytes(peer_public)))
        except Exception:
            shared = bytes(KEY_SIZE)
        if not any(shared):
            raise ValueError('the controller public key is a low-order point')
        return shared

    def __repr__(self) -> str:
        return f'ProxyKeyPair(fingerprint={self.fingerprint!r})'

    def __eq__(self, other:object) -> bool:
        return isinstance(other, ProxyKeyPair) and hmac.compare_digest(self._private, other._private)

    def __hash__(self) -> int:
        return hash(self.public)

def pair_key(key_pair:ProxyKeyPair, controller_public:bytes, ud:bytes, uc:bytes) -> bytes:
    '''Kp = HKDF-SHA256(X25519(sd, Pc), salt Pd ‖ Pc, info "mxr-proxy-pair" ‖
    Ud ‖ Uc).'''
    return _hkdf(key_pair.agree(controller_public), key_pair.public + controller_public,
                 b'mxr-proxy-pair' + ud + uc)

def paired_proof(key:bytes, ud:bytes, uc:bytes) -> bytes:
    '''PAIR_STATUS 0's HMAC: HMAC-SHA256(Kp, "paired" ‖ Ud ‖ Uc).'''
    return hmac.new(key, b'paired' + ud + uc, hashlib.sha256).digest()

def driver_proof(key:bytes, nd:bytes, nc:bytes, ud:bytes, uc:bytes) -> bytes:
    '''PROOF's HMAC: HMAC-SHA256(Kp, "drv" ‖ Nd ‖ Nc ‖ Ud ‖ Uc).'''
    return hmac.new(key, b'drv' + nd + nc + ud + uc, hashlib.sha256).digest()

def controller_proof(key:bytes, nd:bytes, nc:bytes, ud:bytes, uc:bytes, lease:int) -> bytes:
    '''RESULT 0's HMAC: HMAC-SHA256(Kp, "ctl" ‖ Nd ‖ Nc ‖ Ud ‖ Uc ‖ lease),
    the lease a big-endian u16.'''
    return hmac.new(key, b'ctl' + nd + nc + ud + uc + lease.to_bytes(2, 'big'), hashlib.sha256).digest()

def _hkdf(ikm:bytes, salt:bytes, info:bytes, length:int=KEY_SIZE) -> bytes:
    '''HKDF-SHA256 (RFC 5869).'''
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, block = b'', b''
    for i in range(1, -(-length // 32) + 1):
        block = hmac.new(prk, block + info + bytes([i]), hashlib.sha256).digest()
        out += block
    return out[:length]

def session_keys(key:bytes, nd:bytes, nc:bytes, ud:bytes, uc:bytes) -> tuple[bytes, bytes]:
    '''The client-to-controller and controller-to-client keys of a session.'''
    salt = nd + nc
    return (_hkdf(key, salt, b'mxr-proxy' + ud + uc + b'd2c'),
            _hkdf(key, salt, b'mxr-proxy' + ud + uc + b'c2d'))

def seal(key:bytes, uid:bytes, counter:int, inner:bytes) -> bytes:
    '''A whole DATA datagram from uid carrying inner, one complete mx_remote
    frame. The header, sub-op and counter are the additional data.'''
    assert proxy_available(), 'mx_remote[proxy] is not installed'
    ctr = counter.to_bytes(COUNTER_SIZE, 'big')
    header = proxy_frame(uid, bytes(1 + COUNTER_SIZE + len(inner) + TAG_SIZE))[:HEADER_SIZE]
    prefix = header + bytes([ProxySubOp.DATA]) + ctr
    return prefix + ChaCha20Poly1305(key).encrypt(bytes(4) + ctr, inner, prefix)

def unseal(key:bytes, datagram:bytes) -> tuple[int, bytes]|None:
    '''The counter and inner frame of a DATA datagram, None when it fails its
    check.'''
    assert proxy_available(), 'mx_remote[proxy] is not installed'
    at = HEADER_SIZE + 1 + COUNTER_SIZE
    if (len(datagram) < (at + TAG_SIZE)):
        return None
    ctr = datagram[HEADER_SIZE + 1:at]
    try:
        inner = ChaCha20Poly1305(key).decrypt(bytes(4) + ctr, datagram[at:], datagram[:at])
    except Exception:
        return None
    return int.from_bytes(ctr, 'big'), inner

class ReplayWindow:
    '''The counters taken in a direction: each once, and none older than
    REPLAY_WINDOW behind the highest.'''
    def __init__(self) -> None:
        self.highest = 0
        self._seen = 0      # bit n: highest - n was taken

    def accept(self, counter:int) -> bool:
        if (counter < 1):
            return False
        if (counter > self.highest):
            shift = counter - self.highest
            self._seen = ((self._seen << shift) | 1) & ((1 << REPLAY_WINDOW) - 1)
            self.highest = counter
            return True
        back = self.highest - counter
        if (back >= REPLAY_WINDOW) or (self._seen & (1 << back)):
            return False
        self._seen |= (1 << back)
        return True

def _proxy_uid(raw:MxrDeviceUid|bytes|str) -> MxrDeviceUid:
    if isinstance(raw, str) and ('.' not in raw):
        # Exactly 32 hex digits, around which a line read from a file may
        # leave whitespace. bytes.fromhex() refuses anything but hex and
        # spaces; the length refuses the spaces, and a longer uid.
        text = raw.strip()
        if (len(text) != 32):
            raise ValueError(f'a proxy uid is 32 hex digits or the dotted form, not {raw!r}')
        raw = bytes.fromhex(text)
    try:
        uid = raw if isinstance(raw, MxrDeviceUid) else MxrDeviceUid(raw)
    except Exception as e:
        raise ValueError(f'invalid proxy uid {raw!r}: {e}') from None
    if uid.empty:
        raise ValueError("a controller's proxy uid is required")
    return uid

@dataclass(frozen=True)
class ProxyConfig:
    '''How to reach a controller's driver proxy: Remote(proxy=ProxyConfig(...)).

    controller is its uplink address, as on_proxy_found reported it or as
    configured. uplink_uid is the uid it announces there, which this client
    pins: only frames under it are taken. It is a dedicated controller's
    uplink uid, or a OneIP mesh controller's own uid; an MxrDeviceUid, 16
    bytes, or 32 hex characters as a dedicated controller keeps it in
    /data/uplink-uid.

    key_pair is this client's ProxyKeyPair, or its private key as 32 bytes or
    64 hex characters. controller_key is the controller's public key Pc, as
    32 bytes or 64 hex characters, which this client pins: a controller
    answering with another is never taken. Given, it is the one the user
    accepted, as on_proxy_found reported it or as ProxyLink.controller_key
    held it after an earlier pairing. None pins the key of the first approval
    whose proof checks out; until then ProxyLink.controller_key shows the one
    the controller's ANNOUNCE carries, for the user to compare.

    name, application, version and host are what the Drivers tab lists for a
    pairing request, in printable Latin-1 (U+0020 to U+007E and U+00A0 to
    U+00FF): name 1 to 32 characters, application and host up to 32, version
    up to 16. A controller older than Latin-1 pairing texts may refuse all but
    ASCII. port is the proxy's UDP
    port at both ends, PROXY_PORT unless testing.'''
    controller:str
    uplink_uid:MxrDeviceUid|bytes|str
    key_pair:ProxyKeyPair|bytes|str = field(repr=False)
    controller_key:bytes|str|None = None
    name:str = ''
    application:str = ''
    version:str = ''
    host:str = ''
    port:int = PROXY_PORT

    def __post_init__(self) -> None:
        if not proxy_available():
            raise ImportError("a driver proxy client needs the mx_remote[proxy] extra (cryptography)")
        pair = self.key_pair if isinstance(self.key_pair, ProxyKeyPair) else ProxyKeyPair(self.key_pair)
        object.__setattr__(self, 'key_pair', pair)
        if (self.controller_key is not None):
            object.__setattr__(self, 'controller_key', _key_bytes(self.controller_key, 'a controller public key'))
        object.__setattr__(self, 'uplink_uid', _proxy_uid(self.uplink_uid))
        for what, low, high in PAIR_FIELD_LIMITS:
            if ((error := pair_text_error(what, getattr(self, what), low, high)) is not None):
                raise ValueError(error)

    @property
    def fingerprint(self) -> str:
        '''This client's fingerprint, for the user to find on the Drivers tab.'''
        return self.key_pair.fingerprint    # type: ignore[union-attr]

    @property
    def controller_fingerprint(self) -> str|None:
        '''The pinned controller key's fingerprint, None without one.'''
        return None if (self.controller_key is None) else proxy_fingerprint(self.controller_key)  # type: ignore[arg-type]

@dataclass
class _Session:
    address:str
    d2c:bytes
    c2d:bytes
    lease:int
    heard:float
    '''When a valid DATA from the controller last arrived.'''
    since:float
    '''When the controller accepted the join.'''
    preset_heard:bool = False
    '''Whether a PRESET came in this session.'''
    sent:int = 0
    window:ReplayWindow = field(default_factory=ReplayWindow)

@dataclass
class _Join:
    address:str
    nd:bytes
    since:float
    nc:bytes|None = None
    reports:bool = True
    '''Whether its outcome is reported: a join to the controller's own
    address, or one to an address its hello came from while no session
    holds, as after the controller's address changed. One a hello starts
    while a session holds is tried quietly.'''

@dataclass
class _Pairing:
    since:float
    due:float
    '''When the next PAIR_REQUEST goes.'''
    answer:ProxyPairStatus|None = None
    '''The controller's last answer.'''
    answered:bool = False
    '''Whether any PAIR_STATUS came.'''
    stopped:bool = False
    '''No more requests go and no answer is taken: the controller speaks
    another version, or 10 minutes went without an approval.'''

class ProxyLink:
    '''A client's pairing and session with a controller's driver proxy,
    without a socket.

    send(datagram, address) puts a datagram on the wire to address:PROXY_PORT
    and returns the bytes written. deliver(frame, address) hands on a mesh
    frame the controller relayed. report(status, lease) tells how the join
    stands, paired(status) how pairing does, and joined() follows every join.
    previewed(key) hands on every PREVIEW_KEY, answered(result) every
    PRESET_RESULT, and preset_changed() follows every change of mesh_preset,
    aes67_outputs or preset_supported.

    It joins first. A controller holding no pairing for it answers
    NOT_PAIRED, and it then pairs, then joins.'''

    def __init__(self, config:ProxyConfig, own_uid:bytes, send:Callable[[bytes, str], int],
                 deliver:Callable[[bytes, str], None], report:Callable[[ProxyStatus, int|None], None],
                 joined:Callable[[], None], paired:Callable[[ProxyPairStatus], None]|None=None,
                 previewed:Callable[[ProxyPreviewKey], None]|None=None,
                 answered:Callable[[ProxyPresetResult], None]|None=None,
                 preset_changed:Callable[[], None]|None=None) -> None:
        self.uplink_uid:MxrDeviceUid = config.uplink_uid  # type: ignore[assignment]
        self._uc = self.uplink_uid.byte_value
        self._ud = bytes(own_uid)
        if (self._ud == self._uc):
            raise ValueError("this client's uid is the controller's proxy uid")
        key_pair:ProxyKeyPair = config.key_pair   # type: ignore[assignment]
        self._key_pair = key_pair
        self._pinned:bytes|None = config.controller_key     # type: ignore[assignment]
        self._announced:bytes|None = None
        self._key = None if (self._pinned is None) else pair_key(key_pair, self._pinned, self._ud, self._uc)
        self._request = proxy_frame(self._ud, pair_request_payload(key_pair.public, config.name, config.application,
                                                                    config.version, config.host))
        self._send = send
        self._deliver = deliver
        self._report = report
        self._paired = paired or (lambda status: None)
        self._previewed = previewed or (lambda key: None)
        self._answered = answered or (lambda result: None)
        self._preset_changed = preset_changed or (lambda: None)
        self._joined = joined
        self.address = config.controller
        '''The controller's uplink address, which every frame goes to.'''
        self.status:ProxyStatus|None = None
        '''The last join status reported, None before the first.'''
        self.pair_status:ProxyPairStatus|None = None
        '''The last pairing status reported, None before the first of the
        current pairing.'''
        self.fingerprint = key_pair.fingerprint
        '''This client's fingerprint.'''
        self.mesh_uid:MxrDeviceUid|None = None
        '''The controller's uid on its mesh, from INFO, None until it came.'''
        self.mesh_preset:OneIPMeshPreset|None = None
        '''The mesh's network preset, from the controller's last PRESET, None
        until one came or while preset_supported is False.'''
        self.aes67_outputs:tuple[ProxyAes67Output, ...] = ()
        '''The outputs the controller marked for AES67 export, lowest bay
        first, from its last PRESET.'''
        self.preset_supported:bool|None = None
        '''Whether the controller has the mesh preset: True once a PRESET came,
        False after a session went PROXY_PRESET_WAIT seconds without one, None
        before either.'''
        self.name:str|None = None
        self.serial:str|None = None
        self.version:str|None = None
        self._session:_Session|None = None
        self._join:_Join|None = None
        self._pairing:_Pairing|None = None
        self._retry:dict[str, tuple[float, float]] = {}
        self._warned:ProxyStatus|None = None

    @property
    def joined(self) -> bool:
        return (self._session is not None)

    @property
    def pinned(self) -> bool:
        '''Whether a controller key is pinned: given in ProxyConfig, or taken
        from an approval.'''
        return (self._pinned is not None)

    @property
    def controller_key(self) -> bytes|None:
        '''Pc: the pinned controller public key, which the application keeps
        for ProxyConfig.controller_key once pairing pinned it; else the one the
        controller's last ANNOUNCE carried, to show; None before either.'''
        return self._pinned if (self._pinned is not None) else self._announced

    @property
    def controller_fingerprint(self) -> str|None:
        '''The fingerprint of controller_key, None without one.'''
        key = self.controller_key
        return None if (key is None) else proxy_fingerprint(key)

    @property
    def pairing(self) -> bool:
        '''Whether it asks the controller to pair, as it does after a
        NOT_PAIRED until approved, refused for its version, or 10 minutes
        on.'''
        return (self._pairing is not None) and not self._pairing.stopped

    def pair(self, now:float) -> bool:
        '''Ask the controller to pair again, for another 10 minutes, after
        pairing stopped. Refused, returning False, while joined or still
        asking.'''
        if (self._session is not None) or self.pairing:
            return False
        self._start_pairing(now)
        return True

    @property
    def lease(self) -> int|None:
        return None if (self._session is None) else self._session.lease

    # ---- sending

    def transmit(self, inner:bytes) -> int:
        '''Seal inner, a whole mx_remote frame, into DATA to the controller,
        returning len(inner) when it was written whole, 0 when not joined, when
        its payload exceeds RELAY_PAYLOAD_MAX, or when it was not.'''
        s = self._session
        if (s is None):
            return 0
        if ((len(inner) - _MXR_HEADER_LEN) > RELAY_PAYLOAD_MAX):
            _LOGGER.warning(f"not sending a {len(inner) - _MXR_HEADER_LEN}-byte payload: the controller relays "
                            f"at most {RELAY_PAYLOAD_MAX} bytes")
            return 0
        s.sent += 1
        datagram = seal(s.d2c, self._ud, s.sent, inner)
        return len(inner) if (self._send(datagram, s.address) == len(datagram)) else 0

    def preview_open(self, unit:MxrDeviceUid|bytes, port:int) -> bool:
        '''Ask for unit's live preview (PREVIEW_OPEN): relayed to port on this
        client, or the key alone with port 0. The controller answers with
        PREVIEW_KEY, and relays until 15 s after the last ask. False when it
        did not go.'''
        return self.transmit(proxy_frame(self._ud, preview_open_payload(MxrDeviceUid(unit).byte_value, port))) > 0

    def preview_close(self, unit:MxrDeviceUid|bytes) -> bool:
        '''Stop the relay of unit's live preview at once (PREVIEW_CLOSE).'''
        return self.transmit(proxy_frame(self._ud, preview_close_payload(MxrDeviceUid(unit).byte_value))) > 0

    def set_preset(self, preset:OneIPMeshPreset|int) -> bool:
        '''Ask the controller to switch the mesh to preset (PRESET_SET). It
        answers with PRESET_RESULT, and with PRESET once the preset changed.
        False when it did not go.'''
        return self.transmit(proxy_frame(self._ud, preset_set_payload(int(preset)))) > 0

    def _take_preset(self, report:ProxyMeshPreset|None, supported:bool) -> None:
        '''Hold the controller's PRESET, or None for a controller without
        one, reporting a change.'''
        preset = None if (report is None) else report.preset
        outputs = () if (report is None) else report.outputs
        if (preset, outputs, supported) == (self.mesh_preset, self.aes67_outputs, self.preset_supported):
            return
        self.mesh_preset, self.aes67_outputs, self.preset_supported = preset, outputs, supported
        self._preset_changed()

    def leave(self) -> None:
        '''End the session, telling the controller, and stop pairing.'''
        if (self._session is not None):
            self.transmit(proxy_frame(self._ud, leave_payload()))
            self._session = None
        self._join = None
        self._pairing = None

    # ---- pairing

    def _start_pairing(self, now:float) -> None:
        self._join = None
        self._session = None
        self._pairing = _Pairing(since=now, due=now)
        self.pair_status = None
        self._ask(now)

    def _ask(self, now:float) -> None:
        '''Send PAIR_REQUEST when due, and set when the next is.'''
        p = self._pairing
        if (p is None) or (now < p.due):
            return
        self._send(self._request, self.address)
        p.due = now + (PAIR_SLOW_INTERVAL if (p.answer in _SLOW_ANSWERS) else PAIR_INTERVAL)

    def _set_pair_status(self, status:ProxyPairStatus) -> None:
        self.pair_status = status
        self._paired(status)

    def _on_pair_status(self, p:bytes, address:str, now:float) -> None:
        pairing = self._pairing
        if (pairing is None) or pairing.stopped or (address != self.address) or (len(p) < 2):
            return
        pairing.answered = True
        status = p[1]
        if (status == ProxyPairStatus.APPROVED):
            if (len(p) != (2 + PUBLIC_KEY_SIZE + PROOF_SIZE)):
                return
            pc = bytes(p[2:2 + PUBLIC_KEY_SIZE])
            key = self._key
            if (self._pinned is not None):
                if not hmac.compare_digest(pc, self._pinned):
                    self._warn(ProxyStatus.KEY_MISMATCH)
                    return
            else:
                try:
                    key = pair_key(self._key_pair, pc, self._ud, self._uc)
                except ValueError:
                    return
            assert (key is not None)
            if not hmac.compare_digest(p[2 + PUBLIC_KEY_SIZE:2 + PUBLIC_KEY_SIZE + PROOF_SIZE],
                                       paired_proof(key, self._ud, self._uc)):
                # Unproven: nothing a host posing as the controller sends
                # moves this client.
                return
            self._pinned, self._key = pc, key
            self._pairing = None
            self._set_pair_status(ProxyPairStatus.APPROVED)
            self._begin(address, now, reports=True)
            return
        if (status not in ProxyPairStatus._value2member_map_):
            return
        code = ProxyPairStatus(status)
        if (code == ProxyPairStatus.UNKNOWN_VERSION):
            # Asking again changes nothing.
            pairing.stopped = True
        elif (code in _SLOW_ANSWERS):
            pairing.due = max(pairing.due, now + PAIR_SLOW_INTERVAL)
        else:
            pairing.due = min(pairing.due, now + PAIR_INTERVAL)
        if (code != pairing.answer):
            pairing.answer = code
            self._set_pair_status(code)

    # ---- joining

    def _begin(self, address:str, now:float, reports:bool) -> None:
        nd = secrets.token_bytes(NONCE_SIZE)
        self._join = _Join(address=address, nd=nd, since=now, reports=reports)
        self._send(proxy_frame(self._ud, join_payload(nd)), address)

    def _backoff(self, address:str, now:float) -> None:
        delay = self._retry.get(address, (0.0, BACKOFF_MIN))[1]
        self._retry[address] = (now + delay, min(delay * 2, BACKOFF_MAX))

    def _may_join(self, address:str, now:float) -> bool:
        return (now >= self._retry.get(address, (0.0, BACKOFF_MIN))[0])

    def _fail(self, join:_Join, status:ProxyStatus, now:float) -> None:
        self._join = None
        self._backoff(join.address, now)
        if (status == ProxyStatus.FULL):
            at, delay = self._retry[join.address]
            self._retry[join.address] = (max(at, now + FULL_RETRY), delay)
        if join.reports:
            self._set_status(status, None)

    def _set_status(self, status:ProxyStatus, lease:int|None) -> None:
        self.status = status
        self._report(status, lease)

    def _warn(self, status:ProxyStatus) -> None:
        '''Report what an unauthenticated frame says of the controller, once
        until an ANNOUNCE with the pinned key comes; it changes nothing else.'''
        if (self._warned != status):
            self._warned = status
            self._report(status, None)

    def tick(self, now:float) -> None:
        '''Ask to pair when due, or time out a join, expire the lease, and
        start a join that is due.'''
        p = self._pairing
        if (p is not None):
            if not p.stopped and ((now - p.since) >= PAIR_PERIOD):
                p.stopped = True
                self._set_pair_status(ProxyPairStatus.EXPIRED)
            elif not p.stopped and not p.answered and ((now - p.since) >= PAIR_ANSWER_TIMEOUT):
                p.answered = True       # so that it is reported once
                self._set_pair_status(ProxyPairStatus.NO_ANSWER)
            if not p.stopped:
                self._ask(now)
            return
        if (self._key is None):
            # Nothing to join with before an approval pinned a key.
            self._start_pairing(now)
            return
        if (self._join is not None) and ((now - self._join.since) >= JOIN_TIMEOUT):
            self._fail(self._join, ProxyStatus.NO_ANSWER, now)
        s = self._session
        if (s is not None) and not s.preset_heard and ((now - s.since) >= PROXY_PRESET_WAIT):
            self._take_preset(None, False)
        if (s is not None) and ((now - s.heard) >= s.lease):
            self._end(ProxyStatus.LEASE_EXPIRED, now)
        if (self._session is None) and (self._join is None) and self._may_join(self.address, now):
            self._begin(self.address, now, reports=True)

    # ---- receiving

    def _header(self, data:bytes) -> tuple[MxrDeviceUid, int, bytes]|None:
        '''The sender, opcode and payload of a whole mx_remote datagram.'''
        if (len(data) < HEADER_SIZE) or (data[0:2] != b'P8'):
            return None
        opcode, length = struct.unpack_from('<HH', data, 20)
        if (len(data) != (HEADER_SIZE + length)):
            return None
        return MxrDeviceUid(data[4:20]), opcode, data[HEADER_SIZE:]

    def on_datagram(self, data:bytes, address:str, now:float) -> None:
        '''A datagram to PROXY_PORT from address: the controller's PROXY
        frames, under its proxy uid. Anything else is dropped.'''
        parsed = self._header(data)
        if (parsed is None) or (parsed[0] != self.uplink_uid) or (parsed[1] != PROXY_OPCODE) or (len(parsed[2]) < 1):
            return
        p = parsed[2]
        op = p[0]
        if (op == ProxySubOp.CHALLENGE):
            self._on_challenge(p, address)
        elif (op == ProxySubOp.RESULT):
            self._on_result(p, address, now)
        elif (op == ProxySubOp.DATA):
            self._on_data(data, address, now)
        elif (op == ProxySubOp.PAIR_STATUS):
            self._on_pair_status(p, address, now)

    def _on_challenge(self, p:bytes, address:str) -> None:
        j = self._join
        if (j is None) or (j.address != address) or (j.nc is not None) or (len(p) < (1 + 2 * NONCE_SIZE)):
            return
        if not hmac.compare_digest(p[1:1 + NONCE_SIZE], j.nd):
            return
        j.nc = p[1 + NONCE_SIZE:1 + 2 * NONCE_SIZE]
        self._send(proxy_frame(self._ud, proof_payload(j.nd, j.nc, driver_proof(self._key, j.nd, j.nc,
                                                                                self._ud, self._uc))), address)

    def _on_result(self, p:bytes, address:str, now:float) -> None:
        if (len(p) < 4):
            return
        status, lease = p[1], int.from_bytes(p[2:4], 'big')
        j = self._join
        if (status == ProxyStatus.JOINED):
            if (j is None) or (j.address != address) or (j.nc is None) \
                    or (len(p) < (4 + 2 * NONCE_SIZE + PROOF_SIZE)):
                return
            nd, nc = p[4:4 + NONCE_SIZE], p[4 + NONCE_SIZE:4 + 2 * NONCE_SIZE]
            proof = p[4 + 2 * NONCE_SIZE:4 + 2 * NONCE_SIZE + PROOF_SIZE]
            if not (hmac.compare_digest(nd, j.nd) and hmac.compare_digest(nc, j.nc)
                    and hmac.compare_digest(proof, controller_proof(self._key, nd, nc, self._ud, self._uc, lease))):
                # Unproven: nothing a host posing as the controller sends moves
                # this client.
                return
            d2c, c2d = session_keys(self._key, nd, nc, self._ud, self._uc)
            self._session = _Session(address=address, d2c=d2c, c2d=c2d, lease=lease, heard=now, since=now)
            self._join = None
            self._retry.pop(address, None)
            self.address = address
            self._set_status(ProxyStatus.JOINED, lease)
            self._joined()
            return
        code = ProxyStatus(status) if (status in ProxyStatus._value2member_map_) else ProxyStatus.NOT_JOINED
        s = self._session
        if (code == ProxyStatus.NOT_PAIRED) and (((j is not None) and (j.address == address) and j.reports)
                                                 or ((s is not None) and (s.address == address))):
            # No pairing for this client, or a revoked one: pair again with
            # the same key pair. A controller still holding the pairing
            # approves at once, so a forged one costs a round trip.
            # Pairing starts before NOT_PAIRED is reported, so that the report
            # finds it under way.
            self.address = address
            self._start_pairing(now)
            self._set_status(code, None)
            return
        if (j is not None) and (j.address == address):
            self._fail(j, code, now)
            return
        if (s is not None) and (s.address == address):
            # The controller holds no session for this client, as after its
            # restart, or will not keep it. Unproven, so at worst a forged one
            # costs a join.
            self._end(code, now)

    def _end(self, status:ProxyStatus, now:float) -> None:
        '''End the session, reporting why, and join again at once unless the
        address is backing off; tick() joins once it no longer is.'''
        self._session = None
        self._set_status(status, None)
        if (self._join is None) and self._may_join(self.address, now):
            self._begin(self.address, now, reports=True)

    def _on_data(self, datagram:bytes, address:str, now:float) -> None:
        s = self._session
        if (s is None) or (s.address != address):
            return
        opened = unseal(s.c2d, datagram)
        if (opened is None) or not s.window.accept(opened[0]):
            return
        s.heard = now
        inner = opened[1]
        parsed = self._header(inner)
        if (parsed is None):
            return
        if (parsed[1] != PROXY_OPCODE):
            self._deliver(inner, address)
            return
        # PROXY inside DATA: INFO, PREVIEW_KEY, PRESET_RESULT, PRESET and LEAVE
        # from the controller, nothing else.
        if (parsed[0] != self.uplink_uid) or (len(parsed[2]) < 1):
            return
        p = parsed[2]
        if (p[0] == ProxySubOp.INFO) and (len(p) >= 2 + 16) and (p[1] == PROXY_VERSION):
            self.mesh_uid = MxrDeviceUid(p[2:18])
        elif (p[0] == ProxySubOp.PREVIEW_KEY) and ((key := ProxyPreviewKey.parse(p)) is not None):
            self._previewed(key)
        elif (p[0] == ProxySubOp.PRESET_RESULT) and ((result := ProxyPresetResult.parse(p)) is not None):
            self._answered(result)
        elif (p[0] == ProxySubOp.PRESET) and ((report := ProxyMeshPreset.parse(p)) is not None):
            s.preset_heard = True
            self._take_preset(report, True)
        elif (p[0] == ProxySubOp.LEAVE):
            self._end(ProxyStatus.LEFT, now)

    def on_passive(self, data:bytes, address:str, now:float) -> None:
        '''A datagram heard on a mesh endpoint, under the pinned uid: the
        controller's uplink hello and its ANNOUNCE.

        The hello names the controller. One from another address starts a
        join there, which replaces the session only once the controller
        proved the pairing key at that address; while pairing, the requests
        follow it. An ANNOUNCE of another version, or carrying another public
        key, is reported, and changes nothing.'''
        parsed = self._header(data)
        if (parsed is None) or (parsed[0] != self.uplink_uid):
            return
        p = parsed[2]
        if (parsed[1] == PROXY_OPCODE):
            if (len(p) >= 2) and (p[0] == ProxySubOp.ANNOUNCE) and (address == self.address):
                self._on_announce(p)
            return
        if (parsed[1] != 0x00):
            return
        if (len(p) >= 50):
            def text(at:int) -> str:
                return wire_text(p[at:at + 16])
            self.name, self.serial, self.version = text(2), text(18), text(34)
        if (address == self.address):
            return
        if (self._pairing is not None):
            self.address = address
        elif (self._key is not None) and (self._join is None) and self._may_join(address, now):
            self._begin(address, now, reports=not self.joined)

    def _on_announce(self, p:bytes) -> None:
        if (p[1] != PROXY_VERSION):
            self._warn(ProxyStatus.CONTROLLER_TOO_OLD)
        elif (len(p) < (2 + PUBLIC_KEY_SIZE)):
            return
        elif (self._pinned is None):
            self._announced = bytes(p[2:2 + PUBLIC_KEY_SIZE])
            self._warned = None
        elif not hmac.compare_digest(p[2:2 + PUBLIC_KEY_SIZE], self._pinned):
            self._warn(ProxyStatus.KEY_MISMATCH)
        else:
            self._warned = None

class _ProxySocket(asyncio.DatagramProtocol):
    '''The socket on PROXY_PORT that every ProxyConnection in this process
    shares. A controller sends everything to its client's PROXY_PORT, and the
    kernel hands each unicast datagram to just one of the sockets bound there,
    so a socket per connection would lose another controller's answers. Each
    datagram goes to every connection; each link takes only its own
    controller's.

    For the same reason all of them bind one local address: a socket on a
    specific address and one on 0.0.0.0 would split the datagrams again.'''
    def __init__(self, key:tuple[str, int]) -> None:
        self.key = key
        self.owners:list['ProxyConnection'] = []
        self.transport:asyncio.DatagramTransport|None = None
        self.ready = asyncio.Event()
        '''Set once the bind succeeded or failed; transport says which.'''

    def connection_made(self, transport:asyncio.BaseTransport) -> None:
        self.transport = transport     # type: ignore[assignment]

    def datagram_received(self, data:bytes, addr:tuple[str, int]) -> None:
        for owner in list(self.owners):
            owner.on_proxy_datagram(data, addr)

    @staticmethod
    async def acquire(owner:'ProxyConnection', key:tuple[str, int]) -> '_ProxySocket':
        '''The shared socket on key's port, bound to key's address on first
        use. Refused for another address while the socket is open.'''
        shared = _SHARED.get(key[1])
        if (shared is not None) and (shared.key != key):
            raise OSError(f'the driver proxy socket on port {key[1]} is bound to {shared.key[0]}, '
                          f'not {key[0]}: every proxy client in a process uses one local address')
        if (shared is None):
            shared = _SHARED[key[1]] = _ProxySocket(key)
            try:
                await asyncio.get_running_loop().create_datagram_endpoint(lambda: shared, local_addr=key,
                                                                          reuse_port=True)
            except Exception:
                del _SHARED[key[1]]
                raise
            finally:
                shared.ready.set()
        else:
            await shared.ready.wait()
            if (shared.transport is None):
                raise OSError(f'the driver proxy socket on {key[0]}:{key[1]} failed to open')
        shared.owners.append(owner)
        return shared

    def release(self, owner:'ProxyConnection') -> None:
        '''Drop owner, closing the socket after the last.'''
        if owner in self.owners:
            self.owners.remove(owner)
        if not self.owners:
            if (_SHARED.get(self.key[1]) is self):
                del _SHARED[self.key[1]]
            if (self.transport is not None):
                self.transport.close()

_SHARED:dict[int, _ProxySocket] = {}
'''The shared proxy socket of each local port.'''

class ProxyConnection:
    '''The transport of a client joined to a controller's driver proxy, in
    place of ConnectionAsync: every frame goes sealed to the controller, and
    every frame taken came from it.

    The mesh endpoints are opened to listen only, for the controller's uplink
    hello; nothing is sent there.'''

    def __init__(self, callbacks:'ProxyCallbacks', config:ProxyConfig, local_ip:str|None,
                 clock:Callable[[], float]|None=None) -> None:
        from .ConnectionAsync import _Endpoint
        import time
        self._callbacks = callbacks
        self._config = config
        self._local_ip = local_ip
        self._port = config.port
        self._clock = clock or time.time
        self._socket:_ProxySocket|None = None
        self._listen = [_Endpoint(self, MX_MCAST_UDP_IP, MX_MCAST_UDP_PORT, self.local_ip, Endpoints.MULTICAST),  # type: ignore[arg-type]
                        _Endpoint(self, '255.255.255.255', MX_BCAST_UDP_PORT, self.local_ip, Endpoints.BROADCAST)]  # type: ignore[arg-type]
        self.link:ProxyLink|None = None
        self._closed = True

    @property
    def local_ip(self) -> str|None:
        if not self._local_ip:
            from ..Interface import mxr_valid_addresses
            addresses = mxr_valid_addresses()
            self._local_ip = addresses[0] if addresses else None
        return self._local_ip

    @property
    def is_dual(self) -> bool:
        return False

    @property
    def is_open(self) -> bool:
        return not self._closed

    def reach(self) -> list[tuple[str|None, int]]:
        return []

    async def start_srv(self) -> None:
        '''Open the proxy socket and the listen on the mesh endpoints, then
        start joining, which pairs first where the controller asks.'''
        from .ConnectionAsync import arrival_for
        try:
            self._socket = await _ProxySocket.acquire(self, (self._local_ip or '0.0.0.0', self._port))
            arrival = arrival_for(self._local_ip)
            for endpoint in self._listen:
                endpoint.arrival = arrival
                await endpoint.start()
        except Exception as e:
            _LOGGER.warning(f"failed to start the driver proxy client: {e}")
            self.close()
            raise
        uid = self._callbacks.uid_raw
        assert (uid is not None)
        self.link = ProxyLink(self._config, bytes(uid), self._send, self._deliver,
                              self._callbacks.on_proxy_status, self._callbacks.on_proxy_joined,
                              self._callbacks.on_proxy_pair_status, self._callbacks.on_proxy_preview_key,
                              self._callbacks.on_proxy_preset_result, self._callbacks.on_proxy_preset_changed)
        self._closed = False
        self.link.tick(self._clock())
        self._callbacks.on_connection_made()

    def _send(self, datagram:bytes, address:str) -> int:
        if (self._socket is None) or (self._socket.transport is None):
            return 0
        self._socket.transport.sendto(datagram, (address, self._port))
        return len(datagram)

    def _deliver(self, frame:bytes, address:str) -> None:
        self._callbacks.on_datagram_received(frame, (address, self._port), None)

    def on_proxy_datagram(self, data:bytes, addr:tuple[str, int]) -> None:
        if (self.link is not None):
            self.link.on_datagram(data, addr[0], self._clock())

    def _received(self, data:bytes, addr:tuple[str, int], path:Endpoints) -> None:
        '''A datagram on a mesh endpoint, which only the link reads.'''
        if (self.link is not None):
            self.link.on_passive(data, addr[0], self._clock())

    def tick(self) -> None:
        if (self.link is not None) and not self._closed:
            self.link.tick(self._clock())

    def pair(self) -> bool:
        '''ProxyLink.pair() on this connection's clock; False while closed.'''
        if (self.link is None) or self._closed:
            return False
        return self.link.pair(self._clock())

    def transmit(self, data:bytes, endpoints:Endpoints=Endpoints.MULTICAST) -> int:
        '''Seal a frame to the controller, returning len(data) when it went,
        0 while not joined, which a closed connection is not.'''
        if (self.link is None):
            return 0
        return self.link.transmit(data)

    def close(self) -> None:
        '''Leave the session and close every socket.'''
        if (self.link is not None) and not self._closed:
            self.link.leave()
        for endpoint in self._listen:
            endpoint.close()
        if (self._socket is not None):
            self._socket.release(self)
        self._socket = None
        self._closed = True

class ProxyCallbacks:
    '''What ProxyConnection needs of its owner, a Remote.'''
    uid_raw:bytes|None
    def on_connection_made(self) -> None: ...
    def on_datagram_received(self, data:bytes, addr:tuple[str, int], path:Endpoints|None=None) -> None: ...
    def on_proxy_status(self, status:ProxyStatus, lease:int|None) -> None: ...
    def on_proxy_joined(self) -> None: ...
    def on_proxy_pair_status(self, status:ProxyPairStatus) -> None: ...
    def on_proxy_preview_key(self, key:ProxyPreviewKey) -> None: ...
    def on_proxy_preset_result(self, result:ProxyPresetResult) -> None: ...
    def on_proxy_preset_changed(self) -> None: ...
