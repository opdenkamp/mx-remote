######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The source MAC address of each hello, which a UDP socket does not tell, read
from a packet socket. Linux only, and needs CAP_NET_RAW.'''

import asyncio
import ctypes
import errno
import logging
import socket
import struct
import sys
from typing import Callable

_LOGGER = logging.getLogger(__name__)

_ETH_P_IP = 0x0800
_SO_ATTACH_FILTER = 26
_READ_MAX = 65535
_READS_PER_WAKE = 64
'''Datagrams read before other work gets its turn.'''

def udp_filter(ports:list[int]) -> bytes:
    '''The classic BPF program passing, of the IPv4 packets the socket is bound
    to, whole UDP datagrams to one of ports.

    Without it every IPv4 packet the host receives, a video stream's included,
    would be copied here to be thrown away.'''
    n = len(ports)
    # Every test jumps to the last instruction when it fails; a matching port
    # to the one before it.
    code = [(0x30, 0, 0, 23), (0x15, 0, 4 + n, 17),          # the IP protocol
            (0x28, 0, 0, 20), (0x45, 2 + n, 0, 0x3FFF),      # any fragment
            (0xB1, 0, 0, 14), (0x48, 0, 0, 16)]              # the port, past the IP header
    code += [(0x15, n - i, 0, port) for i, port in enumerate(ports)]
    code += [(0x06, 0, 0, 0), (0x06, 0, 0, _READ_MAX)]
    return b''.join(struct.pack('=HBBI', *c) for c in code)

def udp_payload(frame:bytes, ports:list[int]) -> tuple[str, bytes]|None:
    '''The source MAC address and UDP payload of an Ethernet frame, None for one
    that is not a whole IPv4 UDP datagram to one of ports.'''
    if (len(frame) < 42) or (frame[12:14] != b'\x08\x00') or ((frame[14] >> 4) != 4) or (frame[23] != 17):
        return None
    header = (frame[14] & 0xF) * 4
    total, _, fragment = struct.unpack_from('>HHH', frame, 16)
    if (header < 20) or (fragment & 0x3FFF) or (len(frame) < 14 + total):
        return None
    udp = 14 + header
    _, port, length = struct.unpack_from('>HHH', frame, udp)
    if (port not in ports) or not (8 <= length <= total - header):
        return None
    return ':'.join(f'{b:02X}' for b in frame[6:12]), frame[udp + 8:udp + length]

class HelloCapture:
    '''A packet socket handing on what arrives at ports, with its source MAC
    address: on one interface, or on every one for None.'''

    def __init__(self, ports:list[int], interface:str|None, taken:Callable[[str, bytes], None],
                 stopped:Callable[[OSError], None]) -> None:
        self._ports = ports
        self._interface = interface
        self._taken = taken
        self._stopped = stopped
        self._sock:socket.socket|None = None
        self._loop:asyncio.AbstractEventLoop|None = None

    def open(self) -> None:
        '''Start capturing. Raises OSError off Linux and without the privilege.'''
        if not sys.platform.startswith('linux'):
            raise OSError(errno.EOPNOTSUPP, 'capture_hello_mac works on Linux only')
        try:
            # Protocol 0 takes nothing in until the filter is on and bind()
            # names the protocol.
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
        except PermissionError as e:
            raise PermissionError(e.errno, 'capture_hello_mac needs CAP_NET_RAW') from e
        try:
            program = udp_filter(self._ports)
            code = ctypes.create_string_buffer(program, len(program))
            sock.setsockopt(socket.SOL_SOCKET, _SO_ATTACH_FILTER,
                            struct.pack('@HP', len(program) // 8, ctypes.addressof(code)))
            sock.bind((self._interface or '', _ETH_P_IP))
            sock.setblocking(False)
            loop = asyncio.get_running_loop()
            loop.add_reader(sock.fileno(), self._read)
        except BaseException:
            sock.close()
            raise
        self._sock, self._loop = sock, loop

    def close(self) -> None:
        if (self._sock is None):
            return
        if (self._loop is not None) and not self._loop.is_closed():
            self._loop.remove_reader(self._sock.fileno())
        self._sock.close()
        self._sock = None

    def _interface_exists(self) -> bool:
        '''Whether the interface the socket is bound to is still there. One
        created anew under the same name is another.'''
        return (self._sock is not None) and bool(self._sock.getsockname()[0])

    def _read(self) -> None:
        for _ in range(_READS_PER_WAKE):
            if (self._sock is None):
                return
            try:
                frame = self._sock.recv(_READ_MAX)
            except (BlockingIOError, InterruptedError):
                return
            except OSError as e:
                if (e.errno == errno.ENETDOWN) and self._interface_exists():
                    # Capturing goes on once the interface is up again.
                    _LOGGER.debug('the interface hellos are captured on went down')
                    return
                _LOGGER.warning(f'capturing hello MAC addresses stopped: {e}')
                self.close()
                self._stopped(e)
                return
            if ((got := udp_payload(frame, self._ports)) is not None):
                try:
                    self._taken(*got)
                except Exception as e:
                    _LOGGER.debug(f'captured hello dropped: {e}')
