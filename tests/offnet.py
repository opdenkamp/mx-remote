######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''What tests/loopback.py refuses and allows.

Each refusal is tried so that nothing leaves this host even with the guard
broken: a UDP connect sends no packet, multicast goes with TTL 0, and the join
names an address no interface holds.
'''

import os
import socket
import subprocess
import sys

# Run from run.py, the guard is in force before the suite starts; on its own,
# the suite puts it in force itself.
from_run = ('loopback' in sys.modules)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback      # noqa: E402

if loopback.live():
    print(f'skipped, {loopback.LIVE} lifts the guard')
    print('ALL OK')
    sys.exit(0)
if from_run:
    assert (socket.socket.sendto.__name__ == 'guarded_sendto'), 'run.py did not put the guard in force'
else:
    loopback.install()

def refused(action) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
    try:
        action(s)
    except loopback.NetworkReached:
        return True
    finally:
        s.close()
    return False

OUTSIDE = ('192.0.2.1', 9)
GROUP = ('239.255.77.99', 9)
assert refused(lambda s: s.connect(OUTSIDE)), 'connected outside this host'
assert refused(lambda s: s.connect_ex(OUTSIDE)), 'connected outside this host (connect_ex)'
assert refused(lambda s: s.sendto(b'x', GROUP)), 'multicast sent by the default interface'
assert refused(lambda s: s.sendto(b'x', 0, GROUP)), 'multicast sent with flags by the default interface'
assert refused(lambda s: s.sendmsg([b'x'], [], 0, GROUP)), 'multicast sent by sendmsg'
assert refused(lambda s: s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                      socket.inet_aton(GROUP[0]) + socket.inet_aton('192.0.2.250'))), \
    'joined a group on an interface'
assert refused(lambda s: s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                      socket.inet_aton(GROUP[0]) + socket.inet_aton('0.0.0.0'))), \
    'joined a group on the default interface'
print('refused   : outside this host, multicast and joins off loopback')

def allowed(action) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
    try:
        action(s)
        return True
    finally:
        s.close()

def by_loopback(s):
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton('127.0.0.1'))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP[0]) + socket.inet_aton('127.0.0.1'))
    s.sendto(b'x', GROUP)
assert allowed(lambda s: s.sendto(b'x', ('127.0.0.1', 9)))
assert allowed(lambda s: s.connect(('127.0.0.2', 9)))
assert allowed(by_loopback)
held = loopback._host_addresses() - {'127.0.0.1'}
if held:
    assert allowed(lambda s: s.connect((sorted(held)[0], 9))), 'refused an address this host holds'
print('allowed   : loopback, multicast by loopback, and addresses this host holds')

# LIVE lifts the guard: install() leaves the sockets alone.
lifted = subprocess.run([sys.executable, '-B', '-c', 'import loopback, socket; loopback.install(); '
                         'print(socket.socket.sendto.__name__)'],
                        cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True,
                        env=dict(os.environ, **{loopback.LIVE: '1'}))
assert (lifted.stdout.strip() == 'sendto'), (lifted.stdout, lifted.stderr)
print(f'lifted    : by {loopback.LIVE}=1')

print('ALL OK')
