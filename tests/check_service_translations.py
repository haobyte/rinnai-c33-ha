"""Check HA's action descriptions and both locales without a running controller."""

import asyncio
import json
import tempfile
from pathlib import Path

import yaml
from check_onboarding import DOMAIN, isolate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.helpers.translation import async_get_translations
from homeassistant.loader import async_get_integration, async_setup


def translated_keys(services, schemas):
    """Require explicit descriptions for every action and field before HA fallback."""
    assert set(services) == set(schemas)
    expected = {}
    for action, schema in schemas.items():
        item = services[action]
        fields = schema.get("fields", {})
        assert set(item.get("fields", {})) == set(fields), action
        labels = {"": item}
        labels.update({f"fields.{key}.": item["fields"][key] for key in fields})
        for prefix, label in labels.items():
            for key in ("name", "description"):
                value = label[key]
                assert isinstance(value, str) and value.strip(), (action, prefix, key)
                expected[f"component.{DOMAIN}.services.{action}.{prefix}{key}"] = value
    return expected


async def check():
    attempted = isolate()
    repo = Path(__file__).resolve().parents[1]
    component = repo / "custom_components" / DOMAIN
    schemas = yaml.safe_load((component / "services.yaml").read_text())
    assert len(schemas) == 9
    for schema in schemas.values():
        for item in (schema, *schema.get("fields", {}).values()):
            assert "name" not in item and "description" not in item
    primary = json.loads((component / "strings.json").read_text())["services"]
    english = translated_keys(primary, schemas)
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "custom_components").symlink_to(
            repo / "custom_components", target_is_directory=True
        )
        hass = HomeAssistant(tmp)
        async_setup(hass)
        try:
            integration = await async_get_integration(hass, DOMAIN)
            module = await integration.async_get_component()
            assert set(schemas) == set(module.SERVICES)
            # Register names only to exercise HA's actual services.yaml loader.
            for action in module.SERVICES:
                hass.services.async_register(DOMAIN, action, lambda call: None)
            descriptions = (await async_get_all_descriptions(hass))[DOMAIN]
            for action, schema in schemas.items():
                registered = descriptions[action]["fields"]
                fields = schema.get("fields", {})
                assert set(registered) == set(fields), action
                for key, declaration in fields.items():
                    actual = registered[key]
                    assert actual["required"] == declaration["required"]
                    assert set(actual["selector"]) == set(declaration["selector"])
                    # HA expands selectors with default options.
                    for selector, options in declaration["selector"].items():
                        for name, value in (options or {}).items():
                            assert actual["selector"][selector][name] == value

            for lang in ("en", "zh-Hans"):
                path = component / "translations" / f"{lang}.json"
                raw = json.loads(path.read_text())["services"]
                expected = translated_keys(raw, schemas)
                if lang == "en":
                    assert raw == primary
                else:
                    assert all(text != english[key] for key, text in expected.items())
                loaded = await async_get_translations(hass, lang, "services", [DOMAIN])
                assert loaded == expected, lang
        finally:
            await hass.async_stop()
    assert not attempted, attempted
    print(f"PASS: {len(schemas)} actions, {len(english)} labels per language (en, zh-Hans)")


if __name__ == "__main__":
    asyncio.run(check())
