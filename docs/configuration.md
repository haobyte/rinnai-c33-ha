# 配置与迁移

[返回首页](../README.zh-CN.md) · [测试记录](verification.md)

本文使用示例网段。路由器为 `192.168.50.1`，HA 为 `192.168.50.20`，遥控器为 `192.168.50.31`。请换成自己的固定 IPv4。只管理你有权配置的家庭网络和设备。

## OpenWrt 配置文件

普通用户优先使用 [README 的图形界面步骤](../README.zh-CN.md#3-在路由器上做单域名-dns-劫持)。当 OpenWrt 的 DNS 服务由 dnsmasq 提供，且没有其他插件接管该域名时，可以在路由器的 `/etc/config/dhcp` 里**追加一个独立段落**。先备份原配置，存在同名规则时不要再追加。

```uci
config domain 'rinnai_c33_local'
        option name 'wifiboiler_s1.rinnai.com.cn'
        option ip '192.168.50.20'
```

保存后通过 LuCI 重新加载 dnsmasq，或在路由器终端执行 `/etc/init.d/dnsmasq reload`。该段由 [OpenWrt 的 dnsmasq 启动脚本](https://raw.githubusercontent.com/openwrt/openwrt/main/package/network/services/dnsmasq/files/dnsmasq.init) 生成本地主机记录。使用独立 dnsmasq 的家庭也可以按[官方手册](https://thekelleys.org.uk/dnsmasq/docs/dnsmasq-man.html)添加一条 `host-record=wifiboiler_s1.rinnai.com.cn,192.168.50.20`。二选一，不要同时设置。撤销时只删除自己添加的记录，再重新加载。

1. 对照遥控器的网络信息，确认域名、端口和 DNS。多路由环境尤其要区分负责 Wi-Fi 的接入点与实际提供 DNS 的服务器。
2. 用 `nslookup wifiboiler_s1.rinnai.com.cn 192.168.50.1` 直接查询实际 DNS。若 HA 的局域网 IP 没出现在答案中，检查规则是否已经应用、拼写和其他 DNS 服务是否覆盖了记录。
3. 若电脑查对、遥控器仍无上报，检查其是否继续使用旧 DNS，或者同时分配了一个没有相同规则的备用 DNS。更新租约后按说明让遥控器重连 Wi-Fi。遥控器没有采用家庭 DNS 时，这种方案可能不适用。
4. 如果还有其他同品牌设备依赖这个域名，优先让本条规则仅对该遥控器生效。家用路由器不支持按设备区分且改动会影响其他设备时，先撤销记录。无需改公共 DNS、设置通配域名、重定向其他设备流量或开放公网端口。

## 已有设备 ID 时使用 YAML

图形界面配对和 YAML 导入二选一。没有协议 ID 时，走界面配对即可。设备 ID 是遥控器上报的四字节标识，由八位十六进制字符组成。不要把 MAC、序列号或示例值直接当成设备 ID。

将 [configuration.example.yaml](../examples/configuration.example.yaml) 合并到 HA 的 `configuration.yaml` 顶层。把 [secrets.example.yaml](../examples/secrets.example.yaml) 的键合并到同目录 `secrets.yaml`，用已知设备 ID 替换演示值，保留引号。[HA 的 secrets 说明](https://www.home-assistant.io/docs/configuration/secrets/)

```yaml
rinnai_c33_capture:
  host: "192.168.50.20"
  remote_host: "192.168.50.31"
  port: 6969
  device_id: !secret rinnai_device_id
  mode: local_readonly
```

运行 [HA 配置检查](https://www.home-assistant.io/docs/configuration/troubleshooting/) 并重启 HA，然后按首页配置 DNS 和验证状态。此方式不需要再通过「添加集成」配对。若要开放写入，先核对只读上报、确认 HA 周计划关闭，再将 `mode` 改为 `local`，检查配置并重启。只重新加载实体不会重新读取这个 YAML。

| 字段 | 说明 |
| --- | --- |
| `host` | HA 进程实际能绑定的固定局域网 IPv4。禁止填网址、路由器 IP 或 `0.0.0.0` |
| `remote_host` | 遥控器的固定来源 IPv4。桥接容器或转发器若改写来源地址，配对可能失败 |
| `port` | 遥控器要访问的 TCP 端口，默认 6969。DNS 只改地址，不能改端口 |
| `mode` | 新 YAML 和界面配对默认 `local_readonly`。设为 `local` 后在完整设置上报前仍禁写 |
| `command_timeout` | 等待一次设备确认或查询的秒数，默认 8，允许 1–20 |
| `stale_after` | 连接失去有效上报后的超时秒数，默认 120，允许 60–600 |

为旧用户保留 `proxy` 模式，必须在 YAML 显式写出 `mode: proxy` 及已有的 `upstream_ip`。该模式会向厂商服务转发流量，依赖上游可用。两种局域网模式中都应删除上游字段。不要混用旧版的 `upstream_host` 或把一个公开示例中的服务器 IP 写死到自己家里。

## 手机面板与资源

日常使用可以只添加原生实体。需要中文卡片时，三张卡片共用一个 JS 文件，由集成提供，无需再复制到 `www/`。请先确认集成加载成功。

- 若资源由界面管理，在「设置 → 仪表盘 → ⋮ → 资源」只注册一次。资源 URL 和名称见[首页](../README.zh-CN.md#手机面板)。
- 已使用 YAML 管理资源的用户，将下方条目合并到已有资源数组。不要为了单张卡片切换整个站点的资源管理方式。参见 [HA 仪表盘说明](https://www.home-assistant.io/dashboards/dashboards/)。

```yaml
lovelace:
  resource_mode: yaml
  resources:
    - url: /rinnai-c33/native-schedule-card.js?v=0.7.0b6
      type: module
```

想单独建一个左侧栏入口，可把 [rinnai_mobile_dashboard.yaml](../examples/rinnai_mobile_dashboard.yaml) 复制成 `/config/rinnai_dashboard.yaml`，再把 [dashboard-registration.example.yaml](../examples/dashboard-registration.example.yaml) 合并到现有的 `lovelace:`。检查并重启后打开 `/rinnai-panel/boiler`。资源和面板共用一个顶层 `lovelace:`，不能重复声明。

### 常用实体

| 用途 | 默认实体 ID |
| --- | --- |
| 生活热水温度 / 采暖设定 | `number.rinnai_dhw_temperature` / `number.rinnai_heating_temperature` |
| 采暖 / 快速热水 | `switch.rinnai_heating` / `switch.rinnai_fast_hot_water` |
| 原厂预约开关 | `switch.rinnai_native_custom1_enabled` |
| 原厂时段 / 预约状态 | `sensor.rinnai_c33_native_custom1` / `sensor.rinnai_c33_native_schedule_readback` |
| 在线 / 通信状态 | `binary_sensor.rinnai_c33_connected` / `sensor.rinnai_c33_last_packet` |

卡片根据默认实体 ID 查找设备。如果同名实体导致 HA 自动追加 `_2`，或你手动改过 ID，请在设备页核对归属。不要仅根据实体名称给其他设备发指令。

**只读诊断**　`rinnai_c33_capture.get_reported_fields` 返回缓存，`rinnai_c33_capture.refresh_snapshot` 请求新报告，`rinnai_c33_capture.read_native_custom1` 读取预约。诊断属性 `lan_heartbeats` 最多记到 3，`lan_clock_sent` 表示已发送校时应答。自定义 1 的启用状态未知时，只适合查看时段。

### 温度动作与自动化

`rinnai_c33_capture.set_dhw_temperature`（生活热水）和 `rinnai_c33_capture.set_heating_temperature`（采暖）使用参数 `temperature`。两者都接受整度数值或十进制文本，如 `42`、`42.0`、`"42"` 和 `"42.0"`。不接受带单位的文本、布尔值、非有限数或非整数温度。超出生活热水 30–65℃ 或采暖 35–60℃ 的输入也会被拒绝。模板无需用 `int` 截去小数。

## 可选的 HA 周计划

若只想编辑炉内「自定义 1」，**跳过本节**。以下步骤会增加自动化。启用前确认时区、计划和使用方式；HA 重启、重连或到达计划边界时都可能改变采暖开关。

1. 在「设置 → 设备与服务 → 辅助元素」创建 [Schedule](https://www.home-assistant.io/integrations/schedule/) 时段助手，名称可填 `Rinnai heating`，确认实体 ID 为 `schedule.rinnai_heating`。先填好每周时段。
2. 若已有命名包目录，沿用该目录。否则参考 [weekly-registration.example.yaml](../examples/weekly-registration.example.yaml) 在已有的 `homeassistant:` 下配置 `packages: !include_dir_named packages`。不要重复添加顶层键。参见 [HA Packages](https://www.home-assistant.io/docs/configuration/packages/)。
3. 将 [rinnai_mobile_package.yaml](../examples/rinnai_mobile_package.yaml) 放到 `/config/packages/rinnai.yaml`。该文件按命名包目录组织。运行配置检查并重启。确认 `input_boolean.rinnai_heating_schedule_enabled` 为 `off`。
4. 按需要在仪表盘添加 `type: custom:rinnai-local-plan-card`。检查能够读取原厂预约状态。只在原厂自定义 1 明确关闭、已启用局域网写控制、计划非空且确实希望由 HA 接管时，开启 HA 周计划。

周计划开启后，自动化按当前时段核对，每分钟、时段变化及重新上线时均会检查。原厂预约开启或状态未知时跳过控制；HA 周计划开启时集成拒绝启用或编辑原厂预约。手动操作 HA 的采暖开关会暂停周计划。物理面板及其他自动化不保证触发该暂停。要改用原厂预约，先关闭 HA 周计划。

## 从旧版迁移

- 旧项目使用同一 HA 域名 `rinnai_c33_capture`。请先备份 HA、旧组件目录、相关 YAML 和资源设置，关闭可能写设备的自动化。不要同时运行两个同名集成或两个使用 6969 的监听程序。
- 已通过 YAML 配对的用户请沿用已有设备 ID。改用本地模式时移除旧上游配置、指定固定的 `host` 和 `remote_host`，先设 `local_readonly`。旧的模板开关和温度控件不要与新实体同时加载。旧版配置项不会全部自动迁移。
- 用新目录完整替换旧组件，不要把两个版本叠加。更新已注册的 JS 资源版本，检查配置并重启，核对实体和自动化引用后再决定是否恢复控制。不要直接编辑 `.storage`。
- 如果通过界面配对，从设备与服务页进入配置条目旁的「⋮ → 重新配置」，直接修改 HA 主机 IPv4、遥控器 IPv4 和 TCP 端口。换网段前建议先关闭周计划并切到只读。修改监听地址或端口时，集成会先尝试在本机绑定。地址无效或端口占用时保留旧设置。该检查无法验证远端设备是否可达。
- 网络参数变更后，仍然只接受原来配对的那一台遥控器。若 HA 主机地址变动，请更新原有 DNS 记录。若遥控器地址变动，请更新路由器的静态租约和集成中的来源地址。端口应与遥控器设置相符。重新连接后核对设定值，再恢复所需的控制模式。更换遥控器本身时仍需重新配对。
- YAML 导入的条目由配置文件管理。修改 `host`、`remote_host` 或 `port` 后检查配置并重启 HA。

## 回退与卸载

先暂停自动化并改回只读。要恢复原厂 App，先按[首页步骤](../README.zh-CN.md#恢复原厂连接)撤销本地域名解析，再让遥控器重连并检查 App。确认原厂路径已恢复后再清理 HA。

1. 移除本项目的手动卡片、面板注册、可选周计划和对应资源。不要删除其他集成共用的 `packages`、`lovelace` 或资源列表。
2. 如果是 YAML 导入，先移除该顶层配置并检查配置。再到「设备与服务」移除对应的林内条目。只删 YAML 可能会留下此前已保存的配置条目；只删条目又保留 YAML 则会在下次启动时导入。
3. 移出 `custom_components/rinnai_c33_capture/`，按需移除不再使用的专属 secrets 项，然后重启 HA。回退旧版本时恢复同一份备份里的代码、配置和面板资源。
