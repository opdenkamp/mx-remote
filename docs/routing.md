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

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)
