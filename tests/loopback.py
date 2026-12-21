######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Keeps a test's sockets off every network: install() makes a socket raise
NetworkReached when it would put a packet on any interface but loopback.

The machine running the tests may sit on a live mesh, which must never hear a
test. Refused:
- a datagram or connection to an address outside this host;
- a datagram to a multicast group, unless the socket sends multicast by a
  loopback address (IP_MULTICAST_IF);
- joining a multicast group on any but a loopback address, whose IGMP report
  reaches the network as well.

An address one of this host's interfaces holds stays inside the host and is
allowed.

LIVE is the environment variable that lifts it, for the checks that only a real
interface can prove; they skip unless it is set.
'''

import ipaddress
import os
import socket

LIVE = 'MXR_TEST_LIVE_NET'

class NetworkReached(OSError):
    '''A test socket would have reached a network.'''

def live() -> bool:
    '''Whether the checks on real interfaces are asked for.'''
    return (os.environ.get(LIVE, '') == '1')

def _host_addresses() -> set[str]:
    try:
        import netifaces
    except ImportError:
        return set()
    return {e['addr'] for n in netifaces.interfaces()
            for e in netifaces.ifaddresses(n).get(netifaces.AF_INET, []) if 'addr' in e}

def _loopback(interface:bytes) -> bool:
    return ipaddress.IPv4Address(bytes(interface)).is_loopback

def _check(sock:socket.socket, address:object, what:str) -> None:
    if (sock.family != socket.AF_INET) or not isinstance(address, tuple):
        return
    try:
        ip = ipaddress.IPv4Address(socket.gethostbyname(address[0]) if address[0] else '0.0.0.0')
    except (OSError, ValueError):
        return
    if ip.is_loopback or ip.is_unspecified:
        return
    if ip.is_multicast:
        if _loopback(sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, 4)):
            return
        raise NetworkReached(f'{what} {address}: multicast not sent by loopback')
    if (str(ip) not in _host_addresses()):
        raise NetworkReached(f'{what} {address}: outside this host')

def install() -> None:
    '''Refuse, from now on in this process, every socket operation above.
    Does nothing when LIVE is set.'''
    if live():
        return
    cls = socket.socket
    sendto, sendmsg, connect, connect_ex, setsockopt = cls.sendto, cls.sendmsg, cls.connect, cls.connect_ex, cls.setsockopt

    def guarded_sendto(self, data, *args):
        _check(self, args[-1], 'sendto')
        return sendto(self, data, *args)
    def guarded_sendmsg(self, buffers, ancdata=(), flags=0, address=None):
        if (address is not None):
            _check(self, address, 'sendmsg')
            return sendmsg(self, buffers, ancdata, flags, address)
        return sendmsg(self, buffers, ancdata, flags)
    def guarded_connect(self, address):
        _check(self, address, 'connect')
        return connect(self, address)
    def guarded_connect_ex(self, address):
        _check(self, address, 'connect')
        return connect_ex(self, address)
    def guarded_setsockopt(self, level, option, value, *rest):
        if (level == socket.IPPROTO_IP) and (option == socket.IP_ADD_MEMBERSHIP) and isinstance(value, (bytes, bytearray)):
            interface = bytes(value[4:8])
            if not _loopback(interface):
                raise NetworkReached(f'joining {socket.inet_ntoa(bytes(value[:4]))} on '
                                     f'{socket.inet_ntoa(interface)}, not loopback')
        return setsockopt(self, level, option, value, *rest)

    cls.sendto = guarded_sendto                 # type: ignore[method-assign]
    cls.sendmsg = guarded_sendmsg               # type: ignore[method-assign]
    cls.connect = guarded_connect               # type: ignore[method-assign]
    cls.connect_ex = guarded_connect_ex         # type: ignore[method-assign]
    cls.setsockopt = guarded_setsockopt         # type: ignore[method-assign]
