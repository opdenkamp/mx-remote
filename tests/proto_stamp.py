import os, sys, logging, re, pathlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote.proto.FrameBase import FrameBase
from mx_remote.proto.Constants import MXR_OPCODE_VERSIONS, MXR_PROTOCOL_VERSION

mx = mx_remote.Remote(open_connection=False)
mx._uid = bytes(range(1, 17))   # normally loaded from disk on connect

# the header protocol byte lives at offset 2
def stamped(frame):
    return frame.header.data[2]

# 1. the default now follows the opcode, not the build
f = FrameBase.construct_base(mxr=mx, opcode=0x00)          # hello
assert stamped(f) == 0x01, hex(stamped(f))
f = FrameBase.construct_base(mxr=mx, opcode=0x3C)          # v2ip device cfg
assert stamped(f) == 0x11, hex(stamped(f))
f = FrameBase.construct_base(mxr=mx, opcode=0x49)          # videowall
assert stamped(f) == 0x28, hex(stamped(f))
f = FrameBase.construct_base(mxr=mx, opcode=0x7F)          # unknown: fall back
assert stamped(f) == MXR_PROTOCOL_VERSION, hex(stamped(f))
# an explicit value still wins
f = FrameBase.construct_base(mxr=mx, opcode=0x00, protocol=0x20)
assert stamped(f) == 0x20, hex(stamped(f))
print('construct_base : opcode version by default, explicit override honoured')

# 2. no frame the library actually builds may exceed the ProAmp8 / AmpOS cap of 0x22
PROAMP8_CAP = 0x22
# Except an opcode that did not exist below its own row: no ProAmp8 build has a
# handler for it, so no stamp would reach one, and each is stamped exactly at its
# row rather than above it.
ABOVE_CAP = {
    0x49: 'V2IP_VIDEOWALL',
    0x4A: 'SYS_PING',
    0x4B: 'TIME_ZONE',
    0x4C: 'V2IP_SETTINGS_ALL',
    0x4D: 'TIME',
    0x4E: 'V2IP_TESTCARD',
    0x50: 'SYS_UNIT_COMMAND',
    0x52: 'V2IP_SINK_SDP',
    0x53: 'V2IP_OSD_SYNC',
    0x4F: 'SYS_UNIT_STATUS',
    0x54: 'V2IP_PRIVACY',
    0x56: 'MESH_REPLACE',
    0x57: 'MESH_CONFIG',
    0x58: 'CONTROLLER_STATE',
}
root = pathlib.Path(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'mx_remote', 'proto'))
# Calls only. The pattern also matches the def in FrameBase, which carries a
# type annotation rather than an opcode - exclude it by name rather than
# letting it fall through as unreadable, or a real unreadable call hides
# behind it.
call = re.compile(r'(?<!def )construct_base\((.*?)\)', re.S)
bad, unparsed, checked = [], [], 0
for path in sorted(root.glob('Frame*.py')):
    for args in call.findall(path.read_text(encoding='utf-8')):
        m = re.search(r'opcode\s*=\s*(0x[0-9A-Fa-f]+|\d+|_OPCODE)', args)
        if not m:
            # A site whose opcode this cannot read is unchecked, not compliant.
            # Skipping it silently is how a call written with a named constant
            # would leave the scan green while never being looked at.
            unparsed.append(f'{path.name}: {args.strip()[:60]}')
            continue
        raw = m.group(1)
        if raw == '_OPCODE':
            opcode = 0x24                       # FrameV2IPManualSourceSwitch
        else:
            opcode = int(raw, 0)
        pm = re.search(r'protocol\s*=\s*(0x[0-9A-Fa-f]+|\d+)', args)
        proto = int(pm.group(1), 0) if pm else FrameBase.opcode_protocol(opcode)
        checked += 1
        table = MXR_OPCODE_VERSIONS.get(opcode)
        note = '' if (table is None or proto == table) else f'  (explicit; table says 0x{table:02X})'
        if (table is None):
            # Falls back to this build's own version, which moves with every
            # protocol bump and so stops reaching the devices the opcode was for.
            bad.append(f'{path.name}: opcode 0x{opcode:02X} has no row in MXR_OPCODE_VERSIONS')
        elif (opcode in ABOVE_CAP) and (proto == table):
            pass
        elif proto > PROAMP8_CAP:
            bad.append(f'{path.name}: opcode 0x{opcode:02X} stamps 0x{proto:02X}{note}')
        elif note:
            print(f'  over-stamp   : {path.name} opcode 0x{opcode:02X} -> 0x{proto:02X}{note}')
# A scan that finds nothing passes every assertion made about what it found, so
# the count is asserted too, and before the unparsed list is read - an empty one
# means nothing matched just as readily as it means nothing was unreadable. A
# floor rather than an exact number: a call site that passes its opcode
# positionally is skipped by design, so the two counts need not match.
MIN_SITES = 30
assert checked >= MIN_SITES, \
    f'only {checked} call sites matched, expected at least {MIN_SITES} - the scan is finding nothing'
if unparsed:
    print('construct_base sites whose opcode could not be read:')
    for u in unparsed:
        print(f'  {u}')
assert not unparsed, f'{len(unparsed)} transmit sites went unchecked'
print(f'tx frames      : {checked} construct_base call sites checked')
if bad:
    print('\nSTAMPED WRONG:')
    for b in bad:
        print('  ' + b)
    raise SystemExit(1)
print(f'cap            : none exceed 0x{PROAMP8_CAP:02X}')

# The scan above only inspects the sends it recognises, so it cannot notice a
# second way through. These assert the two structural claims the rest of the
# transmit path rests on - one builder, one socket write - because nothing else
# does, and a scan of construct_base calls stays green while someone bypasses
# construct_base entirely.
lib = pathlib.Path(root).parent

def sites(pattern, skip=()):
    '''Every line in the library matching pattern, excluding comments and defs.'''
    found = []
    for path in sorted(lib.rglob('*.py')):
        if path.name in skip:
            continue
        for i, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
            if re.search(pattern, line) and not line.strip().startswith(('#', 'def ')):
                found.append(f'{path.name}:{i}')
    return found

builders = sites(r'FrameHeader\.construct\(', skip=('FrameHeader.py',))
assert len(builders) == 1 and builders[0].startswith('FrameBase.py:'), \
    f'a frame header is built outside construct_base: {builders}'
print(f'builders       : 1 ({builders[0]})')

# Three writes, all in a transport: an endpoint's; an announcer's, which sends
# only the hellos to interfaces this client announces itself on alone; and the
# driver proxy's, which sends only sealed DATA and its own join frames to the
# controller. Every mesh frame reaching that one went through construct_base
# first and is sealed whole.
writers = sites(r'\.sendto\(|\.send\(')
def within(site, module, cls):
    lines = (lib / 'remote' / module).read_text(encoding='utf-8').splitlines()
    line = int(site.split(':')[1])
    owner = next((l for l in reversed(lines[:line]) if l.startswith('class ')), '')
    return site.startswith(f'{module}:') and owner.startswith(f'class {cls}')
owners = sorted(f'{m}:{c}' for m, c in (('ConnectionAsync.py', '_Endpoint'), ('ConnectionAsync.py', 'Announcer'),
                                         ('Proxy.py', 'ProxyConnection'))
                for w in writers if within(w, m, c))
assert len(writers) == 3 and owners == ['ConnectionAsync.py:Announcer', 'ConnectionAsync.py:_Endpoint',
                                        'Proxy.py:ProxyConnection'], \
    f'a socket write outside an endpoint, the announcer and the proxy transport: {writers}'
print(f'socket writes  : 3 ({", ".join(writers)})')

# The PROXY envelope is the one header built outside construct_base, and it
# stamps from the same table.
from mx_remote.proto.FrameProxy import proxy_frame
from mx_remote.proto.Constants import MXR_OPCODE_VERSIONS
assert proxy_frame(bytes(16), b'\x00\x01')[2] == MXR_OPCODE_VERSIONS[0x59] == 0x36
print('proxy envelope : stamped 0x36 from the table')

# Asserting an empty result is vacuous if the name has been renamed, so confirm
# the symbol still exists before concluding nothing calls it.
assert (lib / 'proto' / 'Factory.py').read_text(encoding='utf-8').count('def create_mxr_frame(') == 1, \
    'create_mxr_frame has moved; this check no longer looks at anything'
raw = sites(r'create_mxr_frame\(')
assert not raw, f'create_mxr_frame bypasses construct_base: {raw}'
print('raw builder    : create_mxr_frame has no caller in the library')
print('\nALL OK')
