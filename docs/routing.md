# Routing

Selecting video and audio sources for an output.

## Video and Audio Routing

Change video and audio sources on output bays:

```python
output = device.get_by_portname("Output 1")

# switch video source by port number
await output.select_video_source(port=0)

# switch video source by user-assigned name
await output.select_video_source_by_user_name("Blu-ray")

# switch audio source
await output.select_audio_source(source=0)
```

On a OneIP output the audio follows the video once the video is routed: a
separate audio route is dropped, so route the audio after the video to keep the
two apart. A unit below protocol 0x27 is told the source's audio stream
instead, since some of those route no audio for "follow the video".
`audio_source` reads the video source while the audio follows it.

A OneIP output also plays streams by their addresses, from a source no unit
lists:

```python
await output.select_source_addresses(video="239.1.2.3", audio="239.1.2.4", anc="239.1.2.5")
```

Each address may carry a port, `"239.1.2.3:50020"`. Give all three: without a
video or an ancillary stream the output does not take it for a manual route.

## Amplifier zones

A ProAmp8 zone is routed to an input of the same amplifier, or to nothing:

```python
zone = amp.get_by_portname("Zone 1")
await zone.set_route(amp.get_by_portname("Input 2"))
await zone.set_route(None)

# Dolby mode 0 standard, 1 three-zone, 2 four-zone; PCM up-mix to 5.1
await amp.set_amp_dolby_settings(mode=1, pcm_upmix=True)
```

- **Management only.** The amplifier takes both requests only from a sender
  that announces itself as management, as this client does.
- **Routes come from the amplifier.** It answers no route request and drops
  one it cannot apply, so `audio_source` changes only once its next bay
  configuration reports the route. A zone it reports with no source is
  unrouted.
- **Dolby groups.** Zones in a Dolby group follow the group's first zone, so
  route the group through that one.
- **Dolby settings go together.** The amplifier applies the mode and the
  up-mix on every request, so pass both. `set_amp_dolby_settings` is refused
  until the amplifier has reported `dolby_settings`, which only a ProAmp8 v1
  does, and for any other mode.

From protocol 0x39 an amplifier also plays test tones on its zones and keeps
a volume backup, again from management only:

```python
await zone.play_amp_test_tone(mx_remote.AmpTestTone.BOTH_NOISE, seconds=10)
await zone.stop_amp_test_tone()

await amp.set_amp_volume_backup(True)   # restore the volumes on startup
print(amp.amp_volume_backup)            # None until the amplifier reports it
```

- **Tones.** A tone lasts 2 to 255 s, since the amplifier may not time a
  shorter one; `stop_amp_test_tone` ends one early. It plays on output bays 0
  to 7; bay 8, the subwoofer zone, is refused. A muted zone is unmuted for the
  tone and muted again after.
- **Older amplifiers.** Both requests are refused below protocol 0x39, since
  an older amplifier ignores them.

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)
