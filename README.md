# Rinnai C33 HA

Connect a Rinnai C33 boiler to Home Assistant (HA) over your home LAN to view domestic hot water and heating targets, toggle heating, and edit schedules. **Keep the original Wi-Fi remote — no teardown, no firmware flashing, and no Rinnai cloud account required.** First pairing starts in read-only mode.

`v0.7.0b6` · `Rinnai C33 (HF-LPB100)` · `Local LAN / No Cloud` · `Read-only by default`

[简体中文](README.zh-CN.md) · [Before you start](#before-you-start) · [Installation](#installation) · [Router DNS](#3-add-a-single-domain-local-dns-record) · [Mobile cards](#mobile-dashboard-cards) · [Restore original app](#restore-the-original-cloud-connection) · [Verification](docs/verification.md)

> [!WARNING]
> **Unofficial experimental integration.** Hardware-tested on one **C33 + HF-LPB100-series Wi-Fi remote** only. Supports a single remote. Overriding the service hostname on your home DNS interrupts the manufacturer's app remote control and push notifications. Keep physical panel access and a rollback path ready.

## What's supported

| Capability | Scope |
| --- | --- |
| Status & targets | Connectivity, domestic hot water (DHW) & heating **setpoints**, heating & fast hot water switches |
| Temperature control | DHW `30–65°C`, heating `35–60°C`, in `1°C` steps |
| Switches | Space heating, fast hot water, appliance native "Custom 1" schedule toggle |
| Native schedule | Read & write 24 hourly slots (`Custom 1`); pausing preserves saved hours |
| HA weekly plan | Optional. Day-of-week schedule driven by HA automations |
| Mobile cards | Overview, switches, native schedule editor, optional weekly plan (light & dark themes) |

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/overview.png" width="320" alt="Read-only overview card showing DHW target, heating target, and switches (simulated data)"><br>
      <sub>Overview card (simulated data)</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/schedule.png" width="320" alt="Native Custom 1 schedule editor with 24 hourly slots and draft preview (simulated data)"><br>
      <sub>Native Custom 1 schedule editor (simulated data)</sub>
    </td>
  </tr>
</table>

Temperature limits are enforced in software; actual usable ranges depend on your appliance and installation. Unconfirmed temperature fields are never labeled as room, inlet, or outlet temperature. The setup wizard and all nine integration actions have English and Simplified Chinese translations. Dashboard cards and some entity labels are in Chinese.

### Verification status

| Status | Coverage |
| --- | --- |
| **Hardware-verified (1 unit)** | LAN connection, heartbeat & clock reply, reading setpoints/switches/native Custom 1 schedule, and a single same-value DHW write (`42°C → 42°C`) with ACK and independent readback |
| **Simulated only (pending hardware verification)** | Actual temperature changes, cloud-free heating/fast-hot-water toggling, cloud-free schedule writes, scheduled ignition, and the new UI pairing wizard |

See [Verification & known limitations](docs/verification.md) for full details.

## How it works

The Wi-Fi remote initiates an outbound TCP connection to Rinnai's cloud hostname. To keep traffic inside your home network, configure your local DNS to resolve that single hostname to your **HA host's LAN IP**.

```text
Remote ──DNS lookup──▶ Home DNS ──returns HA LAN IP──▶ Remote
Remote ◀─────────────── TCP 6969 ────────────────────▶ HA Integration
Phone  ◀────────── HA App / Browser ─────────────────▶ HA
```

In `local_readonly` and `local` modes, HA answers heartbeats, time requests, and reports locally without contacting Rinnai's cloud. Your home needs a reliable local DNS resolver and an HA host with an accurate clock. HA's web UI is typically on port `8123`; **the remote connects to TCP `6969`**.

## Before you start

Confirm all four points before installing:

- Your boiler uses a **Rinnai C33 + HF-LPB100-series Wi-Fi remote** (only one remote is supported).
- Your router or local DNS server can add a **single local A record / Hosts entry** (with an underscore in the hostname).
- You have backed up your HA configuration and current DNS settings, and can operate the boiler from its physical panel.
- You accept that redirecting the remote locally will take the manufacturer's app offline until you undo the DNS record.

## Installation

### 1. Reserve two static LAN IPs

In your router's DHCP client list, assign static leases to your HA host and **the Wi-Fi remote**. Replace these example addresses with your own:

| Device | Example IPv4 | Used for |
| --- | --- | --- |
| Router / local DNS | `192.168.50.1` | The DNS server actually used by the remote |
| HA host | `192.168.50.20` | HA address in pairing UI & DNS record target |
| C33 Wi-Fi remote | `192.168.50.31` | Remote address in pairing UI (source filter) |

- Verify the remote is on your home Wi-Fi (match its MAC against the label on the unit; MAC is only for identification).
- The tested remote connects to `wifiboiler_s1.rinnai.com.cn` on TCP port `6969`. Check your remote's settings or router DNS logs first if your unit may use a different hostname or port.
- Make sure the remote can reach HA over the LAN (no guest network, client isolation, or blocked cross-VLAN rules). Restrict port `6969` to your LAN and **never forward it to the internet**.
- Upgrading from an older integration with the same domain? Read [Migration guide](docs/configuration.md#从旧版迁移) first.

### 2. Install the integration and start pairing

This release is verified for **manual installation** (although the repo includes `hacs.json`, HACS installation has not been validated for this beta).

1. Download the archive from [Releases](https://github.com/haobyte/rinnai-c33-ha/releases) (or click **Code → Download ZIP**), extract it, and copy the entire `custom_components/rinnai_c33_capture/` folder into your HA config's `custom_components/` directory. Do not copy the whole repository folder.
2. Verify the resulting path and **restart Home Assistant** (reloading the browser is not enough):

   | Install method | Target path / network requirement |
   | --- | --- |
   | [HA OS](https://www.home-assistant.io/docs/configuration/) | `/config/custom_components/rinnai_c33_capture/manifest.json` |
   | [HA Container (Linux)](https://www.home-assistant.io/installation/linux/) | Copy into the host directory mapped to `/config`. Use `network_mode: host` so HA can bind its LAN IP and see the remote's true source IP |

3. In HA, go to **Settings → Devices & services → Add integration**, search for **Rinnai C33 HA**, and enter your HA IP (`192.168.50.20`), remote IP (`192.168.50.31`), and port (`6969`).
4. Locate your router's DNS settings page first, then click **Submit** in HA to open a **3-minute** pairing window. No manual device ID or packet capture is required. *(If the window expires while you configure DNS, finish step 3, verify with `nslookup`, then simply start pairing again.)*

Users who already know their 8-hex-digit protocol device ID can use [YAML configuration](docs/configuration.md#已有设备-id-时使用-yaml) instead. Use only one setup method per device.

### 3. Add a single-domain local DNS record

Add **one record only** pointing the remote's service hostname to your HA host. Note the underscore in `wifiboiler_s1`. Do not include `http://`, ports, paths, or wildcards.

| Field | Example value |
| --- | --- |
| Type | Local A record / Hostname / Hosts |
| Hostname | `wifiboiler_s1.rinnai.com.cn` |
| IPv4 | `192.168.50.20` |

Choose **one** method below:

- **OpenWrt / LuCI**: Go to **Network → Hostnames** (or **Network → DHCP and DNS → Hostnames**), add the hostname and IPv4, then save and apply. If the UI rejects underscores, use Hosts or see the [OpenWrt config example](docs/configuration.md#openwrt-配置文件).
- **GL.iNet / Hosts editor**: Open [Edit Hosts](https://docs.gl-inet.com/router/en/4/interface_guide/dns/), keep existing entries, append the line below (**IP first, hostname second**), and apply:

  ```text
  192.168.50.20 wifiboiler_s1.rinnai.com.cn
  ```

- **Other routers / resolvers**: Add the same local A record in your home DNS server (e.g., AdGuard Home, Pi-hole, dnsmasq). This integration does **not** run a DNS server — do not point the remote's DNS server IP to a plain HA host.

Verify from a computer on the same LAN by querying the remote's actual DNS server directly:

```sh
nslookup wifiboiler_s1.rinnai.com.cn 192.168.50.1
```

The resolved address for the hostname must be **`192.168.50.20`** (`192.168.50.1` at the top is the DNS server itself). Confirm the remote actually uses this DNS server (not a secondary external DNS). Other devices using the same resolver will also receive this override.

### 4. Reconnect the remote and verify read-only data

1. Reconnect the remote to Wi-Fi (or wait for it to reconnect) — an existing TCP session will not migrate immediately after a DNS change. **Do not** factory-reset the boiler or wipe Wi-Fi provisioning.
2. When HA reports an incoming device, verify the remote's IP and confirm. The integration stores the device ID and waits for the remote to reconnect.
3. Open **Settings → Devices & services → Rinnai C33 HA → 林内壁挂炉**. You should see 1 device and 16 entities. Wait for a full status report and compare both temperature setpoints and the heating switch with the physical panel.
4. Check **Developer tools → States** (do not test connectivity by writing a temperature):

| Entity | Expected healthy state |
| --- | --- |
| `binary_sensor.rinnai_c33_connected` | `on` (observe for a few minutes) |
| `sensor.rinnai_c33_last_packet` | `connected`, attributes `mode: local_readonly`, `controls_ready: false` |
| `sensor.rinnai_c33_native_custom1` | `decoded: true` when decoded; `selected_hours` lists saved hours |

### 5. Enable write control only when needed

After verifying all readouts, turn off any optional HA weekly plan first. Go to **Settings → Devices & services → Rinnai C33 HA → ⋮ next to the entry → Reconfigure**, check **Allow changes to temperatures, switches and schedules**, and submit.

Wait until `sensor.rinnai_c33_last_packet` shows `mode: local` and `controls_ready: true`. Uncheck the box anytime to return to read-only. Heartbeats alone will not unlock writes. On timeout or uncertain results, read back device state before retrying.

### 6. Update the network settings

For a remote paired through the UI, use **Reconfigure** to change the HA address, the remote's address or the TCP port. The device ID and existing entity registrations are preserved. If HA moves, update the local DNS entry too. The port must match the remote's configured destination. Reconnect the same remote and verify the targets again. YAML users should edit their configuration and restart HA.

## Mobile dashboard cards

Native entities can be added to any dashboard directly. To use the bundled mobile cards, register the frontend module once:

1. Enable **Advanced Mode** in your HA user profile, then go to **Settings → Dashboards → ⋮ → Resources**. Add `/rinnai-c33/native-schedule-card.js?v=0.7.0b6` as a **JavaScript Module**. For YAML-managed resources, see [Dashboard & resources](docs/configuration.md#手机面板与资源).
2. On upgrade, edit the existing resource URL instead of registering a second copy. Refresh the browser, open **Add card** on an editable dashboard and search for `林内`. The picker lists the overview, native schedule and optional HA weekly plan cards.
3. To put the first two together, add a **Manual** card and paste the following YAML.

```yaml
type: vertical-stack
cards:
  - type: custom:rinnai-overview-card
  - type: custom:rinnai-native-schedule-card
```

- **Native "Custom 1"** is stored on the boiler. Read first, click hourly slots to edit a draft, and click Save to write. Pausing preserves saved hours. Empty schedules, other profiles, and recurrence editing are not currently supported.
- **HA weekly plan** (`custom:rinnai-local-plan-card`) runs inside HA and requires HA to stay online. Use it **only** when the native Custom 1 schedule is explicitly turned off. See [Optional HA weekly plan](docs/configuration.md#可选的-ha-周计划).

## Troubleshooting

| Symptom | What to check first |
| --- | --- |
| Integration not found | Verify `manifest.json` path, do a full HA restart, and clear browser cache |
| Cannot listen on port | Check whether HA owns that IP, if an older integration/process holds port `6969`, or if Container lacks `network_mode: host` |
| DNS resolves, pairing times out | Check the remote's actual DNS, DHCP lease, whether it's still connected to the cloud, source IP, and LAN isolation. Editing your PC's hosts file does not affect the remote |
| Online, but controls disabled | Inspect `mode`, `controls_ready`, and full setpoints on `sensor.rinnai_c33_last_packet`. Use `rinnai_c33_capture.refresh_snapshot` for a read-only refresh |
| Custom element not found | Check resource URL, module type, and browser cache. Bump the `?v=` query parameter after upgrades |
| Original Rinnai app shows offline | Local mode does not forward to Rinnai's cloud. Follow the rollback steps below to restore it |

## Restore the original cloud connection

1. Disable the optional HA weekly plan and related automations, keeping physical panel access available.
2. **Remove only the local DNS / Hosts record you added**, and restore the remote's original DNS settings. Re-run `nslookup` to confirm it no longer returns HA's IP.
3. Reconnect the remote to Wi-Fi and verify the original app reads live status again. Only then remove the HA integration entry (and YAML config if used), custom cards, dashboard resource, and component folder, then restart HA. See [Full rollback & uninstall](docs/configuration.md#回退与卸载).

## Credits & license

Development continued from [948462448/rinnai-c33-ha](https://github.com/948462448/rinnai-c33-ha), substantially reworking the communication layer and adding standalone LAN operation, UI pairing, and native schedule editing. Thanks to [qiaofei828's C33 integration write-up](https://bbs.hassbian.com/thread-30119-1-1.html). This is an independent community project with no affiliation with Rinnai or Home Assistant.

**License scope (source-available):** Original contributions and modifications in this distribution are licensed under [MITNC-1.0 (MIT + NO CLAUDE)](LICENSE), which excludes Anthropic and the related parties defined in the license. Upstream portions remain under the [MIT license](LICENSE.upstream). See [NOTICE.md](NOTICE.md) for full boundaries.

[Configuration & migration](docs/configuration.md) · [Verification](docs/verification.md) · [Contributing](CONTRIBUTING.md) · [Security & privacy](SECURITY.md)
