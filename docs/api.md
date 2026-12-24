# API reference

Generated from the docstrings in the package. The guides cover how these fit
together; this page is the exhaustive list.

Autodoc emits reStructuredText, which the markdown parser does not read, so
every directive below sits in an `eval-rst` block. Without it the page renders
the directive source as prose and the build still succeeds.

```{eval-rst}
.. automodule:: mx_remote
```

## Client

`Remote` owns the two endpoints, the device registry and the background probe
that keeps both in step with the mesh. `reboot_all()`, `reboot_mesh()`,
`factory_reset_all()`, `request_all_oneip_power_save()` and
`upgrade_all_video_processors()` act on every unit at once.

```{eval-rst}
.. automodule:: mx_remote.remote.Remote
   :members:
```

`Remote` announces the privacy of the client's own streams through these:

```{eval-rst}
.. automodule:: mx_remote.remote.PrivacyAnnounce
   :members:
```

## Devices, bays and callbacks

A client works against these types rather than the classes implementing them:
they are what the registry hands out and what a callback receives.

```{eval-rst}
.. automodule:: mx_remote.Interface
   :members:
```

## Bay content

What the source on an input is showing, and how much of it a unit keeps.

```{eval-rst}
.. autodata:: mx_remote.proto.Constants.BAY_CONTENT_KEY_MAX

.. autodata:: mx_remote.proto.Constants.BAY_CONTENT_VALUE_MAX
```

## Overlay sync

A management unit having other units copy its overlay captions, logo choice and
place, backgrounds and logo images.

```{eval-rst}
.. autoclass:: mx_remote.proto.Constants.OsdSyncWhat
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdSyncState
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdSyncSize
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdCaptionAlign
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdCaptionFormat
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdCaptionField
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdLogoField
   :members:

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_SLOTS

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_RECORDS_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SETTINGS_ASKED

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_FONT_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_TEXT_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_IMAGE_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_IMAGE_WIDTH_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_IMAGE_HEIGHT_MAX

.. autodata:: mx_remote.proto.Constants.OSD_SYNC_PERCENT_MAX

.. autoclass:: mx_remote.proto.Constants.OsdPreviewAction
   :members:

.. autodata:: mx_remote.proto.Constants.OSD_PREVIEW_TIMEOUT_MAX
```

## Overlay messages

The message on a unit's output, which the overlay sync opcode carries too.

```{eval-rst}
.. autoclass:: mx_remote.OsdMessage
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdMessageFlag
   :members:

.. autoclass:: mx_remote.proto.Constants.OsdMessagePriority
   :members:

.. autodata:: mx_remote.proto.Constants.OSD_MESSAGE_TEXT_MAX
```

## Device identity

```{eval-rst}
.. automodule:: mx_remote.Uid
   :members:
```

## Remote-control keys and actions

The key and action codes a bay reports, and the target a key was aimed at.

```{eval-rst}
.. autoclass:: mx_remote.proto.Constants.RCKey
   :members:
   :undoc-members:

.. autoclass:: mx_remote.proto.Constants.RCAction
   :members:
   :undoc-members:

.. autoclass:: mx_remote.proto.Constants.RCType
   :members:
   :undoc-members:

.. autoclass:: mx_remote.proto.Constants.RCStatus
   :members:
   :undoc-members:

.. autoclass:: mx_remote.RCSettings
   :members:

.. autodata:: mx_remote.KEEP_REPORTED

.. autodata:: mx_remote.proto.Constants.MXR_PROTOCOL_VERSION
```

## OneIP device settings

The settings a OneIP device reports and a controller writes, each behind its own
bit, and the range of the infrared profiles.

```{eval-rst}
.. autoclass:: mx_remote.proto.Constants.OneIPDeviceSetting
   :members:
   :undoc-members:

.. autodata:: mx_remote.proto.Constants.ONEIP_DEVICE_SETTING_SWITCHES

.. autodata:: mx_remote.proto.Constants.ONEIP_IR_PROFILE_NOT_SET

.. autodata:: mx_remote.proto.Constants.ONEIP_IR_PROFILE_MAX

.. autodata:: mx_remote.proto.Constants.ONEIP_DEVICE_SETTINGS_REPORTED_ONLY

.. autodata:: mx_remote.proto.Constants.ONEIP_MINUTES_PER_DAY

.. autoclass:: mx_remote.OneIPPowerSaveSchedule
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPPowerSaveLevel
   :members:

.. autoclass:: mx_remote.OneIPVlan
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPVlanFlag
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_VLAN_PORTS

.. autodata:: mx_remote.proto.Constants.ONEIP_VLAN_PORT_SFP

.. autodata:: mx_remote.proto.Constants.ONEIP_VLAN_ID_MAX
```

## OneIP stereo downmix

How a device's output mixes 5.1 and 7.1 PCM down to stereo.

```{eval-rst}
.. autoclass:: mx_remote.OneIPDownmix
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPDownmixMode
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPDownmixLevel
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_DOWNMIX_LFE_MAX
```

## OneIP locale

The locale a device runs, by its name, such as `NL_NL`.

```{eval-rst}
.. autodata:: mx_remote.proto.Constants.ONEIP_LOCALE_MAX
```

## OneIP tiling

The window a OneIP output takes for a video wall.

```{eval-rst}
.. autoclass:: mx_remote.OneIPTiling
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_TILING_X_STEP

.. autodata:: mx_remote.proto.Constants.ONEIP_TILING_WIDTH_STEP

.. autodata:: mx_remote.proto.Constants.ONEIP_TILING_MIN
```

## OneIP PTP

A device's PTP settings, which it reports and a controller writes, and the PTP
state only the device reports.

```{eval-rst}
.. autoclass:: mx_remote.OneIPPtpState
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPPtpMode
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPPtpFlag
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPPtpLock
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_DEVICE_SETTINGS_PTP

.. autoclass:: mx_remote.OneIPPtpMessages
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_DEVICE_SETTINGS_PTP_MESSAGES

.. autodata:: mx_remote.proto.Constants.ONEIP_DEVICE_SETTINGS_BLOCK

.. autodata:: mx_remote.proto.Constants.ONEIP_STREAM_TTL_DEFAULT

.. autodata:: mx_remote.proto.Constants.ONEIP_SINK_ROTATION_MAX

.. autodata:: mx_remote.proto.Constants.ONEIP_PTP_DOMAIN_MAX
```

## Device reports

What a device reports about itself and its network.

```{eval-rst}
.. autoclass:: mx_remote.TopologyEntry
   :members:

.. autoclass:: mx_remote.SystemStatus
   :members:
```

## Requests seen

What the callbacks reporting other devices' requests carry, and an infrared
capture.

```{eval-rst}
.. autoclass:: mx_remote.IrCapture
   :members:

.. autoclass:: mx_remote.IrTransmitRequest
   :members:

.. autoclass:: mx_remote.IrSignal
   :members:

.. autoclass:: mx_remote.VideoWallWindow
   :members:

.. autoclass:: mx_remote.proto.Constants.VideoWallOperation
   :members:
```

## Unit status and commands

A unit's health and IP configuration, and the commands sent to one unit.

```{eval-rst}
.. autoclass:: mx_remote.UnitStatus
   :members:

.. autoclass:: mx_remote.UnitNetConfig
   :members:

.. autoclass:: mx_remote.proto.Constants.UnitFlag
   :members:

.. autoclass:: mx_remote.proto.Constants.UnitCommandKind
   :members:

.. autoclass:: mx_remote.proto.Constants.UnitCommandFlag
   :members:

.. autodata:: mx_remote.proto.Constants.UNIT_MAX_TEMPERATURES

.. autoclass:: mx_remote.proto.Constants.UnitPowerSave
   :members:

.. autodata:: mx_remote.proto.Constants.UNIT_POWER_SAVE_LEVELS
```

## OneIP session descriptions

What an output plays from a session description, and how it is timed.

```{eval-rst}
.. autoclass:: mx_remote.OneIPSinkSdp
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpFlag
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpEncoding
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpMediaClock
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpRefClock
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpClockMode
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPSdpClockState
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_SDP_MAX
```

## OneIP live preview

```{eval-rst}
.. autoclass:: mx_remote.remote.Preview.OneIPPreview
   :members:

.. autoclass:: mx_remote.remote.Preview.OneIPPreviewFrame
   :members:

.. autoclass:: mx_remote.remote.Preview.OneIPPreviewState
   :members:

.. autodata:: mx_remote.remote.Preview.NO_AUTH

.. autodata:: mx_remote.remote.Preview.NO_KEY

.. autodata:: mx_remote.remote.Preview.PROXY_NO_ANSWER

.. autodata:: mx_remote.remote.Preview.PROXY_REFUSED

.. autodata:: mx_remote.remote.Preview.PROXY_FULL

.. autodata:: mx_remote.remote.Preview.PROXY_UNKNOWN_UNIT

.. autoclass:: mx_remote.proto.RtpJpeg.RtpJpegAssembler
   :members:

.. autoclass:: mx_remote.proto.RtpJpeg.JpegFrame
   :members:

.. autofunction:: mx_remote.proto.RtpJpeg.jpeg_headers

.. autofunction:: mx_remote.proto.RtpJpeg.quant_tables
```

## OneIP stream encryption

How a source unit encrypts its streams, as it reports it.

```{eval-rst}
.. autoclass:: mx_remote.OneIPPrivacy
   :members:

.. autoclass:: mx_remote.OneIPPrivacyStream
   :members:
```

## AES67 export

A unit's AES67 flow, sent unencrypted for receivers outside the mesh once it is
marked for export.

```{eval-rst}
.. autoclass:: mx_remote.Aes67Export
   :members:

.. autoclass:: mx_remote.proto.Constants.Aes67Flag
   :members:

.. autodata:: mx_remote.proto.Constants.AES67_OFFSET_DEFAULT_US

.. autodata:: mx_remote.proto.Constants.AES67_OFFSET_MIN_US

.. autodata:: mx_remote.proto.Constants.AES67_OFFSET_MAX_US
```

## Application messages

Messages applications exchange over the mesh under their own vendor id.

```{eval-rst}
.. autoclass:: mx_remote.ThirdPartyMessage
   :members:

.. autoclass:: mx_remote.ThirdPartyVendor
   :members:

.. autoclass:: mx_remote.proto.Constants.ThirdPartyVendorFlag
   :members:

.. autodata:: mx_remote.proto.Constants.THIRD_PARTY_PAYLOAD_MAX
```

## OneIP test card

A sink's test pattern, tone and lip-sync flash, and the ranges it accepts.

```{eval-rst}
.. autoclass:: mx_remote.OneIPTestcard
   :members:

.. autoclass:: mx_remote.OneIPTestTone
   :members:

.. autoclass:: mx_remote.OneIPTestSync
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPTestPattern
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPToneMode
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPTestcardFlag
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_TONE_FREQ_MIN

.. autodata:: mx_remote.proto.Constants.ONEIP_TONE_FREQ_MAX

.. autodata:: mx_remote.proto.Constants.ONEIP_TONE_LEVEL_MIN

.. autodata:: mx_remote.proto.Constants.ONEIP_TONE_CHANNELS_MAX

.. autodata:: mx_remote.proto.Constants.ONEIP_TONE_RATES

.. autodata:: mx_remote.proto.Constants.ONEIP_SYNC_OFFSET_MAX

.. autodata:: mx_remote.proto.Constants.ONEIP_SYNC_BEEP_MS_MIN

.. autodata:: mx_remote.proto.Constants.ONEIP_SYNC_BEEP_MS_MAX
```

## Mesh time

The time zone and clock a mesh controller announces.

```{eval-rst}
.. autoclass:: mx_remote.TimeZone
   :members:

.. autoclass:: mx_remote.DeviceClock
   :members:
```

## Mesh control

The operations a mesh controller sends, and what a controller announces.

```{eval-rst}
.. autoclass:: mx_remote.MeshOperationMessage
   :members:

.. autoclass:: mx_remote.MeshControllerReport
   :members:

.. autoclass:: mx_remote.proto.Constants.MeshOperation
   :members:

.. autoclass:: mx_remote.proto.Constants.MeshOperationFlag
   :members:

.. autodata:: mx_remote.proto.Constants.MESH_TOKEN_PROTOCOL

.. autodata:: mx_remote.proto.Constants.ONEIP_SOURCE_FILTER_MAX

.. autodata:: mx_remote.proto.Constants.MXR_RC_STATUS_MAX

.. autodata:: mx_remote.proto.FrameV2IPSources.ONEIP_SOURCE_LIST_MAX
```

## Mesh replacement and kept settings

Replacing an offline unit of a mesh, the settings each unit keeps for its mesh,
and the numbering of a controller's bays.

```{eval-rst}
.. autoclass:: mx_remote.MeshReplaceUnit
   :members:

.. autoclass:: mx_remote.MeshReplaceUnits
   :members:

.. autoclass:: mx_remote.MeshReplaceable
   :members:

.. autoclass:: mx_remote.proto.Constants.MeshReplaceResult
   :members:

.. autoclass:: mx_remote.MeshSetting
   :members:

.. autoclass:: mx_remote.MeshConfigDigest
   :members:

.. autoclass:: mx_remote.MeshConfig
   :members:

.. autodata:: mx_remote.proto.Constants.MESH_REPLACE_UNITS_MAX

.. autodata:: mx_remote.proto.Constants.MESH_REPLACE_NAME_MAX

.. autodata:: mx_remote.proto.Constants.MESH_CONFIG_MAX

.. autoclass:: mx_remote.MeshBay
   :members:

.. autoclass:: mx_remote.MeshBays
   :members:

.. autodata:: mx_remote.proto.Constants.MESH_BAYS_MAX

.. autoclass:: mx_remote.MeshPort
   :members:

.. autoclass:: mx_remote.PortMetadataField
   :members:

.. autoclass:: mx_remote.PortMetadata
   :members:

.. autoclass:: mx_remote.PortMetadataStore
   :members:

.. autodata:: mx_remote.proto.Constants.PORT_METADATA_FIELDS_MAX

.. autodata:: mx_remote.proto.Constants.PORT_METADATA_MAX

.. autodata:: mx_remote.proto.Constants.PORT_METADATA_KEY_MAX

.. autodata:: mx_remote.proto.Constants.PORT_METADATA_VALUE_MAX

.. autodata:: mx_remote.proto.Constants.PORT_LONG_NAME_KEY

.. autodata:: mx_remote.proto.Constants.PORT_LONG_NAME_MIN

.. autodata:: mx_remote.proto.Constants.PORT_LONG_NAME_MAX

.. autodata:: mx_remote.proto.Constants.BAY_NAME_WIRE_MAX

.. autofunction:: mx_remote.port_name_matches
```

## Dedicated controllers

What a dedicated mesh controller, such as a router, announces of itself and its
state.

```{eval-rst}
.. autoclass:: mx_remote.ControllerHello
   :members:

.. autoclass:: mx_remote.ControllerPart
   :members:

.. autoclass:: mx_remote.proto.Constants.ControllerRole
   :members:

.. autodata:: mx_remote.proto.Constants.CONTROLLER_PARTS_MAX
```

## Driver proxy

A OneIP controller's driver proxy, which relays the mesh behind it to the
clients on its uplink: how a client finds one, pairs with it, joins it, and
what the session holds.
See [Behind a OneIP controller](configuration.md#behind-a-oneip-controller).

```{eval-rst}
.. autoclass:: mx_remote.ProxyConfig
   :members: fingerprint, controller_fingerprint

.. autoclass:: mx_remote.ProxyKeyPair
   :members: generate, private, public, fingerprint

.. autofunction:: mx_remote.proxy_fingerprint

.. autoclass:: mx_remote.remote.Proxy.ProxyLink
   :members: address, uplink_uid, controller_key, pinned, status, pair_status, pairing, lease, joined, fingerprint, controller_fingerprint, mesh_uid, name, serial, version, preview_open, preview_close, mesh_preset, aes67_outputs, preset_supported, set_preset

.. autoclass:: mx_remote.proto.FrameProxy.ProxyPreviewKey
   :members:

.. autoclass:: mx_remote.proto.Constants.ProxyPreviewStatus
   :members:

.. autoclass:: mx_remote.proto.Constants.OneIPMeshPreset
   :members:

.. autodata:: mx_remote.proto.Constants.ONEIP_MESH_PRESETS_WRITABLE

.. autoclass:: mx_remote.proto.Constants.ProxyPresetStatus
   :members:

.. autoclass:: mx_remote.proto.FrameProxy.ProxyAes67Output
   :members:

.. autoclass:: mx_remote.proto.Constants.ProxyAes67OutputState
   :members:

.. autodata:: mx_remote.proto.Constants.PROXY_PRESET_WAIT

.. autoclass:: mx_remote.proto.Constants.ProxyPairStatus
   :members:

.. autoclass:: mx_remote.proto.Constants.ProxyStatus
   :members:

.. autodata:: mx_remote.proto.Constants.PROXY_PORT

.. autodata:: mx_remote.proto.Constants.PROXY_ANNOUNCE_WINDOW
```

## Frame authentication

A client given `Remote(auth=store)` signs and checks frames as the mesh's mode
says, takes the mesh keys from the controller of the keys it pairs with, and
announces protocol 0x37. The application decides whom to pair and when to
rekey; the `auth_*` methods build and send what that takes as the controller of
the keys, and `MxrCallbacks.on_auth()` reports what happens. Needs the
`mx_remote[auth]` extra; refused with `proxy`. While frames are authenticated a
payload is at most 1420 bytes.

A client without `auth` reads the mesh as a unit holding no mesh key does: a
signed frame that is not sealed is taken unverified, as if it came unsigned,
and a sealed one is dropped.

```{eval-rst}
.. autoclass:: mx_remote.remote.Auth.RemoteAuth
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthStatus
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthPeer
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthJoin
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthFrame
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthResend
   :members:

.. autoclass:: mx_remote.remote.Auth.CarryPage
   :members:

.. autoclass:: mx_remote.remote.Auth.KeyControllerState
   :members:

.. autoclass:: mx_remote.remote.Auth.AuthNotConfigured

.. autoclass:: mx_remote.auth.store.AuthStore
   :members:

.. autoclass:: mx_remote.auth.store.FileAuthStore

.. autoclass:: mx_remote.auth.store.AuthMode
   :members:

.. autoclass:: mx_remote.auth.claim.ClaimCode
   :members: parse

.. autoclass:: mx_remote.auth.claim.PairingCode
   :members:

.. autoclass:: mx_remote.auth.claim.PairKey

.. autoclass:: mx_remote.auth.claim.PasswordSalt
   :members:

.. autoclass:: mx_remote.auth.login.MeshLogin
   :members:

.. autoclass:: mx_remote.auth.preview.PreviewCipher
   :members:

.. autoclass:: mx_remote.auth.preview.StreamKey
   :members:

.. autoclass:: mx_remote.auth.claim.PairFlags
   :members:

.. autoclass:: mx_remote.auth.claim.PairingKind
   :members:

.. automodule:: mx_remote.auth.engine
   :members: AuthEvent, Changed, KeyAcked, PubkeyReceived, PubkeyNotJoined, JoinRequested, JoinHeard,
      HandedOver, StaleEpoch, PakeAgreed, WrongCode, SessionLearnt, PeerHeard, MoveRequested, MoveReplied,
      CarryReceived, PasswordSaltReceived, KeysLost, KeysFound, Unkeyed, Keyed, MoveGrant, CarryFrame,
      KeysLostMark
```

## Names from before OneIP

Releases up to 5.11 used the firmware's internal names in the public API: V2IP
for OneIP and FPGA for the video processor. Each old name maps to the new one
by spelling alone - `V2IP` becomes `OneIP` (`ONEIP` in a constant, `oneip` in
a member), and `Fpga` or `FPGA` becomes `VideoProcessor` or `VIDEO_PROCESSOR`:
`device.v2ip_settings` is `device.oneip_settings`, `V2IPFpgaFeature` is
`OneIPVideoProcessorFeature`, `FirmwareType.FPGA` is
`FirmwareType.VIDEO_PROCESSOR`.

The old names still resolve. A module-level name or a class member raises a
`DeprecationWarning` naming its replacement; an enum member and an
`AudioFeatures` bit constant are plain aliases, since those cannot warn. The old
names are left out of `from mx_remote import *` and out of the type stubs, so a
type checker reports them, and they will be removed in a future major release.

One rename has no alias: a OneIP device's `temperatures` dict reports the video
processor's sensor under `'Video Processor'`, where it used `'FPGA'`.

