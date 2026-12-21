######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''The mesh's network preset behind a controller's driver proxy: PRESET_SET,
PRESET_RESULT and PRESET (driver-proxy.md, version 4), the link that holds the
controller's report, and Remote.proxy_set_preset().

The layouts are checked against bytes written out from the spec, not built by
the code under test. Nothing goes on the wire: the controller is a function
the link sends to, and every key is made up. Needs mx_remote[proxy].
'''

import asyncio, os, struct, sys, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
sys.argv = [sys.argv[0]]
import mx_remote
from mx_remote import MxrDeviceUid, ProxyConfig, ProxyKeyPair
from mx_remote.proto.Constants import (OneIPMeshPreset as MP, ProxyAes67OutputState as OS, ProxyPresetStatus as PS,
                                       PROXY_PRESET_WAIT)
from mx_remote.proto.FrameProxy import ProxyAes67Output, ProxyMeshPreset, ProxyPresetResult, preset_set_payload
from mx_remote.remote import Proxy
from mx_remote.remote.Proxy import ProxyConnection, ProxyLink, seal, unseal, session_keys, pair_key, controller_proof

h = bytes.fromhex
UNIT, UNIT2 = h('10' * 16), h('11' * 16)

# ---------------------------------------------------------------- layouts
assert preset_set_payload(MP.AES67) == h('0d0402'), 'PRESET_SET aes67'
assert preset_set_payload(MP.ONEIP) == h('0d0401'), 'PRESET_SET oneip'

TAKEN = h('0e040200')
assert ProxyPresetResult.parse(TAKEN) == ProxyPresetResult(2, PS.TAKEN)
assert ProxyPresetResult(2, PS.TAKEN).payload() == TAKEN
assert ProxyPresetResult.parse(h('0e040905')) == ProxyPresetResult(9, PS.REFUSED), 'an unknown preset asked'
assert ProxyPresetResult.parse(h('0e040209')).status == PS.UNKNOWN, 'a status this library has no name for'
for bad, why in ((TAKEN[:-1], 'cut short'), (h('0e030200'), 'version 3'), (h('0f040200'), 'another sub-op')):
    assert ProxyPresetResult.parse(bad) is None, why

ONE = h('0f040101' + '10' * 16 + '000102')
assert ProxyMeshPreset.parse(ONE) == ProxyMeshPreset(MP.ONEIP, (ProxyAes67Output(MxrDeviceUid(UNIT), 1, OS.NO_FLOW),))
assert ProxyMeshPreset.parse(ONE).payload() == ONE
TWO = h('0f040202' + '10' * 16 + '0001' + '00' + '11' * 16 + '0102' + '07')
assert ProxyMeshPreset.parse(TWO) == ProxyMeshPreset(MP.AES67, (ProxyAes67Output(MxrDeviceUid(UNIT), 1, OS.SENT),
                                                               ProxyAes67Output(MxrDeviceUid(UNIT2), 0x102, OS.UNKNOWN)))
assert ProxyMeshPreset.parse(h('0f04ff00')) == ProxyMeshPreset(MP.NONE), 'no unit reports one'
assert ProxyMeshPreset.parse(h('0f040000')) == ProxyMeshPreset(MP.CUSTOM)
assert ProxyMeshPreset.parse(h('0f040700')).preset == MP.UNKNOWN, 'a preset this library has no name for'
for bad, why in ((ONE[:-1], 'an output cut short'), (TWO[:4] + TWO[4:23], 'one output of two'),
                 (h('0f04ff'), 'no count'), (h('0f03ff00'), 'version 3'), (h('0e04ff00'), 'another sub-op')):
    assert ProxyMeshPreset.parse(bad) is None, why
print('layouts     : PRESET_SET, PRESET_RESULT and PRESET as driver-proxy.md writes them')

# ---------------------------------------------------------------- ProxyLink
SD = h('606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f')
SC = h('404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f')
UD, UC = h('d0' * 16), h('c0' * 16)
ND, NC = h('101112131415161718191a1b1c1d1e1f'), h('202122232425262728292a2b2c2d2e2f')
KEYS = ProxyKeyPair(SD)
PC = ProxyKeyPair(SC).public
CFG = ProxyConfig(controller='192.0.2.2', uplink_uid=MxrDeviceUid(UC), key_pair=KEYS, controller_key=PC, name='x')
KP = pair_key(KEYS, PC, UD, UC)
D2C, C2D = session_keys(KP, ND, NC, UD, UC)
def frame(uid, payload):
    return b'P8\x36\x00' + uid + struct.pack('<HH', 0x59, len(payload)) + payload
def join(link, now):
    token_bytes, Proxy.secrets.token_bytes = Proxy.secrets.token_bytes, lambda n: ND
    try:
        link.tick(now)
    finally:
        Proxy.secrets.token_bytes = token_bytes
    link.on_datagram(frame(UC, b'\x02' + ND + NC), '192.0.2.2', now)
    link.on_datagram(frame(UC, b'\x04\x00\x00\x3c' + ND + NC + controller_proof(KP, ND, NC, UD, UC, 60)),
                     '192.0.2.2', now)
    assert link.joined
class Wire:
    def __init__(self):
        self.sent, self.results, self.changes = [], [], []
    def link(self, answered=None, changed=None):
        return ProxyLink(CFG, UD, lambda d, a: (self.sent.append(d), len(d))[1], lambda f, a: None,
                         lambda s, l: None, lambda: None, None, None,
                         answered or self.results.append, changed or (lambda: self.changes.append(None)))
class Counter:
    n = 0
    def __call__(self):
        Counter.n += 1
        return Counter.n
counter = Counter()
def ctl(link, payload, now, uid=UC):
    link.on_datagram(seal(C2D, UC, counter(), frame(uid, payload)), '192.0.2.2', now)

w = Wire()
link = w.link()
assert not link.set_preset(MP.AES67), 'asked without a session'
join(link, 0.0)
assert link.set_preset(MP.AES67) and unseal(D2C, w.sent[-1])[1] == frame(UD, h('0d0402')), 'PRESET_SET not sealed'
ctl(link, TAKEN, 0.1)
assert w.results == [ProxyPresetResult(2, PS.TAKEN)], w.results
ctl(link, TAKEN, 0.1, uid=h('c2' * 16))
ctl(link, TAKEN[:-1], 0.1)
assert len(w.results) == 1, 'a PRESET_RESULT under another uid, or cut short, was taken'

assert (link.mesh_preset, link.aes67_outputs, link.preset_supported) == (None, (), None)
ctl(link, ONE, 0.2)
assert (link.mesh_preset, link.preset_supported) == (MP.ONEIP, True) and len(w.changes) == 1
assert link.aes67_outputs == (ProxyAes67Output(MxrDeviceUid(UNIT), 1, OS.NO_FLOW),)
ctl(link, ONE, 0.3)
assert len(w.changes) == 1, 'the same PRESET again was reported as a change'
ctl(link, h('0f040101' + '10' * 16 + '000100'), 0.4)
assert len(w.changes) == 2 and link.aes67_outputs[0].state == OS.SENT, 'an output\'s new state was not taken'
ctl(link, TWO, 0.5)
assert len(w.changes) == 3 and link.mesh_preset == MP.AES67 and len(link.aes67_outputs) == 2
ctl(link, ONE, 0.6, uid=h('c2' * 16))
assert link.mesh_preset == MP.AES67, 'a PRESET under another uid was taken'
link.tick(PROXY_PRESET_WAIT + 1.0)
assert link.preset_supported and link.mesh_preset == MP.AES67, 'a controller that sent PRESET was concluded without'
print('link        : PRESET_SET sealed, PRESET_RESULT handed on, PRESET held and each change reported')

# A controller that sends no PRESET within PROXY_PRESET_WAIT of the join has
# none; one that did on an earlier session is concluded anew.
w = Wire()
link = w.link()
join(link, 100.0)
link.tick(100.0 + PROXY_PRESET_WAIT - 0.1)
assert link.preset_supported is None and w.changes == [], 'concluded before the wait was over'
link.tick(100.0 + PROXY_PRESET_WAIT)
assert link.preset_supported is False and link.mesh_preset is None and len(w.changes) == 1
link.tick(100.0 + PROXY_PRESET_WAIT + 1.0)
assert len(w.changes) == 1, 'concluded twice'
ctl(link, ONE, 106.0)
assert link.preset_supported and link.mesh_preset == MP.ONEIP and len(w.changes) == 2, 'a late PRESET was not taken'
link._session = None
join(link, 200.0)
assert link.mesh_preset == MP.ONEIP, 'a rejoin dropped what the controller reported'
link.tick(200.0 + PROXY_PRESET_WAIT)
assert (link.mesh_preset, link.aes67_outputs, link.preset_supported) == (None, (), False), \
    'a rejoin without PRESET kept the earlier session\'s'
assert len(w.changes) == 3
print('wait        : no PRESET within the wait after a join means no preset, concluded once per session')

# ---------------------------------------------------------------- Remote
class Calls(mx_remote.MxrCallbacks):
    def __init__(self):
        self.presets = []
    def on_proxy_mesh_preset(self, preset, outputs):
        self.presets.append((preset, outputs))
calls = Calls()
mx = mx_remote.Remote(open_connection=False, callbacks=calls, proxy=CFG)
mx._uid = UD
wire = Wire()
conn = ProxyConnection(callbacks=mx, config=CFG, local_ip='192.0.2.1')
conn.link = wire.link(mx.on_proxy_preset_result, mx.on_proxy_preset_changed)
conn._closed = False
mx.conn = conn

async def remote():
    link = conn.link
    assert await mx.proxy_set_preset(MP.AES67) is None, 'asked without a session'
    join(link, 0.0)
    for preset in (MP.CUSTOM, MP.NONE, MP.UNKNOWN, 7):
        assert await mx.proxy_set_preset(preset) is None and len(wire.sent) == 2, f'{preset} was written'
    asking = asyncio.ensure_future(mx.proxy_set_preset(MP.AES67))
    other = asyncio.ensure_future(mx.proxy_set_preset(MP.ONEIP))
    await asyncio.sleep(0)
    assert [unseal(D2C, d)[1] for d in wire.sent[-2:]] == [frame(UD, h('0d0402')), frame(UD, h('0d0401'))]
    ctl(link, h('0e040104'), 0.1)
    ctl(link, h('0e040200'), 0.1)
    assert await asking == PS.TAKEN and await other == PS.PARTLY, 'an answer went to the ask for another preset'
    first = asyncio.ensure_future(mx.proxy_set_preset(MP.AES67))
    second = asyncio.ensure_future(mx.proxy_set_preset(MP.AES67))
    await asyncio.sleep(0)
    ctl(link, h('0e040202'), 0.2)
    assert await first == PS.NOT_LEADING and not second.done(), 'not the oldest ask answered'
    ctl(link, h('0e040203'), 0.2)
    assert await second == PS.FAILED
    assert await mx.proxy_set_preset(MP.AES67, timeout=0.01) is None, 'no answer did not time out'
    assert mx._preset_waits == [], 'an ask that timed out still waits'
    ctl(link, h('0e040200'), 0.3)       # its late answer goes to no one
    ctl(link, TWO, 0.4)
    assert calls.presets == [(MP.AES67, ProxyMeshPreset.parse(TWO).outputs)], calls.presets
    assert mx.proxy.mesh_preset == MP.AES67
    link._session = None
    join(link, 10.0)
    link.tick(10.0 + PROXY_PRESET_WAIT)
    assert calls.presets[-1] == (None, ()), 'a controller without a preset was not reported'
    sent = len(wire.sent)
    assert await mx.proxy_set_preset(MP.ONEIP) is None and len(wire.sent) == sent, \
        'written to a controller without a preset'
    assert await mx_remote.Remote(open_connection=False).proxy_set_preset(MP.ONEIP) is None
asyncio.run(remote())
print('remote      : proxy_set_preset() returns the answer to its own ask, refuses what cannot go, reports changes')
print('ALL OK')
