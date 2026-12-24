# Rinnai C33 HA

[中文安装指南](README.md) · [Test coverage](docs/verification.md) · [Contributing](CONTRIBUTING.md)

An experimental Home Assistant integration for one Rinnai C33 boiler with an HF-LPB100-series Wi-Fi remote. The remote opens a TCP connection to HA. In both LAN modes HA handles reports, heartbeats and time requests locally. No Rinnai account is required.

**Compatibility is narrow.** One physical C33 remote has reported settings and acknowledged a single same-value domestic hot water command in LAN mode. The target was 42°C before the command and a separate read returned 42°C afterward. This result says nothing about how quickly water heats up. Actual temperature changes, relay-independent heating control, scheduled operation, cold starts without internet and other firmware variants still need hardware testing. The new pairing flow was tested in HA with a simulated remote.

**License scope.** This project is source-available. [MITNC-1.0 (MIT + NO CLAUDE)](LICENSE) covers original contributions in this distribution and excludes Anthropic and the related parties defined in the license. Upstream material remains under the [MIT license](LICENSE.upstream). See [NOTICE.md](NOTICE.md) for the boundaries.

## Features

- A single device with 16 entities, including domestic hot water and heating targets, heating and quick hot water switches, connection status and diagnostics.
- Read, edit and pause the appliance's Custom 1 hourly schedule. An optional HA weekly schedule is available separately.
- Three optional mobile dashboard cards. Pairing is localized in English and Simplified Chinese. The cards and some entity labels are in Chinese.

## Install and pair

1. Back up HA and the router's current DNS settings. Keep access to the physical panel. This setup interrupts the remote's normal connection to the original cloud, so the manufacturer's app and push notifications may stop working.
2. Reserve LAN IPv4 addresses for the HA host and the remote. In this example the DNS server is `192.168.50.1`, HA is `192.168.50.20`, and the remote is `192.168.50.31`. Replace all three. Check that your own remote uses the service name and TCP port shown below.
3. Copy `custom_components/rinnai_c33_capture/` into the `custom_components/` directory next to your `configuration.yaml`. Check that `/config/custom_components/rinnai_c33_capture/manifest.json` exists inside HA. For HA Container on Linux, use [host networking](https://www.home-assistant.io/installation/linux/) so HA can bind its LAN address and see the remote's actual IP. Keep the controller port on the private LAN.
4. Restart HA, then go to **Settings → Devices & services → Add integration → Rinnai C33 HA**. Enter the HA and remote addresses and TCP port `6969`. Submit to start a three-minute pairing window.
5. On the DNS server actually used by your remote, add a **single local A record** mapping `wifiboiler_s1.rinnai.com.cn` to the HA host. If using a router's Hosts editor, enter this one line.

   ```text
   192.168.50.20 wifiboiler_s1.rinnai.com.cn
   ```

   Use the exact name including the underscore. No wildcard, URL scheme or port. The HA integration does not run a DNS server. This record also affects other clients using that resolver. See the [OpenWrt example](docs/configuration.md#openwrt-配置文件).
6. Check `nslookup wifiboiler_s1.rinnai.com.cn 192.168.50.1` from the LAN. The answer should be `192.168.50.20`. Reconnect the remote to Wi-Fi so it opens a new connection. Confirm the remote's address when prompted in HA. The integration learns its device ID automatically and starts in read-only mode.
7. Wait for the remote to reconnect. Compare both targets with the physical panel. Check `binary_sensor.rinnai_c33_connected` and the `mode` attribute of `sensor.rinnai_c33_last_packet`. If you want writes, turn off the optional HA weekly plan first. Use the entry's **Reconfigure** menu to allow control. Wait until `mode` is `local` and `controls_ready` is true. Changing mode reconnects the remote.

Use either UI pairing or the [YAML example](examples/configuration.example.yaml). YAML requires an existing four-byte protocol ID, represented by eight quoted hexadecimal digits in `secrets.yaml`. The device ID is distinct from the MAC address. Reconfigure imported entries by editing the YAML and restarting HA.

## Optional cards

Register `/rinnai-c33/native-schedule-card.js?v=0.7.0b5` as a **JavaScript module** under dashboard resources. Refresh the browser. Add a manual card with the following YAML.

```yaml
type: vertical-stack
cards:
  - type: custom:rinnai-overview-card
  - type: custom:rinnai-native-schedule-card
```

The third card, `custom:rinnai-local-plan-card`, needs the [optional package](examples/rinnai_mobile_package.yaml) and a Schedule helper named `schedule.rinnai_heating`. Keep the appliance's Custom 1 schedule off when using the HA weekly plan. The HA plan may issue a heating command on startup or reconnection if enabled.

## Restore the original service

Pause automations and disable writes. Remove only the local DNS record you added. Verify the hostname no longer resolves to HA, then reconnect the remote and confirm the original app works. Only then remove the integration entry, any related YAML, dashboard resources and component files. Restart HA.

Development started from [948462448/rinnai-c33-ha](https://github.com/948462448/rinnai-c33-ha). This project substantially reworked the communication layer and added standalone LAN operation, UI pairing and schedule editing. See the [upstream MIT notice](LICENSE.upstream). No affiliation with Rinnai.
