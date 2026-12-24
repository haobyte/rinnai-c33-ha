"""Load the public example files with Home Assistant's configuration checker."""

import asyncio
import shutil
import tempfile
from pathlib import Path

from check_onboarding import isolate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.check_config import async_check_ha_config_file
from homeassistant.loader import async_setup
from homeassistant.util.yaml import load_yaml


async def check():
    attempted = isolate()
    repo = Path(__file__).resolve().parents[1]
    examples = repo / "examples"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "custom_components").symlink_to(
            repo / "custom_components", target_is_directory=True
        )
        (root / "packages").mkdir()
        for example, dest in [
            ("secrets.example.yaml", "secrets.yaml"),
            ("rinnai_mobile_dashboard.yaml", "rinnai_dashboard.yaml"),
            ("rinnai_mobile_package.yaml", "packages/rinnai.yaml"),
        ]:
            shutil.copyfile(examples / example, root / dest)
        dashboard = load_yaml(str(root / "rinnai_dashboard.yaml"))
        cards = dashboard["views"][0]["cards"][0]["cards"]
        assert [card["type"] for card in cards] == [
            "custom:rinnai-overview-card",
            "custom:rinnai-native-schedule-card",
        ]
        config = "\n".join(
            (examples / f).read_text()
            for f in [
                "configuration.example.yaml",
                "dashboard-registration.example.yaml",
                "weekly-registration.example.yaml",
            ]
        )
        (root / "configuration.yaml").write_text(config)
        hass = HomeAssistant(tmp)
        async_setup(hass)
        try:
            result = await async_check_ha_config_file(hass)
            assert not result.errors, result.error_str
            assert not result.warnings, [w.message for w in result.warnings]
            entry = result["rinnai_c33_capture"]
            assert entry["mode"] == "local_readonly" and "upstream_ip" not in entry
            assert entry["device_id"] == "01020304"
            assert "input_boolean" in result and "automation" in result
            assert "rinnai-panel" in result["lovelace"]["dashboards"]
        finally:
            await hass.async_stop()
    assert not attempted, attempted
    print("PASS: HA YAML, secrets, weekly package and dashboard examples")


if __name__ == "__main__":
    asyncio.run(check())
