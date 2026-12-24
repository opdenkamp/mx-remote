######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Receiving a OneIP unit's live preview as whole JPEG pictures.

A unit sends its output's preview all the time, once its video processor is
up, to the group it reports as Device.oneip_preview on ONEIP_PREVIEW_PORT: up
to 320x256 at 25 fps, each picture one burst of RTP packets. Nothing asks for
it; a receiver only joins the group. A unit in power save sends none.

Every unit has a receiver of its own while any OneIPPreview of it is open:
- one socket, joined to the unit's group on the client's local_ip, shared by
  every OneIPPreview of the unit, and left when the last one closes;
- following the unit's own report when it moves to another group or to none;
- decrypting under the cipher Remote.auth_preview_cipher() builds, rebuilt
  whenever the unit's oneip_privacy or the mesh keys held change.

Behind a controller's driver proxy, the controller hands out each unit's key
instead (PREVIEW_OPEN, answered by PREVIEW_KEY), asked for every
PROXY_ASK_INTERVAL seconds while the preview is open. It either relays the
unit's packets to a port of this client's, or names the group to join.

A socket is bound to its group's address, which on a POSIX system delivers it
that group's datagrams alone. Windows binds no socket to a group, so there it is
bound to every address; whether two groups joined at once then keep apart is not
established.'''

from __future__ import annotations
import asyncio
from dataclasses import dataclass
from enum import IntEnum
import logging
import socket
import time
from typing import TYPE_CHECKING, AsyncIterator, Callable

from ..proto.Constants import ONEIP_PREVIEW_PORT, ProxyPreviewStatus
from ..proto.FrameProxy import ProxyPreviewKey
from ..proto.FrameV2IPPrivacy import FrameV2IPPrivacy
from ..proto.RtpJpeg import JpegFrame, RtpJpegAssembler
from ..Interface import DeviceBase, MxrDeviceUid, OneIPPrivacy
from .ConnectionAsync import is_posix_os, join_by_index

if TYPE_CHECKING:
    from ..auth.preview import PreviewCipher
    from .Remote import Remote

_LOGGER = logging.getLogger(__name__)

RECEIVE_BUFFER = 1 << 20
'''The receive buffer asked for: a picture arrives as one unpaced burst of
about 13 KB, which a small buffer drops part of.'''
IDLE = 3.0
'''How long OneIPPreview.frames() waits for a picture before it ends.'''
PROXY_ASK_INTERVAL = 5.0
'''How often PREVIEW_OPEN goes while a preview behind a driver proxy is open:
the controller relays until 15 s after the last.'''
PROXY_ANSWER_TIMEOUT = 2.0
'''A controller that answered no PREVIEW_OPEN this many seconds after the
first hands out no preview keys.'''

class OneIPPreviewState(IntEnum):
    '''Where a OneIPPreview stands.'''
    NO_GROUP = 0
    '''The unit reports no group: it sends no preview, or has not reported
    where yet.'''
    PENDING = 1
    '''The group is joined, but the unit has not reported its privacy since it
    may have restarted, and no clear picture has come since. Packets carrying
    the counter of an encrypted preview are dropped meanwhile. A unit that
    encrypts nothing may never report: its packets, which carry no header
    extension, are read as they come.

    Behind a driver proxy: the controller has not answered yet, or holds no
    key for the unit yet. Every packet is dropped meanwhile.'''
    WAITING = 2
    '''The group is joined and its packets can be read, but no picture has come
    whole since it was joined.'''
    RECEIVING = 3
    '''A picture came whole since the group was joined. OneIPPreviewFrame.received
    says how long ago the last one did.'''
    UNDECRYPTABLE = 4
    '''The preview is encrypted under a mesh key this client does not hold, or
    this client runs no frame authentication; behind a driver proxy, the
    controller gives no key for it. Its packets are dropped, and
    OneIPPreview.undecryptable_reason says why.'''
    CLOSED = 5
    '''OneIPPreview.close() was called.'''

NO_AUTH = 'frame authentication is not configured'
'''OneIPPreview.undecryptable_reason when this client runs no frame
authentication (Remote(auth=...)), or the mx_remote[auth] extra is missing.'''
NO_KEY = "no mesh key held matches the preview's"
'''OneIPPreview.undecryptable_reason when no mesh key this client holds is the
one the unit names.'''
PROXY_NO_ANSWER = 'the controller hands out no preview keys'
'''OneIPPreview.undecryptable_reason behind a driver proxy whose controller
answered no PREVIEW_OPEN within PROXY_ANSWER_TIMEOUT.'''
PROXY_REFUSED = 'the controller gives drivers no previews'
PROXY_FULL = 'the controller relays as many previews as it can already'
PROXY_UNKNOWN_UNIT = "the controller's mesh has no OneIP unit by this uid"
_PROXY_REASONS = {ProxyPreviewStatus.REFUSED: PROXY_REFUSED, ProxyPreviewStatus.FULL: PROXY_FULL,
                  ProxyPreviewStatus.UNKNOWN_UNIT: PROXY_UNKNOWN_UNIT}

@dataclass(frozen=True)
class OneIPPreviewFrame:
    '''One whole picture of a unit's live preview.'''
    jpeg: bytes
    '''The picture as a JPEG file.'''
    width: int
    '''Its width in pixels.'''
    height: int
    '''Its height in pixels.'''
    count: int
    '''Counts the pictures the unit's receiver put together, from 1.'''
    rtp_timestamp: int
    '''The RTP timestamp its packets carried, on the unit's 90 kHz clock: a jump
    larger than one picture's 3600 ticks shows pictures that were lost.'''
    received: float
    '''When it came whole, as time.time().'''

    def __repr__(self) -> str:
        return f'OneIPPreviewFrame(#{self.count}, {self.width}x{self.height}, {len(self.jpeg)} bytes)'

class _Socket(asyncio.DatagramProtocol):
    '''One joined group, or a relay's port, handing its datagrams to its
    receiver: a relay's only from source's address, from whatever port a NAT
    on the way gives them.'''

    def __init__(self, receiver:_Receiver, source:Callable[[], str|None]|None=None) -> None:
        self.receiver = receiver
        self.source = source
        self.transport:asyncio.DatagramTransport|None = None

    def connection_made(self, transport:asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data:bytes, addr:tuple[str, int]) -> None:
        if (self.source is None) or (addr[0] == self.source()):
            self.receiver.datagram(data)

    def close(self) -> None:
        if (self.transport is not None):
            self.transport.close()

def open_group_socket(group:str, local_ip:str|None, port:int=ONEIP_PREVIEW_PORT, interface:str|None=None) -> socket.socket:
    '''A socket joined to group on local_ip, every interface's default when
    None, or on the interface named, and bound to port.'''
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        # Another receiver of the group, in this process or another, or one
        # left a moment ago, may hold the port.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER)
        except OSError:
            pass
        sock.bind((group if is_posix_os() else '0.0.0.0', port))
        if (interface is not None):
            join_by_index(sock, group, socket.if_nametoindex(interface))
        else:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(group) + socket.inet_aton(local_ip or '0.0.0.0'))
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock

def open_relay_socket(local_ip:str|None) -> socket.socket:
    '''A socket on a port of the system's choosing on local_ip, every address
    when None, for a driver proxy's relay.'''
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER)
        except OSError:
            pass
        sock.bind((local_ip or '0.0.0.0', 0))
        sock.setblocking(False)
    except BaseException:
        sock.close()
        raise
    return sock

def _stream(key:ProxyPreviewKey) -> tuple[object, ...]:
    return (key.status, key.key_id, key.key_generator, key.key_version, key.iv, key.full_id, key.stream_key)

def _same_stream(a:ProxyPreviewKey|None, b:ProxyPreviewKey) -> bool:
    return (a is not None) and (_stream(a) == _stream(b))

def _answers(key:ProxyPreviewKey|None, privacy:OneIPPrivacy|None) -> bool:
    '''Whether key is for the preview privacy reports, or nothing tells.'''
    if (key is None) or (privacy is None):
        return True
    s = privacy.preview
    if (s is None) or not s.on:
        return (key.status == ProxyPreviewStatus.CLEAR)
    return (key.status == ProxyPreviewStatus.ENCRYPTED) and \
        ((bytes(s.key_id), bytes(s.key_generator), s.key_version, bytes(s.iv))
         == (key.key_id, key.key_generator, key.key_version, key.iv))

class _Receiver:
    '''The preview of one unit, shared by its open OneIPPreview handles.'''

    def __init__(self, hub:PreviewHub, device:DeviceBase) -> None:
        self.hub = hub
        self.device = device
        self.handles:list[OneIPPreview] = []
        self.group:str|None = None
        self.socket:_Socket|None = None
        self.joined_at:float|None = None
        self.last_datagram:float|None = None
        self.frame:OneIPPreviewFrame|None = None
        self.pictured = False
        self._assembler = RtpJpegAssembler()
        self._privacy:OneIPPrivacy|None = None
        self._cipher:PreviewCipher|None = None
        self.undecryptable:str|None = None
        self._clear_unreported = False
        '''A picture came clear while no privacy report was held.'''
        self._count = 0
        self._waiters:list[asyncio.Future[None]] = []
        self._join_task:asyncio.Task[None]|None = None
        self.proxied = hub.proxied
        '''Behind a driver proxy, whose controller hands out the key.'''
        self._answer:ProxyPreviewKey|None = None
        '''The controller's last PREVIEW_KEY, None until one came and while
        the unit's report says it is out of date.'''
        self._asked:float|None = None
        '''When the oldest PREVIEW_OPEN still unanswered went, as
        time.monotonic().'''
        self._relay:_Socket|None = None
        self._reported_group = device.oneip_preview
        self._ask_task:asyncio.Task[None]|None = None
        device.register_callback(self._on_device)

    @property
    def state(self) -> OneIPPreviewState:
        if self.proxied:
            return self._proxy_state()
        if (self.group is None):
            return OneIPPreviewState.NO_GROUP
        if (self._privacy is None) and not self._clear_unreported:
            return OneIPPreviewState.PENDING
        if self._encrypted and (self._cipher is None):
            return OneIPPreviewState.UNDECRYPTABLE
        return OneIPPreviewState.RECEIVING if self.pictured else OneIPPreviewState.WAITING

    def _proxy_state(self) -> OneIPPreviewState:
        a = self._answer
        if (a is None):
            if (self._asked is not None) and ((time.monotonic() - self._asked) >= PROXY_ANSWER_TIMEOUT):
                return OneIPPreviewState.UNDECRYPTABLE
            return OneIPPreviewState.PENDING
        if (a.status == ProxyPreviewStatus.NO_KEY):
            return OneIPPreviewState.PENDING
        if (a.status in _PROXY_REASONS):
            return OneIPPreviewState.UNDECRYPTABLE
        if not a.relayed and (self.group is None):
            return OneIPPreviewState.NO_GROUP
        return OneIPPreviewState.RECEIVING if self.pictured else OneIPPreviewState.WAITING

    @property
    def reason(self) -> str|None:
        '''Why the preview cannot be decrypted, see OneIPPreview.undecryptable_reason.'''
        if not self.proxied:
            return self.undecryptable
        if (self._answer is None):
            return PROXY_NO_ANSWER if (self.state == OneIPPreviewState.UNDECRYPTABLE) else None
        return _PROXY_REASONS.get(self._answer.status)

    @property
    def _encrypted(self) -> bool:
        stream = None if (self._privacy is None) else self._privacy.preview
        return (stream is not None) and stream.on

    async def start(self) -> None:
        self._privacy = self.device.oneip_privacy
        if self.proxied:
            await self._open_relay()
            self._ask_task = asyncio.get_running_loop().create_task(self._ask_loop())
            return
        self.keys_changed()
        await self._join(self._target())
        # A unit that reports answers at once rather than within its minute;
        # one that never reports ignores it.
        if (self._privacy is None):
            frame = FrameV2IPPrivacy.construct_request(mxr=self.hub.remote, target=self.device,
                                                       target_uid=self.device.remote_id)
            if (frame is not None):
                self.hub.remote.transmit(frame.frame)

    def _on_device(self, device:DeviceBase) -> None:
        if self.proxied:
            self._on_device_proxied(device)
            return
        if (device.oneip_privacy != self._privacy):
            self._privacy = device.oneip_privacy
            self._clear_unreported = False
            self.keys_changed()
        if (device.oneip_preview != self.group):
            self.rejoin()

    def keys_changed(self) -> None:
        self._cipher, self.undecryptable = None, None
        if not self._encrypted:
            return
        from .Auth import AuthNotConfigured
        try:
            self._cipher = self.hub.remote.auth_preview_cipher(self.device.remote_id)
        except (AuthNotConfigured, ImportError):
            self.undecryptable = NO_AUTH
            return
        if (self._cipher is None):
            self.undecryptable = NO_KEY

    def _target(self) -> tuple[str, int]|None:
        '''The group to join and its port: the one the unit reports, or behind
        a driver proxy the one the controller names when it relays none.'''
        if not self.proxied:
            group = self.device.oneip_preview
            return None if (group is None) else (group, ONEIP_PREVIEW_PORT)
        a = self._answer
        if (a is None) or a.relayed or (a.status not in (ProxyPreviewStatus.ENCRYPTED, ProxyPreviewStatus.CLEAR)) \
                or (a.group == '0.0.0.0'):
            return None
        return (a.group, a.group_port)

    def rejoin(self) -> None:
        '''Join the group to join now, on the client's local_ip now.'''
        if (self._join_task is not None):
            self._join_task.cancel()
        self._join_task = asyncio.get_running_loop().create_task(self._join(self._target()))

    async def _join(self, target:tuple[str, int]|None) -> None:
        self._leave()
        self.group = None if (target is None) else target[0]
        if (target is None):
            return
        group, port = target
        try:
            remote = self.hub.remote
            if ((name := remote.unaddressed_interface) is not None):
                sock = self.hub.open_socket(group, None, port, name)
            else:
                sock = self.hub.open_socket(group, remote.local_ip, port)
        except OSError as e:
            _LOGGER.warning(f"not receiving the live preview of {self.device}: joining {group} failed: {e}")
            return
        proto = _Socket(self)
        await asyncio.get_running_loop().create_datagram_endpoint(lambda: proto, sock=sock)
        if (self.group != group) or not self.handles:
            proto.close()
            return
        self.socket, self.joined_at = proto, time.time()

    # ---- behind a driver proxy

    def _controller(self) -> str|None:
        link = self.hub.remote.proxy
        return None if (link is None) else link.address

    async def _open_relay(self) -> None:
        '''The port the controller relays to. Without one, the controller is
        asked for the key alone.'''
        try:
            sock = self.hub.open_relay(self.hub.remote.local_ip)
        except OSError as e:
            _LOGGER.warning(f"not taking a relayed live preview of {self.device}: {e}")
            return
        proto = _Socket(self, self._controller)
        await asyncio.get_running_loop().create_datagram_endpoint(lambda: proto, sock=sock)
        if not self.handles:
            proto.close()
            return
        self._relay = proto

    def _relay_port(self) -> int:
        if (self._relay is None) or (self._relay.transport is None):
            return 0
        return self._relay.transport.get_extra_info('sockname')[1]

    def ask(self) -> None:
        '''Send PREVIEW_OPEN now.'''
        link = self.hub.remote.proxy
        if (link is not None) and link.preview_open(self.device.remote_id, self._relay_port()) \
                and (self._asked is None):
            self._asked = time.monotonic()

    async def _ask_loop(self) -> None:
        while True:
            self.ask()
            await asyncio.sleep(PROXY_ASK_INTERVAL)

    def proxy_key(self, key:ProxyPreviewKey) -> None:
        '''The controller's PREVIEW_KEY for this unit.'''
        from ..auth.preview import PreviewCipher
        cipher = None
        if (key.status == ProxyPreviewStatus.ENCRYPTED):
            cipher = PreviewCipher.from_stream_key(key.stream_key, key.iv, key.full_id)
        if not _same_stream(self._answer, key):
            self._assembler = RtpJpegAssembler()
        self._answer, self._asked, self._cipher = key, None, cipher
        target = self._target()
        if (target is None) and (self.group is not None):
            self._leave()
            self.group = None
        elif (target is not None) and (target[0] != self.group):
            self.rejoin()
        if key.relayed and (self.joined_at is None):
            self.joined_at = time.time()

    def _on_device_proxied(self, device:DeviceBase) -> None:
        '''The unit's report of another key, or another group, asks the
        controller at once rather than at the next interval.'''
        ask = False
        if (device.oneip_privacy != self._privacy):
            self._privacy = device.oneip_privacy
            if not _answers(self._answer, self._privacy):
                self._answer, self._asked, self._cipher = None, None, None
                ask = True
        if (device.oneip_preview != self._reported_group):
            self._reported_group = device.oneip_preview
            ask = True
        if ask:
            self.ask()

    def _leave(self) -> None:
        if (self.socket is not None):
            self.socket.close()
        self.socket, self.joined_at, self.last_datagram = None, None, None
        self.pictured = False
        self._assembler = RtpJpegAssembler()

    def datagram(self, data:bytes) -> None:
        self.last_datagram = time.time()
        if self.proxied:
            a = self._answer
            if (a is None) or (a.status not in (ProxyPreviewStatus.ENCRYPTED, ProxyPreviewStatus.CLEAR)):
                return
            if (a.status == ProxyPreviewStatus.ENCRYPTED):
                if (self._cipher is None) or ((packet := self._cipher.decrypt_packet(data)) is None):
                    return
                data = packet
        elif (self._privacy is None):
            # Every encrypted packet carries its counter in a header extension.
            # A clear one carries none: the preview's documented packet is
            # 12 + 8 + 1400 bytes, RTP and JPEG headers and scan alone.
            if (len(data) == 0) or (data[0] & 0x10):
                return
        elif self._encrypted:
            if (self._cipher is None) or ((packet := self._cipher.decrypt_packet(data)) is None):
                return
            data = packet
        if ((picture := self._assembler.push(data)) is not None):
            self._picture(picture)

    def _picture(self, picture:JpegFrame) -> None:
        if (self._privacy is None):
            self._clear_unreported = True
        self._count += 1
        self.pictured = True
        self.frame = OneIPPreviewFrame(picture.jpeg, picture.width, picture.height, self._count,
                                       picture.rtp_timestamp, time.time())
        self._wake()
        for handle in list(self.handles):
            if (handle.on_frame is not None):
                try:
                    handle.on_frame(self.frame)
                except Exception:
                    _LOGGER.exception(f"a live preview callback of {self.device} raised")

    def _wake(self) -> None:
        waiters, self._waiters = self._waiters, []
        for w in waiters:
            if not w.done():
                w.set_result(None)

    async def wait(self, timeout:float) -> None:
        '''Wait for the next picture or a close, up to timeout seconds.'''
        w = asyncio.get_running_loop().create_future()
        self._waiters.append(w)
        try:
            await asyncio.wait_for(w, timeout)
        except asyncio.TimeoutError:
            pass

    def drop(self, handle:OneIPPreview) -> None:
        if handle in self.handles:
            self.handles.remove(handle)
        self._wake()
        if not self.handles:
            self.close()

    def close(self) -> None:
        if (self._join_task is not None):
            self._join_task.cancel()
            self._join_task = None
        if self.proxied:
            if (self._ask_task is not None):
                self._ask_task.cancel()
                self._ask_task = None
            if (self._relay is not None):
                self._relay.close()
                self._relay = None
            if ((link := self.hub.remote.proxy) is not None):
                link.preview_close(self.device.remote_id)
        self.device.unregister_callback(self._on_device)
        self._leave()
        self.group = None
        self._wake()
        self.hub.receivers.pop(self.device.remote_id, None)

class OneIPPreview:
    '''An open live preview of one unit: Remote.open_oneip_preview() opens it
    and close() ends it. Every open preview of a unit shares its socket.'''

    def __init__(self, receiver:_Receiver, on_frame:Callable[[OneIPPreviewFrame], None]|None) -> None:
        self._receiver:_Receiver|None = receiver
        self._device = receiver.device
        self.on_frame = on_frame
        '''Called on the event loop with every picture that comes whole.'''

    @property
    def device(self) -> DeviceBase:
        '''The unit whose preview this is.'''
        return self._device

    @property
    def frame(self) -> OneIPPreviewFrame|None:
        '''The newest picture, however old: its received says when it came.
        None before the first, and once closed.'''
        return None if (self._receiver is None) else self._receiver.frame

    @property
    def state(self) -> OneIPPreviewState:
        return OneIPPreviewState.CLOSED if (self._receiver is None) else self._receiver.state

    @property
    def undecryptable_reason(self) -> str|None:
        '''Why the preview cannot be decrypted while state is UNDECRYPTABLE:
        NO_AUTH or NO_KEY, and behind a driver proxy PROXY_NO_ANSWER,
        PROXY_REFUSED, PROXY_FULL or PROXY_UNKNOWN_UNIT; None otherwise.'''
        return None if (self._receiver is None) else self._receiver.reason

    @property
    def group(self) -> str|None:
        '''The group joined, None while the unit reports none, while a driver
        proxy relays the preview, and once closed.'''
        return None if (self._receiver is None) else self._receiver.group

    @property
    def joined_at(self) -> float|None:
        '''When the group was joined, or a driver proxy first said it relays
        the preview, as time.time(); None while neither.'''
        return None if (self._receiver is None) else self._receiver.joined_at

    @property
    def last_datagram(self) -> float|None:
        '''When the group last delivered a datagram, readable or not, as
        time.time(); None since it was joined. A group joined for seconds with
        none points at the switch: IGMP snooping without a querier or a router
        port, or fast leave.'''
        return None if (self._receiver is None) else self._receiver.last_datagram

    async def next_frame(self, timeout:float=IDLE, after:int=0) -> OneIPPreviewFrame|None:
        '''The newest picture once one counted past after has come, waiting
        up to timeout seconds; None on the timeout and once closed.'''
        deadline = time.monotonic() + timeout
        while ((r := self._receiver) is not None):
            if (r.frame is not None) and (r.frame.count > after):
                return r.frame
            if ((left := deadline - time.monotonic()) <= 0):
                return None
            await r.wait(left)
        return None

    async def frames(self, idle:float=IDLE) -> AsyncIterator[OneIPPreviewFrame]:
        '''Every picture newer than the last given out, skipping to the newest
        when the caller is slower than the unit; ends after idle seconds
        without one and on close().'''
        after = 0
        while ((frame := await self.next_frame(idle, after)) is not None):
            after = frame.count
            yield frame

    def __aiter__(self) -> AsyncIterator[OneIPPreviewFrame]:
        return self.frames()

    def close(self) -> None:
        '''End this preview; the last one of a unit leaves its group. Closing
        again does nothing.'''
        if ((r := self._receiver) is not None):
            self._receiver = None
            r.drop(self)

    def __repr__(self) -> str:
        return f'OneIPPreview({self._device}, {self.state.name.lower()})'

class PreviewHub:
    '''The receivers of one Remote, a unit each.'''

    def __init__(self, remote:Remote) -> None:
        self.remote = remote
        self.receivers:dict[MxrDeviceUid, _Receiver] = {}
        self.open_socket = open_group_socket
        self.open_relay = open_relay_socket

    @property
    def proxied(self) -> bool:
        return (self.remote._proxy is not None)

    async def open(self, device:DeviceBase, on_frame:Callable[[OneIPPreviewFrame], None]|None) -> OneIPPreview:
        receiver = self.receivers.get(device.remote_id)
        fresh = (receiver is None)
        if (receiver is None):
            receiver = self.receivers[device.remote_id] = _Receiver(self, device)
        handle = OneIPPreview(receiver, on_frame)
        receiver.handles.append(handle)
        if fresh:
            await receiver.start()
        return handle

    def keys_changed(self) -> None:
        for receiver in list(self.receivers.values()):
            receiver.keys_changed()

    def rejoin(self) -> None:
        for receiver in list(self.receivers.values()):
            receiver.rejoin()

    def proxy_key(self, key:ProxyPreviewKey) -> None:
        '''A controller's PREVIEW_KEY, for the unit's receiver.'''
        if ((receiver := self.receivers.get(key.unit)) is not None):
            receiver.proxy_key(key)

    def proxy_joined(self) -> None:
        '''A new session with the controller relays nothing yet: ask again.'''
        for receiver in list(self.receivers.values()):
            receiver.ask()

    def close(self) -> None:
        for receiver in list(self.receivers.values()):
            for handle in list(receiver.handles):
                handle.close()
