# Audio

Volume, mute and remote-control passthrough.

## Volume Control

```python
bay.volume_up()
bay.volume_down()
bay.volume_set(volume=50)           # set to 50%
bay.volume_set(volume=50, muted=False)
bay.mute_set(mute=True)
```

- A volume past 0 or 100 goes as that limit, so `volume_up()` at 100 and
  `volume_down()` at 0 send the limit again.
- Without `muted`, a volume goes with the mute the bay last reported, or with
  "unchanged" while none is known.
- On zone 0 of a ProAmp8's Dolby group, a mute goes in a command of its own
  with the volume left out, after the volume when one is given. On firmware
  up to 5.1.12 that zone ignores a mute sent together with a volume.
  Raising its volume unmutes it, so a raise of a muted zone 0 without
  `muted` is followed by the mute on its own.
- A ProAmp8 refuses every command to the other zones of its Dolby group and
  to output 9. `volume_set` and `mute_set` return False there and send
  nothing; control the group through its zone 0.
- A sent command shows at once in `bay.volume_status`, and `on_volume_changed`
  reports it. A command that could not be sent returns False and changes
  nothing.
- For `VOLUME_REPORT_GUARD` (10 s) after the last command, the bay's reports
  that disagree with it are held back. A ProAmp8 up to 5.1.12 first reports a
  command's volume with the mute it had before, and a report built before the
  command can still arrive after it.
- `VOLUME_ASK_DELAY` (1 s) after the last command, the unit is asked for its
  state once, with a discover naming it.
- When the guard runs out, the held reports are taken, the latest leading on
  each setting, whatever they say: a
  command the unit did not take shows as not taken, and a change made on the
  unit itself or by another client shows. Outside a guard every report shows
  at once.

## Clipping

A ProAmp8 reports the clip level of each amplifier output when it changes. The
ProAmp8v2 does not.

```python
if bay.clipping:
    print(bay.clip_level)
```

- `bay.clipping` is True at any level but 0. What each level means is not
  settled, so do not rely on their order.
- The end of clipping is reported, so `clipping` needs no timeout.
- `clip_level` is `None` until the output first reports one, and again once the
  amplifier went offline or may have restarted: it does not repeat a level.
- `on_audio_clip_changed` reports each change. Music can switch it quickly, so
  a warning on a screen is best held for a moment after `clipping` turns False.

## Audio endpoints

A OneIP device reports its audio endpoints, each with its features and a status
word on the same bits: `FEATURE_MUTE` while it is muted, `FEATURE_TRIGGER`
while its trigger is active, and `FEATURE_AUDIO_LOCK` while its audio source is
locked.

```python
ep = device.audio_endpoint_by_id(1)
print(ep.features, ep.status, ep.audio_locked)

# keep the endpoint's audio source when the video route changes
await device.set_audio_endpoint_locked(1, True)
await device.set_audio_endpoint_muted(1, True)
await device.set_audio_endpoint_trigger(1, True)
```

Each switch is sent only to an endpoint whose features include its bit, since
the device ignores the rest. Once the frame is away `status` and `audio_locked`
read the new state, until the device reports its endpoints again. A report
whose only change is a status, the routing, the device's own address or its
AES67 export fires the device's callbacks.

`device.audio_endpoints.address` is the device's own address and HTTP port, as
its report gives them. `device.audio_reported` is when its last report was
taken, as `time.time()` read it.

The commands other devices send to an audio endpoint reach
`on_audio_mute_requested`, `on_audio_trigger_requested`,
`on_audio_lock_requested`, `on_audio_volume_requested` and
`on_audio_input_requested`, where `dev` is the device that must act, not the
sender. Only a command it takes is reported, and what came of it is in its next
report.

### AES67 export

A unit encrypting its streams encrypts its AES67 flow too, unless the flow is
marked for export: then the unit sends it unencrypted, for receivers outside
the mesh such as Dante and Ravenna. A flow has two marks, and either one
exports it:

- the installer's, `Aes67Flag.EXPORT`: a setting the unit keeps across reboots;
- the mesh controller's, `Aes67Flag.OUTPUT_EXPORT`: held in memory only, and
  dropped on a reboot or when the unit's mesh controller changes.

A unit with the feature reports its export in `device.audio_endpoints.aes67`,
an `Aes67Export`:

```python
export = device.audio_endpoints.aes67
print(export.flags, export.offset_us, export.exported)

await device.set_aes67_export(True)          # the installer's mark
await device.set_aes67_output_export(True)   # the mesh controller's mark
await device.set_aes67_offset(5000)         # play-out offset in microseconds
```

- `flags`: `EXPORT` and `OUTPUT_EXPORT` for the marks, `FLOW` while the flow
  runs, `CLEAR` while it goes out unencrypted, and `OUTPUT_EXPORT_SUPPORTED`
  when the unit takes the mesh controller's mark. `OUTPUT_EXPORT_WAITING`: the
  unit has restarted and holds its audio until `set_aes67_output_export` is
  sent, with `True` or `False`.
- `exported`: marked either way and unencrypted, the only state in which a
  receiver outside the mesh can play the flow.
- `offset_us`: 0 for the unit's default of `AES67_OFFSET_DEFAULT_US` (4000);
  the offsets a unit takes are 0 and 1000 to 20000.

Every command is refused for a unit that reports no export, which a unit
without the feature never does. `set_aes67_output_export` is also refused
unless the export reports `OUTPUT_EXPORT_SUPPORTED`: older firmware ignores
it. Once the frame is away, `aes67` reads the new value until the unit
reports its endpoints again.

`aes67` becomes `None` when a unit may have restarted: it was offline, its
reboot toggle flipped or it announced a reboot. Its flow may be encrypted again
by then, and encrypted audio played as unencrypted is loud noise. Until the
unit's next report, treat the flow as encrypted; the commands are refused.

### What a command holds

For 500 ms after a mute, trigger, lock or route command to a device, its
features and links reports are ignored, so one it sent before it took the
command cannot undo what the command set. The report after that replaces it.

For 500 ms after an AES67 command, a features report is taken only if it shows
what was commanded. Commands sent within 500 ms of each other add up, and the
report has to show them all. Links reports are taken as usual.

## Audio routes

A route can run from an endpoint on one unit to an endpoint on another, such as
an encoder's HDMI input to a decoder's HDMI output. Every unit owning an
endpoint on the way switches its own hops, and each finds the path itself from
the two units' endpoint tables. `audio_route()` finds the same path and returns
it hop by hop from the source, or `None` when there is none:

```python
hops = mx.audio_route(decoder.remote_id, 3, encoder.remote_id, 2)
for hop in hops:    # AudioHop(sink_device, sink, source_device, source)
    print(hop)

await mx.select_audio_endpoint_input(decoder.remote_id, 3, encoder.remote_id, 2)
```

`select_audio_endpoint_input()` sends the request to every unit on the path,
from the sink's end, and each unit's own hops read routed once its frame is
away. It is refused, sending nothing, when no reported path leads from the
source to the sink, and when the path reaches a unit on released firmware up to
4.4.2 from another unit, since such a unit routes only between its own
endpoints. An output bay's `select_audio_source(source, endpoint=...)` goes the
same way.

The path is searched back from the sink, within the sink's unit, depth first.
An endpoint takes the source directly when it is routed from the source's
endpoint id, or when it receives a OneIP stream and the source sends one.
Otherwise the endpoints it is routed from are tried in ascending id, a later
one kept only when its path is strictly shorter. Failing that, the source
unit's first sending endpoint feeds the sink unit's first receiving one.

## Remote Control

Send remote control key presses and actions:

```python
from mx_remote import RCKey, RCAction

# send a key press
await bay.send_key(RCKey.KEY_SELECT)
await bay.send_key(RCKey.KEY_UP)

# send a remote control action
await bay.tx_action(RCAction.ACTION_POWER_ON)
await bay.tx_action(RCAction.ACTION_POWER_OFF)
await bay.tx_action(RCAction.ACTION_POWER_TOGGLE)
await bay.tx_action(RCAction.ACTION_VOLUME_UP)
await bay.tx_action(RCAction.ACTION_VOLUME_DOWN)
```

A key goes where a unit's own web API sends it, and the unit answers nothing,
so success shows only at the device:

- for an input, to the device on it;
- for an output routed to an input of the same unit, as on a matrix, to the
  device on the output, keyed with the input's remote type;
- for an output routed to another unit, as a OneIP receiver's is, to the
  source device on that unit's input.

An output with nothing routed to it takes no key. An action (`tx_action`) for
an output always drives the device on the output, such as powering the display.

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)
