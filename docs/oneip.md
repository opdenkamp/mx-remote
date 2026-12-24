# OneIP

Streaming endpoints, stream sources and statistics.

Releases up to 5.11 named this API after the firmware's internal names: V2IP
for OneIP and FPGA for the video processor, as in `device.v2ip_settings` or
`V2IPFpgaFeature`. Those spellings still work, with a `DeprecationWarning`,
and will be removed in a future major release; see
[the API reference](api.md#names-from-before-oneip).

## Pulse-Eight OneIP Devices

[Pulse-Eight OneIP](https://www.pulse-eight.com/p/248/oneip-tx) HDMI-over-IP devices expose additional streaming properties:

```python
# stream source addresses
if device.is_oneip and device.oneip_sources:
    for source in device.oneip_sources:
        print(f"Video: {source.video.ip}:{source.video.port}")
        print(f"Audio: {source.audio.ip}:{source.audio.port}")

# stream details (encoder/decoder config)
# A configuration frame names its subject in the payload, so a controller's
# write for a transceiver reaches the transceiver's record - the controller's
# own stays empty, which is what the device always meant.
if device.oneip_details:
    details = device.oneip_details
    print(f"Video: {details.video}")
    print(f"TX rate: {details.tx_rate}")   # None when the sender offered no rate

    # per-stream DSCP marking (None from peers that predate it)
    if details.dscp and details.dscp.complete:
        print(f"DSCP: {details.dscp}")     # video / audio / anc, 0..63

# mark a source's three streams; a unit takes a marking only for all three at
# once, so a partial one or one above ONEIP_DSCP_MAX is refused before sending,
# as is a device that announces no source. Read back from oneip_details.dscp
# until the device reports its own.
await device.set_oneip_dscp(mx_remote.OneIPDscpConfig(video=46, audio=34, anc=26))

# streaming statistics
# The subscription lapses 60s after the request and there is no free-running
# mode, so call this again inside the minute to keep the 1Hz reports coming.
await device.read_stats(enable=True)   # start collecting
# ... later ...
stats = device.oneip_stats

# what the sink's decoder recovered from the codestream it is being given.
# Three answers, and they mean different things:
if stats.decoder is None:
    pass                                  # sender predates MatrixOS 10.12.46
elif stats.decoder.reading is None:
    pass                                  # decoder has never answered
else:
    reading = stats.decoder.reading
    # Geometry is what says a picture was recovered. `format` never does: with
    # no stream it reads RGB, which is indistinguishable from a real RGB source.
    if reading.recovered:
        print(f"{reading.width}x{reading.height} {reading.format}")
    # `reason` for display, `causes` for logic. Every true cause sets its bit
    # in flags; which one keeps `reason` is a fixed priority in the video
    # processor, not the numbering. TX_BRIDGE_UNLOCKED ranks below every
    # input-side cause, so a repeating pipeline restart shows as bit 9 in
    # `causes` while `reason` names the input cause instead.
    print(f"{reading.reason}")            # None for a cause this build cannot name
    print(f"{reading.causes}")            # raw reason values, lowest first
```

### Trusting a decoder reading after a switch

The values are read off the video processor every 2s and reported every 1s,
latched between reads, so roughly every other report repeats a reading already
seen — a frame arriving says nothing about freshness. `reading.updates` counts
readings actually **stored**, so it stays still while a processor is stalled
rather than implying a refresh. It is monotonic, never reset, and wraps at
65535 (~36h).

After changing what a sink is pointed at, wait for `updates` to advance by
**two** before trusting the geometry. It ticks when the reply lands, not when
the query is sent, so a single tick can carry an answer read fractionally
before the switch.

```python
before = device.oneip_stats.decoder.reading.updates
await sink.switch_source(...)
# ... wait until reading.updates - before >= 2 (mod 65536) ...
```

Colour depth is deliberately absent: the video processor answers depth from a
driver constant rather than from the codestream, so it was withheld rather than
shipped as a constant that looks like a measurement. Assert depth at the
encoder's input bay instead.

### What this block cannot tell you

**Whether a sink is off on purpose.** A sink someone deliberately disabled
reports `NO_PACKETS`, indefinitely — the same cause as a sink that should be
receiving and is not. There is no enablement field here, so read that from
`MXR_OP_V2IP_DEVICE_CFG` or the device's HTTP status. `IDLE` sounds like the
answer and is not: it is effectively unreachable in shipping firmware.

**Whether a single sample is representative.** `reason` during a teardown is a
sequence, not a state — a measured one passed through `SWITCH_PENDING` before
settling on `NO_PACKETS` six seconds later. Use `updates` to tell a fresh
reading from a repeat, and note it cannot see a `TX_BRIDGE_UNLOCKED` flag
carried forward across a format change: a value held over is a stored reading
like any other.

## Sink output scaling

A sink scales for two independent reasons: automatic scaling, and a configured
output mode. Each is written behind its own validity bit, so moving one leaves
the other where it is.

```python
# what the sink reports, read only from a device whose hello carries
# CONFIG_INITIALISED - firmware without it builds the block over uninitialised
# stack, where the valid bit itself is noise. No released build announces it.
scaling = device.oneip_details.scaling
print(scaling.auto_scaling)        # None when the sender did not say
print(scaling.configured_mode)     # (signal type, refresh), None when it has none

# a mode is given as a depth and a colour space, never as a packed signal-type
# word read back off the wire: a sink with no mode reports the word carrying the
# index for "no depth", which a receiver decodes to zero and drops in silence.
mode = mx_remote.OneIPOutputMode(svd=16, depth=12,
                                colour=mx_remote.VideoColourSpace.YUV422, refresh=60)

await device.set_oneip_auto_scaling(False)   # turn it off before setting a mode
await device.set_oneip_output_mode(mode)
await device.set_oneip_auto_scaling(True)    # back on, if that is what you want

await device.clear_oneip_output_mode()       # the only way to say "no mode"

# skip the check that the display lists 4:2:0; one validity bit covers this and
# match-source, so the write restates match-source as the sink last reported it
print(scaling.skip_420, scaling.match_source)
await device.set_oneip_skip_420(True)
```

**Set the mode with automatic scaling off.** A sink scaling automatically
refuses a mode whose format the attached display does not list, and refuses it
in silence. Setting the mode first and turning automatic scaling back on
afterwards is the order that survives, because the mode is checked while
automatic scaling is still off.

These are refused for a unit below protocol 0x2F: released firmware drops a
scaling write from management.

Nothing acknowledges any of these. `set_oneip_output_mode` returns False for a
mode no sink would take, but a True only says the frame went out: the sink
weighs the format against the display's EDID and against what its own output
stage can produce, and refuses silently either way. Read `oneip_details.scaling`
back on the device's next report to learn what it did.

A scaling change makes the device rebuild and rebroadcast its sink block, so
expect `device.oneip_sink` to read empty for a moment afterwards - see
[what an empty sink block means](#what-an-empty-sink-block-means).

## What an empty sink block means

`device.oneip_sink` addresses that read as unset mean "no route, or the sink
could not work one out", never "definitely not subscribed". This is the one part
of a device configuration with no validity marker of its own, so a sink with
nothing to say sends zeros and the library stores them. A sender leaves it
empty whenever its own stream configuration does not resolve, which covers more
than having no route: a selected source whose record has not arrived yet, the
state after a restart at either end, missing audio bay configuration, or a
stream failing its validity check.

Expect that reading rather than guarding against it. Any scaling change rebuilds
and rebroadcasts the block, so an empty reading turns up most often during exactly
the no-signal troubleshooting that prompted the change. A device's periodic
report puts a real route back within a minute of it having one, so wait one out
rather than treat the first empty reading as an answer.

The library caches an empty reading rather than dropping it. A sink that has
genuinely lost its route sends the same zeros, and so does every report after
it, so refusing them would hold a route that nothing later could clear.

Only the device's own report sets the block. A controller writing another
device's configuration sends it zeroed, and the library ignores that copy.

## Device settings

A OneIP device reports its settings in its configuration: decoder auto-disable,
HDMI off without signal, IR modulation, the status and network LEDs, quiet fan,
CEC combo keys, and the infrared profiles. Each sits behind its own bit, so a
device reports only the settings it has, and a write changes one without
restating the rest.

```python
from mx_remote import OneIPDeviceSetting

settings = device.oneip_settings             # None until the device has reported
print(settings.get(OneIPDeviceSetting.FAN_QUIET))   # None: the device lacks it
print(settings.ir_profile, settings.ir_profile_sink)

await device.set_oneip_setting(OneIPDeviceSetting.STATUS_LED, False)
await device.set_oneip_ir_profile(2)
await device.set_oneip_sink_ir_profile(mx_remote.ONEIP_IR_PROFILE_NOT_SET)  # follow the global port
```

A write returns False, without sending anything, for whatever the device would
ignore in silence: a setting it has not reported, a profile out of range, or a
device that has reported no settings at all. So a True is never a change that
does not happen, though nothing acknowledges it either: the device answers by
reporting its settings, and until then `oneip_settings` reads back what was
written.

A write from another controller is cached only as far as the device takes it.
The list of stored infrared profiles and whether the device's clock is set are
the device's own, and are never taken from a write.

### Power save

A device powers down by itself after a number of idle minutes, and during a
daily window per weekday, kept in the device's own time zone. Times are minutes
after midnight, Monday first; a window that ends before it starts runs past
midnight, and one that ends where it starts means none that day.

```python
from mx_remote import OneIPPowerSaveSchedule

print(settings.auto_power_save)            # idle minutes, 0 for never
print(settings.power_save_schedule)        # e.g. "mon 22:00-07:00, ..."
print(settings.get(OneIPDeviceSetting.CLOCK_SET))

await device.set_oneip_auto_power_save(30)
await device.set_oneip_power_save_schedule(OneIPPowerSaveSchedule(
    start=(22 * 60,) * 5 + (0, 0), end=(7 * 60,) * 5 + (0, 0)))  # weeknights
```

A schedule time that is not a time of day is refused before it is sent. A write
goes out at 176 bytes: a receiver with the schedule ignores the settings of a
shorter frame, and one whose settings end at the idle minutes takes it all the
same.

Power save is switched on or off. Switched on, a device powers down by itself
to its power save level: reduced, low or off, each powering more down than the
one before. The device picks the level itself, the one that saves the most
while its input and display can still wake it, and reports it. Its unit status
says which levels it supports and what wakes it at each.

```python
from mx_remote import OneIPPowerSaveLevel, UnitPowerSave

print(settings.get(OneIPDeviceSetting.POWER_SAVE_DISABLED))         # False: switched on
print(settings.power_save_level)                                    # the level it picked
print(device.unit_status.power_save_level(OneIPPowerSaveLevel.LOW))  # e.g. SUPPORTED|INPUT_WAKE

await device.set_oneip_power_save(True)
await mx.set_all_oneip_power_save(False)   # every OneIP device of the mesh

# ask for the state now, as a mesh controller does, rather than the setting
await device.request_oneip_power_save(True)      # 0x41 naming the unit
await mx.request_all_oneip_power_save(False)     # 0x41 with the flag alone
```

A power save request reaches a unit only from its mesh controller or a
management application, and one that cannot power down ignores it. A unit tells
the two forms apart by their exact length.

Switched off, `OneIPDeviceSetting.POWER_SAVE_DISABLED` is on: the device does
not power down by itself, and a power save request still powers it down.
Switching on is written as a mesh controller writes it, with that switch clear
and the power save level at 0, so a device whose firmware still takes the level
as its setting returns to its own default.

`set_oneip_power_save_level()` writes a level, which switches power save on. A
current device ignores the level; one whose firmware predates picking it takes
it. A written level is never cached, from this client or another controller:
`power_save_level` is what the device reports. A level write without the switch
only clears `POWER_SAVE_DISABLED` on a device that reports it. A level this
library does not name is refused before it is sent. Firmware without the switch
never reports it, and switching is refused there.

`OneIPDeviceSetting.CLOUD` is a switch for whether a device connects to the
cloud service. A device that does not report it connects regardless, and the
switch is refused there.

### PTP

A device's PTP mode, domain and grandmaster priority1 are settings like the
others, each behind its own bit.

```python
from mx_remote import OneIPPtpMode

print(settings.ptp_mode, settings.ptp_domain, settings.ptp_priority1)

await device.set_oneip_ptp_mode(OneIPPtpMode.AUTO)   # follow, or lead when no one does
await device.set_oneip_ptp_domain(0)                 # up to ONEIP_PTP_DOMAIN_MAX
await device.set_oneip_ptp_priority1(128)            # lower wins
```

A mode this library does not name and a domain above `ONEIP_PTP_DOMAIN_MAX` are
refused before they are sent, and not cached from another controller's write.

How the device paces its PTP messages is five settings more, whose values
travel in a block of their own: the announce, sync and delay request intervals
as base-2 logarithms of seconds, the announce timeout and the messages' DSCP.

```python
from mx_remote import OneIPDeviceSetting, OneIPPtpMessages

print(settings.ptp_messages)   # None until the device reports one of them

await device.set_oneip_ptp_messages(
    OneIPDeviceSetting.PTP_SYNC | OneIPDeviceSetting.PTP_DSCP,
    OneIPPtpMessages(log_sync_interval=-3, dscp=46))   # 125 ms, EF
```

The SAP expiry in minutes and announcement interval in seconds travel in the
same block, behind `SAP_EXPIRE` and `SAP_INTERVAL`, and are set the same way;
`SAP_LISTEN` and `SAP_ANNOUNCE` are switches like the other on/off settings.
A device with an encoder reports its streams' TTL there too, behind
`STREAM_TTL`; a TTL of 0 is refused, as a device changes nothing for one.
A device with an HDMI output reports the angle its output is turned by,
clockwise, behind `SINK_ROTATION`, with the step its video processor turns by.
It takes 0 or a multiple of that step up to `ONEIP_SINK_ROTATION_MAX`, so any
other angle is refused before it is sent, and the step is never written.
`set_all_oneip_device_settings` can only check the range; each device judges
the step.

```python
m = settings.ptp_messages
print(m.sink_rotation, m.sink_rotation_step)   # e.g. 0 and 90
await device.set_oneip_ptp_messages(OneIPDeviceSetting.SINK_ROTATION,
                                    OneIPPtpMessages(sink_rotation=180))
```

Only the values behind the bits named are sent. A DSCP above `ONEIP_DSCP_MAX` is
refused, and not cached from another controller's write. A write carrying one of
these runs on to 224 bytes, or 232 with the TTL or the rotation; every other write keeps the 176
every device knows.

What the device's clock is actually doing is its PTP state, which only the
device reports about itself and nothing writes:

```python
ptp = device.oneip_ptp        # None: no report yet, no PTP, or in power save
if ptp is not None:
    print(ptp.mode, ptp.domain, ptp.lock, ptp.port_state)   # port_state per IEEE 1588
    print(ptp.followed)       # locked to a master since PTP started
    print(ptp.grandmaster)    # its clock identity, None while there is none
```

### Stereo downmix

A device whose output can mix 5.1 and 7.1 PCM down to stereo reports how,
once its video processor has answered for it: a mode, a level and the percent
the LFE channel is mixed in at, which a controller writes, and the state and
channel count, which only the device reports. A device that reports none has
no downmix to set, so a write to one is refused, as is a mode, level or LFE
percent out of range. The write sends the mode, level and LFE together; the
status, whether the stream is mixed down now, is the device's own and never
sent. After this client's write it is None until the device reports how it
mixes the new settings; another controller's write keeps the status the device
reported.

```python
from mx_remote import OneIPDownmix
from mx_remote.proto.Constants import OneIPDownmixMode, OneIPDownmixLevel

downmix = device.oneip_downmix    # None: no report yet, or no downmix
if downmix is not None:
    print(downmix.mode, downmix.level, downmix.lfe)   # LFE up to ONEIP_DOWNMIX_LFE_MAX
    if downmix.status is not None:                    # the device's own
        print(downmix.status.state, downmix.status.channels)
    await device.set_oneip_downmix(OneIPDownmix(mode=OneIPDownmixMode.AUTO,
                                                level=OneIPDownmixLevel.NORMALISED, lfe=50))
```

The downmix ends the settings block, behind a second valid word, so the write
runs on to 248 bytes and carries no other setting.

### Locale

A device whose firmware has locales reports the one it runs by its name, such
as `NL_NL`: up to `ONEIP_LOCALE_MAX` bytes, NUL padded, at the end of its
settings block, behind the preview group.

```python
print(device.oneip_locale)        # 'EN_UK', or None: no report yet, or no locales
await device.set_oneip_locale('NL_NL')
```

A device stores a locale it knows and ignores one it does not, so the write goes
also to a device that has not reported its settings yet, and the locale is
cached once sent until the device's next report. The write runs on to 256
bytes, as a device takes a locale only from a block that holds the whole name.
Refused before sending: a name that is empty, longer than `ONEIP_LOCALE_MAX`
bytes or not printable ASCII, and a device whose settings arrived without a
locale, as its firmware has none. Another controller's write reaches only a
device that reports a locale.

### Live preview

A device whose firmware sends a live preview names the multicast group it sends
it to at the end of its settings block. The preview is RFC 2435 RTP/JPEG on
UDP port `ONEIP_PREVIEW_PORT` (50024), after the stream ports.

```python
from mx_remote.proto.Constants import ONEIP_PREVIEW_PORT

print(device.oneip_preview)       # '239.7.8.9', or None: no report, or no preview
```

Only the device's own report names it; another sender's configuration about the
device leaves it alone. A group of 0, or a block too short to hold one, is
firmware that sends no preview. A group means the device was asked to send,
not that pictures flow: none come in power save.

#### Receiving it

A device sends its preview all the time once its video processor is up: up to
320x256 at 25 fps, about 13 KB a picture. Nothing asks for it; a receiver joins
the group and puts each picture's packets back together as a JPEG file.

```python
preview = await mx.open_oneip_preview(device)     # None for a device that is not OneIP

frame = preview.frame          # the newest picture, or None before the first
if frame is not None:
    jpeg, size, age = frame.jpeg, (frame.width, frame.height), time.time() - frame.received

async for frame in preview:    # every new picture, skipping to the newest; ends after 3 s without one
    ...

preview.close()                # the last open preview of a device leaves its group
```

`on_frame=` takes a callback instead, called on the event loop with every
picture. Every open preview of one device shares one socket, joined on the
client's `local_ip`. The receiver follows the device when it reports another
group, or none, and rejoins when `update_config()` moves `local_ip`.

`preview.state` says why no pictures come:

| State | Meaning |
|---|---|
| `NO_GROUP` | the device reports no group |
| `PENDING` | joined, but the device has not reported its privacy since it may have restarted, and its packets carry an encrypted preview's counter |
| `WAITING` | joined and readable, but no whole picture yet |
| `RECEIVING` | a whole picture came since the group was joined |
| `UNDECRYPTABLE` | encrypted, and `preview.undecryptable_reason` says why: no frame authentication, or no mesh key held matches; behind a driver proxy, the controller gives no key |
| `CLOSED` | closed |

Opening the preview of a device that has not reported its privacy asks for the
report. A device that encrypts nothing may never report; its packets
carry no header extension, where every encrypted one carries its counter in
one, so they are read as they come.

A mesh member sends its preview off-board encrypted, so receiving one needs
frame authentication (`Remote(auth=...)`) paired into that mesh; the receiver
builds the cipher itself, again whenever the device's `oneip_privacy` or the
keys held change. `preview.joined_at` and `preview.last_datagram` show a group
joined with nothing arriving, which is the switch: IGMP snooping without a
querier or a router port, or fast leave.

Behind a controller's driver proxy (`Remote(proxy=...)`), the controller hands
out the key instead: no frame authentication is needed.
- While a preview is open, the client asks for it every 5 s (PREVIEW_OPEN),
  and at once when the device reports another key or group.
- The controller answers with the stream's key, and either relays the
  device's packets to a port of the client's or names the group to join.
- Until the controller answers, or while it holds no key yet, the preview is
  `PENDING`.
- `undecryptable_reason` is `PROXY_NO_ANSWER` for a controller that answered
  nothing within 2 s, as one that predates it does, and `PROXY_REFUSED`,
  `PROXY_FULL` or `PROXY_UNKNOWN_UNIT` for its refusals.

The key a controller hands out decrypts whatever the device sends under the
same key generator and version, which need not be the preview alone.

On Windows, where no socket binds to a group's address, whether two previews
open at once keep apart is not established.

### VLAN

A device that announces `DeviceFeature.VLAN` tags its uplink by a VLAN
configuration: its own VLAN id, one per external port (the SFP port, the UTP
port with PoE, then the UTP port), and the port pinned as the uplink. Ids run
0 to `ONEIP_VLAN_ID_MAX`, 0 meaning untagged; ports are numbered from 1 on the
wire, 0 meaning detect the uplink.

```python
from mx_remote import OneIPVlan

vlan = device.oneip_vlan          # None until the device reports one
print(vlan.device, vlan.port, vlan.pinned_uplink_port, vlan.active_uplink_port)
print(vlan.is_pending, vlan.revert_s)

await device.set_oneip_vlan(OneIPVlan(device=10, port=(0, 20, 0), uplink=2))
if device.oneip_vlan.is_pending:
    await device.confirm_oneip_vlan()   # keep it, as the mesh controller does
```

Only the device knows what it runs, so `oneip_vlan` is read only from the device
describing itself, and a write is not cached. The device applies a change at
once and reverts it after `revert_s` seconds unless the mesh controller, hearing
it report the change as pending, confirms it. `confirm_oneip_vlan()` sends that
confirmation: the pending configuration echoed with its trunk bit and CONFIRM. A
device repeats its report every 3 s while the change is pending, so a
confirmation lost or sent twice is answered by the next report. Refused unless
the device announces the VLAN feature and last reported a pending change.

Only the ids, the uplink and the trunk bit are written. Refused before sending:
a device without the VLAN feature or that has not reported its configuration, an
id above `ONEIP_VLAN_ID_MAX`, an uplink that names no port, and an SFP uplink on
a device that reports no SFP port. The write goes out as a settings write that
carries no setting plus the block, so a receiver that predates the block sees a
frame it already understood.

### Test pattern, tone and lip-sync

A sink whose video processor reports `OneIPVideoProcessorFeature.RTOS` draws a
test card on its output: a pattern, a test tone, and a lip-sync flash that marks
a frame and beeps a set number of sample periods after it.

```python
from mx_remote import OneIPTestPattern, OneIPTestSync, OneIPTestTone, OneIPToneMode

await sink.request_oneip_testcard()                        # the sink reports straight back
await sink.set_oneip_test_pattern(OneIPTestPattern.FLAT, 0x3050A0)
await sink.set_oneip_test_tone(OneIPTestTone(mode=OneIPToneMode.CONTINUOUS,
                                           freq=1000, level=-20, channels=2, rate=48000))
await sink.set_oneip_test_sync(OneIPTestSync(period=60, lead=0, offset=0, beep_ms=40))
await sink.set_oneip_test_pattern(OneIPTestPattern.OFF)

print(sink.oneip_testcard)   # None until the sink has reported
```

A pattern runs until it is turned off, and holds the output on while it does.
The sink answers every request and change with its test card, on the group, so
every client records it against the sink; a write is not cached. A sink with the
feature but without the module that draws the test card does not answer.

Each value is checked against the ranges the sink accepts, since it drops what
falls outside them in silence: see `OneIPTestTone.is_valid()` and
`OneIPTestSync.is_valid()`. A tone turned off goes out whatever else it holds,
as the sink stops it regardless. The frame needs protocol 0x2B, so a sink
announcing less is refused as well.

### Session descriptions

An output plays an AES67 stream from a session description it is handed, and
reports what it plays when that changes and at least once a minute.

```python
await sink.play_oneip_sdp(sdp_text)     # sent in 1 KB pages, played once the last is in
await sink.set_oneip_sdp_screen(1)      # what it shows while it plays audio alone
await sink.request_oneip_sink_sdp()     # report now
await sink.stop_oneip_sdp()

print(sink.oneip_sink_sdp)   # None until the output has reported
print(sink.oneip_sink_sdp_received)   # when it last reported, a repeat included
```

An output takes these only from its mesh controller or a management
application, which this client announces itself as, and only from protocol
0x2E. A description is 1 to `ONEIP_SDP_MAX` bytes: an output drops a longer one
after its last page, so one is refused before it is sent. Nothing acknowledges
the pages; `oneip_sink_sdp` reads what the output reports next.

From protocol 0x31 an output also reports the description it plays, when it
starts a stream other than by its mesh controller's command and when asked:

```python
await sink.request_oneip_sink_description()   # False below protocol 0x31
print(sink.oneip_sink_description)   # None until reported, and once it plays none
```

### Overlay sync

A management unit can have the other units copy its overlay captions, logo
choice and place, backgrounds and logo images. Watching one between units:

```python
print(controller.osd_sync)         # the last sync it sent
print(unit.osd_sync_report)        # taking, done, failed or deferred, and why
```

This client can send one too, which every unit then takes:

```python
from mx_remote import OsdCaption, OsdSyncContent, OsdSyncEntry, OsdSyncImage
from mx_remote.proto.Constants import OsdCaptionField, OsdSyncWhat

seq = await mx.send_osd_sync(OsdSyncContent(
    what=OsdSyncWhat.CAPTIONS,
    entries=(OsdSyncEntry(value=OsdCaption(text='Lobby'), set=OsdCaptionField.TEXT),),
    images=None))                  # or four OsdSyncImage, served by this client
await mx.resend_osd_sync(unit)     # one unit again
await mx.clear_osd_sync()          # stop answering for it
```

Each unit asks for the settings it lacks and takes only those, so this client
holds the content and answers until it is replaced or cleared, announcing
itself meanwhile as the mesh's overlay sync manager: a unit waking from power
save then takes this content rather than the controller's. Logo images are
served over HTTP from this client, on `logo_port` or a free port, at `local_ip`
when one is given and on every address otherwise; a changed `local_ip` moves
the server there on the same port. Content a unit
would refuse is refused before anything is sent; see `send_osd_sync`.

A mesh controller holding the sync its units already took from another source
keeps it without sending it again, and sends it to a unit that joins:

```python
await mx.keep_osd_sync(content)    # held and served, sent to no unit
await mx.resend_osd_sync(joined)
```

A management application editing a layout shows it live on one unit before the
unit stores it. The preview is answered from its own content, beside the sync
held for the mesh, and its images come from a server of its own:

```python
seq = await mx.send_osd_preview(unit, content, layer=1, timeout=600)   # 0 stands for 300 s
await mx.hold_osd_preview(unit, seq, layer=2, timeout=600)   # another layer, the timeout restarted
await mx.commit_osd_preview(unit, seq)    # the unit stores it, reporting DONE
await mx.revert_osd_preview(unit, seq)    # or puts its stored settings back, reporting REVERTED
```

The unit reports `OsdSyncState.PREVIEWING` once it shows every setting, and
reverts on its own when the timeout runs out. A unit whose overlay module
predates previews drops the sync and answers nothing, so a `TAKING` report is
the sign the unit previews. A logo is stored as it is uploaded, so a revert
does not take it back. The preview layout is provisional: it follows the Rust
crate, and the firmware has not confirmed it yet.

A client made with `Remote(osd_sync=True)` takes a sync the way a unit does,
which a dedicated controller needs to hold the mesh's overlays. Its hello
announces `DeviceFeature.OSD_SYNC`, so a source sends it a sync of its own:

```python
await mx.request_osd_sync(OsdSyncWhat.CAPTIONS | OsdSyncWhat.LOGO_SLOTS)
# MxrCallbacks.on_osd_sync(dev, sync): the sync naming this client
await mx.request_osd_settings(dev, sync.seq, sync.what, missing=list(range(sync.records)))
# MxrCallbacks.on_osd_sync_setting(dev, setting), once per setting
url = sync.logo_url(sender_address, 1)    # where slot 1's PNG is fetched
```

A sync naming this client is read from any device for 10 s after it asked for
one, and a setting naming it from the source of one of the last
`OSD_SETTINGS_ASKED` (8) syncs it asked the settings of. A source sends a few
settings at a time; a unit asks again for those still missing a second after
the last one came. `setting.entry` converts a setting into the `OsdSyncEntry`
that `send_osd_sync()` and `keep_osd_sync()` take, so the client can serve the
sync it took. Fetching the logos is the caller's.

Like a unit, it reports to the source at each stage, so the source lists it
with the units that took the sync:

```python
await mx.send_osd_report(dev, OsdSyncReport(seq=sync.seq, state=OsdSyncState.DONE, written=3, refused=0,
                                            reason=''))
```

The reason is cut to 63 bytes at a character boundary.

A caption setting with `OsdCaptionField.DEFAULT_TEXT` in place of
`OsdCaptionField.TEXT`, and no text, sends a unit back to its layout's default
caption, drawn in its own locale. A unit whose firmware predates it keeps the
text it has.

### Overlay messages

A unit shows a message on its output, over the picture, until it restarts. The
text is markup of at most `OSD_MESSAGE_TEXT_MAX` characters with no control
character, shown with a logo: 0 the built-in one, -1 none, 1 to 5 a slot. Its
priority places it against the unit's own messages, such as Locate Device.

```python
from mx_remote.proto.Constants import OsdMessagePriority

await sink.show_osd_message('Back at <b>3</b>', logo=-1, priority=OsdMessagePriority.TOP)
await sink.request_osd_message()   # the unit answers with what it shows
await sink.clear_osd_message()

print(sink.osd_message)            # None until the unit has answered
print(sink.osd_message_reported)   # when it last answered, a repeat included
```

A unit takes a message only from management, which this client announces
itself as, and answers every write and request with the message it then has;
`on_osd_message_changed` reports a change. A repeated message reports none,
so `osd_message_reported` later than a write is what says the unit answered
it. The answer carries
`OsdMessageFlag.REFUSED` when the unit did not take the write, as when its
video processor has no message layer. A text, logo or priority a unit would
refuse is refused before it is sent, as is a device that is not a OneIP output.

### Stream encryption

A source unit from protocol 0x30 encrypts its video, audio and ancillary
streams, and reports what a receiver needs to decrypt them whenever that
changes and at least once a minute. The key itself never travels: every unit of
a mesh holds the same one.

```python
await source.request_oneip_privacy()    # report now
await mx.request_all_oneip_privacy()    # every source unit of the mesh

print(source.oneip_privacy)   # None until the unit has reported
```

The video processor picks a new key generator every boot, so a hello showing
the unit may have restarted - it was offline, flipped its reboot toggle or is
about to reboot - drops the report, and `oneip_privacy` reads None until the
unit reports again.

A request to a unit that is not a source, or that is below protocol 0x30, is
refused before it is sent.

#### Live preview

A unit whose video processor can encrypt its output's live preview reports it
as a fourth entry, `oneip_privacy.preview`. `open_oneip_preview()` decrypts it
as it receives it (see Receiving it, above); a client receiving the packets
itself decrypts them under the mesh key it holds:

```python
cipher = mx.auth_preview_cipher(unit.remote_id)   # None until it can decrypt
if cipher is not None:
    jpeg_packet = cipher.decrypt_packet(rtp_packet)   # None for a packet it cannot read
```

The cipher holds only that preview's stream key, never the mesh key. Build a
new one when the unit's `oneip_privacy` changes: a restart or a rekey changes
the key. `auth_preview_cipher` returns None until the unit has reported its
preview, for a preview sent in the clear, and when neither the current nor the
next mesh key held matches the one the unit names.

#### Other streams

An application that receives or sends OneIP streams itself gets their keys
from the mesh key it holds; the library encrypts and decrypts nothing but the
live preview.

```python
key = mx.auth_stream_key(device.oneip_privacy.video)    # a StreamKey, or None
own = mx.auth_own_stream_key(key_generator, key_version)  # for a stream it sends
```

- `auth_stream_key()` takes an entry of a unit's privacy report and answers as
  `auth_preview_cipher` does: None for a stream in the clear, and when no held
  mesh key matches the one it names.
- `auth_own_stream_key()` derives under the current mesh key, None while none
  is held; its `key_id` is the one to report for the stream. Pick a random key
  generator at every start and an IV of its own for every stream under one
  key, new whenever its counter restarts. After a rekey (`AuthEvent` Changed),
  ask again: where the key id differs, step the key version and send under the
  new key.
- Streams under the same key generator and version share one key; only the IV
  tells them apart. A `StreamKey` keeps the key out of its repr.

#### Announcing a client's own streams

A client sending OneIP streams of its own reports how they are encrypted as a
source unit does, so a unit receiving them can decrypt them:

```python
own = mx.auth_own_stream_key(key_generator, key_version)
stream = OneIPPrivacyStream(group='239.1.2.3', port=50020, version=1, on=True, full_id=3, short_id=4,
                            iv=iv, key_generator=key_generator, key_id=own.key_id,
                            key_version=key_version)
mx.announce_oneip_privacy(OneIPPrivacy(video=stream, audio=audio_stream, anc=anc_stream))
...
mx.announce_oneip_privacy(None)   # the streams go back to the clear
```

- The report goes out at once, every 30 s after, and whenever a device asks
  for it, by this client's uid or every source's. It returns False when it
  could not be sent; the report stays and goes on the next pass of the probe
  loop.
- Every change steps a stream's `version`, and each stream encrypted under one
  key has its own `iv`, a new one whenever its counter restarts. The library
  sends what it is given and checks neither.
- An encrypted stream needs two different header extension ids, each 1 to 14;
  a report with others raises ValueError and the current one stays. A client
  reports no preview entry.
- `None` sends the last report once more with every stream in the clear and
  its version stepped, and then nothing.
- A unit keeps the entry for a stream, matched by group and port, only from a
  client whose hello it has heard, and drops it when the client restarts or
  the stream goes unreported for 10 s.
- Refused behind a controller's driver proxy.

### Every device at once

One broadcast changes settings on every OneIP device of the mesh. Each device
applies the settings it has and ignores the rest, and none below protocol 0x2A
applies any.

```python
from mx_remote import OneIPDeviceSettings

await mx.set_all_oneip_device_settings(OneIPDeviceSettings(
    valid=OneIPDeviceSetting.STATUS_LED | OneIPDeviceSetting.AUTO_POWER_SAVE,
    flags=OneIPDeviceSetting.STATUS_LED,      # the LED on
    auto_power_save=30))
```

Nothing is cached from it: each device that applies a change reports its
settings, and its `oneip_settings` reads that. What every device would ignore is
refused rather than sent - no setting at all, one only a device reports about
itself, a profile, PTP mode or PTP domain out of range, or a schedule time that
is not a time of day.

## Unit status and commands

A unit on protocol 0x2C reports its health and IP configuration with its
periodic broadcast, and within a few seconds of a change to its flags, status
or addresses.

```python
from mx_remote import UnitFlag

status = device.unit_status     # None until the unit has reported
print(status.uptime, status.boot_count, status.reboot_count)
print(status.network)           # address, netmask, gateway, two DNS servers
print(status.fan_rpm, status.temperatures, status.status_message)
print(UnitFlag.DHCP in status.flags, status.network_pending)
```

A unit takes a command only from its mesh controller or a management
application, which this client announces itself as:

```python
from mx_remote import UnitNetConfig

await device.clear_unit_status()
await device.upgrade_unit_video_processor(force=False)
await mx.upgrade_all_video_processors()    # every unit, flashing only a differing image
await device.set_unit_network(UnitNetConfig(
    ip='10.1.2.3', netmask='255.255.255.0', gateway='10.1.2.254', dns1='10.1.2.254'))
await device.confirm_unit_network()    # keep it, once the unit reports it
await device.set_unit_dhcp()
await device.locate_unit(timed=True)   # flash its LED for 30 s; timed=False until stopped
await device.stop_locating_unit()
```

A unit is located only once its status carries `UnitFlag.LOCATE_SUPPORTED`. Its
board-ID LED flashes and an output shows "Locate Device"; `UnitFlag.LOCATE` in
the cached status says so from the moment the command is sent.
`UnitFlag.FIRMWARE_UPGRADE` says the update service offered the unit a firmware
upgrade, and `UnitFlag.UPGRADE_INSTALLING` that it is writing one to its flash,
with its picture gone until it restarts.

A changed IP configuration applies at once and reverts unless the mesh
controller confirms it in time; `status.network_pending` says whether it still
waits. Each command returns False without sending for a device that is not a
OneIP unit, one below 0x2C, or an address and netmask a unit cannot hold.
Nothing acknowledges a command: `unit_status` reads what the unit reports next.

This client reports its own status the way a unit does, to every device:

```python
from mx_remote import UnitStatus

await mx.send_unit_status(UnitStatus(flags=UnitFlag.FIRMWARE_UPGRADE, uptime=3600))
```

A mesh controller that runs no update checks of its own passes its members'
upgrade flags on this way: a member that sees `UnitFlag.FIRMWARE_UPGRADE` or
`UnitFlag.VIDEO_PROCESSOR_UPGRADE` appear in its controller's report checks
for the upgrade itself. More than six temperatures, or a status message over
48 bytes or holding a NUL, is refused before anything is sent.

## Mesh and firmware

```python
# mesh operations
await device.mesh_promote()   # promote to mesh master
await device.mesh_remove()    # remove from mesh
await source.auto_assign_oneip_source_addresses()  # drop addresses set by hand

# firmware versions
if device.oneip_firmware_versions:
    for fw_type, fw in device.oneip_firmware_versions.items():
        print(f"{fw_type}: {fw.version}")
```

A OneIP source acts on `auto_assign_oneip_source_addresses()` only from
management, which this client announces itself as, and nothing acknowledges it:
the source's next configuration report carries the addresses it ends up with, in
`oneip_details`. A device that is not a source, or announces less than protocol
0x2B, would ignore the operation, so it is refused before anything is sent.

### Taking the controller role

A client can stand in for a unit as mesh controller. It announces itself as a
mesh device rather than a management application, so a mesh takes it as a
member, and under a serial and version of its own so the device list tells it
apart from the unit it replaces. A unit counts a mesh device without bays as a
member only under a serial that is `P9SN00000000` or does not start `P9SN0000`:

```python
from mx_remote import MeshOperationMessage

mx = mx_remote.Remote(mesh_device=True, serial='P9SN66660600', version='1.2.3')
mx.set_mesh_controller(mx.uid)      # follow itself as controller; None for none
mx.set_mesh_bays_mapped(True)       # the role is announced only with bays mapped
await mx.send_mesh_operation(MeshOperationMessage.report_controller(mx.uid, priority=1, installer=0x1234))
await mx.send_mesh_operation(MeshOperationMessage.register(unit.remote_id, mx.uid))
await mx.send_oneip_source_list(sources)   # the mesh's whole source list
await mx.set_mesh_setup_completed(True)    # every unit that hears it
mx.set_setup_completed(True)                # this client's own, in its hello
await mx.set_member_setup_completed(unit, True)   # one member, 0x33 or later
await mx.set_mesh_installer(0x1234)

await output.set_oneip_mirroring(other_output)   # None to stop
await output.set_oneip_source_filter([source.remote_id])
await output.set_oneip_tiling(pos_x=0, pos_y=0, width=1920, height=1080)
await unit.set_rc_settings(rc_target=RCType.CEC, ip=None, cec_enabled=True, cec_auto_on=True,
                           forward_rc=True, forward_ir=False)
await unit.set_rc_settings(forward_ir=True)      # the rest as the unit reported
```

`set_mesh_setup_completed()` names no unit, so every unit that hears it takes
it. `set_member_setup_completed()` reaches one member alone: a controller marks
the members of the moment its setup completes, and sends it again to one that
missed it until that member's hello carries `DeviceFeature.SETUP_COMPLETED`; a
replacement takes the mark of the unit it replaced. A member takes it only from
its own controller, and one whose mesh module predates it drops it.

The tiling window is in pixels of the decoded source picture: the output crops
it out and scales it up. A width or height of 0 shows the whole picture. An
output ignores, without a word, a window whose `pos_x` is not a multiple of
`ONEIP_TILING_X_STEP` (64), whose width is not a multiple of
`ONEIP_TILING_WIDTH_STEP` (4), or whose sides are under `ONEIP_TILING_MIN` (64),
so the library refuses those before sending. The output keeps a window in
memory only: a reboot, a stream restart or a change of source format drops it.

An output running the video wall module, which `device.supports_video_wall`
says, keeps a window of its own, so set it there instead:

```python
window = mx_remote.VideoWallWindow(pos_x=1920, pos_y=0, width=1920, height=1080,
                                   raster_width=3840, raster_height=2160)
await output.set_oneip_video_wall(window)               # a preview
await output.set_oneip_video_wall(window, store=True)   # kept across restarts
await output.revert_oneip_video_wall()                  # back to the stored one
```

The raster is the size of the picture the window was drawn against. A window
the output cannot show is refused before sending, as an older module stores
such a window all the same and keeps it through a power cycle.

`output.oneip_tiling` is the window the output last reported showing (a
`OneIPTiling`), None before, and `on_oneip_tiling_changed` reports a change. It
follows the output's own report alone: between a `set_oneip_tiling()`, of this
or another client, and the output's next report it still reads the old window.
The Rust crate shows the requested window in between.

Every unit reports its remote control settings itself, periodically and right
after a change, and `unit.rc_settings` holds the last report (an `RCSettings`).
A report is what runs, not what is stored: `rc_type` is the driver in use, and
the CEC switches read False while the unit's CEC module is not loaded. A
setting `set_rc_settings()` is not given, or `ip` left at `KEEP_REPORTED`, is
sent as last reported, so it can store what runs; it is refused until the unit
has reported.

`set_mesh_controller()` changes only the announcement, at once: membership
while there is a controller, and the controller role while it is this client
and `set_mesh_bays_mapped()` says it has bays, as a unit announces it.
`mx.features` is what the hello announces as of now. `send_oneip_detect_bays()`
asks every unit to detect its bays, which current firmware ignores.
Membership reports and the units that follow this client are the caller's to
keep in step. A mesh device's writes reach a unit only while that unit follows
it as its controller.

A unit named in a source list, hearing it from the controller it follows,
registers every unit listed and unregisters every source unit that is not, so
the list must always be complete. A list longer than 36 entries goes in
numbered pages.

What is set on an output is held once the frame is away: `mirroring` and
`filtered` on its output bay read it until the output reports again. Each write
is refused before anything is sent where a unit would drop it: a device that is
not a OneIP output (or unit, for remote control settings), an output whose bay
has not been reported, an output mirroring itself, a filter longer than
`ONEIP_SOURCE_FILTER_MAX` (89), or a field that does not fit its width.

A controller routes an output unit by the streams a source unit advertises for
its own input, so the output plays them whether or not it lists the source:

```python
await output.route_oneip_unit(source)                    # audio follows the video
await output.route_oneip_unit(source, audio=other)       # audio from another unit's input
await output.route_oneip_unit(source, power_on=False)    # leave the display as it is
await output.route_oneip_unit_with_arc(source, tv_unit)  # audio from tv_unit's audio return
await output.unroute_oneip_unit()                        # names no streams
```

Each powers the output's display on with the switch unless `power_on=False`. An
output below protocol 0x27 is told the source's own audio rather than none, as
`select_video_source()` does. `route_oneip_unit_with_arc()` names the audio
return group the other unit last reported in `oneip_details.arc`. The output
resolves that group to the other unit's audio return, but audio return is
compiled out of OneIP firmware, so such a route plays no audio. It is what a
controller sends all the same. A route is refused
before anything is sent where the device is not a OneIP output, a source has no
input of its own or has not reported its stream addresses, or the other unit has
not reported a usable audio return group.

A unit's controller report is kept as `device.mesh_controller_report`, and its
membership report as `mesh_master`, `mesh_membership_lost` and
`mesh_membership_token`. Every other mesh operation a device sends
arrives at `MxrCallbacks.on_mesh_operation()`, one this library has no name for
with its raw value.

From protocol 0x35 a controller gives each unit a membership token on a
register or promotion, and the unit reports it back, so a controller can tell
its own member from one another controller took. A unit already holding
another token may keep it on a repeated register, depending on its firmware,
so answering every mismatched report with a fresh token can loop:

```python
await mx.send_mesh_operation(MeshOperationMessage.register_with_token(unit.remote_id, mx.uid, token))
await mx.send_mesh_operation(MeshOperationMessage.promote_controller_with_token(
    mx.uid, previous, token, MeshOperationFlag.PROMOTE_CORRECTIVE))
unit.mesh_membership_token          # 0 until the unit reports one
```

An operation with a token or flags goes out as 48 bytes; one with neither
stays at the 40 every unit takes. `PROMOTE_CORRECTIVE` marks a promotion
correcting a member that reports another controller, rather than taking over
a mesh.

### Replacing a unit, and kept settings

Units with the mesh module (protocol 0x32 for replacing, 0x33 for kept
settings) let a unit outside any mesh take the place of an offline one. A
device without the module answers nothing, and the library sends neither
opcode to a unit below its version.

```python
await mx.query_mesh_replaceable()        # every device; at most every 2 s
for r in mx.mesh_replaceable:            # listed in the last 30 s, each unit once
    print(r.lister, r.offline_controller, r.unit.uid, r.unit.input_name)
await mx.request_mesh_replace(lister, r.unit.uid)   # answered at on_mesh_replace_answered()
```

Each controller lists its own offline units, once it has been up 120 s, and a
member whose controller is offline lists that controller. The device asked
takes the replacing unit in: the unit's bays, their names and routes, and its
kept settings. A member asked to replace its offline controller sends this
client the controller's kept settings instead, and taking over is then this
client's own: promoting itself to controller and having the members replace
the old one with `send_mesh_operation()`. A request is refused before sending
where the device would refuse it: the unit was not listed by that device in the
last 30 s, this client follows a mesh controller or is on a default serial
(one starting `P9SN0000` other than `P9SN00000000`), or the unit has a
`ONEIP_SOURCE`, `ONEIP_SINK` or `MULTIVIEWER` feature this client lacks. As a
controller this client answers with `send_mesh_replaceable()` and
`send_mesh_replace_result()`.

Every unit in a mesh keeps settings of its own, such as `led.status`, and
announces their length and crc32 as `device.mesh_config_digest`. The controller
keeps a copy of every member's, and every member one of its controller's, so a
replacing unit inherits them:

```python
await mx.request_mesh_config(holder, subject.remote_id)  # holder's copy, or its own
config = mx.mesh_config(subject.remote_id)               # once every frame has arrived
await mx.send_mesh_config_hello(settings)                # this client's own, in a mesh
await mx.send_mesh_config(to, subject_uid, settings)     # the answer to a request
await mx.send_mesh_config_set(member, settings)          # a member takes these, resets the rest
```

Settings are taken only once every frame has arrived, in order, from one
sender, and their crc32 matches. A set reaches `on_mesh_config_set_requested()`
only from the controller this client follows; `send_mesh_config_set()` is
refused unless the member reports this client as its controller, and a member
whose settings changed restarts 3 s later. Names and values are at most 255
bytes with no NUL, and all of them at most `MESH_CONFIG_MAX` (1984) bytes.

A unit that lost its settings says so, and announces its defaults: `lost` is set
on its `mesh_config_digest`, and on a `MeshConfig` of its own settings (never on
a copy). A controller that keeps a record of it sends that record back as a
set. Its membership report flags the same, as `device.mesh_membership_lost`:
a controller that has it as a member adds it back rather than drop it for
naming no master. Units that predate the flags never set them.

A unit that takes over from a controller numbers its bays as that controller
did, so drivers keep addressing the same ports. A controller answers for its
own numbering, and a member with the copy it keeps of its controller's, also
once that controller is offline:

```python
await mx.request_mesh_bays(member, controller.remote_id)
bays = mx.mesh_bays(controller.remote_id)   # MeshBays, None until it arrived whole
for bay in bays.bays:
    print('input' if bay.input else 'output', bay.bay, bay.unit)

# answering a request, MxrCallbacks.on_mesh_bays_requested(dev, subject)
await mx.send_mesh_bays(dev, mx.uid, [MeshBay(input=True, bay=1, features=DeviceFeature.ONEIP_SOURCE,
                                              unit=source.remote_id)])
```

A numbering arrives at `on_mesh_bays_received()`, put together as a dump is;
bay 0 is the controller's own. It is asked only of a unit at 0x33 or later,
and holds at most `MESH_BAYS_MAX` (512) bays.

### Port metadata

An installer records fields about the device on a port, such as `device_type`
and `logo`, on the mesh controller. Every unit holds every port's, and this
client takes part as a unit does: as a member it follows its controller's
index, asking for each port it lacks; as controller it sends a changed port to
every unit at once, and its index 1 s later and every 45 to 60 s; and it
answers every request for a port's metadata.

```python
port = MeshPort.input_of(source.remote_id)
await mx.set_port_metadata(port, [PortMetadataField('device_type', 'Sony PlayStation 4')])
mx.port_metadata(port)                  # the fields, None when it holds none
await mx.request_port_metadata(unit, port)   # taken from unit for 30 s

store = mx.port_metadata_store()        # persist it as a controller does
mx.restore_port_metadata(store)         # and load it back, before start_async()
```

A change arrives at `on_port_metadata_changed(source, metadata)`, no fields
meaning the port's was removed, and the generation at
`on_port_metadata_generation_changed(source, generation)`. A member's
metadata is set on its controller, so `set_port_metadata()` is refused while
this client follows another unit. A key is 1 to 31 characters of `A-Z`,
`a-z`, `0-9`, `_` and `-`; a value 1 to 255 characters of printable Latin-1;
at most 16 fields and 1024 bytes as carried.

A key starting with `_` is the system's: `port_metadata()` and
`on_port_metadata_changed()` leave it out, `set_port_metadata()` refuses one
and keeps the port's own. `_name` holds a bay's long name, of 16 to 32 characters,
where every other frame carries its first 15:

```python
mx.port_long_name(port)                 # its _name, None when it holds none
mx.bay_name(port, bay.bay_name)         # the long name when the reported one is its head
await mx.set_port_long_name(port, 'Living Room Projector')   # as controller
mx.port_name_reported(port, reported)   # as controller: drop it once the bay reports another
mx.set_own_port_long_name(MeshPort.output_of(mx.uid), name)  # as a member, for its own port
```

The controller takes `_name` from the member whose port it is, and drops it
once that member reports a name that is neither it nor its first 15 characters. A
member sends its own port's long name to its controller every 10 s until the
controller's copy carries it. A change arrives at
`on_port_long_name_changed(source, port, name)`.

### Dedicated controllers

A mesh controller without bays of its own, such as a router, marks itself as
dedicated with a `CONTROLLER_STATE` (0x58) hello. A OneIP unit at protocol 0x34
or later then takes the controller role from none while one it follows is
online.

```python
print(device.dedicated_controller)   # True once it has sent such a hello
print(device.controller_hello)       # ControllerHello: role, generation, primary, parts
```

`MxrCallbacks.on_controller_hello_changed(dev, hello)` reports each hello that
differs from that device's last.

A client made with `Remote(dedicated_controller=True)` sends one itself, right
after its hello to every unit, at most every 10 s, in a mesh or not; its own
hello stays at the 54 bytes every unit takes.

```python
mx = Remote(dedicated_controller=True)
mx.set_controller_role(ControllerRole.PRIMARY, primary=mx.uid)   # sent at once when it changed
```

It starts as `ControllerRole.NONE` with no primary, and any other client is
refused.

Dedicated controllers replicate their state between themselves: the library
does the transfer, and the application only gives and takes part bytes.

```python
# serving: the hello lists each part's length and crc32 under the generation
mx.set_controller_parts(generation=3, parts=[(0, state_bytes), (1, logo_png)])

# pulling a part another controller's hello lists
part = router.controller_hello.parts[0]
await mx.pull_controller_part(router, part.part, router.controller_hello.generation, part.length, part.crc)
# arrives at MxrCallbacks.on_controller_part_received(dev, part, generation, data),
# or ends at on_controller_part_failed(dev, part, generation)

mx.allow_controller_state(new_router.remote_id)   # also a controller of no mesh of this client's
```

A request is answered with the window it asks, at most 8192 bytes, in frames of
at most 1024. A pull asks from the first byte it lacks, again after 2 s without
data and once on a frame out of order, and ends on a generation no longer held,
a part other than the one its hello described, the device going offline, or
ten asks without progress. Requests and data are taken only from a dedicated
controller of this client's mesh, or the one `allow_controller_state()` names,
and never from a sender that sent no hello. More than five parts, or one listed
twice, is refused.

### Time zone and time

The mesh controller announces its time zone and clock with every periodic
broadcast, and each device keeps its clock and power save windows by them. Both
are recorded against the device that announced them.

```python
print(controller.time_zone)   # TimeZone(zone='Europe/Amsterdam', rule='CET-1CEST,...')
print(controller.clock)       # its clock as of now, None until it has announced one

await mx.set_mesh_time_zone('Europe/Amsterdam', 'CET-1CEST,M3.5.0,M10.5.0/3')
await mx.clear_mesh_time_zone() # no time zone: the devices keep UTC
await mx.set_mesh_time()      # now; or pass a datetime
```

A device takes either only from the controller or a management application,
which is what this client announces itself as; the controller takes them too
and announces them from then on. A device keeps its own clock where it is within
2s of the time sent. A name or rule that is empty, holds a NUL or is too long
for its field, and a time before 1970 or past 2106, are refused. A controller
without a time zone announces an empty one.

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)

## Running as a OneIP unit

A client made with `Remote(oneip_unit=...)` is a OneIP unit to the mesh rather
than a mesh device without bays: an input (port 0), an output (port 127), or
both. It describes itself as a unit does, and a mesh controller routes,
renames and adopts it as it would any unit.

```python
unit = OneIPUnit(
    input=OneIPUnitInput('Laptop', video=OneIPUnitStream('239.1.2.3'),
                         audio=OneIPUnitStream('239.1.2.4'), anc=OneIPUnitStream('239.1.2.5')),
    output=OneIPUnitOutput('Player'))
mx = Remote(mesh_device=True, serial='APP0123456789', oneip_unit=unit,
            mesh_membership=stored_membership, callbacks=MyCallbacks())
```

- A stream at `0.0.0.0` is none; port 0 is the stream's standard port: video
  50020, ancillary 50021, audio 50022. Streams need a video and an ancillary
  group, all multicast, no two on the same group and port.
- Names are 1 to 15 printable Latin-1 characters.
- The serial is 1 to 13 characters, not starting `P9SN0000` or `P9SNDEV-`:
  a unit takes those for a client without bays or a development unit.
- `mesh_device` is required; `dedicated_controller` is refused.

The library keeps the unit's state and speaks for it on the wire. Playing a
route, sending the streams, storing the membership, the names and the hidden
flags are the application's.

### What it sends

At start, after a socket move and when a discover names it: its hello, then
the whole description. It repeats every 45 to 60 s, stretched by one step for
every 32 devices known; a discover to every device brings it within 5 s on the
same scale, never later than it was due. A frame that fails to send has all of
it go again on the next second.

Its hello announces `CONFIG_INITIALISED`, `ONEIP_SOURCE` for an input,
`ONEIP_SINK | VIDEO_ROUTING` for an output, and `MESH | MESH_MEMBER` only while
it follows a controller. It never announces `MANAGER` or `MESH_MASTER`. The
last hello `close()` sends carries `STATUS_REBOOTING`.

`set_oneip_unit()` describes it anew: new names, streams, signals or hidden
flags go out at once, and nothing when nothing changed. Its input or output
cannot come or go.

```python
mx.set_oneip_unit(OneIPUnit(
    input=OneIPUnitInput('Laptop', video=..., audio=..., anc=...,
                         signal=OneIPUnitSignal(OneIPUnitVideo(svd=16, width=1920, height=1080,
                                                               colour=0, bpp=8), frame_rate=60)),
    output=OneIPUnitOutput('Player', signal=..., hidden=False)))
```

An output's `signal` is the format it drives, with the audio and the HDR flag
it receives, and `None` while it plays nothing. Without a route the mesh is told
of no signal, whatever `signal` holds. The output's status says:

| Output | Status |
|---|---|
| no route | `DECODER_DISABLED` |
| a route, no signal | none of the three |
| a route and a signal | `SIGNAL_DETECTED`, `HPD_DETECTED` |

`hidden` on an input or output adds `HIDDEN`.

### What it takes from the mesh

A command counts from the controller the unit follows, or from a device
announcing `MANAGER`, unless frame authentication withheld its authority.

| From the mesh | Callback | The application |
|---|---|---|
| a route of the output | `on_oneip_unit_route(route)`, `None` for nothing | plays `route.streams`, the sound from `route.audio_source` |
| new stream groups, new ones picked, or automatic ones | `on_oneip_unit_streams(request)` | moves its streams, then `set_oneip_unit()` |
| a rename of port 0 or 127, `''` for the default name | `on_oneip_unit_name_requested(port, name)` | `set_oneip_unit()` with the name |
| hiding or showing port 0 or 127 | `on_oneip_unit_hidden_requested(port, hidden)` | stores it, then `set_oneip_unit()` with the flag |
| a new controller or token | `on_mesh_membership(membership)` | stores it for `Remote(mesh_membership=...)` |

A route names the unit whose streams it plays, zero when no known unit sends
them. Units played from are numbered 1 to 126 in the order first played and
keep their number; past 126 the numbering restarts with the current route.

The application picks a route of its own with `set_oneip_unit_route(route)`:
the mesh hears it as the unit's own choice, and no callback follows.
`set_mesh_controller()` moves the unit as the mesh would, with a fresh token;
leaving tells the old controller, signed while the mesh keys are still held.
The controller it already follows only reports the membership again. No
callback follows either.

Not built: a number for another output's audio return, and leaving a
controller that stops being one.

```{eval-rst}
.. autoclass:: mx_remote.OneIPUnit
   :members:

.. autoclass:: mx_remote.OneIPUnitInput
   :members:

.. autoclass:: mx_remote.OneIPUnitOutput
   :members:

.. autoclass:: mx_remote.OneIPUnitStream
   :members:

.. autoclass:: mx_remote.OneIPUnitSignal
   :members:

.. autoclass:: mx_remote.OneIPUnitVideo
   :members:

.. autoclass:: mx_remote.OneIPUnitAudio
   :members:

.. autoclass:: mx_remote.OneIPUnitRoute
   :members:

.. autoclass:: mx_remote.OneIPUnitStreams
   :members:

.. autoclass:: mx_remote.OneIPStreamsRequest
   :members:

.. autoclass:: mx_remote.OneIPStreamsKind
   :members:

.. autoclass:: mx_remote.MeshMembership
   :members:

.. autofunction:: mx_remote.unit_refusal
```
