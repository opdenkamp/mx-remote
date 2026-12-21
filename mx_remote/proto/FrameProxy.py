######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''PROXY (0x59): a OneIP controller's driver proxy.

A controller relays its mesh to the clients on its uplink, by unicast on
PROXY_PORT, so that no mx_remote multicast or broadcast reaches the uplink. On
the uplink it sends a reduced hello under its proxy uid and, while the proxy
is on, ANNOUNCE under that uid every 10 s. A client pairs once, which the user
approves on the controller, then joins with the pairing key, after which every
frame between the two goes sealed in DATA.

The layout is driver-proxy.md's, version 2, version 3 for the three PREVIEW
sub-ops and version 4 for the three PRESET sub-ops, which a dedicated
controller and a OneIP mesh controller both run: units drop the opcode
unread. After the sub-op
byte, every integer is big endian, unlike the rest of mx_remote.

    ANNOUNCE      0, version, Pc[32]
    JOIN          1, version, Nd[16]
    CHALLENGE     2, Nd[16], Nc[16]
    PROOF         3, Nd[16], Nc[16], proof[32]
    RESULT        4, status, lease u16; status 0 adds Nd[16], Nc[16], proof[32]
    LEAVE         5                              (inside DATA only)
    DATA          6, counter u64, ciphertext, tag[16]
    INFO          7, version, mesh uid[16]       (inside DATA only)
    PAIR_REQUEST  8, version, Pd[32], then name, application, version and
                  host, each a u8 byte count and Latin-1
    PAIR_STATUS   9, status; status 0 adds Pc[32], proof[32]
    PREVIEW_OPEN  10, version, unit uid[16], port u16  (inside DATA only)
    PREVIEW_KEY   11, version, unit uid[16], status, relayed, group[4],
                  group port u16; status 0 adds key id[8], key generator[16],
                  key version u32, IV[8], full id, stream key[16]
                                                 (inside DATA only)
    PREVIEW_CLOSE 12, version, unit uid[16]      (inside DATA only)
    PRESET_SET    13, version, preset            (inside DATA only)
    PRESET_RESULT 14, version, preset asked, status  (inside DATA only)
    PRESET        15, version, preset, count, then count outputs of unit
                  uid[16], bay u16, state        (inside DATA only)
'''

from __future__ import annotations
from dataclasses import dataclass
from functools import cached_property
import socket
import struct
from .FrameBase import FrameBase
from .Text import printable_latin1
from .Constants import (PROXY_OPCODE, PROXY_PRESET_VERSION, PROXY_PREVIEW_VERSION, PROXY_VERSION, MXR_OPCODE_VERSIONS,
						OneIPMeshPreset, ProxyAes67OutputState, ProxyPresetStatus, ProxyPreviewStatus, ProxySubOp,
						decode_enum)
from ..Uid import MxrDeviceUid

NONCE_SIZE = 16
PROOF_SIZE = 32
TAG_SIZE = 16
COUNTER_SIZE = 8
HEADER_SIZE = 24
PUBLIC_KEY_SIZE = 32
PAIR_FIELD_LIMITS = (('name', 1, 32), ('application', 0, 32), ('version', 0, 16), ('host', 0, 32))
'''Each PAIR_REQUEST text field, with its fewest and most characters.'''

def proxy_frame(uid:bytes, payload:bytes) -> bytes:
	'''A whole PROXY datagram from uid carrying payload, its sub-op first.'''
	return bytes([0x50, 0x38, MXR_OPCODE_VERSIONS[PROXY_OPCODE], 0]) + bytes(uid) \
		+ struct.pack('<HH', PROXY_OPCODE, len(payload)) + payload

def join_payload(nd:bytes) -> bytes:
	return bytes([ProxySubOp.JOIN, PROXY_VERSION]) + nd

def proof_payload(nd:bytes, nc:bytes, proof:bytes) -> bytes:
	return bytes([ProxySubOp.PROOF]) + nd + nc + proof

def leave_payload() -> bytes:
	return bytes([ProxySubOp.LEAVE])

def info_payload(mesh_uid:bytes) -> bytes:
	return bytes([ProxySubOp.INFO, PROXY_VERSION]) + mesh_uid

def announce_payload(controller_public:bytes) -> bytes:
	return bytes([ProxySubOp.ANNOUNCE, PROXY_VERSION]) + controller_public

def pair_text_error(what:str, text:str, low:int, high:int) -> str|None:
	'''Why text cannot be the PAIR_REQUEST field what, None when it can: a
	controller refuses a length outside low to high characters, and any
	character outside printable Latin-1, U+0020 to U+007E and U+00A0 to
	U+00FF. A controller older than Latin-1 pairing texts may refuse all but
	ASCII.'''
	if not (low <= len(text) <= high):
		return f'a driver {what} is {low} to {high} characters, not {len(text)}'
	if not all(printable_latin1(c) for c in text):
		return f'a driver {what} is printable Latin-1'
	return None

def pair_request_payload(driver_public:bytes, name:str, application:str, version:str, host:str) -> bytes:
	'''PAIR_REQUEST: the driver's public key and the four fields its Drivers
	tab entry shows. Raises ValueError for a field a controller refuses.'''
	out = bytes([ProxySubOp.PAIR_REQUEST, PROXY_VERSION]) + driver_public
	for (what, low, high), text in zip(PAIR_FIELD_LIMITS, (name, application, version, host)):
		if ((error := pair_text_error(what, text, low, high)) is not None):
			raise ValueError(error)
		out += bytes([len(text)]) + text.encode('latin-1')
	return out

def pair_status_payload(status:int, controller_public:bytes=b'', proof:bytes=b'') -> bytes:
	return bytes([ProxySubOp.PAIR_STATUS, status]) + controller_public + proof

def preview_open_payload(unit:bytes, port:int) -> bytes:
	'''PREVIEW_OPEN for unit's preview, relayed to port, or the key alone with
	port 0.'''
	return bytes([ProxySubOp.PREVIEW_OPEN, PROXY_PREVIEW_VERSION]) + bytes(unit) + struct.pack('>H', port)

def preview_close_payload(unit:bytes) -> bytes:
	return bytes([ProxySubOp.PREVIEW_CLOSE, PROXY_PREVIEW_VERSION]) + bytes(unit)

PREVIEW_KEY_SIZE = 26
'''PREVIEW_KEY up to and including the group port: what every status carries.'''
PREVIEW_STREAM_SIZE = 53
'''What follows in PREVIEW_KEY with ENCRYPTED: key id 8, key generator 16, key
version 4, IV 8, full id 1, stream key 16.'''

@dataclass(frozen=True)
class ProxyPreviewKey:
	'''A controller's PREVIEW_KEY: how a unit's live preview reaches a driver,
	and its key.'''
	unit: MxrDeviceUid
	status: ProxyPreviewStatus
	relayed: bool
	'''The controller sends the unit's packets on to the port PREVIEW_OPEN
	named, unchanged and from its uplink address; else the driver joins group
	itself.'''
	group: str
	'''0.0.0.0 while the unit sends its preview to no group.'''
	group_port: int
	key_id: bytes = b''
	key_generator: bytes = b''
	key_version: int = 0
	iv: bytes = b''
	full_id: int = 0
	stream_key: bytes = b''
	'''AES-CMAC(content key, 0xAB || key generator || key version), with
	ENCRYPTED; empty otherwise. It decrypts whatever the unit sends under that
	key generator and version, which need not be the preview alone.'''

	@staticmethod
	def parse(p:bytes) -> 'ProxyPreviewKey|None':
		'''The PREVIEW_KEY payload p, None when it is not one this library
		reads: another version, an unknown status, or cut short.'''
		if (len(p) < PREVIEW_KEY_SIZE) or (p[0] != ProxySubOp.PREVIEW_KEY) or (p[1] != PROXY_PREVIEW_VERSION) \
				or (p[18] not in ProxyPreviewStatus._value2member_map_):
			return None
		status = ProxyPreviewStatus(p[18])
		head = ProxyPreviewKey(MxrDeviceUid(bytes(p[2:18])), status, bool(p[19]), socket.inet_ntoa(bytes(p[20:24])),
							   struct.unpack_from('>H', p, 24)[0])
		if (status != ProxyPreviewStatus.ENCRYPTED):
			return head
		if (len(p) < (PREVIEW_KEY_SIZE + PREVIEW_STREAM_SIZE)):
			return None
		s = bytes(p[PREVIEW_KEY_SIZE:PREVIEW_KEY_SIZE + PREVIEW_STREAM_SIZE])
		return ProxyPreviewKey(head.unit, status, head.relayed, head.group, head.group_port, key_id=s[0:8],
							   key_generator=s[8:24], key_version=struct.unpack_from('>I', s, 24)[0], iv=s[28:36],
							   full_id=s[36], stream_key=s[37:53])

	def payload(self) -> bytes:
		'''As the controller sends it.'''
		p = bytes([ProxySubOp.PREVIEW_KEY, PROXY_PREVIEW_VERSION]) + self.unit.byte_value \
			+ bytes([self.status, int(self.relayed)]) + socket.inet_aton(self.group) + struct.pack('>H', self.group_port)
		if (self.status == ProxyPreviewStatus.ENCRYPTED):
			p += self.key_id + self.key_generator + struct.pack('>I', self.key_version) + self.iv \
				+ bytes([self.full_id]) + self.stream_key
		return p

def preset_set_payload(preset:int) -> bytes:
	return bytes([ProxySubOp.PRESET_SET, PROXY_PRESET_VERSION, preset])

@dataclass(frozen=True)
class ProxyPresetResult:
	'''A controller's PRESET_RESULT: its answer to a PRESET_SET.'''
	preset: int
	'''The preset number PRESET_SET asked for.'''
	status: ProxyPresetStatus

	@staticmethod
	def parse(p:bytes) -> 'ProxyPresetResult|None':
		'''The PRESET_RESULT payload p, None when it is not one this library
		reads: another version, or cut short.'''
		if (len(p) < 4) or (p[0] != ProxySubOp.PRESET_RESULT) or (p[1] != PROXY_PRESET_VERSION):
			return None
		return ProxyPresetResult(p[2], decode_enum(ProxyPresetStatus, p[3]))  # type: ignore[arg-type]

	def payload(self) -> bytes:
		'''As the controller sends it.'''
		return bytes([ProxySubOp.PRESET_RESULT, PROXY_PRESET_VERSION, self.preset, self.status])

PRESET_OUTPUT_SIZE = 19
'''One output in PRESET: unit uid 16, bay 2, state 1.'''

@dataclass(frozen=True)
class ProxyAes67Output:
	'''An output the controller marked for AES67 export, as PRESET reports it.'''
	unit: MxrDeviceUid
	'''The output's unit, which identifies the output: the controller's
	output table holds one output per unit.'''
	bay: int
	'''The output's place in the controller's output table, from 1: the bay
	the controller's own API names it by, not the unit's port number. 0 is
	the controller's own place, which a unit holds only when it led the mesh
	before this controller took over. It changes when the mesh's bays are
	renumbered.'''
	state: ProxyAes67OutputState

@dataclass(frozen=True)
class ProxyMeshPreset:
	'''A controller's PRESET: the mesh's network preset, and the outputs marked
	for AES67 export, lowest bay first.'''
	preset: OneIPMeshPreset
	outputs: tuple[ProxyAes67Output, ...] = ()

	@staticmethod
	def parse(p:bytes) -> 'ProxyMeshPreset|None':
		'''The PRESET payload p, None when it is not one this library reads:
		another version, or shorter than its count of outputs.'''
		if (len(p) < 4) or (p[0] != ProxySubOp.PRESET) or (p[1] != PROXY_PRESET_VERSION) \
				or (len(p) < 4 + p[3] * PRESET_OUTPUT_SIZE):
			return None
		outputs = []
		for at in range(4, 4 + p[3] * PRESET_OUTPUT_SIZE, PRESET_OUTPUT_SIZE):
			outputs.append(ProxyAes67Output(MxrDeviceUid(bytes(p[at:at + 16])), struct.unpack_from('>H', p, at + 16)[0],
											decode_enum(ProxyAes67OutputState, p[at + 18])))  # type: ignore[arg-type]
		return ProxyMeshPreset(decode_enum(OneIPMeshPreset, p[2]), tuple(outputs))  # type: ignore[arg-type]

	def payload(self) -> bytes:
		'''As the controller sends it.'''
		p = bytes([ProxySubOp.PRESET, PROXY_PRESET_VERSION, self.preset, len(self.outputs)])
		for o in self.outputs:
			p += o.unit.byte_value + struct.pack('>HB', o.bay, o.state)
		return p

class FrameProxy(FrameBase):
	'''A PROXY frame. Only ANNOUNCE is processed as a mesh frame; a client
	joined to a controller takes the others where they arrive.'''

	@cached_property
	def sub_op(self) -> ProxySubOp|None:
		return decode_enum(ProxySubOp, self.payload_u8(0))

	@cached_property
	def version(self) -> int|None:
		'''The version byte of ANNOUNCE, JOIN, INFO and PAIR_REQUEST.'''
		if self.sub_op not in (ProxySubOp.ANNOUNCE, ProxySubOp.JOIN, ProxySubOp.INFO, ProxySubOp.PAIR_REQUEST):
			return None
		return self.payload_u8(1)

	def _bytes(self, at:int, size:int) -> bytes|None:
		p = self.payload
		if (p is None) or (len(p) < (at + size)):
			return None
		return bytes(p[at:at + size])

	@cached_property
	def driver_nonce(self) -> bytes|None:
		'''Nd: in JOIN, CHALLENGE, PROOF and RESULT 0.'''
		op = self.sub_op
		if (op == ProxySubOp.JOIN):
			return self._bytes(2, NONCE_SIZE)
		if op in (ProxySubOp.CHALLENGE, ProxySubOp.PROOF):
			return self._bytes(1, NONCE_SIZE)
		if (op == ProxySubOp.RESULT) and (self.status == 0):
			return self._bytes(4, NONCE_SIZE)
		return None

	@cached_property
	def controller_nonce(self) -> bytes|None:
		'''Nc: in CHALLENGE, PROOF and RESULT 0.'''
		op = self.sub_op
		if op in (ProxySubOp.CHALLENGE, ProxySubOp.PROOF):
			return self._bytes(1 + NONCE_SIZE, NONCE_SIZE)
		if (op == ProxySubOp.RESULT) and (self.status == 0):
			return self._bytes(4 + NONCE_SIZE, NONCE_SIZE)
		return None

	@cached_property
	def proof(self) -> bytes|None:
		'''The HMAC in PROOF, and the controller's in RESULT 0 and
		PAIR_STATUS 0.'''
		op = self.sub_op
		if (op == ProxySubOp.PROOF):
			return self._bytes(1 + 2 * NONCE_SIZE, PROOF_SIZE)
		if (op == ProxySubOp.RESULT) and (self.status == 0):
			return self._bytes(4 + 2 * NONCE_SIZE, PROOF_SIZE)
		if (op == ProxySubOp.PAIR_STATUS) and (self.status == 0):
			return self._bytes(2 + PUBLIC_KEY_SIZE, PROOF_SIZE)
		return None

	@cached_property
	def status(self) -> int|None:
		'''The status byte of RESULT, as ProxyStatus numbers it, and of
		PAIR_STATUS, as ProxyPairStatus does.'''
		if (self.sub_op not in (ProxySubOp.RESULT, ProxySubOp.PAIR_STATUS)) or ((b := self._bytes(1, 1)) is None):
			return None
		return b[0]

	@cached_property
	def public_key(self) -> bytes|None:
		'''The controller's public key Pc, in ANNOUNCE of this library's
		version and in PAIR_STATUS 0; the driver's Pd, in PAIR_REQUEST.'''
		op = self.sub_op
		if (op == ProxySubOp.ANNOUNCE) and (self.version == PROXY_VERSION):
			return self._bytes(2, PUBLIC_KEY_SIZE)
		if (op == ProxySubOp.PAIR_REQUEST):
			return self._bytes(2, PUBLIC_KEY_SIZE)
		if (op == ProxySubOp.PAIR_STATUS) and (self.status == 0):
			return self._bytes(2, PUBLIC_KEY_SIZE)
		return None

	@cached_property
	def lease(self) -> int|None:
		'''The lease of RESULT, in seconds.'''
		if (self.sub_op != ProxySubOp.RESULT) or ((b := self._bytes(2, 2)) is None):
			return None
		return int.from_bytes(b, 'big')

	@cached_property
	def counter(self) -> int|None:
		'''The counter of DATA.'''
		if (self.sub_op != ProxySubOp.DATA) or ((b := self._bytes(1, COUNTER_SIZE)) is None):
			return None
		return int.from_bytes(b, 'big')

	@cached_property
	def mesh_uid(self) -> MxrDeviceUid|None:
		'''The controller's mesh uid, in INFO.'''
		if (self.sub_op != ProxySubOp.INFO) or (self.version != PROXY_VERSION):
			return None
		b = self._bytes(2, 16)
		return None if (b is None) else MxrDeviceUid(b)

	@property
	def announces(self) -> bool:
		'''Whether this is an ANNOUNCE, of any version: a controller whose
		version this library does not speak is still one, which public_key
		None then tells.'''
		return (self.sub_op == ProxySubOp.ANNOUNCE) and (self.version is not None)

	def process(self) -> None:
		'''Hand an ANNOUNCE to the registry, which marks its sender a proxy
		controller. Every other sub-op belongs to a joined client's session.'''
		if self.announces:
			self.mxr.on_mxr_update(self)

	def __str__(self) -> str:
		op = self.sub_op
		if (op is None):
			return "proxy: unknown sub-op"
		if (op == ProxySubOp.RESULT):
			return f"proxy result {self.status}, lease {self.lease}"
		if (op == ProxySubOp.DATA):
			return f"proxy data #{self.counter}"
		if (op == ProxySubOp.INFO):
			return f"proxy info, mesh uid {self.mesh_uid}"
		if (op == ProxySubOp.PAIR_STATUS):
			return f"proxy pair status {self.status}"
		return f"proxy {op.name.lower()}"
