# 参与开发

欢迎提供不同遥控器型号、固件和 HA 安装方式的兼容性反馈。提交前先阅读[使用边界与隐私](SECURITY.md)。请把设备实测与模拟结果分开，说明验证了读取、同值设置、实际变温还是预约执行。

## 贡献许可

请在提交前阅读 [MITNC-1.0](LICENSE) 和[许可范围](NOTICE.md)。提交原创贡献时，请确认你有权按 MITNC-1.0 授权这些内容。若改动包含第三方材料，请列明来源、版本和适用条款，并保留原有版权和许可声明。上游的 MIT 部分继续适用 [LICENSE.upstream](LICENSE.upstream)。

仓库根目录和组件目录都保留两份许可及署名，以便单独安装组件。变更这些文件时请同步两处，并运行标准库测试。

## 项目结构

| 路径 | 内容 |
| --- | --- |
| `custom_components/rinnai_c33_capture/` | HA 配置流程、协议、连接、实体与服务 |
| `custom_components/rinnai_c33_capture/frontend/` | 直接由 HA 提供的三张卡片，无前端构建步骤 |
| `examples/` | 可合并的配置、面板和可选的周计划包 |
| `tests/` | 临时配置、合成设备和 UI 回归用例 |

## 本地测试

在仓库根目录运行。所有测试均使用合成数据，本机需允许回环端口。不要在运行家庭 HA 的配置目录中进行测试。

### 标准库测试

使用 Python 3.11 或更高版本，无需安装 Home Assistant。

```sh
python3 -B -m unittest discover -s tests -p 'test_*.py'
```

### HA 集成测试

使用单独的 HA Core Python 环境。已验证的测试环境为 Python 3.14 和 HA 2026.11.2，使用临时配置与回环连接。这个版本号用于复现实验，家庭部署请使用仍受支持且已更新的版本。

```sh
python -B tests/check_examples.py
python -B tests/check_onboarding.py
python -B tests/check_service_translations.py
python -B tests/check_homeassistant.py --local
python -B tests/check_homeassistant.py
```

第一项加载实际示例，第二项从空白 UI 配置开始并测试更换网络参数，第三项核对中英文动作及字段，后两项检查局域网控制及旧代理迁移。测试不需要家庭账号、局域网地址、真实设备或云端连接。

### 卡片与代码风格

在有 Python Playwright 和 Chromium 的开发环境中运行。已安装的 Chromium 也可以通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定。仅在需要更新文档截图时附加 `--screenshots`。

```sh
python -B tests/check_native_card.py
ruff check custom_components tests
ruff format --check custom_components tests
```

涉及设备控制的改动应包括只读拒绝、离线、回执超时、回读矛盾和不重放测试。使用模拟设备覆盖失败路径；不要将实机设置作为安装自检。提交前检查 `git diff --cached` 和文件列表。
