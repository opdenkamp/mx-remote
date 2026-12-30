# Callbacks

Reacting to state changes rather than polling for them.

## Callbacks

Subclass `MxrCallbacks` to receive notifications when device or bay state changes:

```python
class MyCallbacks(mx_remote.MxrCallbacks):
    def on_device_config_complete(self, dev):
        print(f"Device ready: {dev.serial} ({dev.name})")

    def on_bay_registered(self, bay):
        print(f"Bay found: {bay.bay_label}")

    def on_video_source_changed(self, bay, video_source):
        print(f"{bay.user_name} video source -> {video_source.user_name}")

    def on_audio_source_changed(self, bay, audio_source):
        print(f"{bay.user_name} audio source -> {audio_source.user_name}")

    def on_volume_changed(self, bay, volume):
        print(f"{bay.user_name} volume: {volume}")

    def on_power_changed(self, bay, power):
        print(f"{bay.user_name} power: {power}")

    def on_device_online_status_changed(self, dev, online):
        print(f"{dev.serial} {'online' if online else 'offline'}")

mx = mx_remote.Remote(callbacks=MyCallbacks())
```

Available callback methods:

| Method | Trigger |
|---|---|
| `on_device_update` | any device property changed |
| `on_bay_update` | any bay property changed |
| `on_device_config_changed` | device configuration updated |
| `on_device_config_complete` | all device configuration received |
| `on_device_online_status_changed` | device went online/offline |
| `on_device_unregistered` | device forgotten after three offline windows of silence |
| `on_device_temperature_changed` | temperature readings changed |
| `on_bay_registered` | new bay discovered |
| `on_video_source_changed` | video routing changed |
| `on_audio_source_changed` | audio routing changed |
| `on_own_route_reported` | an output was routed on its own unit, reported every time (protocol 0x36) |
| `on_volume_changed` | volume or mute status changed |
| `on_power_changed` | CEC power status changed |
| `on_name_changed` | user-assigned bay name changed |
| `on_status_signal_detected_changed` | signal detect status changed |
| `on_status_faulty_changed` | fault status changed |
| `on_status_hidden_changed` | hidden status changed |
| `on_status_zone_powered_changed` | The amplifier zone a bay drives powered on or off (ProAmp8v2) |
| `on_status_hdbt_connected_changed` | HDBaseT link status changed |
| `on_status_signal_type_changed` | signal type changed |
| `on_status_hpd_detected_changed` | hotplug detect changed |
| `on_status_cec_detected_changed` | CEC device detected/lost |
| `on_proxy_found` | a OneIP controller's driver proxy was found, by its hello and `PROXY ANNOUNCE` |
| `on_proxy_controller_changed` | a device became a driver proxy, or stopped announcing as one |
| `on_proxy_pair_status` | with `Remote(proxy=...)`: pairing with the controller changed, with both fingerprints |
| `on_hello_capture_stopped` | with `Remote(capture_hello_mac=True)`: capturing failed while running, and `Device.hello_mac` no longer changes |
| `on_proxy_join_status` | with `Remote(proxy=...)`: a join was answered, the session ended, or the controller's ANNOUNCE cannot be taken |
| `on_proxy_mesh_preset` | with `Remote(proxy=...)`: the mesh's network preset or its AES67 export outputs changed, or the controller has no preset |
| `on_auth` | with `Remote(auth=...)`: frame authentication reported an event (`mx_remote.auth.engine`) |
| `on_status_arc_changed` | audio return channel status changed |
| `on_key_pressed` | remote control key press received |
| `on_action_received` | remote control action received |
| `on_bay_linked` | virtual link created |
| `on_bay_unlinked` | virtual link removed |
| `on_mirror_status_changed` | bay mirroring changed |
| `on_filter_status_changed` | bay filtering changed |
| `on_edid_profile_changed` | EDID profile changed |
| `on_edid_received` | a device reported an EDID, changed or not |
| `on_edid_requested` | a device asked a unit for an EDID |
| `on_discover_request` | a device asked every device, or this client, to announce itself |
| `on_set_route_requested` | a device asked a device to route one of its outputs |
| `on_key_transmit_requested` | a device asked a device to send a remote control key |
| `on_action_transmit_requested` | a device asked a device to perform a remote control action |
| `on_ir_transmit_requested` | a device asked a device to send an infrared signal |
| `on_bay_name_change_requested` | a device asked a device to rename a bay |
| `on_edid_profile_change_requested` | a device asked a device to change its EDID profile |
| `on_reboot_requested` | a device asked one device, or every one, to reboot |
| `on_factory_reset_requested` | a device asked one device, or every one, for a factory reset |
| `on_video_processor_upgrade_requested` | management asked every OneIP unit to flash its video processor |
| `on_unit_command_requested` | a device sent a unit a command, such as an IP configuration |
| `on_power_save_requested` | a device asked OneIP units to enter or leave power save |
| `on_detect_bays_requested` | a device asked OneIP units to detect their bays |
| `on_video_wall_requested` | a device asked a OneIP output to preview, store or revert a video wall window |
| `on_multiviewer_command` | a multiviewer was sent a command, or reported its status |
| `on_volume_step` | the volume up or down button was pressed for a bay |
| `on_audio_clip` | an amplifier reported the clip level of an output, 0 when clipping ended |
| `on_audio_clip_changed` | the clip level kept for an output changed, `None` when its amplifier went offline or may have restarted |
| `on_ir_captured` | a bay received an infrared signal |
| `on_monitoring_pulse` | a device told every unit to check for new firmware |
| `on_oneip_link_changed` | a device reported its remote control link with a OneIP unit |
| `on_audio_mute_requested` | a device was asked to mute an audio endpoint |
| `on_audio_trigger_requested` | a device was asked to switch the trigger of an audio endpoint |
| `on_audio_lock_requested` | a device was asked to lock the source of an audio endpoint |
| `on_audio_volume_requested` | a device was sent a volume for an audio endpoint |
| `on_audio_input_requested` | a device was asked for another audio route |
| `on_topology_changed` | a device reported another list of devices learnt on its network ports |
| `on_system_status_changed` | a device reported another system status |
| `on_installer_id_changed` | a device sent the mesh another installer id |
| `on_setup_status_changed` | a device told the mesh its setup is completed, or no longer |
| `on_oneip_tiling_changed` | a OneIP output reported another video wall window |
| `on_rc_type_changed` | remote control type changed |
| `on_amp_zone_settings_changed` | amplifier zone settings changed |
| `on_amp_dolby_settings_changed` | amplifier Dolby settings changed |
| `on_amp_volume_backup_changed` | whether an amplifier restores its volumes on startup changed |
| `on_third_party_message` | another application sent a message under its vendor id |
| `on_mesh_operation` | a device sent a mesh operation other than a membership or controller report |
| `on_port_metadata_changed` | the port metadata this client holds changed |
| `on_port_long_name_changed` | the long name of a port this client holds changed |
| `on_port_metadata_generation_changed` | the generation of that port metadata changed |
| `on_oneip_unit_route` | with `Remote(oneip_unit=...)`: the mesh routed the unit's output |
| `on_oneip_unit_streams` | with `Remote(oneip_unit=...)`: the mesh asks the unit's input to move its streams |
| `on_oneip_unit_name_requested` | with `Remote(oneip_unit=...)`: the mesh asks to rename the unit's input or output |
| `on_oneip_unit_hidden_requested` | with `Remote(oneip_unit=...)`: the mesh asks to hide or show the unit's input or output |
| `on_mesh_membership` | with `Remote(oneip_unit=...)`: the mesh moved the unit to another controller or token |

You can also register per-device and per-bay callbacks:

```python
def on_device_changed(device):
    print(f"{device.serial} updated")

def on_bay_changed(bay):
    print(f"{bay.bay_label} updated")

device.register_callback(on_device_changed)
bay.register_callback(on_bay_changed)

# to unregister:
device.unregister_callback(on_device_changed)
bay.unregister_callback(on_bay_changed)
```

## Requests other devices send

The `_requested` callbacks report what one device asks of another, for an
application that follows or logs the mesh, or that stands in for a unit itself:

- `dev` is the device asking. `target` is the one asked, `None` for every one.
  The `on_audio_..._requested` ones differ: their `dev` is the device asked.
- A request for another device is reported whoever sent it, also when that
  device goes on to refuse it. `on_bay_name_change_requested`,
  `on_multiviewer_command` and the audio ones report only what the target takes.
- A request for this client, or for every device, to change its EDID profile,
  power save, IP configuration or video processor, to reboot or to reset, is
  reported only from management: the controller this client follows, or a
  device announcing `DeviceFeature.MANAGER`.
- Every request is reported, repeats included except for an audio route. It
  changes no state: what came of it arrives in the target's own reports.
- The library answers only a discover, with this client's announcement.

## Application messages

Applications built on this library can message each other over the mesh. A
message carries a vendor id, then up to `THIRD_PARTY_PAYLOAD_MAX` (1444) bytes
that only the application reads. The vendor id is the vendor's IEEE OUI, or an
identifier it chose, such as three letters:

```python
from mx_remote import ThirdPartyVendor

ODK = ThirdPartyVendor.private(b'ODK')

await mx.send_third_party(ODK, b'hello')    # False when over 1444 bytes

class MyCallbacks(mx_remote.MxrCallbacks):
    def on_third_party_message(self, dev, message):
        if message.vendor.same_vendor(ODK):
            print(f"{dev} says {message.payload!r}")
```

Every other client that has heard this one announce itself receives the
message; this client does not. No unit reads it, and nothing acknowledges it,
so an application that needs to know a message arrived has its peers answer.

---

[Documentation index](README.md) | [Project README](https://github.com/opdenkamp/mx-remote#readme)
