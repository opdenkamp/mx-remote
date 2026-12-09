######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Replay protection for signed frames, per sender.

A sender signs under a random session, counting frames from 1. A receiver
keeps, per sender uid: the session, the highest counter taken, a 64-bit window
of the counters below it, and the last four frames it verified. Nothing is
persisted: a restart forgets every sender and relearns each one through
CHALLENGE and RESPONSE.'''

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable
from .crypto import ct_eq

COPY_WINDOW = 0.1
'''How long the other endpoint's copy of a verified frame passes, its tag
checked again, rather than being dropped as a replay, in seconds.'''
CHALLENGE_RETRY = 2.0
'''How long an unanswered CHALLENGE stands before another goes out.'''
WINDOW_BITS = 64
'''Counters within this distance below the highest are still taken once.'''
RECENT = 4
_ALL = (1 << WINDOW_BITS) - 1

@dataclass
class _Recent:
    counter: int
    tag: bytes
    at: float

@dataclass
class _Sender:
    session: int
    highest: int
    window: int = _ALL
    '''Bit n set: counter highest - n was taken. Bit 0 is highest.'''
    recent: list[_Recent] = field(default_factory=list)

    def seen(self, counter:int) -> bool:
        if (counter > self.highest):
            return False
        diff = self.highest - counter
        return (diff >= WINDOW_BITS) or bool(self.window & (1 << diff))

    def take(self, counter:int, tag:bytes, now:float) -> None:
        if (counter > self.highest):
            shift = counter - self.highest
            self.window = 0 if (shift >= WINDOW_BITS) else ((self.window << shift) & _ALL)
            self.highest = counter
        self.window |= 1 << (self.highest - counter)
        self.recent = (self.recent + [_Recent(counter, bytes(tag), now)])[-RECENT:]

    def copy_of_recent(self, counter:int, tag:bytes, now:float) -> bool:
        return any((r.counter == counter) and ct_eq(r.tag, tag) and ((now - r.at) <= COPY_WINDOW)
                   for r in self.recent)

class Precheck(Enum):
    '''What to do with a signed frame under a key this unit holds, before its
    tag has been checked.'''
    COPY = 'copy'
    '''The other endpoint's copy of a frame just verified: check its tag, and
    pass it on rather than drop it as a replay.'''
    REPLAY = 'replay'
    '''Already taken, or too far below the highest: drop it unchecked.'''
    VERIFY = 'verify'
    '''A known session: check the tag, then accept() it.'''
    UNKNOWN = 'unknown'
    '''A session not yet learnt: check the tag, then unknown().'''

@dataclass(frozen=True)
class Learnt:
    '''It answered this unit's CHALLENGE: the session is learnt and the frame
    consumed. Send the sender a directed discover so it re-sends its state.'''

@dataclass(frozen=True)
class SendChallenge:
    '''Dropped; send the sender this CHALLENGE.'''
    nonce: bytes

@dataclass(frozen=True)
class Dropped:
    '''Dropped; a CHALLENGE to this sender is already standing.'''

Unknown = Learnt | SendChallenge | Dropped
'''What became of a verified frame from a session not yet learnt.'''

class Replay:
    '''The replay state of every sender this unit has verified a frame from.'''

    def __init__(self) -> None:
        self._senders:dict[bytes, _Sender] = {}
        self._challenges:dict[bytes, tuple[bytes, float]] = {}

    def precheck(self, sender:bytes, session:int, counter:int, tag:bytes, now:float) -> Precheck:
        s = self._senders.get(sender)
        if (s is None) or (s.session != session):
            return Precheck.UNKNOWN
        if s.copy_of_recent(counter, tag, now):
            return Precheck.COPY
        return Precheck.REPLAY if s.seen(counter) else Precheck.VERIFY

    def accept(self, sender:bytes, counter:int, tag:bytes, now:float) -> None:
        '''Take a frame Precheck.VERIFY allowed, once its tag verified.'''
        if ((s := self._senders.get(sender)) is not None):
            s.take(counter, tag, now)

    def unknown(self, sender:bytes, session:int, counter:int, response:bytes|None, now:float,
                fresh:Callable[[], bytes]) -> Unknown:
        '''Handle a frame Precheck.UNKNOWN gave, once its tag verified.

        response is the nonce when the frame is a RESPONSE addressed to this
        unit. fresh makes a challenge nonce, and is called only when a
        CHALLENGE goes out.'''
        out = self._challenges.get(sender)
        if (response is not None) and (out is not None) and ct_eq(response, out[0]):
            del self._challenges[sender]
            self._senders[sender] = _Sender(session, counter)
            return Learnt()
        if (out is not None) and ((now - out[1]) < CHALLENGE_RETRY):
            return Dropped()
        nonce = fresh()
        self._challenges[sender] = (nonce, now)
        return SendChallenge(nonce)

    def clear(self) -> None:
        '''Forget every sender: the key changed hands, or this unit forgot its
        keys.'''
        self._senders.clear()
        self._challenges.clear()

PER_CHALLENGER = 2
IN_ALL = 16
PER = 1.0

class ResponseLimit:
    '''Limits how often this unit answers CHALLENGE: at most two a second per
    challenger and sixteen a second in all.'''

    def __init__(self) -> None:
        self._per:dict[bytes, list[float]] = {}
        self._all:list[float] = []

    def allow(self, challenger:bytes, now:float) -> bool:
        '''Whether a RESPONSE to challenger may go out now; counts it if so.'''
        recent = lambda t: (now - t) < PER
        self._all = [t for t in self._all if recent(t)]
        self._per = {k: kept for k, v in self._per.items() if (kept := [t for t in v if recent(t)])}
        if (len(self._per.get(challenger, [])) >= PER_CHALLENGER) or (len(self._all) >= IN_ALL):
            return False
        self._per.setdefault(challenger, []).append(now)
        self._all.append(now)
        return True
