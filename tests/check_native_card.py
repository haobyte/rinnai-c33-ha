"""Headless UI tests with fake hass only; never a real HA or appliance."""

import argparse
import asyncio
import json
import os
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]


async def check_picker(page):
    """Load the module twice under distinct URLs, as after a resource version change."""
    module = ROOT / "custom_components/rinnai_c33_capture/frontend/native-schedule-card.js"
    expected = {
        "rinnai-overview-card": "林内壁挂炉概览",
        "rinnai-native-schedule-card": "林内原厂自定义1",
        "rinnai-local-plan-card": "林内 HA 本地周计划",
    }
    load = """async (source) => {
        const url = URL.createObjectURL(new Blob([source], {type:"text/javascript"}));
        try { await import(url); } finally { URL.revokeObjectURL(url); }
        return window.customCards;
    }"""
    source = module.read_text(encoding="utf-8")
    cards = await page.evaluate(load, source)
    assert len(cards) == len(expected)
    assert {card["type"]: card["name"] for card in cards} == expected
    assert all(card["description"].strip() for card in cards)
    assert await page.evaluate("cards => cards.every(card => customElements.get(card.type))", cards)
    other = {"type": "another-card", "name": "Other"}
    await page.evaluate("card => window.customCards.push(card)", other)
    assert await page.evaluate(load, source) == [*cards, other]


async def check_access(page, screenshots):
    """Simulate first boot, partial status, a missing helper and read-only mode."""
    overview = page.locator("rinnai-overview-card")
    local = page.locator("rinnai-local-plan-card")
    blocked = ".minus,.plus,.apply,.control,.activation-toggle,.hour,.save,.manage"

    async def verify_disabled():
        assert await page.locator(blocked).count() == 35
        assert await page.locator(":is(" + blocked + "):enabled").count() == 0
        assert await page.locator(".load").is_enabled()
        assert not await local.locator("a.edit").get_attribute("href")

    await page.evaluate("setAccess('local_readonly',false)")
    assert await overview.locator(".connection").inner_text() == "局域网 · 只读"
    assert "只读" in await page.locator(".status").inner_text()
    assert await overview.locator(".control.heating small").inner_text() == "已开启"
    assert await overview.locator(".control.fast small").inner_text() == "已关闭"
    assert await overview.locator(".degrees").all_inner_texts() == ["43", "41"]
    await verify_disabled()
    if screenshots:
        await overview.screenshot(path=str(screenshots / "overview.png"), animations="disabled")
    await page.locator(".load").click()
    await page.wait_for_function("!card._busy && card._baseline !== null")
    assert await page.locator('.hour[aria-pressed="true"]').count() == 4
    await verify_disabled()
    await page.evaluate("""() => {
   for (const c of cards) for(const b of c.shadowRoot.querySelectorAll('button:disabled')) b.click();
   cards[0]._adjust({key:"heating", entity:"number.rinnai_heating_temperature"},1);
   card._save(); card._toggleActivation();
 }""")
    assert await page.evaluate("calls.map(c=>c.service)") == ["read_native_custom1"]
    assert not await page.evaluate("infos")
    assert await page.locator(".commit:visible").count() == 0
    for action in (
        "setAccess('local_readonly',true)",
        "setAccess('local',false)",
        "setAccess('other',true)",
        "delete fake.states['sensor.rinnai_c33_last_packet'];updateCards()",
    ):
        await page.evaluate(action)
        await verify_disabled()
    assert await overview.locator(".connection").inner_text() == "控制未就绪"
    await page.evaluate("setAccess('proxy',true)")
    assert await overview.locator(".plus").first.is_enabled()
    assert await page.locator(".hour").first.is_disabled(), (
        "draft should require a new read after mode change"
    )
    await page.evaluate("setAccess('local',true)")
    for missing in (
        "schedule.rinnai_heating",
        "input_boolean.rinnai_heating_schedule_enabled",
    ):
        await page.evaluate("name=>{delete fake.states[name];updateCards()}", missing)
        assert await local.locator(".state").inner_text() == "未配置"
        assert await local.locator(".manage").is_disabled()
        await page.evaluate(
            "name=>{fake.states[name]={state:'unavailable'};updateCards()}", missing
        )
        assert await local.locator(".state").inner_text() == "不可用"
        assert await local.locator(".manage").is_disabled()
        await page.evaluate("name=>{fake.states[name]={state:'off'};updateCards()}", missing)
    assert await local.locator(".manage").is_enabled()
    await page.evaluate("calls.length=0")


async def main(screenshots):
    async with async_playwright() as p:
        executable = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH") or os.getenv("CHROMIUM_PATH")
        browser = await p.chromium.launch(executable_path=executable, headless=True)
        page = await browser.new_page(
            viewport={"width": 390, "height": 1100}, device_scale_factor=2, offline=True
        )
        page.set_default_timeout(4000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.set_content(
            '<html lang="zh"><meta charset="UTF-8"><style>body{margin:0;padding:6px 0 18px;background:#f3f4ef;font-family:Arial,sans-serif}</style><body></body></html>'
        )
        await check_picker(page)
        await page.evaluate("""() => {
   window.calls=[];window.mode='ok';window.nativeHours=[6,7,18,19];
   window.confirm=()=>{throw new Error('Unexpected confirmation dialog');};
   window.infos=[];document.body.addEventListener('hass-more-info',e=>infos.push(e.detail.entityId));
   const card=document.createElement('rinnai-native-schedule-card');
   const overview=document.createElement('rinnai-overview-card'),local=document.createElement('rinnai-local-plan-card');window.cards=[overview,card,local];for(const c of cards){c.setConfig({});document.body.append(c);}window.card=card;
   window.fake={connected:true,themes:{darkMode:false},states:{
    'number.rinnai_dhw_temperature':{state:'43',attributes:{min:30,max:65,step:1,unit_of_measurement:'°C'}},
    'number.rinnai_heating_temperature':{state:'41',attributes:{min:35,max:60,step:1,unit_of_measurement:'°C'}},
    'switch.rinnai_heating':{state:'on'},
    'switch.rinnai_fast_hot_water':{state:'off'},
    'switch.rinnai_native_custom1_enabled':{state:'off'},
    'binary_sensor.rinnai_c33_connected':{state:'on'},
    'schedule.rinnai_heating':{state:'off'},
    'sensor.rinnai_c33_native_custom1':{state:'06:00–08:00、18:00–20:00',attributes:{selected_hours:[6,7,18,19]}},
    'input_boolean.rinnai_heating_schedule_enabled':{state:'off'}},
    async callWS(msg){calls.push(msg); await new Promise(r=>setTimeout(r,30));
      if(mode==='failure') throw new Error('设备回读不一致');
      if(msg.domain==='number'){
        fake.states[msg.target.entity_id].state=String(msg.service_data.value);
        for(const c of cards)c.hass=fake;
        return {};
      }
      if(msg.service==='set_native_custom1_enabled'){
        const enabled=msg.service_data.enabled;
        fake.states['switch.rinnai_native_custom1_enabled'].state=enabled?'on':'off';
        card.hass=fake;
        return {response:{verified:true,supported:enabled,enabled,hours:[6,7,18,19]}};
      }
      if(msg.service==='set_native_custom1'){
        if(mode==='receipt_lost_unchanged') throw new Error('保存回执丢失');
        nativeHours=[...msg.service_data.hours];
        if(mode==='receipt_lost_applied') throw new Error('保存回执丢失');
      }
      return {response:{verified:true,supported:mode!=='unsupported',hours:[...nativeHours]}};
    }};
   window.updateCards=()=>{for (const c of cards) c.hass=fake;};
   window.setAccess=(mode,controls_ready)=>{
     fake.states['sensor.rinnai_c33_last_packet']={state:'connected',attributes:{mode,controls_ready}};
     updateCards();
   };
   setAccess('local_readonly',false);
  }""")
        assert await page.locator(".editor").is_hidden()
        assert await page.locator(".activation-state").inner_text() == "壁挂炉预约已关闭"
        await check_access(page, screenshots)
        for action, status in [
            ("开启预约", "已开启"),
            ("关闭预约", "已关闭"),
            ("开启预约", "已开启"),
        ]:
            assert await page.locator(".activation-toggle").inner_text() == action
            await page.locator(".activation-toggle").click()
            await page.wait_for_function("!card._busy")
            assert await page.locator(".activation-state").inner_text() == "壁挂炉预约" + status
        assert (await page.evaluate("calls.map(c=>c.service_data)")) == [
            {"enabled": True},
            {"enabled": False},
            {"enabled": True},
        ]
        await page.evaluate("calls.length=0")
        heating = page.locator('.temperature[data-key="heating"]')
        hot_water = page.locator('.temperature[data-key="hot-water"]')
        assert await heating.locator(".degrees").inner_text() == "41"
        assert await hot_water.locator(".degrees").inner_text() == "43"
        await heating.locator(".plus").click()
        await heating.locator(".plus").click()
        assert await heating.locator(".degrees").inner_text() == "43"
        assert await heating.locator(".reading-label").inner_text() == "设备 41°C"
        assert not await page.evaluate("calls"), "adjusting a draft must not send a setting"
        await heating.locator(".cancel").click()
        assert await heating.locator(".degrees").inner_text() == "41"
        await heating.locator(".plus").click()
        await heating.locator(".apply").click()
        await page.wait_for_function(
            "fake.states['number.rinnai_heating_temperature'].state === '42'"
        )
        assert (await page.evaluate("calls")) == [
            {
                "type": "call_service",
                "domain": "number",
                "service": "set_value",
                "target": {"entity_id": "number.rinnai_heating_temperature"},
                "service_data": {"value": 42},
            }
        ]
        assert await hot_water.locator(".degrees").inner_text() == "43"
        await hot_water.locator(".minus").click()
        await page.evaluate(
            "fake.states['number.rinnai_dhw_temperature'].state='44';cards[0].hass=fake"
        )
        assert await hot_water.locator(".apply").is_hidden()
        assert await hot_water.locator(".degrees").inner_text() == "44"
        await page.evaluate(
            "calls.length=0;fake.states['number.rinnai_dhw_temperature'].state='43';fake.states['number.rinnai_heating_temperature'].state='41';cards[0].hass=fake"
        )
        await hot_water.locator(".minus").click()
        await hot_water.locator(".cancel").click()
        await page.locator(".control.heating").click()
        await page.locator(".control.fast").click()
        assert await page.evaluate("infos") == [
            "switch.rinnai_heating",
            "switch.rinnai_fast_hot_water",
        ]
        await page.locator("rinnai-local-plan-card summary").click()
        await page.evaluate("updateCards()")
        assert await page.locator(".manage").is_disabled()
        await page.evaluate(
            "fake.states['switch.rinnai_native_custom1_enabled'].state='off';updateCards()"
        )
        await page.locator(".manage").click()
        await page.evaluate(
            "fake.states['switch.rinnai_native_custom1_enabled'].state='on';updateCards()"
        )
        assert (await page.evaluate("infos"))[-1] == "input_boolean.rinnai_heating_schedule_enabled"
        await page.locator("rinnai-local-plan-card summary").click()
        for width in [320, 390, 900]:
            await page.set_viewport_size({"width": width, "height": 1100})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.set_viewport_size({"width": 390, "height": 1100})
        await page.evaluate(
            "fake.themes.darkMode=true;for(const c of cards)c.hass=fake;document.body.style.background='#111c17'"
        )
        assert await page.locator("rinnai-overview-card").count() == 1
        await page.evaluate("scrollTo(0,0)")
        await page.wait_for_timeout(150)
        assert await page.locator("rinnai-overview-card[dark]").count() == 1
        await page.evaluate(
            "fake.themes.darkMode=false;for(const c of cards)c.hass=fake;document.body.style.background='#f3f4ef'"
        )
        assert await page.locator(".save").is_disabled()
        await page.locator(".load").click()
        await page.wait_for_function("!card._busy && card._baseline !== null")
        assert len(await page.evaluate("calls")) == 1
        assert await page.locator('.hour[aria-pressed="true"]').count() == 4
        assert await page.locator(".am .hour").count() == 12
        assert await page.locator(".pm .hour").count() == 12
        await heating.locator(".plus").click()
        await page.locator('.hour[data-hour="4"]').click()
        assert len(await page.evaluate("calls")) == 1, "draft emitted service"
        assert await page.locator(".slot.selected").count() == 5
        assert await page.locator(".timeline-label").inner_text() == "24 小时 · 草稿预览"
        await page.evaluate("scrollTo(0,0)")
        if screenshots:
            await page.locator("rinnai-native-schedule-card").screenshot(
                path=str(screenshots / "schedule.png"), animations="disabled"
            )
        await heating.locator(".cancel").click()
        await page.locator(".save").click()
        await page.wait_for_function("!card._busy")
        assert await page.locator(".status").inner_text() == "已保存，设备回读一致。"
        call = (await page.evaluate("calls"))[-1]
        assert call["service"] == "set_native_custom1" and call["service_data"] == {
            "hours": [4, 6, 7, 18, 19],
            "expected_hours": [6, 7, 18, 19],
        }
        await page.locator('.hour[data-hour="5"]').click()
        await page.evaluate("mode='receipt_lost_applied'")
        await page.locator(".save").click()
        await page.wait_for_function("!card._busy")
        assert await page.evaluate("calls.slice(-2).map(c=>c.service)") == [
            "set_native_custom1",
            "read_native_custom1",
        ]
        assert await page.locator(".status").inner_text() == "已保存，设备回读一致。"
        await page.locator('.hour[data-hour="3"]').click()
        await page.evaluate("mode='receipt_lost_unchanged'")
        await page.locator(".save").click()
        await page.wait_for_function("!card._busy")
        assert "提交的时段未生效" in await page.locator(".status").inner_text()
        assert await page.locator('.hour[data-hour="3"]').get_attribute("aria-pressed") == "true"
        await page.locator(".load").click()
        await page.wait_for_function("!card._busy")
        assert "草稿仍可继续编辑" in await page.locator(".status").inner_text()
        await page.evaluate("mode='failure'")
        await page.locator(".save").click()
        await page.wait_for_function("!card._busy")
        assert await page.locator(".save").is_disabled()
        assert "重新读取" in await page.locator(".status").inner_text()
        await page.evaluate("mode='unsupported';nativeHours=[6,7,18,19]")
        await page.locator(".load").click()
        await page.wait_for_function("!card._busy")
        assert "设备时段已变化，已载入最新时段" in await page.locator(".status").inner_text()
        count = len(await page.evaluate("calls"))
        await page.locator('.hour[data-hour="4"]').click()
        assert await page.locator('.hour[data-hour="4"]').get_attribute("aria-pressed") == "true"
        assert await page.locator(".save").is_disabled()
        assert len(await page.evaluate("calls")) == count
        await page.evaluate(
            "fake.states['binary_sensor.rinnai_c33_connected'].state='off';for(const c of cards)c.hass=fake"
        )
        assert await page.locator(".load").is_disabled()
        assert await page.locator(".activation-toggle").is_disabled()
        assert await heating.locator(".plus").is_disabled()
        await page.evaluate(
            "fake.states['binary_sensor.rinnai_c33_connected'].state='on';setAccess('local',true)"
        )
        await heating.locator(".plus").click()
        await page.evaluate("setAccess('local_readonly',false)")
        assert await heating.locator(".apply").is_disabled()
        assert await heating.locator(".commit").is_hidden()
        assert await heating.locator(".degrees").inner_text() == "41"
        assert await page.locator(".hour").first.is_disabled()
        assert not errors, errors
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        print(
            json.dumps(
                {
                    "result": "PASS",
                    "checks": [
                        "three picker entries and idempotent module reload",
                        "readonly, unready and missing diagnostics block writes but retain reads",
                        "missing weekly plan helpers and native schedule conflict",
                        "320/390/900px no overflow",
                        "light and dark render",
                        "temperature draft, cancel, save and external change",
                        "Custom 1 switch",
                        "schedule saves and reads without confirmation dialogs",
                        "save uses original baseline",
                        "automatic readback distinguishes applied and unchanged plans",
                        "draft retained on matching reload",
                        "offline controls disabled",
                    ],
                    "console_errors": errors,
                }
            )
        )
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--screenshots",
        action="store_true",
        help="Refresh the two README screenshots using simulated data",
    )
    args = parser.parse_args()
    screenshots = ROOT / "docs" / "images" if args.screenshots else None
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    asyncio.run(main(screenshots))
