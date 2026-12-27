######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''A unit's AES67 export (0x43 sub 7, 8 and 9, features entry type 6).

The export is reported in an entry about the device itself, id 0xFF: flags at
8 and the play-out offset at 12. Every other byte of that entry is poisoned, so
a field read at the wrong offset or width shows.

Each command is asserted in both directions: every refusal sits next to a
command that goes out, to a unit that reports an export.
'''

import asyncio, os, struct, sys, logging, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import AudioFeatures, DeviceFeature, MxrDeviceUid
from mx_remote.proto.Factory import create_mxr_frame

ADDR = ('192.0.2.9', 8812)
mx = mx_remote.Remote(open_connection=False)
mx._uid = bytes(range(0x20, 0x30))

# The flags, written out so a wrong constant in the library cannot agree with
# itself here.
EXPORT, FLOW, CLEAR, OUTPUT, SUPPORTED = 1 << 0, 1 << 1, 1 << 2, 1 << 3, 1 << 4

def uid(n):
    return bytes([n]) * 16

def name(s, sz=16):
    b = s.encode('ascii')[:sz]
    return b + bytes(sz - len(b))

def rx(sender, opcode, payload=b'', at=None):
    frame = bytearray(create_mxr_frame(sender, opcode, payload))
    frame[2] = 0x2B
    mx.process_frame(time.time() if at is None else at, bytes(frame), ADDR)

def hello(n):
    rx(uid(n), 0x00, struct.pack('<H', 0x2B) + name('ONEIP') + name('P8SN12345678')
                   + name('5.0.0') + struct.pack('<I', int(DeviceFeature.ONEIP_SINK)))
    return mx.get_by_uid(MxrDeviceUid(uid(n)))

def tree(reporter, export=None, entry_id=0xFF):
    '''One output endpoint, and when export is (flags, offset) an AES67 entry.'''
    p = bytearray(36 + 16)
    p[4:20] = reporter
    p[28:30] = struct.pack('<H', 1)
    p[36], p[37] = 0, 1
    p[44:48] = struct.pack('<I', AudioFeatures.FEATURE_OUTPUT)
    if export is not None:
        flags, offset = export
        entry = bytearray([0xA5] * 16)
        entry[0], entry[1] = entry_id, 6
        entry[8:12] = struct.pack('<I', flags)
        entry[12:16] = struct.pack('<I', offset)
        p += entry
        p[28:30] = struct.pack('<H', 2)
    return bytes(p)

# ------------------------------------------------------------------- reading

dev = hello(0x10)
calls = []
dev.register_callback(lambda d: calls.append(d))
rx(uid(0x10), 0x43, tree(uid(0x10)))
assert dev.audio_endpoints.aes67 is None, 'a unit that reports no export'

rx(uid(0x10), 0x43, tree(uid(0x10), (EXPORT | FLOW | CLEAR, 5000)))
export = dev.audio_endpoints.aes67
assert export is not None, 'the export was not read'
assert int(export.flags) == EXPORT | FLOW | CLEAR, export
assert export.exported and export.offset_us == 5000, export
assert list(dev.audio_endpoints.endpoints) == [0], 'the device entry became an endpoint'
print('reading     : flags at 8, offset at 12, from the entry about the device')

n = len(calls)
rx(uid(0x10), 0x43, tree(uid(0x10), (EXPORT | FLOW | CLEAR, 5000)))
assert len(calls) == n, 'an unchanged report was reported as a change'
rx(uid(0x10), 0x43, tree(uid(0x10), (EXPORT | FLOW, 5000)))
assert len(calls) == n + 1, 'the flow going encrypted was not reported'
assert not dev.audio_endpoints.aes67.exported, 'a flow marked but encrypted counts as exported'
print('reading     : a change to the export alone is a change')

rx(uid(0x10), 0x43, tree(uid(0x10), (0x80000000 | EXPORT, 0)))
assert int(dev.audio_endpoints.aes67.flags) == 0x80000000 | EXPORT, 'a bit with no name was lost'
rx(uid(0x10), 0x43, tree(uid(0x10), (EXPORT, 0), entry_id=1))
assert dev.audio_endpoints.aes67 is None, 'an AES67 entry about an endpoint was taken as the device\'s'
print('reading     : unnamed bits kept; only the entry about the device itself')

# Either mark exports the flow, and only while it goes out unencrypted.
for flags, exported in ((EXPORT | CLEAR, True), (OUTPUT | CLEAR, True), (EXPORT | OUTPUT | CLEAR, True),
                        (OUTPUT, False), (EXPORT, False), (FLOW | CLEAR, False),
                        (SUPPORTED | FLOW | CLEAR, False)):
    e = mx_remote.Aes67Export(flags=mx_remote.Aes67Flag(flags), offset_us=0)
    assert e.exported is exported, f'{flags:#07b}'
print('reading     : exported is either mark, and clear')

# A command another management application sends caches nothing: the unit
# reports its endpoints again once it has acted.
rx(uid(0x10), 0x43, tree(uid(0x10), (0, 0)))
MANAGER = uid(0x30)
rx(MANAGER, 0x00, struct.pack('<H', 0x2F) + name('MXR Python') + name('P9SN00000000')
                 + name('8.0.0') + struct.pack('<I', int(DeviceFeature.MANAGER)))
class Warnings(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []
    def emit(self, record):
        self.records.append(record)
warned = Warnings()
logging.getLogger('mx_remote').addHandler(warned)
logging.disable(logging.NOTSET)
for sub in (7, 8, 9):
    rx(MANAGER, 0x43, struct.pack('<H', sub) + bytes(2) + uid(0x10) + struct.pack('<HHI', 0xFF, 0, 1000))
    assert dev.audio_endpoints.aes67 == mx_remote.Aes67Export(flags=mx_remote.Aes67Flag(0), offset_us=0), sub
logging.disable(logging.CRITICAL)
logging.getLogger('mx_remote').removeHandler(warned)
assert warned.records == [], [r.getMessage() for r in warned.records]
from mx_remote.proto.Factory import process_mxr_frame
for sub, says in ((7, ': 1'), (8, ': 1000 us'), (9, ': 1')):
    f = process_mxr_frame(mx, 0.0, create_mxr_frame(MANAGER, 0x43, struct.pack('<H', sub) + bytes(2) + uid(0x10)
                                                    + struct.pack('<HHI', 0xFF, 0, {7: 1, 8: 1000, 9: 1}[sub])), ADDR)
    assert str(f).startswith('audio AES67') and str(f).endswith(says), str(f)
print('reading     : a command another application sends caches nothing, quietly')

# --------------------------------------------------------------------- writing

sent = []
mx.transmit = lambda data, to=None: (sent.append(data), len(data))[1]

def call(coro):
    return asyncio.new_event_loop().run_until_complete(coro)

def refused(coro, why):
    n = len(sent)
    assert call(coro) is False, why
    assert len(sent) == n, f'{why}: refused, but transmitted anyway'

without = hello(0x11)
rx(uid(0x11), 0x43, tree(uid(0x11)))
unreported = hello(0x12)
refused(without.set_aes67_export(True), 'a unit that reports no export')
refused(unreported.set_aes67_export(True), 'a unit that reported no endpoints')
refused(without.set_aes67_offset(5000), 'an offset to a unit that reports no export')
for offset in (999, 20001):
    refused(dev.set_aes67_offset(offset), f'an offset of {offset} us')

n = len(calls)
assert call(dev.set_aes67_export(True)) is True
p = sent[-1][24:]
assert int.from_bytes(sent[-1][20:22], 'little') == 0x43
assert len(p) == 28, len(p)
assert p[:2] == bytes([7, 0]), 'the AES67_EXPORT sub-opcode'
assert p[4:20] == uid(0x10)
assert p[20:28] == bytes([0xFF, 0, 0, 0, 1, 0, 0, 0]), p[20:28].hex()
assert int(dev.audio_endpoints.aes67.flags) == EXPORT, 'the mark was not held'
assert len(calls) == n + 1, 'holding the mark was not reported'
print('export      : sub-opcode 7 about the device, held until it reports')

for offset in (0, 1000, 20000):
    assert call(dev.set_aes67_offset(offset)) is True, offset
    p = sent[-1][24:]
    assert p[:2] == bytes([8, 0]), 'the AES67_OFFSET sub-opcode'
    assert p[20:22] == bytes([0xFF, 0])
    assert p[24:28] == struct.pack('<I', offset), p.hex()
    assert dev.audio_endpoints.aes67.offset_us == offset, 'the offset was not held'
    assert int(dev.audio_endpoints.aes67.flags) == EXPORT, 'the offset lost the mark'
print('offset      : sub-opcode 8, 0 or 1000 to 20000 us')

assert call(dev.set_aes67_export(False)) is True
assert sent[-1][24 + 24:] == bytes(4), 'unmark'
assert int(dev.audio_endpoints.aes67.flags) == 0, 'the unmark was not held'

# A report the unit sent before it took the command does not undo it.
call(dev.set_aes67_export(True))
rx(uid(0x10), 0x43, tree(uid(0x10), (0, 0)), at=0.0)
assert int(dev.audio_endpoints.aes67.flags) == EXPORT, 'a report from before the command undid the mark'
print('export      : unmarked, and a stale report ignored')

# The mesh controller's mark goes only to a unit that reports it takes it.
older = hello(0x13)
rx(uid(0x13), 0x43, tree(uid(0x13), (EXPORT, 0)))
refused(older.set_aes67_output_export(True), 'output export to a unit without OUTPUT_EXPORT_SUPPORTED')
refused(without.set_aes67_output_export(True), 'output export to a unit that reports no export')
refused(unreported.set_aes67_output_export(True), 'output export to a unit that reported no endpoints')
assert call(older.set_aes67_export(True)) is True, 'the installer\'s mark needs no OUTPUT_EXPORT_SUPPORTED'

newer = hello(0x14)
rx(uid(0x14), 0x43, tree(uid(0x14), (SUPPORTED | EXPORT, 0)))
n = len(calls)
assert call(newer.set_aes67_output_export(True)) is True
p = sent[-1][24:]
assert len(p) == 28, len(p)
assert p[:4] == bytes([9, 0, 0, 0]), 'the AES67_OUTPUT_EXPORT sub-opcode'
assert p[4:20] == uid(0x14)
assert p[20:28] == bytes([0xFF, 0, 0, 0, 1, 0, 0, 0]), p[20:28].hex()
assert int(newer.audio_endpoints.aes67.flags) == SUPPORTED | OUTPUT | EXPORT, 'the mark was not held'
assert call(newer.set_aes67_output_export(False)) is True
assert sent[-1][24 + 24:] == bytes(4), 'clear'
assert int(newer.audio_endpoints.aes67.flags) == SUPPORTED | EXPORT, 'the clear was not held, or took EXPORT'
print('output      : sub-opcode 9, only where supported, held beside EXPORT')


# ------------------------------------------------------------ the confirmation
# For 500 ms after an AES67 command only a features report showing what was
# commanded is taken. Links reports are taken throughout.
GUARD, WAITING = 0.5, 1 << 7
STALE = 0x100  # a bit with no name, marking a report that has to be ignored

def export_of(d):
    e = d.audio_endpoints.aes67
    return None if e is None else (int(e.flags), e.offset_us)

def unit(n, flags, offset=0):
    d = hello(n)
    rx(uid(n), 0x43, tree(uid(n), (flags, offset)))
    assert export_of(d) == (flags, offset)
    return d

def links(n, far):
    return struct.pack('<H', 5) + bytes(2) + uid(n) + struct.pack('<H', 1) + bytes(2) \
        + struct.pack('<BB', 0, 0) + bytes(2) + uid(far)

d = unit(0x40, SUPPORTED)
assert call(d.set_aes67_export(True)) is True
at = d._aes67_commanded + 0.1
rx(uid(0x40), 0x43, tree(uid(0x40), (SUPPORTED | STALE, 0)), at=at)
assert export_of(d) == (SUPPORTED | EXPORT, 0), 'a report without the mark undid it'
rx(uid(0x40), 0x43, tree(uid(0x40)), at=at)
assert export_of(d) == (SUPPORTED | EXPORT, 0), 'a report without an export undid the mark'
rx(uid(0x40), 0x43, links(0x40, 0x10), at=at)
assert d.audio_endpoint_by_id(0).link(mx) is dev.audio_endpoint_by_id(0), 'an AES67 command blocked a links report'
rx(uid(0x40), 0x43, tree(uid(0x40), (SUPPORTED | EXPORT | FLOW | CLEAR, 7000)), at=at)
assert export_of(d) == (SUPPORTED | EXPORT | FLOW | CLEAR, 7000), 'the confirming report was ignored'
assert d.audio_reported == at, 'the confirming report did not count'
rx(uid(0x40), 0x43, tree(uid(0x40), (SUPPORTED | STALE, 0)), at=at + 0.1)
assert export_of(d) == (SUPPORTED | EXPORT | FLOW | CLEAR, 7000), 'a stale report after the confirming one was taken'
rx(uid(0x40), 0x43, tree(uid(0x40), (SUPPORTED, 0)), at=d._aes67_commanded + GUARD)
assert export_of(d) == (SUPPORTED, 0), 'the guard outlived 500 ms'
print('confirmed   : a report showing the command is taken at once, a stale one not')

d = unit(0x41, SUPPORTED | EXPORT)
assert call(d.set_aes67_export(False)) is True
rx(uid(0x41), 0x43, tree(uid(0x41), (SUPPORTED | EXPORT | STALE, 0)), at=d._aes67_commanded + 0.1)
assert export_of(d) == (SUPPORTED, 0), 'a report still marked undid the unmark'
rx(uid(0x41), 0x43, tree(uid(0x41), (SUPPORTED | FLOW, 0)), at=d._aes67_commanded + 0.1)
assert export_of(d) == (SUPPORTED | FLOW, 0), 'the report confirming an unmark was ignored'

# A bit with no name neither goes missing in what is held nor keeps a report
# from confirming.
d = unit(0x47, SUPPORTED | EXPORT | STALE)
assert call(d.set_aes67_export(False)) is True
assert export_of(d) == (SUPPORTED | STALE, 0), 'the hold lost a bit with no name'
rx(uid(0x47), 0x43, tree(uid(0x47), (SUPPORTED | FLOW | STALE, 0)), at=d._aes67_commanded + 0.1)
assert export_of(d) == (SUPPORTED | FLOW | STALE, 0), 'a bit with no name kept a report from confirming'

# Commands add up, the later one winning where two set the same.
d = unit(0x42, SUPPORTED)
for command in (d.set_aes67_export(True), d.set_aes67_offset(5000), d.set_aes67_output_export(True),
                d.set_aes67_offset(6000), d.set_aes67_export(False)):
    assert call(command) is True
assert export_of(d) == (SUPPORTED | OUTPUT, 6000)
at = d._aes67_commanded + 0.1
for what, flags, offset in (('the first offset', OUTPUT, 5000), ('no output mark', 0, 6000),
                            ('the mark cleared since', OUTPUT | EXPORT, 6000)):
    rx(uid(0x42), 0x43, tree(uid(0x42), (SUPPORTED | STALE | flags, offset)), at=at)
    assert export_of(d) == (SUPPORTED | OUTPUT, 6000), f'taken with {what}'
rx(uid(0x42), 0x43, tree(uid(0x42), (SUPPORTED | OUTPUT | FLOW, 6000)), at=at)
assert export_of(d) == (SUPPORTED | OUTPUT | FLOW, 6000), 'a report showing them all was ignored'

# A command older than the guard no longer has to be shown.
d = unit(0x43, SUPPORTED)
assert call(d.set_aes67_export(True)) is True
d._aes67_commanded -= GUARD
assert call(d.set_aes67_offset(5000)) is True
rx(uid(0x43), 0x43, tree(uid(0x43), (SUPPORTED, 5000)), at=d._aes67_commanded + 0.1)
assert export_of(d) == (SUPPORTED, 5000), 'a command from before the guard still had to be shown'
print('added up    : every command within 500 ms has to show, the later winning')

# Links behind a features report held back by an AES67 command still apply; one
# held back by another audio command is ignored whole.
for n, other in ((0x48, False), (0x49, True)):
    d = unit(n, SUPPORTED)
    assert call(d.set_aes67_export(True)) is True
    if other:
        d.audio_commanded()
    rx(uid(n), 0x43, tree(uid(n), (SUPPORTED | STALE, 0)) + links(n, 0x10)[20:], at=d._aes67_commanded + 0.1)
    assert export_of(d) == (SUPPORTED | EXPORT, 0), 'the report was not held back'
    linked = d.audio_endpoint_by_id(0).link(mx)
    assert linked is (None if other else dev.audio_endpoint_by_id(0)), f'links, other command {other}: {linked}'
print('links       : behind a held back report, applied unless another command holds it')

# Another audio command blocks both reports, whatever an AES67 one allows.
d = unit(0x44, SUPPORTED)
assert call(d.set_aes67_export(True)) is True
d.audio_commanded()
at = d._audio_commanded + 0.1
rx(uid(0x44), 0x43, tree(uid(0x44), (SUPPORTED | EXPORT | FLOW, 0)), at=at)
rx(uid(0x44), 0x43, links(0x44, 0x10), at=at)
assert export_of(d) == (SUPPORTED | EXPORT, 0), 'a features report got past another audio command'
assert d.audio_endpoint_by_id(0).link(mx) is None, 'a links report got past another audio command'
print('other       : a mute, trigger, lock or route still blocks both reports')

# ------------------------------------------------------------- held after boot
assert int(mx_remote.Aes67Flag.OUTPUT_EXPORT_WAITING) == WAITING
for on in (True, False):
    d = unit(0x45, SUPPORTED | WAITING)
    mark = OUTPUT if on else 0
    n = len(sent)
    assert call(d.set_aes67_output_export(on)) is True
    assert len(sent) == n + 1 and sent[-1][24:26] == bytes([9, 0]) and sent[-1][48] == int(on)
    assert export_of(d) == (SUPPORTED | WAITING | mark, 0), 'the hold cleared OUTPUT_EXPORT_WAITING'
    at = d._aes67_commanded + 0.1
    rx(uid(0x45), 0x43, tree(uid(0x45), (SUPPORTED | WAITING | STALE | mark, 0)), at=at)
    assert export_of(d) == (SUPPORTED | WAITING | mark, 0), 'a unit still waiting counted as having taken it'
    rx(uid(0x45), 0x43, tree(uid(0x45), (SUPPORTED | mark, 0)), at=at)
    assert export_of(d) == (SUPPORTED | mark, 0), 'the unit no longer waiting was ignored'
    d._aes67_command = None
d = unit(0x46, SUPPORTED | WAITING)
assert call(d.set_aes67_export(True)) is True
rx(uid(0x46), 0x43, tree(uid(0x46), (SUPPORTED | WAITING | EXPORT | FLOW, 0)), at=d._aes67_commanded + 0.1)
assert export_of(d) == (SUPPORTED | WAITING | EXPORT | FLOW, 0), 'waiting held back the installer\'s mark'
print('waiting     : cleared by a report only, and no confirmation while it is set')

# -------------------------------------------------------------------- restarts
from datetime import timedelta
plain = DeviceFeature.ONEIP_SINK

def rehello(n, features=plain):
    rx(uid(n), 0x00, struct.pack('<H', 0x2B) + name('ONEIP') + name('P8SN12345678')
                   + name('5.0.0') + struct.pack('<I', int(features)))

def why_refused(d):
    caught = Warnings()
    logging.getLogger('mx_remote').addHandler(caught)
    logging.disable(logging.NOTSET)
    try:
        for command in (d.set_aes67_export(True), d.set_aes67_offset(5000), d.set_aes67_output_export(True)):
            refused(command, 'a unit without an export')
    finally:
        logging.disable(logging.CRITICAL)
        logging.getLogger('mx_remote').removeHandler(caught)
    assert len(caught.records) == 3
    return {r.getMessage().split(': ', 1)[1] for r in caught.records}

NONE_REPORTED = {'it reports no AES67 export'}
for k, (what, features, silence) in enumerate((('went offline', plain, 120),
                                               ('flipped its reboot toggle', plain | DeviceFeature.BOOT_BIT, 0),
                                               ('announced a reboot', plain | DeviceFeature.STATUS_REBOOTING, 0))):
    n = 0x50 + k
    d = unit(n, SUPPORTED | EXPORT | FLOW | CLEAR)
    rehello(n)
    assert d.audio_endpoints.aes67 is not None, f'a plain hello dropped it ({what})'
    assert call(d.set_aes67_offset(5000)) is True
    seen = []
    d.register_callback(seen.append)
    d._last_ping -= timedelta(seconds=silence)
    rehello(n, features)
    assert d.audio_endpoints.aes67 is None, f'kept after it {what}'
    assert list(d.audio_endpoints.endpoints) == [0], f'the endpoints went too after it {what}'
    assert len(seen) == 1, f'announced {len(seen)} times after it {what}'
    unreported = why_refused(d)
    assert len(unreported) == 1 and unreported != NONE_REPORTED, unreported

    # The offset commanded before the restart needs no showing after it.
    rx(uid(n), 0x43, tree(uid(n), (SUPPORTED, 0)), at=d._aes67_commanded + 0.1)
    assert export_of(d) == (SUPPORTED, 0), f'a command from before it {what} blocked the report'
    d.unregister_callback(seen.append)

d = unit(0x54, SUPPORTED)
rx(uid(0x54), 0x43, tree(uid(0x54)))
assert why_refused(d) == NONE_REPORTED
seen = []
d.register_callback(seen.append)
d._last_ping -= timedelta(seconds=120)
rehello(0x54)
assert seen == [], 'a restart with no export to drop was announced'
rx(uid(0x54), 0x43, tree(uid(0x54)))
assert why_refused(d) == NONE_REPORTED, 'a report after the restart did not count'
print('restart     : a hello showing a possible restart drops the export alone')

# The restart shows while the command's frame goes out.
d = unit(0x55, SUPPORTED)
transmit = mx.transmit
def restarting(data, to=None):
    rehello(0x55, plain | DeviceFeature.BOOT_BIT)
    return transmit(data, to)
mx.transmit = restarting
assert call(d.set_aes67_export(True)) is True
mx.transmit = transmit
assert d.audio_endpoints.aes67 is None, 'holding the mark brought the dropped export back'
rx(uid(0x55), 0x43, tree(uid(0x55), (SUPPORTED, 0)))
assert export_of(d) == (SUPPORTED, 0), 'the command from before the restart blocked the report'
print('restart     : one seen while a command goes out is not undone by it')

print('ALL OK')
