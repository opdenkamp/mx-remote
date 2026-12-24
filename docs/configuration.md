# Configuration

Opening a connection and keeping it in step with the mesh.

## Core Concepts

### Remote

`Remote` is the main entry point. It manages the UDP connection, handles device discovery, and maintains a registry of all discovered devices.

```python
# both endpoints a unit has: the group 224.8.8.8:8812 and the subnet broadcast on 8811
mx = mx_remote.Remote()

# bind to a specific network interface
mx = mx_remote.Remote(local_ip="192.168.1.100")

# the same by name, with the address it has when starting
mx = mx_remote.Remote(interface="eth0")

# tests and development only: one endpoint on a scratch address in place of both
mx = mx_remote.Remote(target_ip="239.255.77.90", port=18890)

# offline mode for processing capture files
mx = mx_remote.Remote(open_connection=False)

# separate identity, to run concurrent clients from one account
mx = mx_remote.Remote(uid_path="/var/lib/myapp/.mxr-uid")

# a mesh device that can take the controller role, under its own serial and version
mx = mx_remote.Remote(mesh_device=True, serial="P9SN66660600", version="1.2.3")
```

A client confined to one interface is invisible on every other, so a dedicated
controller speaking the protocol on its mesh link alone is not listed by the
units on its uplink LAN. `announce_interfaces` names interfaces that get each
hello from a send-only socket bound to the interface's current address. A
dedicated controller's `CONTROLLER_STATE` hello stays off them: a unit hearing
it refuses every other controller's promotion, and this client cannot answer
that unit there.

```python
mx = mx_remote.Remote(local_ip="10.8.80.30", dedicated_controller=True, announce_interfaces=["eth1"])
mx.set_announce_interfaces(["eth1", "wlan0"])   # while running, announced at once
```

The socket is rebound when that address changes and skipped while there is
none, as on a DHCP uplink; nothing arriving there is taken. The hello there
leaves out `MANAGER` (a unit takes a promotion to controller from a manager),
`MESH_MASTER` (a unit joining a mesh joins it) and `OSD_SYNC` (a source syncs
every device with it, in any mesh). It also leaves out `STATUS_MCAST_FAULT`,
for which every unit hearing it repeats its traffic by broadcast, and what tells how the
client and its mesh are doing, such as `SETUP_COMPLETED` and the error status.
`MESH_MEMBER` stays, so no unit takes the client for one free to join.

A unit that heard the client on the mesh and then moves to an interface it only
announces on keeps its record of the client while it hears the same uid there.
`announce_uid` gives the hello there another uid, so that the record expires and
the unit can take another controller. The application stores that uid.

```python
mx = mx_remote.Remote(interface="mesh0", dedicated_controller=True, announce_interfaces=["eth1"], announce_uid=stored_uid)
```

On Linux, the interface `local_ip` selects is the only one datagrams are taken
from, so a device reachable only by another interface stays unknown, and
starting fails when no interface holds the address. Elsewhere, broadcasts on
every interface still arrive. `interface` selects one by name and takes
precedence over `local_ip`. Starting fails when it does not exist; a later change
of its address is followed only when `update_config()` reopens the connection.

On Linux, the interface may have no IPv4 address, as a tagged VLAN often has
not. The client then sends to the group and to 255.255.255.255 there, and takes
the group's traffic alone: the host knows no broadcast address of that subnet.
`local_ip` is None, units cannot fetch overlay logos from this client, and
`proxy` does not work. On other systems starting fails.

On Linux and with `CAP_NET_RAW`, `capture_hello_mac=True` reads the source MAC
address of each hello, which `Device.hello_mac` then holds. Starting fails
without either, before any other socket is opened. `on_hello_capture_stopped`
tells when it stops while running.

Each frame leaves by the endpoints a unit picks for it:

- a frame for every unit at once goes to both: a discover, reboot or factory
  reset of every unit, the monitoring pulse, bay detection and the video
  processor upgrade;
- the hello goes to both when it is the first since the sockets opened, or the
  last one there went 30 s ago or more;
- a frame meant for one device alone, such as a ping or a remote-control
  action, goes by the endpoint that device is heard by;
- every other frame goes to the group, and to the broadcast address as well
  while some peer has not been heard by multicast for two minutes or reports
  that its multicast fails.

A peer heard only by broadcast in that time has this client announce
`DeviceFeature.STATUS_MCAST_FAULT` itself, at once. A datagram arriving by both
endpoints within 100 ms is acted on once. `broadcast=` is deprecated and
ignored.

The uid at `uid_path` (default `~/.mxr-uid`) is this client's identity on the mesh:
addressing is by uid in the payload, and a frame carrying our own uid is dropped as
an echo. Two clients sharing a uid are one peer to every device and each silently
discards everything the other sends, so give concurrent clients separate paths.

### Behind a OneIP controller

A OneIP controller can relay the mesh behind it to clients on its uplink, its
driver proxy, so that no mx_remote multicast or broadcast reaches that network.
A dedicated controller and a OneIP mesh controller run the same proxy (version
2). A client pairs with it once, which the user approves on the controller's
Drivers tab, then joins; every frame between the two then goes sealed
(ChaCha20-Poly1305), by unicast on UDP 8813. That needs the `proxy` extra:

```sh
pip install 'mx_remote[proxy]'
```

On the uplink, a client on the local network finds the controller: a hello and
a `PROXY ANNOUNCE` under one uid make `dev.proxy_controller` true and call
`on_proxy_found`, with the controller's public key. A key of `None` means the
controller runs a proxy version this library cannot pair with: it is too old.
That device counts as configured with no bays, so skip it where units are
offered. The mark lapses 30 s after the last ANNOUNCE, and
`on_proxy_controller_changed` reports both edges. Anyone can send an ANNOUNCE,
so the mark is for discovery only; trust starts at pairing.

```python
class Found(mx_remote.MxrCallbacks):
    def on_proxy_found(self, uid, address, name, serial, version, public_key):
        if public_key is None:
            print(f"{name} at {address} is too old to pair with")
        else:
            print(f"driver proxy {name} at {address}, uid {uid}, key {mx_remote.proxy_fingerprint(public_key)}")
```

The application makes the client's key pair once and keeps it, with the
controller's public key once it is pinned. `controller_key` is optional: left
out, the client pins the key of the first approval whose proof checks out, and
`mx.proxy.controller_key` holds it from then on, to store; before that it shows
the key the controller's ANNOUNCE carries.

```python
keys = mx_remote.ProxyKeyPair.generate()       # once; store keys.private.hex()
keys = mx_remote.ProxyKeyPair(stored_private)  # on every later start

config = mx_remote.ProxyConfig(controller="192.168.1.20", uplink_uid=uid, key_pair=keys,
                               controller_key=stored_controller_key,   # None before pairing
                               name="Home Assistant", application="mx_remote",
                               version=mx_remote.VERSION, host="ha")
mx = mx_remote.Remote(proxy=config, callbacks=MyCallbacks())
await mx.start_async()
```

```python
class MyCallbacks(mx_remote.MxrCallbacks):
    def on_proxy_pair_status(self, status, fingerprint, controller_fingerprint):
        if status == mx_remote.ProxyPairStatus.WAITING:
            ...   # show both fingerprints: the user approves on the Drivers tab
                  # only if both match what it shows there
        elif status == mx_remote.ProxyPairStatus.APPROVED:
            ...   # store mx.proxy.controller_key for the next start
    def on_proxy_join_status(self, status, lease):
        if status == mx_remote.ProxyStatus.KEY_MISMATCH:
            ...   # the controller was reset or replaced, or a host poses as it
```

- With a `controller_key` the client joins first, and a controller holding no
  pairing for it answers `NOT_PAIRED`; without one it pairs at once. It asks to
  pair every 5 s, and every 60 s while the
  controller answers `REJECTED`, `PROXY_OFF` or `FULL`. It stops at
  `UNKNOWN_VERSION`, and after 10 minutes without approval (`EXPIRED`);
  `mx.proxy_pair()` asks again for another 10 minutes, as when the user retries.
  `on_proxy_pair_status` reports each change, and `NO_ANSWER` once when 10 s
  went without any answer. Once `APPROVED`, it joins.
- The fingerprints are the only defence against a host posing as the
  controller: the user must compare both, this client's and the controller's,
  with the Drivers tab before approving. They are 16 hex digits in four groups.
- The controller proves the pairing key in its approval and in every join, and
  an approval is taken only for the pinned controller key. Another key under
  the pinned uid, in an ANNOUNCE or an approval, is reported as
  `KEY_MISMATCH` and never taken; an ANNOUNCE of another version as
  `CONTROLLER_TOO_OLD`.
- The pairing belongs to the key pair and the client's uid (`~/.mxr-uid` or
  `uid_path`): a new either has to be approved again. Keep the key pair
  whatever the controller answers. A revoked pairing shows as `NOT_PAIRED`,
  after which the client asks again with the same key pair.
- The client joins again by itself: after a refusal (10, 20, 40, then 60 s
  later), at least 60 s after `FULL`, when the controller restarted, and when no valid
  frame came from it for the length of the lease. `on_proxy_join_status`
  reports each answer and each end, `mx.proxy` holds the session.
- The mesh endpoints are opened to listen only, for the controller's own
  uplink hello and ANNOUNCE under the pinned `uplink_uid`. A hello from a new
  address, as after a new DHCP lease, starts a join there; the session moves
  only once the controller proved the pairing key at that address. While no
  session holds, that join's answers are reported too, and while pairing, the
  requests follow the hello.
- One process can join several controllers, a `Remote(proxy=...)` each. They
  share one socket on UDP 8813, as every controller answers there, so they
  must all use the same `local_ip`.
- `mx.proxy.mesh_uid` names the controller among the mesh's devices, where it
  is a dedicated controller (`dev.dedicated_controller`).

Behind a controller:

- every unit's `Device.address` is the controller's address; a unit's own is in
  its unit status (`UnitStatus`);
- overlay syncs are refused, since units fetch a sync's images from its sender
  over HTTP; overlay messages and live previews pass;
- `Device.get_api()` and `Device.get_log()` are refused: the controller
  forwards no HTTP;
- the controller relays only what a driver may send, and drops mesh operations,
  factory resets and the reports units send about themselves;
- only the mesh behind the controller is heard, not units on the client's own
  network.

`target_ip`, `mesh_device`, `dedicated_controller`, `osd_sync`,
`announce_interfaces` and `capture_hello_mac` cannot be combined with `proxy`.

#### The mesh's network preset

The controller reports the mesh's network preset, as the majority of its units
runs it, and switches it for a driver:

- `OneIPMeshPreset.ONEIP`: OneIP audio, which passes multichannel bitstreams
  such as 5.1 to a ProAmp8;
- `OneIPMeshPreset.AES67`: every unit's AES67 flow on, PCM only, for AES67
  receivers outside the mesh;
- `CUSTOM` when the majority's settings match neither, `NONE` when no unit
  reports them.

```python
class MyCallbacks(mx_remote.MxrCallbacks):
    def on_proxy_mesh_preset(self, preset, outputs):
        ...   # preset None: this controller has no preset for drivers

status = await mx.proxy_set_preset(mx_remote.OneIPMeshPreset.AES67)
```

- `mx.proxy.mesh_preset` holds the controller's report, `mx.proxy.aes67_outputs`
  the outputs it marked for AES67 export with how each stands, and
  `on_proxy_mesh_preset` reports each change of either.
- `proxy_set_preset()` returns the controller's `ProxyPresetStatus`, or `None`
  without an answer within 5 s. `TAKEN` means the settings went to every unit,
  not that the units applied them: show `mesh_preset`, not what was written.
- A controller that sends no preset within 5 s of a join has none for drivers,
  as an older one does: `mx.proxy.preset_supported` is then `False`,
  `on_proxy_mesh_preset` reports `None`, and `proxy_set_preset()` is refused.

### Device

A `DeviceBase` represents a physical device on the network (a Pulse-Eight neo matrix, OneIP unit, or ProAmp8 amplifier). Devices are automatically registered when they respond to discovery requests.

The registry is kept as a unit keeps its own. Every frame from a live device
keeps it alive, and only a hello brings back one gone silent. A device silent
for three times the window that takes it offline is forgotten:
`on_device_unregistered` fires, and a hello from it later registers it as a new
device. `mx.device_tree` lists every device and this client as a unit lists
them: depth first, each under the device whose topology report names it.

```python
# look up a device by serial number or unique ID
device = mx.get_by_serial("AB1234")
device = mx.get_by_uid(uid)

# device properties
device.serial          # serial number
device.name            # device name
device.model_name      # model (e.g. "neo:8", "OneIP Transmitter")
device.address         # IP address
device.version         # firmware version
device.online          # True if responding
device.bays_online     # online, and its bays have arrived since it was heard,
                       # rebooted or went offline, as a unit judges it
device.multicast       # heard by multicast in the last two minutes; None on one endpoint
device.status          # DeviceStatus enum (ONLINE, OFFLINE, REBOOTING, BOOTING, INACTIVE)
device.raw_name        # name, version and serial as the bytes announced,
device.raw_version     # never substituted or decoded
device.raw_serial
device.igmp_querier    # the IGMP querier its last uplink report names, or None
device.features        # DeviceFeatures bitmask
device.config_initialised  # False if the device broadcasts config blocks built from
                           # uninitialised memory; scaling, bay 0 addresses and the
                           # rc target padding are unreliable from it
device.temperatures    # dict of temperature sensor readings
device.topology        # the devices learnt on its network ports (TopologyEntry), or None
device.system_status   # its last SystemStatus, a code and a text, or None
device.installer_id    # the installer id it last sent the mesh, or None
device.setup_done      # whether it told the mesh its setup is completed, None before;
                       # DeviceFeature.SETUP_COMPLETED in features is its own announcement

# device type checks
device.is_oneip             # Pulse-Eight OneIP HDMI-over-IP device
device.is_video_matrix     # neo video matrix
device.is_audio_matrix     # audio-only matrix
device.is_amp              # ProAmp8 audio amplifier
device.is_oneip_tx         # OneIP transmitter
device.is_oneip_rx         # OneIP receiver
device.is_oneip_tz         # OneIP transceiver
device.is_oneip_multiviewer # OneIP multiviewer
device.supports_video_wall  # sink can crop its source to a video wall window
                            # (advertised ~1s after boot by the v2ipwall module,
                            #  and never withdrawn once advertised)

# iterate bays
for port, bay in device.bays.items():
    print(bay)
for name, bay in device.inputs.items():
    print(f"Input: {name}")
for name, bay in device.outputs.items():
    print(f"Output: {name}")
```

### Bay

A `BayBase` represents a single input or output on a device (e.g. "Input 1", "Output 3").

```python
bay.bay_name         # port name (e.g. "Input 1")
bay.user_name        # user-assigned name
bay.is_input         # True if source/input
bay.is_output        # True if sink/output
bay.is_hdmi          # True if HDMI
bay.is_audio         # True if audio-only
bay.is_hdbaset       # True if HDBaseT
bay.signal_detected  # video/audio signal present
bay.power_status     # PowerStatus enum (ON, OFF, UNKNOWN), at once after power_on()
bay.power_transition # ON or OFF while the display is still switching, or None
bay.faulty           # fault detected
bay.hidden           # hidden from UI
bay.online           # device is online
bay.features         # BayFeaturesMask
bay.status           # DeviceStatus enum
bay.status_word      # the whole BayStatusMask as last sent, or None

# video/audio routing (output bays)
bay.video_source              # currently selected video source bay
bay.audio_source              # currently selected audio source bay
bay.available_video_sources   # list of selectable video sources
bay.available_audio_sources   # list of selectable audio sources

# volume (bays with volume control)
bay.volume           # current volume percentage (or None)
bay.muted            # True if muted (or None)

# EDID and remote control (input bays)
bay.edid_profile     # EdidProfile enum
bay.rc_type          # RCType enum (IR, CEC, Sky, TiVo, etc.)
```

## Configuration Updates

Update connection settings at runtime:

```python
await mx.update_config(
    local_ip="192.168.1.100",
    callbacks=MyCallbacks(),
    name="My Application",
)
```

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)
