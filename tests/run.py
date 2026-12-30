######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''Run every protocol test. Exits non-zero on the first failure.

    python tests/run.py            all suites
    python tests/run.py e2e stats  named suites only

Each suite is a standalone script with no test framework behind it, so it can
also be run on its own. A suite prints what it decoded and ends with ALL OK.

Run from here, a suite's sockets are kept off every network (tests/loopback.py):
a suite that would reach one fails.
'''

import os
import subprocess
import sys

SUITES = [
    'offnet',       # a suite run from here cannot reach a network
    'smoke',        # constants, protocol version, opcode table
    'proto_stamp',  # header protocol version stamped per opcode
    'e2e',          # hello, paged bay config and links, signal status
    'merge',        # V2IP device config field-by-field merge
    'newops',       # opcodes decoded per their firmware struct
    'offsets',      # field offsets against the C layout
    'audio_ir',     # audio source orientation, IR timing offsets
    'rcsettings',   # RC settings, including bitfield packing
    'unknowns',     # unknown enum values must not raise
    'stats',        # V2IP stats block boundaries
    'wirelayout',   # frames a widened or shifted field reads differently
    'sources',      # stream source validity
    'structs',      # alignment padding, u16 bays, packed records
    'roundtrip',    # our builders replayed through our decoders
    'entry',        # the layer the runtime enters at
    'complete',     # when a device counts as fully described
    'handlers_cover',  # the handlers no other suite reaches
    'idempotent',   # the same frame applied twice changes nothing the second time
    'reports',      # state a device reports, kept with an event on a change
    'requested',    # what one device asks of another, reported and not acted on
    'notices',      # what a device reports as an event
    'clipping',     # an amplifier output's clip level, and when it is dropped
    'audioswitch',  # mute, trigger and lock: sent, held, and seen from others
    'commands',     # video wall, signal status, pulse and stream addresses
    'available',    # the sources an output can select
    'powerstate',   # a display that is switching does not jump back
    'clientopts',   # interface by name, announce uid, hello MACs, signal mode
    'handlers',     # which frame handlers the suites above execute
    'txresult',     # a command reports success only when its frame was sent
    'vdetails',     # Bay.video_details prefers a report over the config snapshot
    'protogate',    # a frame is not sent to a device that cannot receive it
    'hello',        # a client announces itself on a clock, not on receipt
    'offline',      # a device that stopped answering is reported gone
    'wirefix',      # layouts and sentinels no protocol version signals
    'lengths',      # no payload length raises out of a handler
    'v2ipsubject',  # a V2IP config belongs to the device its payload names
    'v2ipscaling',  # writing a sink's scaling block, and the cache after it
    'v2ipsettings', # a V2IP device's settings, read and written
    'ping',         # a ping is answered with a hello, and sent only where answered
    'mesh',         # the time zone, time and settings a whole mesh shares
    'v2ipvlan',     # a V2IP device's VLAN configuration, read and written
    'v2ipptp',      # a V2IP device's PTP state
    'unit',         # a unit's status report, and the commands sent to one unit
    'v2iptestcard', # a V2IP sink's test pattern, tone and lip-sync flash
    'audiolock',    # an audio endpoint's status, and locking its source
    'aes67',        # a unit's AES67 export: its report, marking it and its offset
    'ampcontrol',   # a ProAmp8's Dolby settings, routing a zone, and an unrouted zone
    'audioroute',   # audio routes across units, and what a sent audio command holds
    'staterequest', # a device that may have missed state is asked for it
    'routes',       # what a OneIP output is routed to, as the frames a unit acts on move it
    'meshbays',     # the bays a unit lists for other units, from its mappings
    'meshmodule',   # replacing a mesh unit, and the settings a mesh keeps of its units
    'portmetadata', # the port metadata a mesh keeps, as a member and as controller
    'controllerstate',  # a dedicated controller's hello
    'v2ipsdp',      # what a OneIP output plays from a session description
    'privacy',      # how a OneIP source unit encrypts its streams
    'thirdparty',   # applications' own messages, sent and received
    'meshcontrol',  # the mesh controller role and what a controller sends
    'endpoints',    # both endpoints a unit has, and each frame's endpoints
    'registry',     # the device registry kept as a unit keeps it
    'oneiproute',   # a OneIP output unit routed and unrouted as a controller does
    'privacyannounce',  # this client's report of how its own streams are encrypted
    'oneipunit',    # this client as a OneIP unit: its description and what it takes from the mesh
    'connect',      # the Pulse-Eight device a connect frame names on a bay
    'edid',         # EDIDs asked of a unit, and the ones units report
    'baycontent',   # what the source on an input is showing
    'osdsync',      # overlay sync, watched and sent
    'osdpreview',   # an overlay sync previewed on one unit, held, committed or reverted
    'proxyfound',   # a controller's driver proxy, found by its PROXY ANNOUNCE
    'proxy',        # a client joined to a controller's driver proxy (needs mx_remote[proxy])
    'authwire',     # frame authentication's wire format against the reference vectors (needs mx_remote[auth])
    'authengine',   # what a unit takes, signs and keys under frame authentication (needs mx_remote[auth])
    'authremote',   # clients pairing and signing over frame authentication (needs mx_remote[auth])
    'osdmessage',   # the message on a unit's output, read and written
    'downmix',      # how a OneIP output mixes down to stereo, read and written
    'controllerset', # what a mesh controller sets on a OneIP unit
    'preview',      # the group a OneIP device sends its live preview to
    'rtpjpeg',      # RFC 2435 pictures put back together from a live preview
    'previewrx',    # receiving a unit's live preview: joining, decrypting, following
    'previewproxy', # a live preview behind a driver proxy: the key from the controller, and its relay
    'proxypreset',  # the mesh's network preset behind a driver proxy: switched, reported, and absent
    'volumeguard',  # a volume command against the stale reports that follow it
    'uid',          # a device uid's text, and what it equals
    'deprecated',   # the V2IP names 5.11.0 exported still resolve, with a warning
]

_GUARDED = '''
import os, runpy, sys
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
import loopback
loopback.install()
runpy.run_path(sys.argv[0], run_name='__main__')
'''
'''Runs the suite named by the first argument with loopback.install() in force.'''

def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    wanted = sys.argv[1:] or SUITES
    for name in wanted:
        if name not in SUITES:
            print(f'unknown suite: {name}')
            return 2
        # -B: a suite that imports a stale .pyc reports on code that is no
        # longer in the tree, and reports it as a pass.
        r = subprocess.run([sys.executable, '-B', '-c', _GUARDED, os.path.join(here, name + '.py')],
                           capture_output=True, text=True)
        ok = (r.returncode == 0) and ('ALL OK' in r.stdout)
        print(f'{name:<12} {"ok" if ok else "FAILED"}')
        if not ok:
            print(r.stdout, end='')
            print(r.stderr, end='', file=sys.stderr)
            return 1
    print(f'\n{len(wanted)} suites ok')
    return 0

if __name__ == '__main__':
    sys.exit(main())
