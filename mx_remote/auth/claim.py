######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Claim codes, pairing codes and the pairing flags of PUBKEY and JOIN.

A unit's claim code comes from its secret key alone: the controller learns it
from the installer, never from the wire. A KEY locked under the claimed pair
key proves the controller was given it.

A pairing code is the short code a unit shows on its output, a new one every
minute. It never reaches a key directly: CPace turns it into the pair key, so
a recorded pairing gives nothing to guess codes against.'''

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import secrets

CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
'''The 32 symbols of a claim code's text: Crockford base32.'''
CLAIM_CODE_LEN = 10
'''Bytes in a claim code.'''
PAIRING_CODE_LEN = 6
'''Digits in a pairing code.'''

@dataclass(frozen=True)
class ClaimCode:
    '''A unit's claim code: the first 10 bytes of
    HMAC-SHA256(secret key, "P8 mx_remote claim code").

    It prints as 16 characters of Crockford base32, most significant bit first,
    in four groups: XXXX-XXXX-XXXX-XXXX. parse() reads that text with case,
    spaces and dashes ignored, and O, I and L read as 0, 1 and 1. Its repr
    hides it: the code is a secret until the unit is paired.'''
    code: bytes
    '''Its 10 bytes, as the claimed pair key takes them.'''

    def __post_init__(self) -> None:
        if (len(self.code) != CLAIM_CODE_LEN):
            raise ValueError('a claim code is 10 bytes')

    def __repr__(self) -> str:
        return 'ClaimCode(..)'

    def __str__(self) -> str:
        value = int.from_bytes(self.code, 'big')
        symbols = ''.join(CROCKFORD[(value >> (75 - 5 * i)) & 31] for i in range(16))
        return '-'.join(symbols[i:i + 4] for i in range(0, 16, 4))

    @classmethod
    def parse(cls, text:str) -> 'ClaimCode':
        '''The code text spells. Raises ValueError when it is not 16 base32
        symbols, once case, spaces and dashes are set aside.'''
        value, symbols = 0, 0
        for c in text:
            if c in '- ':
                continue
            c = {'O': '0', 'I': '1', 'L': '1'}.get(c.upper(), c.upper())
            if (c not in CROCKFORD):
                raise ValueError('a claim code is 16 characters of Crockford base32')
            value = (value << 5) | CROCKFORD.index(c)
            symbols += 1
        if (symbols != 16):
            raise ValueError('a claim code is 16 characters of Crockford base32')
        return cls(value.to_bytes(CLAIM_CODE_LEN, 'big'))

@dataclass(frozen=True)
class PairingCode:
    '''The 6 digits a unit with PairFlags.otp shows on its output, as the
    installer typed them. Its repr hides it while it shows.'''
    digits: str
    '''The digits, 6 ASCII characters: CPace's password.'''

    def __post_init__(self) -> None:
        if (len(self.digits) != PAIRING_CODE_LEN) or not all('0' <= c <= '9' for c in self.digits):
            raise ValueError('a pairing code is 6 digits')

    def __repr__(self) -> str:
        return 'PairingCode(..)'

    def __str__(self) -> str:
        return self.digits

    @classmethod
    def parse(cls, text:str) -> 'PairingCode':
        '''The code text spells: exactly 6 ASCII digits, spaces and dashes
        ignored. Raises ValueError otherwise.'''
        return cls(''.join(c for c in text if c not in '- '))

    @classmethod
    def from_number(cls, n:int) -> 'PairingCode':
        '''The code for n, 0 to 999999, zero-padded to 6 digits.'''
        if not (0 <= n <= 999_999):
            raise ValueError('a pairing code is 0 to 999999')
        return cls(f'{n:06d}')

    @classmethod
    def random(cls) -> 'PairingCode':
        '''A code drawn uniformly from 000000 to 999999.'''
        return cls.from_number(secrets.randbelow(1_000_000))

    @property
    def number(self) -> int:
        return int(self.digits)

    @property
    def ascii(self) -> bytes:
        return self.digits.encode('ascii')

@dataclass(frozen=True)
class PairKey:
    '''A claimed pair key, as the controller of the keys stores it for one peer:
    the claim code it binds is not needed again once the peer is paired. Its
    repr hides it.'''
    key: bytes
    '''Its 32 bytes, to store.'''

    def __post_init__(self) -> None:
        if (len(self.key) != 32):
            raise ValueError('a pair key is 32 bytes')

    def __repr__(self) -> str:
        return 'PairKey(..)'

FLAG_CLAIM = 0x01
FLAG_OPEN = 0x02
FLAG_SCREEN = 0x04
FLAG_OTP = 0x08
FLAG_UPGRADE = 0x10
FLAG_PINNED = 0x20
FLAG_PASSWORD = 0x40

@dataclass(frozen=True)
class PasswordSalt:
    '''How a unit derives its login verifier from its password:
    PBKDF2-HMAC-SHA256 over the password's UTF-8 with this salt and iteration
    count, 32 bytes long (hashlib.pbkdf2_hmac('sha256', password, salt,
    iterations)). That verifier is what a password run
    (Remote.auth_build_pake_password()) takes, and as secret as the password.
    ValueError for an iteration count outside ITERATIONS_MIN to
    ITERATIONS_MAX.'''
    salt: bytes
    iterations: int

    ITERATIONS_MIN = 4096
    '''The fewest iterations taken.'''
    ITERATIONS_MAX = 65536
    '''The most iterations taken: a unit cannot make its controller spend
    more.'''

    def __post_init__(self) -> None:
        if (len(self.salt) != 16):
            raise ValueError('a password salt is 16 bytes')
        if not (self.ITERATIONS_MIN <= self.iterations <= self.ITERATIONS_MAX):
            raise ValueError(f'iterations are {self.ITERATIONS_MIN} to {self.ITERATIONS_MAX}')

class PairingKind(Enum):
    '''How the controller of the keys pairs one unit.'''
    CLAIMED = 'claimed'
    '''Under the claimed pair key with a code. A wrong code shows only as a KEY
    that is never acked.'''
    UNCLAIMED = 'unclaimed'
    '''Under the unclaimed pair key: the unit's no-code window is open, or its
    firmware predates claim codes. Only its fingerprint vouches for its public
    key.'''
    NEEDS_CODE = 'needs code'
    '''Not yet: the unit requires its claim code, or with PairFlags.otp a
    pairing code, and none was entered. A pinned unit always does. No KEY goes
    out.'''

@dataclass(frozen=True)
class Pairing:
    '''How the controller of the keys pairs one unit, and with which code.'''
    kind: PairingKind
    code: ClaimCode|None = None
    '''The code the pair key takes: set for CLAIMED only.'''

@dataclass(frozen=True)
class PairFlags:
    '''The flags a unit sends in PUBKEY and JOIN: how it can be paired.'''
    claim: bool = False
    '''It takes a KEY under the claimed pair key, and requires that key unless
    open. A unit on firmware from before claim codes sets none of these flags.'''
    open: bool = False
    '''It also takes a KEY under the unclaimed pair key now: its no-code window
    is open. Only firmware from before moving units between meshes has such a
    window; later firmware and this library never set it.'''
    screen: bool = False
    '''It shows its codes on an output too.'''
    otp: bool = False
    '''It shows a pairing code when sent SHOW_CODE, and pairs by it through
    CPace. It still takes a KEY under the claimed pair key. Firmware that moves
    units between meshes sets it on every unit; older firmware sets it only
    with screen.'''
    upgrade: bool = False
    '''It is answering a PAIR from the controller it was a member of before
    frame authentication. It takes one KEY under the unclaimed pair key from
    that controller alone, within two minutes of the PAIR. pairing() ignores
    this flag: the controller that sent the PAIR chooses the unclaimed key
    itself.'''
    pinned: bool = False
    '''It holds another mesh's keys: it takes a KEY only with a code, whatever
    the other flags say.'''
    password: bool = False
    '''It pairs by CPace under its login password too
    (Remote.auth_build_pake_password()), default password included. It sends
    its PasswordSalt after every PUBKEY and JOIN.'''

    @classmethod
    def from_wire(cls, b:int) -> 'PairFlags':
        return cls(claim=bool(b & FLAG_CLAIM), open=bool(b & FLAG_OPEN), screen=bool(b & FLAG_SCREEN),
                   otp=bool(b & FLAG_OTP), upgrade=bool(b & FLAG_UPGRADE), pinned=bool(b & FLAG_PINNED),
                   password=bool(b & FLAG_PASSWORD))

    def to_wire(self) -> int:
        return ((FLAG_CLAIM if self.claim else 0) | (FLAG_OPEN if self.open else 0)
                | (FLAG_SCREEN if self.screen else 0) | (FLAG_OTP if self.otp else 0)
                | (FLAG_UPGRADE if self.upgrade else 0) | (FLAG_PINNED if self.pinned else 0)
                | (FLAG_PASSWORD if self.password else 0))

    def pairing(self, code:ClaimCode|None) -> Pairing:
        '''How the controller of the keys pairs a unit that sent these flags,
        given the claim code the installer entered, if any. A pinned unit needs
        its code.'''
        if (code is not None) and (self.claim or self.pinned):
            return Pairing(PairingKind.CLAIMED, code)
        if (code is None) and (self.pinned or (self.claim and not self.open)):
            return Pairing(PairingKind.NEEDS_CODE)
        return Pairing(PairingKind.UNCLAIMED)
