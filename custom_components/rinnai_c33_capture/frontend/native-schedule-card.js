/* Shared presentation only. Existing HA entities retain all control behavior. */
const rinnaiStyle = `
 :host{display:block;max-width:720px;margin:12px auto;--rn-bg:#fafbf7;--rn-surface:#fff;--rn-ink:#233e34;--rn-muted:#728078;--rn-line:#e4e9e1;--rn-green:#25634e;--rn-tint:#edf4ee;--rn-orange:#b97743;--rn-soft:#faf0e3;font-family:var(--paper-font-body1_-_font-family,inherit)}
 :host([dark]){--rn-bg:#18231f;--rn-surface:#1e2d26;--rn-ink:#e8f1e9;--rn-muted:#a4b5a9;--rn-line:#34473b;--rn-green:#80c5a0;--rn-tint:#2a4034;--rn-orange:#e5b57e;--rn-soft:#3b3025}
 *{box-sizing:border-box}ha-card{display:block;border:1px solid var(--rn-line);border-radius:24px;background:var(--rn-surface);color:var(--rn-ink);box-shadow:0 5px 20px #203d2d05;overflow:hidden}
 .body{padding:24px}h2{font-size:19px;font-weight:650;letter-spacing:-.5px;margin:0}p{margin:8px 0;line-height:1.65}.muted{font-size:12px;color:var(--rn-muted)}
 .row{display:flex;align-items:center;justify-content:space-between;gap:12px}.head{margin-bottom:20px}.eyebrow{font-size:10px;font-weight:700;letter-spacing:2px;color:var(--rn-muted);margin:0 0 7px}
 .pill{font-size:11px;white-space:nowrap;padding:5px 10px;border-radius:30px;background:var(--rn-tint);color:var(--rn-green)}
 button,a{font:inherit;-webkit-tap-highlight-color:transparent}button{cursor:pointer;color:inherit}button:disabled{cursor:default;opacity:.45}button:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid var(--rn-orange);outline-offset:3px}svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
 [hidden]{display:none!important}details{border-top:1px solid var(--rn-line);margin-top:14px;padding-top:12px}summary{cursor:pointer;color:var(--rn-muted);font-size:12px;min-height:32px;line-height:32px}details p{font-size:12px;color:var(--rn-muted)}
 @media(max-width:400px){.body{padding:20px}:host{margin:10px 8px}h2{font-size:18px}}
`;
const rinnaiIcon = (name) =>
  `<svg viewBox="0 0 24 24" aria-hidden="true">${
    {
      water:
        '<path d="M12 3C9 7 6 10 6 14a6 6 0 0 0 12 0c0-4-3-7-6-11Z"/><path d="M9 15c0 2 1 3 3 3"/>',
      heat: '<rect x="4" y="6" width="16" height="13" rx="3"/><path d="M8 9v7m4-7v7m4-7v7M7 3v1m5-1v1m5-1v1M7 19v2m10-2v2"/>',
      bolt: '<path d="m13 2-8 12h6l-1 8 9-13h-7l1-7Z"/>',
      calendar:
        '<rect x="4" y="5" width="16" height="16" rx="3"/><path d="M8 3v4m8-4v4M4 11h16m-11 4h2m3 0h2m-7 3h2"/>',
      arrow: '<path d="m9 5 7 7-7 7"/>',
    }[name]
  }</svg>`;
function rinnaiMoreInfo(element, entityId) {
  element.dispatchEvent(
    new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId } }),
  );
}
// Connection alone is not permission to write. Unknown or stale diagnostics
// must never enable a control, even when a previous reading is still visible.
function rinnaiAccess(hass) {
  const states = hass?.states;
  const link = states?.["binary_sensor.rinnai_c33_connected"];
  const diagnostic = states?.["sensor.rinnai_c33_last_packet"];
  const online = hass?.connected !== false && link?.state === "on";
  const mode = diagnostic?.attributes?.mode;
  const ready = diagnostic?.state === "connected" && diagnostic.attributes?.controls_ready === true;
  if (!online)
    return { online, writable: false, label: "离线", hint: "设备离线，恢复连接后请重新读取。" };
  if (mode === "local_readonly") {
    return {
      online,
      writable: false,
      label: "局域网 · 只读",
      hint: "当前为只读模式，可以查看设定和预约，无法修改。",
    };
  }
  if (!ready || !["local", "proxy"].includes(mode)) {
    return {
      online,
      writable: false,
      label: "控制未就绪",
      hint: "等待设备回报完整设置。若持续未就绪，请检查通信状态实体。",
    };
  }
  return {
    online,
    writable: true,
    label: mode === "local" ? "局域网 · 在线" : "云代理 · 在线",
    hint: "",
  };
}

const rinnaiTemperatures = [
  { key: "hot-water", entity: "number.rinnai_dhw_temperature", label: "生活热水", icon: "water" },
  { key: "heating", entity: "number.rinnai_heating_temperature", label: "采暖设定", icon: "heat" },
];
const rinnaiSwitches = [
  { key: "heating", entity: "switch.rinnai_heating", label: "采暖开关", icon: "heat" },
  { key: "fast", entity: "switch.rinnai_fast_hot_water", label: "快速热水", icon: "bolt" },
];
class RinnaiOverviewCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._drafts = new Map();
    this._messages = new Map();
    this._saving = null;
  }
  setConfig() {
    this._build();
    this._render();
  }
  set hass(value) {
    this._hass = value;
    this._render();
  }
  getCardSize() {
    return 7;
  }
  _online() {
    return rinnaiAccess(this._hass).online;
  }
  _temperature(entity) {
    const state = this._hass?.states?.[entity];
    const current = Number(state?.state ?? NaN);
    const { min, max, step, unit_of_measurement: unit } = state?.attributes ?? {};
    if (
      !this._online() ||
      !Number.isFinite(current) ||
      ![min, max, step].every(Number.isFinite) ||
      min > max ||
      step <= 0
    )
      return null;
    return { current, min, max, step, unit: unit ?? "°C" };
  }
  _build() {
    if (this.shadowRoot.querySelector("ha-card")) return;
    this.shadowRoot.innerHTML = `<style>${rinnaiStyle}
      .access-hint{font-size:12px;color:var(--rn-ink);line-height:1.6;margin:12px 0 0}
      .control:disabled{opacity:1;cursor:default}
      .body{background:linear-gradient(135deg,var(--rn-bg),var(--rn-surface))}
      h1{font-size:23px;line-height:1.35;letter-spacing:-.5px;margin:0;font-weight:680}
      .connection.offline{background:var(--rn-soft);color:var(--rn-orange)}
      .temperatures,.controls{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
      .temperatures{margin:18px 0 12px;align-items:stretch}
      .temperature{min-width:0;border:1px solid var(--rn-line);border-radius:18px;background:var(--rn-tint);padding:14px;text-align:center}
      .temperature[data-key=hot-water]{background:var(--rn-soft)}
      .temperature h2{display:flex;align-items:center;gap:6px;justify-content:center;font-size:13px;letter-spacing:0}
      .temperature h2 svg{width:17px;height:17px}
      .reading{margin:8px 0 0;font-size:clamp(38px,11vw,54px);font-weight:560;line-height:1.15;letter-spacing:-.05em;font-variant-numeric:tabular-nums}
      .unit{font-size:14px;letter-spacing:0;margin-left:4px;color:var(--rn-muted)}
      .reading-label{font-size:11px;color:var(--rn-muted);min-height:18px;line-height:18px}
      .stepper{display:grid;grid-template-columns:repeat(2,minmax(44px,1fr));gap:6px;max-width:166px;margin:10px auto 0}
      .stepper button,.apply,.cancel{min-height:44px;border:1px solid var(--rn-line);border-radius:12px;background:var(--rn-surface)}
      .stepper button{font-size:23px;line-height:1;padding:0}
      .range{display:block;font-size:10px;color:var(--rn-muted);margin-top:7px;white-space:nowrap}
      .commit{display:grid;grid-template-columns:1fr 44px;gap:4px;max-width:166px;margin:8px auto 0}
      .apply,.cancel{width:100%;font-size:12px;padding:4px}
      .apply{background:var(--rn-green);color:var(--rn-surface);border-color:transparent;font-weight:650}
      .cancel{border-color:transparent;background:transparent}
      .feedback{font-size:11px;padding:0 2px;color:var(--rn-muted);margin:0 0 12px}
      .feedback.error{color:var(--error-color,#b3261e)}
      .control{display:flex;align-items:center;gap:8px;border:1px solid var(--rn-line);background:var(--rn-surface);border-radius:14px;padding:9px;text-align:left;min-height:56px}
      .control svg{width:18px;height:18px}.control.on{color:var(--rn-green);background:var(--rn-tint);border-color:transparent}
      .control strong,.control small{display:block}.control strong{font-size:12px}.control small{font-size:11px;color:var(--rn-muted);margin-top:3px}
      @media(max-width:380px){.temperature{padding:10px 8px}h1{font-size:20px}}
    </style><ha-card><div class="body">
      <div class="row"><h1>林内壁挂炉</h1><span class="pill connection" role="status"></span></div>
      <p class="access-hint" hidden></p>
      <div class="temperatures">
        ${rinnaiTemperatures
          .map(
            ({ key, label, icon }) => `
        <section class="temperature" data-key="${key}" aria-label="${label}温度">
          <h2>${rinnaiIcon(icon)}${label}</h2>
          <div class="reading"><span class="degrees">—</span><span class="unit"></span></div>
          <div class="reading-label"></div>
          <div class="stepper">
            <button type="button" class="minus" aria-label="降低${label}温度">−</button>
            <button type="button" class="plus" aria-label="升高${label}温度">+</button>
          </div>
          <span class="range"></span>
          <div class="commit" hidden>
            <button type="button" class="apply">保存</button>
            <button type="button" class="cancel">取消</button>
          </div>
        </section>`,
          )
          .join("")}
      </div>
      <p class="feedback" role="status" aria-live="polite" hidden></p>
      <div class="controls">${rinnaiSwitches
        .map(
          ({ key, label, icon }) =>
            `<button type="button" class="control ${key}">${rinnaiIcon(icon)}<span><strong>${label}</strong><small></small></span></button>`,
        )
        .join("")}</div>
    </div></ha-card>`;
    for (const setting of rinnaiTemperatures) {
      const panel = this.shadowRoot.querySelector(`[data-key="${setting.key}"]`);
      panel.querySelector(".minus").addEventListener("click", () => this._adjust(setting, -1));
      panel.querySelector(".plus").addEventListener("click", () => this._adjust(setting, 1));
      panel.querySelector(".apply").addEventListener("click", () => this._save(setting));
      panel.querySelector(".cancel").addEventListener("click", () => {
        this._drafts.delete(setting.key);
        this._messages.delete(setting.key);
        this._render();
      });
    }
    for (const control of rinnaiSwitches) {
      this.shadowRoot.querySelector(`.${control.key}.control`).addEventListener("click", () => {
        if (rinnaiAccess(this._hass).writable) rinnaiMoreInfo(this, control.entity);
      });
    }
  }
  _adjust({ key, entity }, direction) {
    const report = this._temperature(entity);
    if (!rinnaiAccess(this._hass).writable || !report || this._saving) return;
    const { current, min, max, step } = report;
    const value = this._drafts.get(key)?.value ?? current;
    const next = Math.min(max, Math.max(min, Number((value + direction * step).toFixed(5))));
    this._messages.delete(key);
    if (next === current) this._drafts.delete(key);
    else this._drafts.set(key, { value: next, base: current });
    this._render();
  }
  async _save({ key, entity, label }) {
    const report = this._temperature(entity);
    const draft = this._drafts.get(key);
    if (
      !rinnaiAccess(this._hass).writable ||
      !report ||
      !draft ||
      draft.base !== report.current ||
      this._saving
    )
      return;
    this._saving = key;
    this._messages.delete(key);
    this._render();
    try {
      await this._hass.callWS({
        type: "call_service",
        domain: "number",
        service: "set_value",
        target: { entity_id: entity },
        service_data: { value: draft.value },
      });
      this._messages.set(key, { text: `${label}已设为 ${draft.value} ${report.unit}` });
    } catch (error) {
      this._messages.set(key, {
        error: true,
        text: `${label}设定未确认，请核对设备温度。${error?.message ? " " + error.message : ""}`,
      });
    } finally {
      this._drafts.delete(key);
      this._saving = null;
      this._render();
    }
  }
  _render() {
    if (!this.shadowRoot.querySelector("ha-card")) return;
    this.toggleAttribute("dark", !!this._hass?.themes?.darkMode);
    const { online, writable, label: badge, hint } = rinnaiAccess(this._hass);
    const connection = this.shadowRoot.querySelector(".connection");
    connection.textContent = badge;
    connection.classList.toggle("offline", !online);
    const notice = this.shadowRoot.querySelector(".access-hint");
    notice.textContent = hint;
    notice.hidden = !hint;
    if (!writable) {
      this._drafts.clear();
      this._messages.clear();
    }
    for (const { key, entity, label } of rinnaiTemperatures) {
      const panel = this.shadowRoot.querySelector(`[data-key="${key}"]`);
      const report = this._temperature(entity);
      let draft = this._drafts.get(key);
      if (draft && this._saving !== key && (!report || draft.base !== report.current)) {
        this._drafts.delete(key);
        this._messages.set(key, { text: `${label}已更新，请重新选择温度。` });
        draft = null;
      }
      const value = report ? (draft?.value ?? report.current) : null;
      const busy = !writable || !!this._saving;
      panel.querySelector(".degrees").textContent = value ?? "—";
      panel.querySelector(".unit").textContent = report?.unit ?? "";
      panel.querySelector(".reading-label").textContent = report
        ? draft
          ? `设备 ${report.current}${report.unit}`
          : "设备设定"
        : "暂不可用";
      panel.querySelector(".range").textContent = report
        ? `${report.min}–${report.max} ${report.unit}`
        : "";
      panel.querySelector(".minus").disabled = busy || !report || value <= report.min;
      panel.querySelector(".plus").disabled = busy || !report || value >= report.max;
      panel.querySelector(".commit").hidden = !draft;
      const apply = panel.querySelector(".apply");
      apply.textContent = this._saving === key ? "正在保存…" : "保存";
      apply.disabled = busy || !report;
      panel.querySelector(".cancel").disabled = busy;
    }
    const feedback = this.shadowRoot.querySelector(".feedback");
    const messages = [...this._messages.values()];
    feedback.hidden = !messages.length;
    feedback.textContent = messages.map((message) => message.text).join(" ");
    feedback.classList.toggle(
      "error",
      messages.some((message) => message.error),
    );
    for (const { key, entity } of rinnaiSwitches) {
      const button = this.shadowRoot.querySelector(`.${key}.control`);
      const state = this._hass?.states?.[entity]?.state;
      const known = online && ["on", "off"].includes(state);
      button.disabled = !writable || !known;
      button.classList.toggle("on", known && state === "on");
      button.querySelector("small").textContent = !known
        ? "暂不可用"
        : state === "on"
          ? "已开启"
          : "已关闭";
    }
  }
}
class RinnaiLocalPlanCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }
  setConfig() {
    if (this.shadowRoot.querySelector("ha-card")) return;
    this.shadowRoot.innerHTML = `<style>${rinnaiStyle}
 details{border:0;margin:0;padding:0}summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:50px;color:var(--rn-ink)}summary::-webkit-details-marker{display:none}.title{display:flex;align-items:center;gap:12px}.title strong{font-size:14px;display:block}.title small{font-size:11px;color:var(--rn-muted);display:block;line-height:1.5}.chevron{width:16px;transition:transform .15s}details[open] .chevron{transform:rotate(90deg)}.links{display:flex;gap:10px;margin:18px 0 12px}.links button,.links a{border:1px solid var(--rn-line);border-radius:12px;padding:12px;background:var(--rn-bg);color:var(--rn-ink);text-decoration:none;font-size:13px;flex:1;text-align:center;min-height:44px}
 </style><ha-card><div class="body"><details><summary><span class="title">${rinnaiIcon("calendar")}<span><strong>HA 本地周计划</strong><small>独立执行，与原厂预约分开</small></span></span><span class="row"><span class="pill state"></span><span class="chevron">${rinnaiIcon("arrow")}</span></span></summary><p class="plan-hint" role="status" hidden></p><div class="links"><button class="manage">计划开关</button><a class="edit">编辑周时段 ↗</a></div><p>启用后，选定时段内开采暖、时段外关采暖。手动控制采暖会暂停本计划；关闭计划会保持当前采暖状态。</p><p>编辑原厂预约前，请关闭此计划。使用本计划需要 Home Assistant 主机和网络持续运行。</p></details></div></ha-card>`;
    this.shadowRoot.querySelector(".manage").addEventListener("click", (e) => {
      if (!e.currentTarget.disabled)
        rinnaiMoreInfo(this, "input_boolean.rinnai_heating_schedule_enabled");
    });
    this._render();
  }
  set hass(value) {
    this._hass = value;
    this._render();
  }
  getCardSize() {
    return 2;
  }
  _render() {
    if (!this.shadowRoot.querySelector("ha-card")) return;
    this.toggleAttribute("dark", !!this._hass?.themes?.darkMode);
    const states = this._hass?.states;
    const enabled = states?.["input_boolean.rinnai_heating_schedule_enabled"]?.state;
    const plan = states?.["schedule.rinnai_heating"]?.state;
    const native = states?.["switch.rinnai_native_custom1_enabled"]?.state;
    const access = rinnaiAccess(this._hass);
    const configured = enabled != null && plan != null;
    const ready = [enabled, plan].every((state) => ["on", "off"].includes(state));
    const conflict = enabled !== "on" && native !== "off";
    const label = !configured
      ? "未配置"
      : !ready
        ? "不可用"
        : enabled === "on"
          ? "已启用"
          : "未启用";
    const hint = !configured
      ? "请先安装周计划配置包，并创建时段辅助元素 schedule.rinnai_heating。"
      : !ready
        ? "周计划或计划开关暂不可用，请检查辅助元素。"
        : !access.writable
          ? access.hint
          : conflict
            ? "请先确认壁挂炉的原厂预约已关闭，再开启 HA 周计划。"
            : "";
    this.shadowRoot.querySelector(".state").textContent = label;
    const message = this.shadowRoot.querySelector(".plan-hint");
    message.hidden = !hint;
    message.textContent = hint;
    this.shadowRoot.querySelector(".manage").disabled = !ready || !access.writable || conflict;
    const edit = this.shadowRoot.querySelector(".edit");
    edit.hidden = !ready || !access.writable;
    if (edit.hidden) edit.removeAttribute("href");
    else edit.setAttribute("href", "/config/helpers");
  }
}

/* Native Custom 1 editor. Drafts stay in this card until an explicit save. */
function sameScheduleHours(a, b) {
  return a.length === b.length && a.every((hour) => b.includes(hour));
}
class RinnaiNativeScheduleCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._draft = new Set();
    this._baseline = null;
    this._busy = false;
    this._needsReload = false;
    this._supported = false;
    this._switching = false;
    this._message = "";
  }
  setConfig(config) {
    this._config = config;
    this._build();
    this._render();
  }
  set hass(value) {
    this._hass = value;
    if (!rinnaiAccess(value).writable && this._baseline) this._needsReload = true;
    this._render();
  }
  getCardSize() {
    return 9;
  }
  getGridOptions() {
    return { columns: 12, rows: 9, min_columns: 6 };
  }
  _online() {
    return rinnaiAccess(this._hass).online;
  }
  _hours() {
    return [...this._draft].sort((a, b) => a - b);
  }
  _dirty() {
    return this._baseline !== null && !sameScheduleHours(this._hours(), this._baseline);
  }
  _localPlan() {
    return this._hass?.states["input_boolean.rinnai_heating_schedule_enabled"]?.state === "on";
  }
  _switchState() {
    return this._hass?.states["switch.rinnai_native_custom1_enabled"]?.state;
  }
  _format(hours) {
    if (!hours.length) return "未选择时段";
    const groups = [];
    let start = hours[0],
      end = start + 1;
    for (const hour of hours.slice(1)) {
      if (hour === end) end++;
      else {
        groups.push([start, end]);
        start = hour;
        end = hour + 1;
      }
    }
    groups.push([start, end]);
    return groups
      .map(([a, b]) => `${String(a).padStart(2, "0")}:00–${String(b).padStart(2, "0")}:00`)
      .join("、");
  }
  _build() {
    if (this.shadowRoot.querySelector("ha-card")) return;
    this.shadowRoot.innerHTML = `
      <style>${rinnaiStyle}
        .current{font-size:14px;line-height:1.65;overflow-wrap:anywhere;font-weight:550}
        .saved-label,.timeline-label{font-size:11px;color:var(--rn-muted);margin-bottom:6px}
        .saved{padding:14px;background:var(--rn-bg);border:1px solid var(--rn-line);border-radius:16px}
        .timeline-label{margin-top:14px}
        .timeline{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));gap:2px}
        .slot{height:12px;border-radius:3px;background:var(--rn-line)}
        .slot.selected{background:var(--rn-green)}
        .slot:nth-child(6n):not(:last-child){margin-right:2px}
        .axis{display:flex;justify-content:space-between;color:var(--rn-muted);font-size:10px;font-variant-numeric:tabular-nums;margin-top:6px}
        .period{margin-top:18px}.period h3{font-size:13px;margin:0;color:var(--rn-ink)}
        .period header{margin-bottom:8px}.period small{font-size:11px;color:var(--rn-muted)}
        .grid{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:6px}
        button{border:1px solid var(--rn-line);border-radius:12px;background:var(--rn-surface);color:var(--rn-ink);min-height:46px}
        .hour{position:relative;padding:8px 0;font-size:13px;font-variant-numeric:tabular-nums}
        .hour[aria-pressed=true]{background:var(--rn-tint);color:var(--rn-green);border-color:var(--rn-green);font-weight:650}
        .hour[aria-pressed=true]::after{content:"";position:absolute;right:4px;top:4px;width:4px;height:4px;border-radius:50%;background:currentColor}
        .actions{display:flex;gap:10px;margin-top:18px}.actions button{padding:10px 14px;flex:1;font-size:13px;font-weight:600}
        .save{background:var(--rn-green);color:var(--rn-surface);border:0}
        .draft{font-size:12px;margin:14px 0 0;padding:9px 12px;background:var(--rn-bg);border-radius:10px;overflow-wrap:anywhere}
        .status{font-size:12px;color:var(--rn-muted);margin-top:12px}.status:empty{display:none}
        .status.error{color:var(--error-color,#b3261e)}.dirty-mark{background:var(--rn-soft);color:var(--rn-orange)}
        .activation{margin-bottom:12px}.activation small{display:block;font-size:11px;color:var(--rn-muted);margin-top:4px}
        .activation button{padding:8px 14px;font-size:13px;font-weight:600}
        .activation button[data-enabled=false]{background:var(--rn-green);color:var(--rn-surface)}
        @media(max-width:450px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}}
      </style>
      <ha-card><div class="body">
        <div class="row head"><h2>采暖预约</h2><span class="pill mode">原厂自定义1</span></div>
        <div class="row activation"><div><strong>自定义1预约</strong><small class="activation-state" role="status"></small></div><button type="button" class="activation-toggle" disabled>读取中</button></div>
        <div class="saved"><div class="saved-label">壁挂炉已保存</div><div class="current" aria-label="设备已保存时段"></div><div class="timeline-label"></div><div class="timeline" aria-hidden="true"></div><div class="axis" aria-hidden="true"><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></div>
        <div class="editor" hidden>
          <section class="period"><header class="row"><h3>上午</h3><small>00:00–12:00</small></header><div class="grid am"></div></section>
          <section class="period"><header class="row"><h3>下午及夜间</h3><small>12:00–24:00</small></header><div class="grid pm"></div></section>
          <p class="draft" aria-live="polite"></p>
        </div>
        <div class="actions"><button class="load">读取设备</button><button class="save" hidden>保存到壁挂炉</button></div>
        <p class="status" role="status" aria-live="polite"></p>
        <details><summary>预约说明</summary><p>每格代表一小时。点选会修改草稿，保存后才应用到壁挂炉。当你修改当前小时，采暖可能立即响应新的时段设置。</p><p>关掉预约会保留已保存的时段，下次开启时继续使用。</p></details>
      </div></ha-card>`;
    for (let h = 0; h < 24; h++) {
      const slot = document.createElement("i");
      slot.className = "slot";
      slot.dataset.hour = String(h);
      this.shadowRoot.querySelector(".timeline").append(slot);
      const button = document.createElement("button");
      button.className = "hour";
      button.dataset.hour = String(h);
      button.textContent = `${String(h).padStart(2, "0")}:00`;
      button.setAttribute(
        "aria-label",
        `${String(h).padStart(2, "0")}:00 至 ${String(h + 1).padStart(2, "0")}:00`,
      );
      button.addEventListener("click", () => {
        if (button.disabled) return;
        this._draft.has(h) ? this._draft.delete(h) : this._draft.add(h);
        this._message = this._supported
          ? "草稿尚未保存。"
          : "草稿已更新。设备当前状态暂不支持通过 HA 保存。";
        this._error = false;
        this._render();
      });
      this.shadowRoot.querySelector(h < 12 ? ".am" : ".pm").append(button);
    }
    this.shadowRoot.querySelector(".load").addEventListener("click", () => this._load());
    this.shadowRoot.querySelector(".save").addEventListener("click", () => this._save());
    this.shadowRoot
      .querySelector(".activation-toggle")
      .addEventListener("click", () => this._toggleActivation());
  }
  _render() {
    if (!this.shadowRoot.querySelector("ha-card")) return;
    this.toggleAttribute("dark", !!this._hass?.themes?.darkMode);
    const access = rinnaiAccess(this._hass);
    const current = this._hass?.states?.["sensor.rinnai_c33_native_custom1"];
    this.shadowRoot.querySelector(".editor").hidden = this._baseline === null;
    this.shadowRoot.querySelector(".save").hidden = this._baseline === null;
    const dirty = this._dirty();
    const state = this._switchState(),
      known = this._online() && ["on", "off"].includes(state);
    const toggle = this.shadowRoot.querySelector(".activation-toggle");
    this.shadowRoot.querySelector(".activation-state").textContent = known
      ? state === "on"
        ? "壁挂炉预约已开启"
        : "壁挂炉预约已关闭"
      : "等待设备回读";
    toggle.textContent = this._switching
      ? "确认中…"
      : known
        ? state === "on"
          ? "关闭预约"
          : "开启预约"
        : "暂不可用";
    toggle.dataset.enabled = known ? String(state === "on") : "unknown";
    toggle.disabled =
      this._busy || !access.writable || !known || (this._localPlan() && state === "off");
    const mode = this.shadowRoot.querySelector(".mode");
    mode.textContent = !access.writable ? access.label : dirty ? "草稿未保存" : "原厂自定义1";
    mode.classList.toggle("dirty-mark", access.writable && dirty);
    const savedHours = current?.attributes?.selected_hours ?? this._baseline ?? [];
    const timelineHours = this._online() ? (dirty ? this._hours() : savedHours) : [];
    this.shadowRoot.querySelector(".timeline-label").textContent = dirty
      ? "24 小时 · 草稿预览"
      : "24 小时 · 已保存";
    for (const slot of this.shadowRoot.querySelectorAll(".slot"))
      slot.classList.toggle("selected", timelineHours.includes(Number(slot.dataset.hour)));
    this.shadowRoot.querySelector(".current").textContent =
      this._online() && current && !["unknown", "unavailable"].includes(current.state)
        ? current.state
        : "等待设备在线";
    for (const button of this.shadowRoot.querySelectorAll(".hour")) {
      button.setAttribute("aria-pressed", String(this._draft.has(Number(button.dataset.hour))));
      button.disabled = this._busy || !this._baseline || this._needsReload || !access.writable;
    }
    this.shadowRoot.querySelector(".draft").textContent =
      `${this._draft.size} 小时 · ${this._format(this._hours())}`;
    this.shadowRoot.querySelector(".load").disabled = this._busy || !this._online();
    this.shadowRoot.querySelector(".load").textContent = this._baseline ? "重新读取" : "读取预约";
    this.shadowRoot.querySelector(".save").disabled =
      this._busy ||
      !access.writable ||
      !this._supported ||
      state !== "on" ||
      this._needsReload ||
      !dirty ||
      !this._draft.size ||
      this._localPlan();
    const status = this.shadowRoot.querySelector(".status");
    status.classList.toggle("error", !!this._error);
    status.textContent = !access.online
      ? access.hint
      : this._error || this._busy
        ? this._message
        : !access.writable
          ? access.hint
          : this._localPlan()
            ? "请先关闭 HA 本地周计划，避免两套预约重复控制。"
            : this._needsReload
              ? "请重新读取预约，再编辑时段。"
              : this._message;
  }
  async _call(service, data = {}) {
    const result = await this._hass.callWS({
      type: "call_service",
      domain: "rinnai_c33_capture",
      service,
      service_data: data,
      return_response: true,
    });
    const response = result.response;
    if (
      !response?.verified ||
      !Array.isArray(response.hours) ||
      response.hours.some((h) => !Number.isInteger(h) || h < 0 || h > 23) ||
      new Set(response.hours).size !== response.hours.length
    )
      throw new Error("设备返回的数据不完整，请重新读取。");
    return response;
  }
  _accept(response, keepDraft = false) {
    this._baseline = [...response.hours].sort((a, b) => a - b);
    if (!keepDraft) this._draft = new Set(this._baseline);
    this._supported = response.supported === true;
    this._needsReload = false;
  }
  async _load() {
    if (this._busy || !this._online()) return;
    const wasDirty = this._dirty();
    this._busy = true;
    this._error = false;
    this._message = "正在读取设备…";
    this._render();
    try {
      const result = await this._call("read_native_custom1");
      const keepDraft = wasDirty && sameScheduleHours(this._baseline, result.hours);
      this._accept(result, keepDraft);
      this._message = keepDraft
        ? "设备时段已核对，草稿仍可继续编辑。"
        : wasDirty
          ? "设备时段已变化，已载入最新时段。"
          : result.enabled === false
            ? "已读取壁挂炉时段。开启预约后即可保存修改。"
            : this._supported
              ? "已读取壁挂炉时段，可选择小时后保存。"
              : "已读取壁挂炉时段。设备当前状态暂不支持通过 HA 保存。";
    } catch (error) {
      this._needsReload = true;
      this._error = true;
      this._message = error.message || String(error);
    } finally {
      this._busy = false;
      this._render();
    }
  }
  async _toggleActivation() {
    if (
      !rinnaiAccess(this._hass).writable ||
      this.shadowRoot.querySelector(".activation-toggle").disabled
    )
      return;
    const enabled = this._switchState() === "off";
    this._busy = true;
    this._switching = true;
    this._error = false;
    this._message = "正在核对壁挂炉预约开关…";
    this._render();
    try {
      const result = await this._call("set_native_custom1_enabled", { enabled });
      if (result.enabled !== enabled) throw new Error("壁挂炉回读的预约开关状态不一致。");
      if (this._baseline) {
        this._needsReload = !sameScheduleHours(this._baseline, result.hours);
        this._supported = result.supported === true;
      }
      this._message =
        (enabled ? "预约已开启。" : "预约已关闭，已保存时段保留。") +
        (this._needsReload ? "设备时段已变化，请重新读取后编辑。" : "");
    } catch (error) {
      this._needsReload = true;
      this._error = true;
      this._message = error.message || String(error);
    } finally {
      this._busy = false;
      this._switching = false;
      this._render();
    }
  }
  async _readAfterSaveError() {
    try {
      return await this._call("read_native_custom1");
    } catch {
      // The relay may be reconnecting after an uncertain write.
      await new Promise((resolve) => setTimeout(resolve, 1000));
      return this._call("read_native_custom1");
    }
  }
  async _save() {
    if (!rinnaiAccess(this._hass).writable || this.shadowRoot.querySelector(".save").disabled)
      return;
    const hours = this._hours();
    this._busy = true;
    this._error = false;
    this._message = "正在保存并核对设备回读…";
    this._render();
    try {
      const result = await this._call("set_native_custom1", {
        hours,
        expected_hours: [...this._baseline],
      });
      if (!sameScheduleHours(result.hours, hours)) throw new Error("设备回读的时段与提交不一致。");
      this._accept(result);
      this._message = "已保存，设备回读一致。";
    } catch {
      this._message = "保存回执未确认，正在重新读取壁挂炉…";
      this._render();
      try {
        const actual = await this._readAfterSaveError();
        const matched = sameScheduleHours(actual.hours, hours);
        const keepDraft = !matched && sameScheduleHours(actual.hours, this._baseline);
        this._accept(actual, keepDraft);
        this._error = !matched;
        this._message = matched
          ? "已保存，设备回读一致。"
          : `提交的时段未生效。设备当前保存：${this._format(actual.hours)}。`;
      } catch {
        this._needsReload = true;
        this._error = true;
        this._message = "暂时无法核对是否已保存。设备恢复后可点「重新读取」。";
      }
    } finally {
      this._busy = false;
      this._render();
    }
  }
}

// HA uses customElements to render cards and customCards to populate the picker.
// Keep existing entries when HA loads this module again under a new resource URL.
window.customCards = window.customCards || [];
for (const { element, ...card } of [
  {
    element: RinnaiOverviewCard,
    type: "rinnai-overview-card",
    name: "林内壁挂炉概览",
    description: "查看和调节生活热水、采暖设定，管理采暖和快速热水开关",
  },
  {
    element: RinnaiNativeScheduleCard,
    type: "rinnai-native-schedule-card",
    name: "林内原厂自定义1",
    description: "读取、编辑并确认壁挂炉原厂预约时段",
  },
  {
    element: RinnaiLocalPlanCard,
    type: "rinnai-local-plan-card",
    name: "林内 HA 本地周计划",
    description: "管理由 Home Assistant 执行的每周采暖时段，需先配置周计划辅助元素",
  },
]) {
  if (!customElements.get(card.type)) customElements.define(card.type, element);
  if (!window.customCards.some((entry) => entry?.type === card.type)) {
    window.customCards.push(card);
  }
}
