######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''What a unit keeps of frame authentication across restarts, and where.

The record is opaque bytes to the AuthStore holding it: this library writes and
reads its format, the store only keeps it. Replay state is not in it; a
restart relearns every sender.'''

from __future__ import annotations
from dataclasses import dataclass, field
from enum import IntEnum
import os
import struct

class AuthStore:
    '''Keeps this client's frame-authentication record.

    The record holds the client's secret key and the mesh keys, so whatever
    keeps it should be readable by this client alone. FileAuthStore keeps it
    in a file only its owner can read.'''

    def load(self) -> bytes|None:
        '''The record last saved, or None when none has been.'''
        raise NotImplementedError

    def save(self, record:bytes) -> None:
        '''Replace the record. Called whenever it changes.'''
        raise NotImplementedError

    def clear(self) -> None:
        '''Delete the record.'''
        raise NotImplementedError

class FileAuthStore(AuthStore):
    '''An AuthStore in one file, created readable by its owner alone where the
    platform has such permissions.'''

    def __init__(self, path:str) -> None:
        self.path = path

    def __repr__(self) -> str:
        return f'FileAuthStore({self.path!r})'

    def load(self) -> bytes|None:
        try:
            with open(self.path, 'rb') as f:
                return f.read()
        except FileNotFoundError:
            return None

    def save(self, record:bytes) -> None:
        tmp = self.path + '.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(record)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

class AuthMode(IntEnum):
    '''The mesh's authentication mode, which the controller of the keys sets and
    every KEY carries.'''
    OFF = 0
    '''Frames are taken as they always were; only signed frames under a held
    key are checked.'''
    SIGNING = 1
    '''Keyed members sign every frame, and a plain frame from one is dropped.'''
    ENFORCED = 2
    '''As signing, and a plain frame carries no management or controller
    authority.'''

@dataclass(frozen=True)
class Epoch:
    '''One epoch's mesh key.'''
    number: int
    key: bytes

@dataclass(frozen=True)
class Pin:
    '''The controller of the keys this unit takes key management from.'''
    uid: bytes
    public: bytes
    pair_key: bytes

FORMAT = 2
'''The format Record.encode() writes. Format 1 is format 2 without the pairing
attempts and lock.'''
HAS_SECRET = 1 << 0
HAS_PIN = 1 << 1
HAS_CURRENT = 1 << 2
HAS_NEXT = 1 << 3

@dataclass
class Record:
    '''Everything persisted.'''
    secret: bytes|None = None
    '''This unit's X25519 secret, made at its first pairing.'''
    pin: Pin|None = None
    current: Epoch|None = None
    next: Epoch|None = None
    mode: AuthMode = AuthMode.OFF
    last_key_seq: int = 0
    '''The last KEY, HANDOVER or SUCCESSION seq taken.'''
    last_members_seq: int = 0
    '''The last seq of the last MEMBERS batch taken.'''
    members: list[tuple[bytes, bytes]] = field(default_factory=list)
    '''Every keyed peer, this unit and the controller of the keys included.'''
    pairing_attempts: int = 0
    '''Wrong codes counted towards locking pairing with another controller.'''
    pairing_locked: bool = False
    '''Pairing with another controller is locked. A restart starts the lock
    over.'''

    def encode(self) -> bytes:
        flags, body = 0, b''
        if (self.secret is not None):
            flags |= HAS_SECRET
            body += self.secret
        if (self.pin is not None):
            flags |= HAS_PIN
            body += self.pin.uid + self.pin.public + self.pin.pair_key
        for flag, epoch in ((HAS_CURRENT, self.current), (HAS_NEXT, self.next)):
            if (epoch is not None):
                flags |= flag
                body += struct.pack('<I', epoch.number) + epoch.key
        body += struct.pack('<BIII', int(self.mode), self.last_key_seq, self.last_members_seq, len(self.members))
        body += b''.join(uid + public for uid, public in self.members)
        return bytes([FORMAT, flags]) + body + bytes([self.pairing_attempts, int(self.pairing_locked)])

    @classmethod
    def decode(cls, b:bytes) -> 'Record|None':
        '''A record encode() wrote, or None for any other bytes.'''
        r = _Reader(bytes(b))
        try:
            fmt = r.take(1)[0]
            if not (1 <= fmt <= FORMAT):
                return None
            flags, rec = r.take(1)[0], cls()
            if flags & HAS_SECRET:
                rec.secret = r.take(32)
            if flags & HAS_PIN:
                rec.pin = Pin(r.take(16), r.take(32), r.take(32))
            if flags & HAS_CURRENT:
                rec.current = Epoch(r.u32(), r.take(32))
            if flags & HAS_NEXT:
                rec.next = Epoch(r.u32(), r.take(32))
            rec.mode = AuthMode(r.take(1)[0])
            rec.last_key_seq, rec.last_members_seq = r.u32(), r.u32()
            rec.members = [(r.take(16), r.take(32)) for _ in range(r.u32())]
            if (fmt >= 2):
                rec.pairing_attempts = r.take(1)[0]
                locked = r.take(1)[0]
                if (locked > 1):
                    return None
                rec.pairing_locked = bool(locked)
        except (ValueError, IndexError):
            return None
        return rec if (r.at == len(r.b)) else None

class _Reader:
    def __init__(self, b:bytes) -> None:
        self.b, self.at = b, 0

    def take(self, n:int) -> bytes:
        if (self.at + n > len(self.b)):
            raise ValueError('short')
        out = self.b[self.at:self.at + n]
        self.at += n
        return out

    def u32(self) -> int:
        return struct.unpack('<I', self.take(4))[0]
