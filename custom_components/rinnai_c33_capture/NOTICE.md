# Rinnai C33 HA · 来源和许可范围 / Attribution and licensing

## 本项目的贡献

Rinnai C33 HA contributors 在本发行版中有权许可的原创内容，包括新增代码、对现有代码的原创修改、文档、卡片和测试，适用 [MIT + NO CLAUDE License](LICENSE)（MITNC-1.0，SPDX 自定义标识 `LicenseRef-MITNC-1.0`）。该许可排除 Anthropic 及第 2 节列明的相关方。分发时须保留相应声明和适用的排除条款。请以英文许可原文为准。

## 上游内容

本项目从 [948462448/rinnai-c33-ha 的 44e88f1 版本](https://github.com/948462448/rinnai-c33-ha/tree/44e88f1ed577d96fbc1d22d0453f16a007b7ddb8) 继续开发。上游内容版权归 948462448（2026）所有，原有内容继续适用 [MIT 许可](LICENSE.upstream)，包括保留在修改文件中的上游部分。例如，组件的 `services.yaml` 沿用了原有的 `set_dhw_temperature`、`set_heating` 和 `set_fast_hot_water` 三项服务定义。

在同一文件中，许可范围按内容来源区分。上游 MIT 授权不受本项目附加条款限制，新增贡献也未同时提供 MIT 选项。本次许可调整不撤销此前已合法授予的权利。再分发此版本或单独分发 HA 组件时，请将这份说明与两份许可一并保留。

## English

Original contributions to this distribution, including new code, original modifications, documentation, dashboard cards and tests, are offered under [MITNC-1.0](LICENSE) to the extent the contributors have the right to license them. Its exclusion and downstream requirements apply to those contributions. The [license template](https://github.com/the-shop/mitnc) uses the custom SPDX identifier `LicenseRef-MITNC-1.0`.

Upstream material from [948462448/rinnai-c33-ha](https://github.com/948462448/rinnai-c33-ha/tree/44e88f1ed577d96fbc1d22d0453f16a007b7ddb8), copyright (c) 2026 948462448, retains its [original MIT terms](LICENSE.upstream), including the upstream portions of mixed files. The three service definitions listed above are examples. New contributions are not offered under MIT as an alternative. This notice does not curtail rights already granted under earlier licenses. Please keep both licenses and this notice when redistributing the distribution or the standalone component.

The upstream project provided the C33 integration and cloud relay. This project substantially reworked the communication layer and added a standalone LAN endpoint, configuration flow, verified commands, schedule support, dashboard cards and tests. Both distributions use the same Home Assistant domain. Install only one at a time.

The [community write-up by qiaofei828](https://bbs.hassbian.com/thread-30119-1-1.html) describes an earlier local DNS approach. This project is independent of Rinnai and Home Assistant.
