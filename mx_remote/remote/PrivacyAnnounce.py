######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''This client's report of how its own streams are encrypted, sent as a OneIP
source unit sends its V2IP_PRIVACY (0x54).

A unit decrypting a stream from this client takes the iv, key generator and key
version from it, matching the stream by group and port. It keeps the entry only
from a client whose hello it has heard, and drops it when the client restarts
or the stream has gone unreported for 10 s.'''

from __future__ import annotations
from dataclasses import replace
import logging
import time
from typing import TYPE_CHECKING, Any

from ..Interface import OneIPPrivacy, OneIPPrivacyStream
from ..proto.FrameBase import FrameBase
from ..proto.FrameV2IPPrivacy import FrameV2IPPrivacy, PRIVACY_REQUEST
from ..Uid import MxrDeviceUid

if TYPE_CHECKING:
    from ..Interface import DeviceRegistry

_LOGGER = logging.getLogger(__name__)

PRIVACY_INTERVAL = 30.0
'''How often the report is repeated, in seconds: a source reports at least once
a minute.'''

_EXTENSION_IDS = range(1, 15)
'''The RTP header extension ids an encrypted stream may use for its counters.'''

def privacy_refusal(report:OneIPPrivacy) -> str|None:
    '''Why report can't be announced, None when it can.

    An encrypted stream needs two different header extension ids, each 1 to
    14; a stream in the clear is not checked. A client reports no preview,
    which only a unit's video processor encrypts.'''
    if (report.preview is not None):
        return "a client reports no preview"
    for name, stream in (('video', report.video), ('audio', report.audio), ('anc', report.anc)):
        if (len(stream.iv) != 8) or (len(stream.key_generator) != 16) or (len(stream.key_id) != 8):
            return f"the {name} stream's iv, key generator or key id has the wrong size"
        if not (0 <= stream.version <= 0xFF) or not (0 <= stream.port <= 0xFFFF) \
                or not (0 <= stream.key_version <= 0xFFFFFFFF):
            return f"the {name} stream's version, port or key version is out of range"
        if stream.on and ((stream.full_id not in _EXTENSION_IDS) or (stream.short_id not in _EXTENSION_IDS)
                          or (stream.full_id == stream.short_id)):
            return f"the {name} stream is encrypted with header extension ids {stream.full_id} and " \
                   f"{stream.short_id}: they must differ and be 1 to 14"
    return None

def _closing(report:OneIPPrivacy) -> OneIPPrivacy:
    '''report as its streams go back to the clear: each off, its version
    stepped.'''
    clear = lambda s: replace(s, on=False, version=((s.version + 1) & 0xFF))
    return replace(report, video=clear(report.video), audio=clear(report.audio), anc=clear(report.anc))

class RemotePrivacy:
    '''Remote's part announcing the privacy of this client's own streams.'''

    # Provided by Remote.
    _proxy:Any
    if TYPE_CHECKING:
        @property
        def uid(self) -> MxrDeviceUid: ...
        def transmit(self, data:bytes, to:Any=None) -> int: ...

    def _privacy_init(self) -> None:
        self._privacy:OneIPPrivacy|None = None
        '''The report this client announces, None while it announces none.'''
        self._privacy_due = 0.0
        '''When the report is repeated.'''
        self._privacy_failed = False
        '''Whether the report's last send failed, which the next tick retries.'''

    @property
    def oneip_privacy(self) -> OneIPPrivacy|None:
        '''The report this client announces, as announce_oneip_privacy() last
        set it; None while it announces none.'''
        return self._privacy

    def announce_oneip_privacy(self, report:OneIPPrivacy|None) -> bool:
        '''Announce how this client's own streams are encrypted, as a OneIP
        source unit does: at once, every PRIVACY_INTERVAL after, and whenever a
        device asks. True when it went out.

        The caller keeps the values right, which nothing here checks: each
        change steps a stream's version, and each stream encrypted under one
        key has its own iv, a new one whenever its counter restarts. The key
        for a key generator and version is auth_own_stream_key()'s.

        A report that could not be sent is still the one announced: the next
        pass of the probe loop sends it, and False says this one did not go.

        None ends the announcement: the last report goes once more with every
        stream in the clear and its version stepped, wrapping at 255, and is
        not repeated or retried. With none announced, None sends nothing.

        Raises ValueError behind a controller's driver proxy, and for a report
        privacy_refusal() refuses, sending nothing and keeping the current
        report.'''
        if (self._proxy is not None):
            raise ValueError("a driver proxy client announces no stream privacy")
        if (report is None):
            last, self._privacy = self._privacy, None
            return True if (last is None) else self._privacy_send(_closing(last))
        if ((why := privacy_refusal(report)) is not None):
            raise ValueError(why)
        self._privacy = report
        return self._privacy_announce(time.time())

    def _privacy_send(self, report:OneIPPrivacy) -> bool:
        '''Send report to every device, True when it went out whole.'''
        frame = FrameV2IPPrivacy.construct_report(mxr=self._privacy_registry, uid=self.uid, privacy=report)
        if (frame is None):
            return False
        try:
            return self.transmit(frame.frame) == len(frame.frame)
        except Exception as e:
            # No connection yet, or none any more: the caller retries.
            _LOGGER.debug(f"stream privacy not sent: {e}")
            return False

    def _privacy_announce(self, now:float) -> bool:
        '''Send the report now, the next one due PRIVACY_INTERVAL on, or on
        the next tick when this one did not go out.

        Sent in one go from the event loop, so an older report never follows
        a newer one.'''
        if (self._privacy is None):
            return False
        sent = self._privacy_send(self._privacy)
        self._privacy_failed = not sent
        self._privacy_due = now + PRIVACY_INTERVAL
        return sent

    def _privacy_tick(self, now:float) -> None:
        '''Once a second: the report when due, or when its last send failed.'''
        if (self._privacy is not None) and (self._privacy_failed or (now >= self._privacy_due)):
            self._privacy_announce(now)

    def _privacy_on_frame(self, frame:FrameBase) -> None:
        '''Answer a known device's request naming this client, or every
        source with the zero uid, while a report is announced.'''
        if (frame.header.opcode != 0x54):
            return
        payload = frame.payload or b''
        if (len(payload) < 20) or (payload[16] != PRIVACY_REQUEST):
            return
        if payload[0:16] not in (self.uid.byte_value, bytes(16)):
            return
        self._privacy_announce(time.time())

    @property
    def _privacy_registry(self) -> 'DeviceRegistry':
        return self  # type: ignore[return-value]
