######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################
'''This client as a OneIP unit: the description it sends, byte for byte, and
what it takes from the mesh.

The bytes asserted are the ones the Rust crate pins for its OneIP unit. Every
uid, name and group here is made up, and nothing leaves the process: the
client writes to a fake connection, and frames reach it through
process_frame().
'''

import asyncio, os, struct, sys, logging
from datetime import datetime, timedelta
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.disable(logging.CRITICAL)
import mx_remote
from mx_remote import (DeviceFeature as D, MeshMembership, MeshOperationMessage, MxrDeviceUid, OneIPAudioFormat,
                       OneIPStreamsKind, OneIPUnit, OneIPUnitAudio, OneIPUnitInput, OneIPUnitOutput, OneIPUnitRoute,
                       OneIPUnitSignal, OneIPUnitStream as S, OneIPUnitStreams, OneIPUnitVideo, MXR_PROTOCOL_VERSION)
from mx_remote.proto.Constants import MXR_OPCODE_VERSIONS, MeshOperation as Op, MeshOperationFlag
from mx_remote.proto.Factory import create_mxr_frame
from mx_remote.remote import Unit as UnitModule
from mx_remote.remote.Remote import announced_only

ADDR = ('192.0.2.9', 8812)
HDR = 24

def uid(n):
    return bytes([n]) * 16

ME, CTRL, STRANGER, SOURCE, OTHER = uid(0x10), uid(0x20), uid(0x30), uid(0x51), uid(0x52)
FF = bytes([0xFF]) * 16
SERIAL = 'APP0123456789'

def U(raw):
    return MxrDeviceUid(raw)

def text(s, n):
    b = s.encode('latin-1')
    return b + bytes(n - len(b))

def ip4(s):
    return bytes(int(x) for x in s.split('.'))

INPUT = OneIPUnitInput('Laptop \xe9', S('234.1.2.3'), S('234.1.2.4', 0x1234), S('234.1.2.5'))
OUTPUT = OneIPUnitOutput('Player')
BOTH = OneIPUnit(INPUT, OUTPUT)
SIGNAL = OneIPUnitSignal(OneIPUnitVideo(16, 1920, 1080, 2, 10, hdr=True), 60, non_integer=True,
                         audio=OneIPUnitAudio(48000, 2))

class Clock:
    def __init__(self):
        self.now = 1000.0
    def time(self):
        return self.now

class Dice:
    def __init__(self):
        self.value = 0.0
    def random(self):
        return self.value

clock, dice = Clock(), Dice()
UnitModule.time = clock
UnitModule.random = dice

class Conn:
    is_dual = False
    def __init__(self):
        self.sent = []
        self.fail = False
    async def start_srv(self):
        return (None, None)
    def transmit(self, data, endpoints=None):
        self.sent.append(bytes(data))
        return 0 if self.fail else len(data)
    def close(self):
        pass

class Events(mx_remote.MxrCallbacks):
    def __init__(self):
        self.routes, self.streams, self.names, self.memberships, self.hides = [], [], [], [], []
    def on_oneip_unit_route(self, route):
        self.routes.append(route)
    def on_oneip_unit_streams(self, request):
        self.streams.append(request)
    def on_oneip_unit_name_requested(self, port, name):
        self.names.append((port, name))
    def on_oneip_unit_hidden_requested(self, port, hidden):
        self.hides.append((port, hidden))
    def on_mesh_membership(self, membership):
        self.memberships.append(membership)

class Client:
    '''A OneIP unit client with uid ME, started, its start's frames taken;
    with unit None a plain mesh device client.'''
    def __init__(self, unit=BOTH, membership=None, start=True, **kw):
        self.events = Events()
        kw.setdefault('mesh_device', True)
        kw.setdefault('serial', SERIAL)
        self.mx = mx_remote.Remote(open_connection=False, callbacks=self.events, oneip_unit=unit,
                                   mesh_membership=membership, **kw)
        self.mx._uid = ME
        self.conn = Conn()
        self.mx.conn = self.conn
        if start:
            self.start()
            self.take()

    def start(self):
        async def nothing():
            pass
        with mock.patch.object(self.mx, '_background_probe', nothing), mock.patch.object(self.mx, '_osd_loop', nothing):
            asyncio.run(self.mx.start_async())

    def take(self):
        out, self.conn.sent = self.conn.sent, []
        return out

    def rx(self, sender, opcode, payload=b''):
        frame = bytearray(create_mxr_frame(sender, opcode, payload))
        frame[2] = MXR_OPCODE_VERSIONS.get(opcode, 1)
        self.mx.process_frame(0.0, bytes(frame), ADDR)

    def hello(self, sender, features=D(0), protocol=MXR_PROTOCOL_VERSION):
        self.rx(sender, 0x00, struct.pack('<H', protocol) + text('Unit', 16) + text('P8SN%08d' % sender[0], 16)
                + text('5.0.0', 16) + struct.pack('<I', int(features)))
        self.take()

    def tick(self):
        self.mx._unit_tick()
        return self.take()

    def features(self):
        return self.mx.features

def opcodes(frames):
    return [f[20] for f in frames]

def payloads(frames, opcode):
    return [f[HDR:] for f in frames if f[20] == opcode]

def payload(frames, opcode):
    found = payloads(frames, opcode)
    assert len(found) == 1, (hex(opcode), opcodes(frames))
    return found[0]

WHOLE = [0x02, 0x26, 0x3C, 0x20, 0x3B, 0x39, 0x31, 0x31]

def stamped(frames):
    for f in frames:
        assert f[2] == MXR_OPCODE_VERSIONS[f[20]], (hex(f[20]), f[2])

cases = 0
def case(fn):
    global cases
    clock.now, dice.value = 1000.0, 0.0
    fn()
    cases += 1
    print(f'{fn.__name__:<70} ok')
    return fn

# -------------------------------------------------------------- the vectors

BAYS = (bytes([0, 0, 0, 0, 0]) + text('Input 1', 16) + text('Laptop \xe9', 16) + text('no signal', 14) + bytes(6)
        + bytes([0x02, 0x80, 0, 0])
        + bytes([0x7F, 1, 0, 0xFF, 0xFF]) + text('Output 1', 16) + text('Player', 16) + text('no signal', 14) + bytes(2)
        + bytes([0, 0x40, 0, 0]) + bytes([1, 0, 1, 0]))
OWN = ME + bytes.fromhex('EA010203 64C30000 EA010204 34120000 EA010205 65C30000')
STATUS = (bytes([0, 0]) + text('no signal', 14) + bytes(8) + bytes([0x02, 0x80, 0, 0]) + bytes(4)
          + bytes([0x7F, 0]) + text('no signal', 14) + bytes(4) + bytes([0, 0x40, 0, 0]) + bytes([1, 0, 1, 0]) + bytes(4))
# The output with no route: decoder disabled, and no scaler word.
OUT_SIGNAL = bytearray(112); OUT_SIGNAL[100] = 0x7F; OUT_SIGNAL[103] = 0x40

def source_unit(c, n=SOURCE, video='234.9.1.1', audio='234.9.1.2', anc='234.9.1.3', features=D.ONEIP_SOURCE):
    '''Make n known as a OneIP source unit sending to the groups given.'''
    c.hello(n, features)
    rec = bytes([0, 0, 0, 0, 0]) + text('Input 1', 16) + text('Input 1', 16) + text('1080p', 16) \
        + struct.pack('<II', 0, int(mx_remote.proto.Constants.BayFeaturesMask.HDMI_IN | mx_remote.proto.Constants.BayFeaturesMask.ONEIP_SOURCE_LOCAL))
    c.rx(n, 0x02, rec)
    c.rx(n, 0x26, n + b''.join(ip4(ip) + struct.pack('<H', port) + bytes(2)
                               for ip, port in ((video, 50020), (audio, 50022), (anc, 50021))))
    c.take()

def switch(c, video, audio, sender=CTRL, target=ME):
    c.rx(sender, 0x1F, target + ip4(video) + ip4(audio) + bytes(8))

def member(**kw):
    c = Client(membership=MeshMembership(U(CTRL), 7), **kw)
    c.hello(CTRL)
    for n in (STRANGER, SOURCE, OTHER):
        c.hello(n)
    return c

def alone(**kw):
    c = Client(**kw)
    for n in (CTRL, STRANGER, SOURCE, OTHER):
        c.hello(n)
    return c

def mesh_op(c, sender, op, target, param, token=0, flags=0):
    message = MeshOperationMessage(op, U(target), U(param), token, MeshOperationFlag(flags))
    frame = mx_remote.proto.FrameMeshOperation.FrameMeshOperation.construct_message(mxr=c.mx, message=message)
    c.rx(sender, 0x3B, frame.payload)

# -------------------------------------------------------------- description

@case
def the_description_byte_for_byte():
    c = Client(start=False)
    c.start()
    frames = c.take()
    stamped(frames)
    assert opcodes(frames) == [0x00] + WHOLE + [0x01], opcodes(frames)
    assert payload(frames, 0x02) == BAYS, payload(frames, 0x02).hex()
    assert payload(frames, 0x26) == OWN
    assert payload(frames, 0x3C) == OWN + bytes([0xFF]) + bytes(256 - 41)
    assert payload(frames, 0x20) == bytes(16)
    assert payload(frames, 0x3B) == bytes([0xFF]) + bytes(39)
    assert payload(frames, 0x39) == STATUS, payload(frames, 0x39).hex()
    assert payloads(frames, 0x31) == [bytes(112), bytes(OUT_SIGNAL)]

@case
def a_second_client_lists_the_unit():
    c = Client(start=False)
    c.start()
    frames = c.take()
    peer = mx_remote.Remote(open_connection=False)
    peer._uid = uid(0x77)
    peer.transmit = lambda data, to=None: len(data)
    for f in frames:
        peer.process_frame(0.0, f, ADDR)
    dev = peer.get_by_uid(U(ME))
    assert dev is not None
    names = sorted(b.user_name for b in dev.bays.values())
    assert names == ['Laptop \xe9', 'Player'], names
    assert 'OneIP Transceiver' in str(dev.model_name), dev.model_name

@case
def hello_features():
    base = D.CONFIG_INITIALISED
    for unit, bits in ((BOTH, D.ONEIP_SOURCE | D.ONEIP_SINK | D.VIDEO_ROUTING), (OneIPUnit(INPUT), D.ONEIP_SOURCE),
                       (OneIPUnit(output=OUTPUT), D.ONEIP_SINK | D.VIDEO_ROUTING)):
        assert alone(unit=unit).features() == base | bits, unit
        assert member(unit=unit).features() == base | bits | D.MESH | D.MESH_MEMBER, unit
    assert D.MANAGER not in alone().features()
    assert announced_only(member().features()) == base | D.MESH | D.MESH_MEMBER
    c = alone()
    c.mx.set_setup_completed(True)
    assert D.SETUP_COMPLETED in c.features(), 'a unit hid the setup the application completed'
    assert D.OSD_SYNC in alone(osd_sync=True).features(), 'a unit hid the overlay syncs it takes'

@case
def output_only_sends_seven_frames():
    c = Client(OneIPUnit(output=OUTPUT), start=False)
    c.start()
    frames = c.take()[1:-1]
    assert opcodes(frames) == [0x02, 0x26, 0x3C, 0x20, 0x3B, 0x39, 0x31], opcodes(frames)
    assert payload(frames, 0x26) == b''
    assert payload(frames, 0x3C)[16:40] == bytes(24)
    assert payload(frames, 0x02) == BAYS[61:]
    c = Client(OneIPUnit(INPUT), start=False)
    c.start()
    frames = c.take()[1:-1]
    assert opcodes(frames) == [0x02, 0x26, 0x3C, 0x3B, 0x39, 0x31], opcodes(frames)
    assert payload(frames, 0x02) == BAYS[:61]

@case
def own_uid_as_controller_is_ignored():
    c = alone()
    c.mx.set_mesh_controller(U(ME))
    assert c.mx.mesh_membership == MeshMembership(None, 0)
    assert D.MESH_MASTER not in c.features()
    assert c.take() == []

@case
def the_description_repeats():
    c = Client()
    clock.now += 45 - 0.001
    assert c.tick() == []
    clock.now += 0.001
    assert opcodes(c.tick()) == WHOLE
    dice.value = 0.999999
    c.mx._unit_describe(); c.take()
    clock.now += 60 - 0.01
    assert c.tick() == []
    clock.now += 0.01
    assert opcodes(c.tick()) == WHOLE
    # 31 known devices keep the factor 1, 32 make it 2.
    for n in range(31):
        c.mx.remotes[U(bytes([0x60 + n]) * 16)] = object()
    dice.value = 0.0
    c.mx._unit_describe(); c.take()
    clock.now += 45
    assert opcodes(c.tick()) == WHOLE
    c.mx.remotes[U(bytes([0xA0]) * 16)] = object()
    c.mx._unit_describe(); c.take()
    clock.now += 90 - 0.001
    assert c.tick() == []
    clock.now += 0.001
    assert opcodes(c.tick()) == WHOLE
    c.mx.remotes.clear()

@case
def a_discover():
    c = alone()
    c.rx(CTRL, 0x01, OTHER)
    assert c.take() == []
    assert c.tick() == []
    dice.value = 0.5
    c.rx(CTRL, 0x01)
    assert opcodes(c.take()) == [0x00]
    clock.now += 2.5 - 0.001
    assert c.tick() == []
    # Later discovers never postpone it.
    dice.value = 1.0
    for _ in range(50):
        c.rx(CTRL, 0x01)
    c.take()
    clock.now += 0.001
    assert opcodes(c.tick()) == WHOLE
    c.rx(CTRL, 0x01, ME)
    assert opcodes(c.take()) == [0x00] + WHOLE

@case
def setting_the_unit():
    c = Client()
    assert c.mx.set_oneip_unit(BOTH)
    assert c.take() == []
    cleared = OneIPUnit(OneIPUnitInput(INPUT.name), OUTPUT)
    assert c.mx.set_oneip_unit(cleared)
    frames = c.take()
    assert opcodes(frames) == WHOLE
    assert payload(frames, 0x26) == ME + bytes(24)
    # Before the start, kept for it.
    c = Client(start=False)
    assert c.mx.set_oneip_unit(cleared)
    assert c.take() == []
    c.start()
    assert payload(c.take(), 0x26) == ME + bytes(24)
    # Bays cannot come or go.
    assert not c.mx.set_oneip_unit(OneIPUnit(INPUT))
    assert not c.mx.set_oneip_unit(OneIPUnit(output=OUTPUT))
    assert c.mx.oneip_unit == cleared
    # A plain client is no unit.
    plain = mx_remote.Remote(open_connection=False)
    assert not plain.set_oneip_unit(BOTH)
    assert not plain.set_oneip_unit_route(None)

def refused(**kw):
    try:
        kw.setdefault('mesh_device', True)
        kw.setdefault('serial', SERIAL)
        kw.setdefault('oneip_unit', BOTH)
        mx_remote.Remote(open_connection=False, **kw)
    except ValueError:
        return True
    return False

def unit_with(**kw):
    return OneIPUnit(OneIPUnitInput(**{'name': 'In', 'video': S('234.1.1.1'), 'anc': S('234.1.1.2'), **kw}))

@case
def refusals():
    assert not refused()
    assert refused(mesh_device=False)
    assert refused(dedicated_controller=True)
    for serial in ('', 'A' * 14, 'P9SN00001234', 'P9SNDEV-1234'):
        assert refused(serial=serial), serial
    assert not refused(serial='A' * 13)
    assert refused(oneip_unit=None, mesh_membership=MeshMembership(U(CTRL), 1))
    assert not refused(oneip_unit=None, mesh_membership=MeshMembership())
    assert refused(mesh_membership=MeshMembership(None, 3))
    assert refused(mesh_membership=MeshMembership(U(bytes(16)), 3))
    assert not refused(mesh_membership=MeshMembership(U(bytes(16)), 0))
    c = Client(membership=MeshMembership(U(ME), 1), start=False)
    try:
        c.start()
        assert False, 'started following itself'
    except ValueError:
        pass
    bad = [OneIPUnit(), OneIPUnit(output=OneIPUnitOutput('')), OneIPUnit(output=OneIPUnitOutput('x' * 16)),
           OneIPUnit(output=OneIPUnitOutput('tab\there')), OneIPUnit(output=OneIPUnitOutput('\u0100')),
           unit_with(video=S('10.1.1.1')), unit_with(anc=S()), unit_with(video=S(), audio=S('234.1.1.3')),
           unit_with(audio=S('234.1.1.1', 50020)), unit_with(anc=S('234.1.1.1', 50020)),
           unit_with(video=S('234.1.1.1', 70000))]
    video = OneIPUnitVideo(16, 1920, 1080, 0, 8)
    bad.append(OneIPUnit(output=OneIPUnitOutput('Out', OneIPUnitSignal(video, 0))))
    for v, rate in ((OneIPUnitVideo(16, 0, 1080, 0, 8), 60), (OneIPUnitVideo(16, 1920, 0, 0, 8), 60), (video, 0),
                    (OneIPUnitVideo(16, 1920, 1080, 4, 8), 60), (OneIPUnitVideo(16, 1920, 1080, 0, 9), 60)):
        bad.append(unit_with(signal=OneIPUnitSignal(v, rate)))
    good = [OneIPUnit(output=OneIPUnitOutput('\xe9' * 15)), unit_with(anc=S('234.1.1.1', 50021)),
            unit_with(audio=S()), OneIPUnit(OneIPUnitInput('In')),
            unit_with(signal=OneIPUnitSignal(OneIPUnitVideo(0, 1, 1, 3, 16), 1)),
            OneIPUnit(output=OneIPUnitOutput('Out', OneIPUnitSignal(video, 60)))]
    c = Client(unit_with())
    for unit in bad:
        assert refused(oneip_unit=unit), unit
        if (unit.input is not None):
            assert not c.mx.set_oneip_unit(unit), unit
    for unit in good:
        assert not refused(oneip_unit=unit), unit

@case
def described_at_start_and_after_a_move():
    c = Client(start=False)
    c.start()
    assert opcodes(c.take()) == [0x00] + WHOLE + [0x01]
    moved = Conn()
    with mock.patch.object(c.mx, '_connection', lambda: moved), \
            mock.patch.object(c.mx._logos, 'move_to', mock.AsyncMock()), \
            mock.patch.object(c.mx, '_move_preview_servers', mock.AsyncMock()):
        asyncio.run(c.mx.update_config(local_ip='127.0.0.2'))
    assert opcodes(moved.sent) == [0x00] + WHOLE, opcodes(moved.sent)

@case
def a_failed_send_is_retried():
    c = alone()
    c.conn.fail = True
    c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput('Other'), OUTPUT))
    c.take()
    c.conn.fail = False
    assert opcodes(c.tick()) == WHOLE
    assert c.tick() == []
    # So does a failed signal answer.
    c.rx(CTRL, 0x31)
    c.conn.fail = True
    assert opcodes(c.tick()) == [0x39, 0x31, 0x31]
    c.conn.fail = False
    assert opcodes(c.tick()) == WHOLE

@case
def the_signal_byte_for_byte():
    c = Client()
    c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput(INPUT.name, INPUT.video, INPUT.audio, INPUT.anc, SIGNAL), OUTPUT))
    frames = c.take()
    bays = payload(frames, 0x02)
    assert bays[37:61] == text('1920x1080', 14) + bytes([0x10, 0x52]) + bytes([8, 0, 0, 0]) + bytes([2, 0x80, 0, 0]), bays[37:61].hex()
    status = payload(frames, 0x39)
    assert status[16:18] == bytes([0x10, 0x52]) and status[20:24] == bytes([8, 0, 0, 0])
    sig = payloads(frames, 0x31)[0]
    want = bytearray(112)
    want[2], want[3], want[4] = 0x67, 0x18, 0x0A
    want[34], want[35], want[36:40] = 1, 2, bytes.fromhex('80BB0000')
    want[40:43] = bytes([0x10, 2, 0x0A])
    want[48] = 0x3C
    want[58:60], want[68:70] = bytes.fromhex('8007'), bytes.fromhex('3804')
    want[102] = 8
    assert sig == bytes(want), sig.hex()
    # 16 bits is code 4, and a client reads it back.
    other = OneIPUnitSignal(OneIPUnitVideo(0, 1366, 768, 1, 16, interlaced=True), 60, non_integer=True)
    c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput(INPUT.name, INPUT.video, INPUT.audio, INPUT.anc, other), OUTPUT))
    frames = c.take()
    assert payload(frames, 0x02)[51:53] == struct.pack('<H', 0 | 1 << 8 | 1 << 12 | 4 << 13)
    peer = mx_remote.Remote(open_connection=False)
    peer._uid = uid(0x77)
    peer.transmit = lambda data, to=None: len(data)
    peer.process_frame(0.0, create_mxr_frame(ME, 0x00, struct.pack('<H', MXR_PROTOCOL_VERSION) + text('x', 16)
                                             + text(SERIAL, 16) + text('1', 16) + struct.pack('<I', 0)), ADDR)
    for f in frames:
        peer.process_frame(0.0, f, ADDR)
    bay = peer.get_by_uid(U(ME)).get_by_portnum(0)
    details = bay.video_details
    assert details is not None, 'no signal details'
    assert (details.width, details.height, details.interlaced, details.bpp) == (1366, 768, True, 16), details
    assert '59.94Hz' in bay.signal_type, bay.signal_type

def output_words(frames):
    """The output's signal text and type, and its status word in each frame."""
    bays, status = payload(frames, 0x02)[61:], payload(frames, 0x39)[32:]
    report = payloads(frames, 0x31)[-1]
    assert bays[37:53] == status[2:18], (bays[37:53].hex(), status[2:18].hex())
    return bays[37:53], [struct.unpack('<I', w)[0] for w in (bays[53:57], status[20:24], report[102:106])], report

ROUTE = OneIPUnitRoute(OneIPUnitStreams(U(bytes(16)), S('234.9.1.1', 50020), S(), S('234.9.1.3', 50021)), U(bytes(16)))
SILENT = text('no signal', 14) + bytes(2)

@case
def the_output_signal_byte_for_byte():
    c = Client()
    playing = OneIPUnit(INPUT, OneIPUnitOutput('Player', SIGNAL))
    # Without a route a signal given is not reported.
    assert c.mx.set_oneip_unit(playing)
    seen, words, report = output_words(c.take())
    assert seen == SILENT and words == [0x4000] * 3, (seen, words)
    assert report == bytes(OUT_SIGNAL), report.hex()
    # A route reports it at once.
    assert c.mx.set_oneip_unit_route(ROUTE)
    seen, words, report = output_words(c.take())
    assert seen == text('1920x1080', 14) + bytes([0x10, 0x52]) and words == [0x18] * 3, (seen, words)
    want = bytearray(112)
    want[2], want[3], want[4] = 0x67, 0x18, 0x0A
    want[34], want[35], want[36:40] = 1, 2, bytes.fromhex('80BB0000')
    want[40:43] = bytes([0x10, 2, 0x0A])
    want[48] = 0x3C
    want[58:60], want[68:70] = bytes.fromhex('8007'), bytes.fromhex('3804')
    want[100], want[102], want[107] = 0x7F, 0x18, 0xA0
    assert report == bytes(want), report.hex()
    # A route that plays nothing.
    assert c.mx.set_oneip_unit(BOTH)
    seen, words, report = output_words(c.take())
    want = bytearray(112)
    want[100], want[107] = 0x7F, 0xA0
    assert seen == SILENT and words == [0] * 3 and report == bytes(want), (seen, words, report.hex())
    # The input's words say nothing of the output's.
    c.mx.set_oneip_unit(playing)
    frames = c.take()
    assert payload(frames, 0x02)[53:57] == bytes(4) and payload(frames, 0x39)[20:24] == bytes(4)
    assert payloads(frames, 0x31)[0] == bytes(112)

@case
def hidden_bays():
    c = Client()
    for inp, out in ((True, False), (False, True)):
        assert c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput(INPUT.name, INPUT.video, INPUT.audio, INPUT.anc, hidden=inp),
                                             OneIPUnitOutput('Player', hidden=out)))
        frames = c.take()
        assert opcodes(frames) == WHOLE, opcodes(frames)
        want = [2 if inp else 0] * 3
        have = [struct.unpack('<I', w)[0] for w in (payload(frames, 0x02)[53:57], payload(frames, 0x39)[20:24],
                                                    payloads(frames, 0x31)[0][102:106])]
        assert have == want, (inp, have)
        assert output_words(frames)[1] == [0x4002 if out else 0x4000] * 3, out
    # Beside a signal.
    c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput(INPUT.name, INPUT.video, INPUT.audio, INPUT.anc, SIGNAL, True),
                                  OneIPUnitOutput('Player', SIGNAL, True)))
    c.mx.set_oneip_unit_route(ROUTE)
    frames = c.take()
    frames = frames[len(frames) - len(WHOLE) - 1:]
    assert payload(frames, 0x39)[20:24] == bytes([0x0A, 0, 0, 0])
    assert output_words(frames)[1] == [0x1A] * 3

@case
def a_signal_request():
    c = alone()
    c.rx(CTRL, 0x31, OTHER)
    assert c.tick() == []
    c.rx(CTRL, 0x31)
    c.rx(STRANGER, 0x31, ME)
    assert c.take() == []
    assert opcodes(c.tick()) == [0x39, 0x31, 0x31]
    assert c.tick() == []
    # The client's probe pass is what ticks the unit.
    c.rx(CTRL, 0x31)
    c.mx._hello_due = float('inf')
    c.mx._probe_once()
    assert opcodes(c.take()).count(0x39) == 1

@case
def close_says_goodbye():
    c = Client()
    asyncio.run(c.mx.close())
    frames = c.take()
    assert opcodes(frames)[-1:] == [0x00]
    assert struct.unpack_from('<I', frames[-1], HDR + 50)[0] & D.STATUS_REBOOTING
    asyncio.run(c.mx.close())
    assert c.take() == []
    c.start()
    assert D.STATUS_REBOOTING not in c.features()
    assert opcodes(c.take())[:2] == [0x00, 0x02]
    plain = mx_remote.Remote(open_connection=False, mesh_device=True)
    plain._uid = ME
    plain.conn = Conn()
    asyncio.run(plain.close())
    assert plain.conn.sent == []

# -------------------------------------------------------------- routes

@case
def audio_and_video_apart():
    c = alone()
    c.hello(CTRL, D.MANAGER)
    source_unit(c, SOURCE, '234.9.1.1', '234.9.1.2', '234.9.1.3')
    source_unit(c, OTHER, '234.9.2.1', '234.9.2.2', '234.9.2.3')
    switch(c, '234.9.1.1', '0.0.0.0')
    frames = c.take()
    assert opcodes(frames) == [0x02, 0x26, 0x44, 0x3C, 0x20, 0x3B, 0x39, 0x31, 0x31, 0x08], opcodes(frames)
    assert payload(frames, 0x02)[61:66] == bytes([0x7F, 1, 0, 1, 1])
    assert payload(frames, 0x44) == bytes([3, 0, 1, 0]) + bytes(4) + SOURCE
    assert payload(frames, 0x3C)[88:120] == bytes.fromhex('EA090101 64C30000 EA090102 66C30000 EA090103 65C30000') + bytes(8)
    assert payload(frames, 0x20) == SOURCE
    assert payload(frames, 0x08) == bytes.fromhex('7F00 0100 0100 00 0100 00')
    route = c.events.routes[-1]
    assert route.streams.uid == U(SOURCE) and route.audio_source == U(SOURCE)
    switch(c, '234.9.1.1', '234.9.2.2')
    frames = c.take()
    assert payload(frames, 0x08) == bytes.fromhex('7F00 0100 0100 00 0200 00')
    assert c.events.routes[-1].audio_source == U(OTHER)
    assert c.events.routes[-1].streams.audio == S('234.9.2.2', 50022)
    switch(c, '234.9.1.1', '0.0.0.0')
    assert payload(c.take(), 0x08)[7:9] == bytes.fromhex('0100')
    # Audio alone keeps the picture.
    switch(c, '0.0.0.0', '234.9.2.2')
    frames = c.take()
    assert payload(frames, 0x08) == bytes.fromhex('7F00 0100 0100 00 0200 00')
    assert c.events.routes[-1].streams.video == S('234.9.1.1', 50020)
    # Cleared.
    switch(c, '0.0.0.0', '0.0.0.0')
    frames = c.take()
    assert payload(frames, 0x08) == bytes.fromhex('7F00 FEFF FEFF 00 FFFF 00')
    assert payload(frames, 0x02)[64:66] == bytes([0xFF, 0xFF])
    assert payload(frames, 0x3C)[88:120] == bytes(32)
    assert payload(frames, 0x20) == bytes(16)
    assert c.events.routes[-1] is None
    # A repeat of the route is still reported.
    switch(c, '0.0.0.0', '0.0.0.0')
    assert c.events.routes[-2:] == [None, None]

@case
def unknown_addresses():
    c = member()
    c.hello(OTHER)
    # Its device configuration: its own streams, then its audio return.
    av = b''.join(ip4(ip) + struct.pack('<HH', port, 0)
                  for ip, port in (('234.9.2.1', 50020), ('234.9.2.2', 50022), ('234.9.2.3', 50021)))
    c.rx(OTHER, 0x3C, OTHER + av + bytes([60, 0, 0, 0]) + bytes(4) + ip4('234.8.8.8') + struct.pack('<HH', 50023, 0)
         + bytes(32))
    assert c.mx.remotes[U(OTHER)].oneip_details.arc.ip == '234.8.8.8'
    c.take()
    switch(c, '234.7.7.7', '0.0.0.0')
    frames = c.take()
    assert 0x44 not in opcodes(frames)
    route = c.events.routes[-1]
    assert route.streams == OneIPUnitStreams(U(bytes(16)), S('234.7.7.7', 50020), S(), S('234.7.7.7', 50021))
    assert payload(frames, 0x08) == bytes.fromhex('7F00 FEFF FEFF 00 FFFF 00')
    switch(c, '0.0.0.0', '234.6.6.6')
    assert c.events.routes[-1].streams.audio == S('234.6.6.6', 50022)
    assert c.events.routes[-1].audio_source == U(bytes(16))
    switch(c, '0.0.0.0', '234.8.8.8')
    assert c.events.routes[-1].streams.audio == S('234.8.8.8', 50023)
    # Its own input is port 0.
    c.take()
    switch(c, '234.1.2.3', '0.0.0.0')
    frames = c.take()
    assert payload(frames, 0x08) == bytes.fromhex('7F00 0000 0000 00 0000 00')
    assert c.events.routes[-1].streams.audio == S('234.1.2.4', 0x1234)
    assert 0x44 not in opcodes(frames)

@case
def a_manual_switch():
    c = member()
    streams = (ip4('234.5.0.1') + struct.pack('<HH', 0x1001, 0) + ip4('234.5.0.2') + struct.pack('<HH', 0x1002, 0)
               + ip4('234.5.0.3') + struct.pack('<HH', 0x1003, 0))
    fmt = struct.pack('<I', 96000) + bytes([6, 0, 0, 0])
    c.rx(CTRL, 0x24, ME + streams + fmt)
    frames = c.take()
    route = c.events.routes[-1]
    assert route.streams.video == S('234.5.0.1', 0x1001) and route.streams.anc == S('234.5.0.3', 0x1003)
    assert route.audio_format == OneIPAudioFormat(96000, 6)
    assert payload(frames, 0x3C)[88:118] == (ME + streams + fmt)[16:46]
    n = len(c.events.routes)
    c.rx(CTRL, 0x24, (ME + streams)[:39])
    assert len(c.events.routes) == n
    c.rx(CTRL, 0x24, ME + streams)
    assert c.events.routes[-1].audio_format is None
    c.rx(CTRL, 0x24, ME + streams + struct.pack('<I', 96000) + bytes(4))
    assert c.events.routes[-1].audio_format is None
    c.rx(CTRL, 0x24, ME + bytes(24))
    assert c.events.routes[-1] is None

@case
def who_may_route():
    c = member()
    source_unit(c)
    for sender in (STRANGER, OTHER):
        switch(c, '234.9.1.1', '0.0.0.0', sender=sender)
    switch(c, '234.9.1.1', '0.0.0.0', target=OTHER)
    # A short switch: the frame's own decoder raises on it before the unit
    # sees it, so the unit's check is exercised on its own.
    c.mx._unit_source_switch(ME + ip4('234.9.1.1') + bytes(3))
    assert c.events.routes == [] and c.take() == []
    c.hello(STRANGER, D.MANAGER)
    switch(c, '234.9.1.1', '0.0.0.0', sender=STRANGER)
    assert len(c.events.routes) == 1
    c.mx._authority_withheld = True
    assert not c.mx._unit_managed(U(CTRL))
    c.mx._authority_withheld = False
    c = member(unit=OneIPUnit(INPUT))
    source_unit(c)
    switch(c, '234.9.1.1', '0.0.0.0')
    assert c.events.routes == [] and c.take() == []

@case
def its_own_pick():
    c = member()
    source_unit(c)
    route = OneIPUnitRoute(OneIPUnitStreams(U(bytes(16)), S('234.9.1.1', 50020), S('234.9.1.2', 50022), S('234.9.1.3', 50021)),
                           U(bytes(16)))
    assert c.mx.set_oneip_unit_route(route)
    frames = c.take()
    assert opcodes(frames)[-1] == 0x08 and payload(frames, 0x08)[-1] == 1
    assert c.events.routes == []
    assert c.mx.oneip_unit_route.streams.uid == U(SOURCE) and c.mx.oneip_unit_route.audio_source == U(SOURCE)
    route = OneIPUnitRoute(OneIPUnitStreams(U(bytes(16)), S('234.9.1.1', 50020), S(), S('234.9.1.3', 50021)), U(bytes(16)))
    c.mx.set_oneip_unit_route(route)
    assert payload(c.take(), 0x08) == bytes.fromhex('7F00 0100 0100 00 FFFF 01')
    # Even naming the unit the sound would be from.
    c.mx.set_oneip_unit_route(OneIPUnitRoute(route.streams, U(SOURCE)))
    frames = c.take()
    assert payload(frames, 0x08) == bytes.fromhex('7F00 0100 0100 00 FFFF 01')
    assert payload(frames, 0x02)[65] == 0xFF
    # A source never heard of is numbered all the same.
    unheard = uid(0x60)
    c.mx.set_oneip_unit_route(OneIPUnitRoute(OneIPUnitStreams(U(unheard), S('234.9.6.1', 50020), S(), S('234.9.6.1', 50021)),
                                             U(bytes(16))))
    frames = c.take()
    assert payload(frames, 0x08)[2:4] == bytes([2, 0]) and payload(frames, 0x44)[8 + 16:8 + 32] == unheard, \
        'a source never heard of was not numbered'
    assert not Client(OneIPUnit(INPUT)).mx.set_oneip_unit_route(None)

@case
def numbering_restarts_past_126():
    c = member()
    for i in range(127):
        n = bytes([0x80 + (i >> 4) if i < 112 else 0x40, 0x11 + i % 16 if i < 112 else i]) + bytes([0xAB]) * 14
        c.mx.set_oneip_unit_route(OneIPUnitRoute(OneIPUnitStreams(U(n), S('234.4.0.1', 1), S(), S('234.4.0.2', 2)),
                                                 U(bytes(16))))
        frames = c.take()
        if i == 125:
            pages = payloads(frames, 0x44)
            assert [p[:4] for p in pages] == [bytes.fromhex('B1000100'), bytes.fromhex('4D005900')], [p[:4].hex() for p in pages]
            assert [len(p) for p in pages] == [8 + 88 * 16, 8 + 38 * 16]
            assert payload(frames, 0x08)[2:4] == struct.pack('<H', 126)
        if i == 126:
            assert payload(frames, 0x08)[2:4] == struct.pack('<H', 1)
            assert payloads(frames, 0x44) == [bytes([3, 0, 1, 0]) + bytes(4) + n]

# -------------------------------------------------------------- streams

def groups(c, video, audio, anc, sender=CTRL, target=ME, size=64):
    p = target + b''.join(ip4(ip) + struct.pack('<HH', port, 0) for ip, port in (video, audio, anc))
    c.rx(sender, 0x3C, (p + bytes(256))[:size])

@case
def stream_groups():
    c = member()
    want = (('234.3.0.1', 0), ('234.3.0.2', 0), ('234.3.0.3', 0))
    groups(c, *want)
    assert c.take() == []
    assert c.events.streams[-1].kind == OneIPStreamsKind.USE
    assert c.events.streams[-1].video == S('234.3.0.1') and c.events.streams[-1].anc == S('234.3.0.3')
    c.mx.set_oneip_unit(OneIPUnit(OneIPUnitInput(INPUT.name, S('234.3.0.1'), S('234.3.0.2'), S('234.3.0.3')), OUTPUT))
    c.take()
    groups(c, ('234.3.0.1', 50020), ('234.3.0.2', 0), ('234.3.0.3', 50021))
    assert opcodes(c.take()) == WHOLE
    assert len(c.events.streams) == 1
    groups(c, *want, sender=STRANGER)
    groups(c, *want, target=OTHER)
    groups(c, ('0.0.0.0', 0), ('234.3.0.2', 0), ('234.3.0.3', 0))
    # A short one the frame's own decoder raises on first.
    c.mx._unit_streams((ME + ip4('234.9.9.9') + bytes(64))[:63])
    assert len(c.events.streams) == 1 and c.take() == []
    mesh_op(c, STRANGER, Op.REGENERATE_ADDRESSES, ME, bytes(16))
    mesh_op(c, CTRL, Op.REGENERATE_ADDRESSES, OTHER, bytes(16))
    assert len(c.events.streams) == 1
    mesh_op(c, CTRL, Op.REGENERATE_ADDRESSES, ME, bytes(16))
    mesh_op(c, CTRL, Op.AUTO_ADDRESSES, ME, bytes(16))
    assert [r.kind for r in c.events.streams[1:]] == [OneIPStreamsKind.REGENERATE, OneIPStreamsKind.AUTOMATIC]

# -------------------------------------------------------------- rename

def rename(c, port, name, sender=CTRL, target=ME):
    c.rx(sender, 0x22, target + struct.pack('<H', port) + text(name, 22))

@case
def a_rename():
    c = member()
    rename(c, 0, 'Desk')
    rename(c, 127, '')
    rename(c, 16, 'Nope')
    rename(c, 0, 'Desk', sender=STRANGER)
    rename(c, 0, 'Desk', target=OTHER)
    assert c.events.names == [(0, 'Desk'), (127, '')], c.events.names
    rename(c, 0, 'A' * 20)
    assert c.events.names[-1] == (0, 'A' * 15)
    assert c.mx.oneip_unit == BOTH
    c = member(unit=OneIPUnit(output=OUTPUT))
    rename(c, 0, 'Desk')
    assert c.events.names == []

# -------------------------------------------------------------- hiding

def hide(c, port, hidden, sender=CTRL, target=ME, size=24):
    c.rx(sender, 0x27, (target + struct.pack('<H', port) + bytes([hidden]) + bytes(8))[:size])

@case
def a_hide():
    c = member()
    hide(c, 0, 1)
    hide(c, 127, 0)
    assert c.events.hides == [(0, True), (127, False)], c.events.hides
    assert c.mx.oneip_unit == BOTH and c.take() == []
    hide(c, 16, 1)
    hide(c, 0, 1, sender=STRANGER)
    hide(c, 0, 1, target=OTHER)
    hide(c, 0, 1, size=23)
    assert len(c.events.hides) == 2, c.events.hides
    c.hello(STRANGER, D.MANAGER)
    hide(c, 127, 1, sender=STRANGER)
    assert c.events.hides[-1] == (127, True)
    hide(c, 127, 2)
    assert c.events.hides[-1] == (127, True) and len(c.events.hides) == 4, c.events.hides
    for unit, own, other in ((OneIPUnit(output=OUTPUT), 127, 0), (OneIPUnit(INPUT), 0, 127)):
        c = member(unit=unit)
        hide(c, other, 1)
        assert c.events.hides == []
        hide(c, own, 1)
        assert c.events.hides == [(own, True)]

# -------------------------------------------------------------- membership

def reports(frames):
    return [p for p in payloads(frames, 0x3B) if p[0] == 0xFF]

@case
def join_and_leave():
    c = alone()
    mesh_op(c, CTRL, Op.REGISTER, ME, CTRL, token=4)
    frames = c.take()
    assert opcodes(frames) == [0x00] + WHOLE, opcodes(frames)
    assert payload(frames, 0x3B)[4:20] == CTRL and payload(frames, 0x3B)[24:28] == struct.pack('<I', 4)
    assert c.events.memberships == [MeshMembership(U(CTRL), 4)]
    assert {D.MESH, D.MESH_MEMBER} <= set(D(b) for b in D if b in c.features())
    mesh_op(c, CTRL, Op.REGISTER, ME, CTRL, token=4)
    frames = c.take()
    assert opcodes(frames) == [0x3B] and len(c.events.memberships) == 1
    mesh_op(c, CTRL, Op.UNREGISTER, ME, CTRL)
    frames = c.take()
    ops = payloads(frames, 0x3B)
    assert [p[0] for p in ops[:2]] == [Op.UNREGISTER, 0xFF], [p[0] for p in ops]
    assert ops[0][4:36] == ME + CTRL and ops[1] == bytes([0xFF]) + bytes(39)
    assert opcodes(frames)[2:] == [0x00] + WHOLE
    assert D.MESH not in c.features() and c.events.memberships[-1] == MeshMembership(None, 0)
    mesh_op(c, STRANGER, Op.UNREGISTER, ME, CTRL)
    assert opcodes(c.take()) == [0x3B] and len(c.events.memberships) == 2

TABLE = [
    # (sender, op, target, param, token, flags) -> (controller, token) after, None for unchanged
    ((OTHER, Op.REGISTER, ME, OTHER, 9, 0), (OTHER, 9)),
    ((STRANGER, Op.REGISTER, ME, OTHER, 9, 0), None),
    ((CTRL, Op.REGISTER, ME, OTHER, 9, 0), (OTHER, 9)),
    ((OTHER, Op.REGISTER, SOURCE, OTHER, 9, 0), None),
    ((CTRL, Op.REGISTER, ME, ME, 9, 0), None),
    ((CTRL, Op.REGISTER, ME, bytes(16), 9, 0), None),
    ((CTRL, Op.REGISTER, ME, FF, 9, 0), None),
    ((CTRL, Op.REGISTER, ME, CTRL, 9, 0), (CTRL, 9)),
    ((CTRL, Op.REPLACE, ME, OTHER, 0, 0), (None, 0)),
    ((STRANGER, Op.REPLACE, ME, OTHER, 0, 0), None),
    ((CTRL, Op.REPLACE, CTRL, OTHER, 0, 0), (OTHER, 7)),
    ((OTHER, Op.REPLACE, CTRL, OTHER, 0, 0), None),
    ((CTRL, Op.REPLACE, CTRL, ME, 0, 0), None),
    ((CTRL, Op.REPLACE, SOURCE, OTHER, 0, 0), None),
    ((CTRL, Op.PROMOTE_CONTROLLER, OTHER, CTRL, 0, 0), (OTHER, 7)),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, CTRL, 0, 0), (OTHER, 7)),
    ((STRANGER, Op.PROMOTE_CONTROLLER, OTHER, CTRL, 0, 0), None),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, SOURCE, 0, 0), None),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, bytes(16), 0, 0), None),
    ((CTRL, Op.PROMOTE_CONTROLLER, ME, CTRL, 0, 0), None),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, ME, 9, 0), (OTHER, 9)),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, ME, 9, 1), None),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, ME, 7, 1), (OTHER, 7)),
    ((OTHER, Op.PROMOTE_CONTROLLER, OTHER, ME, 0, 1), (OTHER, 7)),
    ((CTRL, Op.UNREGISTER, ME, CTRL, 0, 0), (None, 0)),
]

@case
def who_may_move_a_member():
    for (sender, op, target, param, token, flags), after in TABLE:
        c = member()
        mesh_op(c, sender, op, target, param, token, flags)
        have = c.mx.mesh_membership
        if after is None:
            assert have == MeshMembership(U(CTRL), 7), (op, have)
            assert c.events.memberships == [], op
        else:
            want = MeshMembership(None if after[0] is None else U(after[0]), after[1])
            assert have == want, (sender[0], op, target[0], param[0], token, flags, have)
            assert c.events.memberships == [want]
    # A token alone changing is reported, and nothing else goes.
    c = member()
    mesh_op(c, CTRL, Op.REGISTER, ME, CTRL, 9)
    frames = c.take()
    assert opcodes(frames) == [0x3B] and frames[0][HDR + 24:HDR + 28] == struct.pack('<I', 9)
    # Promoting the controller it follows keeps it, and reports it.
    for sender, target, param in ((CTRL, CTRL, SOURCE), (CTRL, OTHER, CTRL)):
        c = member()
        mesh_op(c, sender, Op.PROMOTE_CONTROLLER, target, param)
        frames = c.take()
        assert c.mx.mesh_membership == MeshMembership(U(target), 7), (target[0], param[0])
        assert len(reports(frames)) == 1

@case
def moving_a_unit_that_follows_nobody():
    c = alone()
    mesh_op(c, CTRL, Op.PROMOTE_CONTROLLER, CTRL, OTHER)
    assert c.mx.mesh_membership == MeshMembership()
    mesh_op(c, CTRL, Op.PROMOTE_CONTROLLER, CTRL, bytes(16))
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 0)
    c.hello(STRANGER, D.MANAGER)
    mesh_op(c, STRANGER, Op.REGISTER, ME, CTRL, 5)
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 5)
    c.take()
    mesh_op(c, STRANGER, Op.REGISTER, ME, CTRL, 6)
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 5)
    assert len(reports(c.take())) == 1
    c = alone()
    mesh_op(c, CTRL, Op.PROMOTE_CONTROLLER, CTRL, ME, 8, 1)
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 8)

def dedicated(c, n, online=True):
    from mx_remote import ControllerHello
    c.mx.remotes[U(n)]._controller_hello = ControllerHello()
    if not online:
        c.mx.remotes[U(n)]._last_ping = datetime.now() - timedelta(days=1)

@case
def a_dedicated_controller_holds_its_members():
    c = member()
    dedicated(c, CTRL)
    assert c.mx.remotes[U(CTRL)].dedicated_controller
    mesh_op(c, OTHER, Op.PROMOTE_CONTROLLER, OTHER, CTRL)
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 7)
    dedicated(c, OTHER)
    mesh_op(c, OTHER, Op.PROMOTE_CONTROLLER, OTHER, CTRL)
    assert c.mx.mesh_membership == MeshMembership(U(OTHER), 7)
    c = member()
    dedicated(c, CTRL, online=False)
    mesh_op(c, OTHER, Op.PROMOTE_CONTROLLER, OTHER, CTRL)
    assert c.mx.mesh_membership == MeshMembership(U(OTHER), 7)

@case
def leaving_locally():
    c = member()
    c.mx.set_mesh_controller(None)
    frames = c.take()
    ops = payloads(frames, 0x3B)
    assert ops[0][0] == Op.UNREGISTER and ops[1] == bytes([0xFF]) + bytes(39)
    assert c.events.memberships == [] and c.mx.mesh_membership == MeshMembership()
    c.mx.set_mesh_controller(U(OTHER))
    assert c.mx.mesh_membership == MeshMembership(U(OTHER), 0)
    frames = c.take()
    assert opcodes(frames)[0] == 0x00 and opcodes(frames)[1:] == WHOLE
    c.mx.set_mesh_controller(U(OTHER))
    frames = c.take()
    assert opcodes(frames) == [0x3B] and payload(frames, 0x3B)[4:20] == OTHER, 'the same controller did not report once'
    c.mx.set_mesh_controller(U(ME))
    assert c.mx.mesh_membership == MeshMembership(U(OTHER), 0) and c.take() == []
    c = alone()
    c.mx.set_mesh_controller(None)
    frames = c.take()
    assert opcodes(frames) == [0x3B] and payload(frames, 0x3B) == bytes([0xFF]) + bytes(39), 'none again did not report once'

class MemStore(mx_remote.AuthStore):
    def __init__(self):
        self.record = None
    def load(self):
        return self.record
    def save(self, record):
        self.record = bytes(record)
    def clear(self):
        self.record = None

@case
def signed_membership_under_mesh_keys():
    from mx_remote.auth.frame import Signed
    from mx_remote.remote.Auth import KeyControllerState
    mesh_key = bytes([0xC0]) * 32
    # The controller of the keys is a plain client.
    ctrl = Client(None, start=False, auth=MemStore())
    ctrl.mx._uid = CTRL
    c = Client(start=False, auth=MemStore())
    def hear(to, frm):
        for f in frm.take():
            to.mx.on_datagram_received(f, ADDR)
    def knows(to, n):
        from mx_remote.auth.msg import AUTH_PROTOCOL
        to.hello(n, protocol=AUTH_PROTOCOL)
    knows(c, CTRL)
    knows(ctrl, ME)
    c.mx.set_mesh_controller(U(CTRL))
    c.take()
    public = c.mx.auth_public_key()
    ctrl.mx.auth_set_key_controller(KeyControllerState((1, mesh_key), mx_remote.AuthMode.SIGNING, []))
    ctrl.mx.auth_send_pair(U(ME))
    hear(c, ctrl)
    code = c.mx.auth_claim_code()
    pair_key = None if (code is None) else ctrl.mx.auth_claimed_pair_key(U(ME), public, code)
    ctrl.mx.auth_send(ctrl.mx.auth_build_key(U(ME), public, pair_key, 1, mesh_key, mx_remote.AuthMode.SIGNING, True, 1))
    hear(c, ctrl)
    c.take()
    assert c.mx.auth_status().mode == mx_remote.AuthMode.SIGNING
    assert c.mx.auth_status().epoch == 1
    # Plain operations are dropped before the unit sees them.
    mesh_op(c, CTRL, Op.REGISTER, ME, OTHER, 9)
    mesh_op(c, CTRL, Op.UNREGISTER, ME, CTRL)
    assert c.mx.mesh_membership == MeshMembership(U(CTRL), 0), c.mx.mesh_membership
    assert c.events.memberships == []
    for _ in range(3):
        asyncio.run(ctrl.mx.send_mesh_operation(MeshOperationMessage.unregister(U(ME), U(CTRL))))
        hear(c, ctrl)
        if c.mx.mesh_membership.controller is None:
            break
        hear(ctrl, c)
    assert c.mx.mesh_membership == MeshMembership(), c.mx.mesh_membership
    ops = [f for f in c.take() if f[20] == 0x3B]
    assert [f[HDR] for f in ops[:2]] == [Op.UNREGISTER, 0xFF], [f[HDR] for f in ops]
    assert all(Signed.parse(f) is not None for f in ops[:2]), 'an unsigned leave'
    assert c.mx.auth_status().epoch == 0

print(f'ALL OK ({cases} cases)')
