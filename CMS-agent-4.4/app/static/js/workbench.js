import {
  api, button, card, el, field, imageTile, link, maintenanceLabels, modes, options, prompt, reviewStates, status, table, tiers,
} from "./api.js";
import {evidenceCard} from "./v40_panel.js";

const CHANNELS = {trend: "温振趋势 Excel", V: "V 轴 · 垂直 CSV", A: "A 轴 · 轴向 CSV", H: "H 轴 · 水平 CSV"};
const DEMO = {trend: "演示_温振趋势.xlsx", V: "demo_26837Hz_V.csv", A: "demo_26837Hz_A.csv", H: "demo_26837Hz_H.csv"};
const HOTFAN_DEMO = {trend: "演示_热风机温振趋势.xlsx", V: "demo_hotfan_26641Hz-V.csv", A: "demo_hotfan_26641Hz-A.csv", H: "demo_hotfan_26641Hz-H.csv"};
const COMPONENTS = {unspecified: "按测点名称提示", motor: "电机轴与轴承座", bearing: "轴承座", coupling: "联轴器两侧",
  drive_input: "主机或传动输入端", drive_output: "主机或传动输出端", gear: "齿轮箱或啮合侧", belt: "皮带传动端",
  fluid: "叶轮／泵风机侧", screw: "螺杆转子侧", recip: "往复机构", structure: "机座或固定结构"};
const COLORS = {V: "#286ab4", A: "#aa591c", H: "#147a68"};
const summaryText = {
  FULL_TRIAXIAL: "运行趋势哨兵、三轴频谱、方向比和联合证据核验。",
  PARTIAL_WAVEFORM: "保留温振哨兵和实测波形。R6 三轴方向比为未测。",
  WAVEFORM_ONLY: "执行实测波形频谱与扫查，趋势哨兵、温振象限未测。",
  TREND_ONLY: "根据温振趋势筛查风险与候选机理。频谱与盲轴承未测。",
};
const EMPTY_STOP = {stop_mode: "unknown", stop_source: "", stop_axis: "", stop_limit: null};
const FORM = {...EMPTY_STOP};
const files = {};
let shaftXY = null;
const enabled = Object.fromEntries(Object.keys(CHANNELS).map(key => [key, true]));
let session = null;
let final = null;
let step = "input";
let catalog = [];
let lastCheck = null;
let precheckVersion = 0;
let analysisPending = false;
let precheckTimer;
let chosenKey = "";

const input = (value = "", props = {}) => el("input", {type: "text", value, ...props});
const area = (value = "", props = {}) => el("textarea", {value, ...props});

function sketch(canvas, values, color, background = false) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const {width: w, height: h} = canvas;
  ctx.clearRect(0, 0, w, h);
  const xStart = background ? 20 : 2;
  const yy = background ? [h * .30, h * .53, h * .76] : [h * .50];
  if (background) {
    ctx.beginPath();
    for (let x = 20; x < w; x += 35) { ctx.moveTo(x, 12); ctx.lineTo(x, h - 12); }
    for (const y of yy) { ctx.moveTo(20, y); ctx.lineTo(w - 18, y); }
    ctx.strokeStyle = "#b8d7f0"; ctx.lineWidth = 1; ctx.stroke();
  }
  for (let series = 0; series < yy.length; series++) {
    const data = background ? Array.from({length: 220}, (_, i) =>
      (.38 + .60 * Math.exp(-((i - (110 + series * 14)) ** 2) / 400)) * Math.sin(i * (.24 + series * .06)) +
      .27 * Math.sin(i * .77 + series)) : values;
    if (!data?.length) continue;
    const max = Math.max(.001, ...data.map(n => Math.abs(n ?? 0)));
    ctx.beginPath();
    data.forEach((v, i) => {
      const x = xStart + i * (w - xStart * 2) / Math.max(data.length - 1, 1);
      const y = yy[series] - (v ?? 0) * (background ? h * .086 : h * .42) / max;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = background ? Object.values(COLORS)[series] : color;
    ctx.lineWidth = background ? 2 : 1.5; ctx.stroke();
  }
}

function inputMode() {
  const trend = enabled.trend && files.trend;
  const size = "VAH".split("").filter(key => enabled[key] && files[key]).length;
  return trend ? size === 3 ? "FULL_TRIAXIAL" : size ? "PARTIAL_WAVEFORM" : "TREND_ONLY" : size ? "WAVEFORM_ONLY" : "";
}

function uploadForm() {
  const form = new FormData();
  for (const key of Object.keys(CHANNELS)) if (enabled[key] && files[key]) form.append(key, files[key], files[key].name);
  if (shaftXY) form.append("shaft_xy",shaftXY,shaftXY.name);
  return form;
}

function fillFromChoice(value) {
  if (!value) return;
  Object.assign(FORM, EMPTY_STOP, {
    template_id: value.template_id, asset_id: value.asset_id ?? "", equipment_name: value.asset_name ?? "",
    point_name: value.point_name ?? "", rated_rpm: value.rated_rpm ?? null, rpm: null,
    blades: value.blade_count ?? null, bearing_model: value.bearing_model ?? "",
    component_role: value.component_role || "unspecified", motor_drive: value.motor_drive || "unknown",
    drive_type: value.drive_type || null,
    motor_poles: value.motor_poles || null, bearing_type: value.bearing_type || "unknown",
    bearing_bpfo_order: value.bearing_bpfo_order || null, gear_teeth: value.gear_teeth || null,
    axes_synchronous: false, vfd_output_hz: null, bearing_elements: null, rolling_diameter_mm: null,
    pitch_diameter_mm: null, bearing_contact_angle_deg: null, slot_count: null, observed_trend_axis: "",
    observed_trough_mm_s: null, observed_peak_mm_s: null, waveform_timestamp: "",
    chain_rpm: null, chain_teeth: null, chain_links: null, chain_grinding: false, recip_baseline_confirmed: false,
  });
}

function syncForm(form) {
  for (const control of form.querySelectorAll("[name]")) {
    if (!(control.name in FORM)) continue;
    if (control.type === "checkbox") control.checked = FORM[control.name];
    else control.value = FORM[control.name] ?? "";
  }
}

function deviceChoice(form) {
  const search = input("", {placeholder: "输入设备编码、设备名或模板名", "aria-label": "搜索设备"});
  const select = el("select", {"aria-label": "选择设备或模板"});
  const keyOf = row => row.kind === "asset" ? `asset-${row.asset_id}` : `template-${row.template_id}`;
  function show() {
    const query = search.value.trim().toLocaleLowerCase();
    const rows = catalog.filter(x => [x.asset_id, x.asset_name, x.template_name, x.template_id, ...(x.aliases || [])].some(v => String(v ?? "").toLocaleLowerCase().includes(query)));
    select.replaceChildren(el("option", {value: ""}, rows.length ? "从匹配记录中选择" : "没有匹配设备"));
    for (const row of rows) select.append(el("option", {value: keyOf(row)},
      row.kind === "asset" ? `${row.asset_id} · ${row.asset_name}（${row.template_name}）` : `模板 ${row.template_id} · ${row.template_name}`));
    select.value = chosenKey;
  }
  search.addEventListener("input", show);
  select.addEventListener("change", () => {
    const choice = catalog.find(row => keyOf(row) === select.value);
    if (choice) { chosenKey = select.value; fillFromChoice(choice); syncForm(form); }
  });
  catalog.length && show();
  return {search, select, show};
}

function reportGallery(output) {
  return el("div", {className: "gallery"}, output.images.map((url, i) =>
    el("div", {className: "output-card"}, imageTile(`诊断大图第 ${i + 1} 页`, url),
      link(`下载第 ${i + 1} 页 PNG`, url, "small"))));
}

function go(container, next) {
  step = next;
  renderWorkbench(container);
  container.scrollIntoView({block: "start"});
}

function steps(container) {
  return el("div", {className: "steps", "aria-label": "诊断流程"}, [
    ["input", "数据与参数", true], ["draft", "编辑与复核", !!session], ["output", "定稿与归档", !!final],
  ].map(([key, title, allowed], i) => el("button", {type: "button", className: step === key ? "active" : "",
    disabled: !allowed, onClick: () => go(container, key), "aria-current": step === key ? "step" : null},
  el("span", {className: "step-index"}, `${i + 1}`), title)));
}

async function resumeDialog(container) {
  const items = await api("/api/diagnosis/sessions");
  const dialog = prompt("最近诊断会话", items.length ? items.map(item =>
    el("div", {className: "actions"}, el("span", {className: "muted"}, item.created_at.replace("T", " ").slice(0, 16)),
      el("strong", {}, item.equipment_name), el("span", {}, modes[item.input_mode]),
      button("继续", async () => {
        session = await api(`/api/diagnosis/${item.session_id}`);
        final = session.final ?? null;
        dialog.close(); go(container, final ? "output" : "draft");
      }, "small"))) : el("p", {className: "muted"}, "暂无已分析的会话。"));
}

function hero(container, loadDemo) {
  const wave = el("canvas", {className: "hero-chart", width: 495, height: 142, "aria-label": "三轴振动信号示意", role: "img"});
  sketch(wave, [], "", true);
  return el("section", {className: "hero"}, el("div", {}, el("h1", {}, "旋转设备故障诊断"),
    el("p", {}, "导入温振趋势或波形，复核诊断草稿后生成正式报告。"),
    el("div", {className: "hero-actions"},
      loadDemo && button("载入热风机演示", (event, btn) => loadDemo(event, btn, "hotfan"), "primary"),
      loadDemo && button("载入循环水泵演示", (event, btn) => loadDemo(event, btn, "pump")),
      button("最近会话", () => resumeDialog(container)))), wave);
}

function localField(name, title, props = {}) {
  const control = input(FORM[name] ?? "", {name, ...props});
  control.addEventListener("input", () => {
    FORM[name] = control.type === "number" ? (control.value ? Number(control.value) : null) : control.value;
  });
  return field(title, control);
}

function localSelect(name, title, labels, initial = "", empty = null) {
  const control = options(labels, FORM[name] ?? initial, empty);
  control.name = name;
  control.addEventListener("change", () => { FORM[name] = control.value; });
  return field(title, control);
}

function localCheck(name, text, defaultValue = false) {
  const control = el("input", {type: "checkbox", name, checked: FORM[name] ?? defaultValue});
  control.addEventListener("change", () => { FORM[name] = control.checked; });
  return el("label", {className: "check"}, control, text);
}

async function renderInput(container) {
  const form = el("form", {className: "card"});
  const resetStop = () => { Object.assign(FORM, EMPTY_STOP); syncForm(form); };
  form.addEventListener("change", event => {
    if (event.target.name === "stop_mode") {
      Object.assign(FORM, {stop_source:"", stop_limit:null, stop_axis:""});
      syncForm(form);
    }
    if (["asset_id","point_name","waveform_timestamp","equipment_name"].includes(event.target.name)) resetStop();
  });
  const device = deviceChoice(form);
  const coverage = el("p", {className: "mode-display"});
  const modeNote = el("p", {className: "subtext"});
  const feedback = el("div", {role: "status", hidden: true});
  const channels = {};
  const run = button("执行诊断分析", null, "primary", {type: "submit"});
  function paint() {
    const mode = inputMode();
    coverage.textContent = modes[mode] || "等待导入数据";
    modeNote.textContent = summaryText[mode] || "可组合温振趋势和任意 V / A / H 轴波形。";
    run.disabled = !mode || analysisPending || lastCheck?.blocked;
    for (const [key, {box, target, info, preview, switcher, remove}] of Object.entries(channels)) {
      switcher.checked = enabled[key];
      box.classList.toggle("off", !enabled[key]);
      target.disabled = !enabled[key];
      remove.hidden = !files[key] || !enabled[key];
      target.textContent = files[key]?.name || "拖入文件，或点击选择";
      const channel = lastCheck?.channels?.[key];
      const details = [];
      if (files[key]) details.push(`${(files[key].size / 1024).toFixed(1)} KB`);
      if (enabled[key] && channel?.samples) details.push(`${channel.samples.toLocaleString("zh-CN")} 点`);
      if (enabled[key] && channel?.sample_rate) details.push(`${channel.sample_rate} Hz · ${channel.unit}`);
      if (enabled[key] && channel?.start) details.push(`${channel.start.slice(0, 16)} 至 ${channel.end.slice(0, 16)}`);
      info.textContent = details.join(" · ");
      preview.hidden = !(enabled[key] && channel?.preview?.length);
      if (!preview.hidden) sketch(preview, channel.preview, COLORS[key]);
    }
    const issues = lastCheck?.issues ?? [];
    feedback.hidden = !issues.length;
    feedback.className = `note ${lastCheck?.blocked ? "error" : "warn"}`;
    feedback.replaceChildren(...(issues.length ? [el("strong", {}, lastCheck?.duplicate_channels_detected ?
      "发现疑似同源波形，三轴方向比已停用" : "数据预检"), el("ul", {}, issues.map(issue => el("li", {}, issue)))] : []));
  }
  function check() {
    const id = ++precheckVersion;
    clearTimeout(precheckTimer);
    lastCheck = null;
    paint();
    if (!inputMode()) return;
    precheckTimer = setTimeout(async () => {
      try {
        const response = await api("/api/diagnosis/precheck", {method: "POST", body: uploadForm()});
        if (precheckVersion === id) { lastCheck = response; paint(); }
      } catch (error) {
        if (precheckVersion === id) { lastCheck = {blocked: true, issues: [error.message]}; paint(); }
      }
    }, 170);
  }
  const uploadGrid = el("div", {className: "upload-grid"});
  for (const [key, title] of Object.entries(CHANNELS)) {
    const id = `enable-${key}`;
    const switcher = el("input", {type: "checkbox", id, checked: enabled[key],
      onChange: () => { enabled[key] = switcher.checked; resetStop(); check(); }});
    const picker = el("input", {type: "file", hidden: true, accept: key === "trend" ? ".xlsx,.xls" : ".csv"});
    const target = button("选择文件", () => picker.click(), "", {"aria-label": `选择${title}`});
    target.className = "drop-target";
    const updated = file => {
      if (!file) return;
      files[key] = file; resetStop(); check();
    };
    picker.addEventListener("change", () => { updated(picker.files[0]); picker.value = ""; });
    const remove = button("移除", () => { delete files[key]; resetStop(); check(); }, "small", {hidden: true});
    remove.classList.add("quiet");
    const info = el("p", {className: "file-meta"});
    const preview = el("canvas", {className: "drop-preview", width: 390, height: 32, hidden: true, "aria-hidden": "true"});
    const box = el("div", {className: "drop", "data-channel": key},
      el("div", {className: "drop-head"}, switcher, el("label", {htmlFor: id}, title), remove), picker, target, info, preview);
    box.addEventListener("dragover", event => { event.preventDefault(); if (enabled[key]) box.classList.add("drag"); });
    box.addEventListener("dragleave", () => box.classList.remove("drag"));
    box.addEventListener("drop", event => { event.preventDefault(); box.classList.remove("drag"); if (enabled[key]) updated(event.dataTransfer.files[0]); });
    channels[key] = {box, target, info, preview, switcher, remove};
    uploadGrid.append(box);
  }

  const stop = el("details", {}, el("summary", {}, "现场保护与停机条件"),
    el("div", {className:"grid two"},
      localSelect("stop_mode", "本次现场核实结果", {
        unknown:"未提供已核实的停机依据", trip:"已确认本机保护跳停",
        field_stop:"现场已确认本机达到规程停机条件", single_window:"已确认本机规程适用本次工况，单窗达到限值即停机"
      }, "unknown"),
      localField("stop_source","保护事件或规程条款及本次工况核对记录",{maxLength:180}),
      localSelect("stop_axis", "规程规定的测量方向", {V:"V 垂直",A:"A 轴向",H:"H 水平"},"","按需选择"),
      localField("stop_limit","单窗停机值（10–1000 Hz 全窗速度 RMS，mm/s）",{type:"number",min:0,step:"any"})),
    el("p",{className:"help"},"若规程包含延时、多测点投票或特定加载条件，请以现场保护系统核验结果为准。"));
  const advanced = el("details", {}, el("summary", {}, "高级先验参数与参考线"),
    el("div", {className: "grid three"},
      localField("waveform_timestamp", "可信波形采集时间（北京时间）", {type: "datetime-local", step: 1}),
      localField("rpm", "实测转速 (RPM)", {type: "number", min: 1, step: "any"}),
      localField("rated_rpm", "设备额定转速 (RPM)", {type: "number", min: 1, step: "any"}),
      localField("blades", "叶轮叶片数 Z", {type: "number", min: 1, step: 1}),
      localField("bearing_model", "轴承型号", {maxLength: 180}),
      localField("reference_value", "参考线 (mm/s)", {type: "number", min: .01, step: "any", placeholder: "默认 2.8"}),
      localField("reference_source", "参考线来源", {placeholder: "如现场基线或标准条款"}),
      localField("reference_machine", "参考线适用机组"),
      localField("reference_condition", "参考线适用测量条件"),
      localCheck("include_layer2", "启用 Layer2 盲轴承筛查", true),
      localCheck("site_calibrated", "采用现场标定参考线")));
  const newPriors = el("details", {}, el("summary", {}, "传动、轴承与历史工况"),
    el("div", {className: "grid three"},
      localSelect("engine_version", "诊断版本", {"4.3": "V4.3", "4.4": "V4.4 试验", "4.2.1": "V4.2.1 对照", "4.2": "V4.2 对照", "4.1": "V4.1 对照", "3.6": "V3.6 对照"}, "4.3"),
      localSelect("component_role", "当前测点部件", COMPONENTS, "unspecified"),
      localSelect("motor_drive", "电机驱动方式", {unknown: "待核实", vfd: "变频", fixed: "定频"}, "unknown"),
      localSelect("drive_type", "本机传动型式", {"": "按设备台账", unknown: "待核实", direct: "直联", belt: "皮带",
        gear: "齿轮", magnetic: "磁力耦合", hydraulic: "液力", chain: "链传动"}, ""),
      localField("motor_poles", "电机极数", {type: "number", min: 2, step: 2, max: 48}),
      localField("vfd_output_hz", "同窗 VFD 输出电频 (Hz)", {type: "number", min: .01, step: "any"}),
      localField("mains_hz", "供电工频 (Hz)", {type: "number", min: 40, max: 70, step: "any", placeholder: "50"}),
      localSelect("bearing_type", "测点轴承形式", {unknown: "待核实", rolling: "滚动轴承", fluid_film: "滑动轴承", none: "非轴承位置"}, "unknown"),
      localField("bearing_bpfo_order", "厂家 BPFO 阶次", {type: "number", min: .01, step: "any"}),
      localField("bearing_elements", "滚动体个数", {type: "number", min: 3, step: 1}),
      localField("rolling_diameter_mm", "滚动体直径 (mm)", {type: "number", min: .01, step: "any"}),
      localField("pitch_diameter_mm", "轴承节圆直径 (mm)", {type: "number", min: .01, step: "any"}),
      localField("bearing_contact_angle_deg", "轴承接触角 (°)", {type: "number", min: 0, max: 90, step: "any"}),
      localField("gear_teeth", "该轴齿数", {type: "number", min: 1, step: 1}),
      localField("slot_count", "实际相关槽数", {type: "number", min: 1, step: 1}),
      localCheck("axes_synchronous", "已确认 H/V 同步且轴向有效"),
      localSelect("observed_trend_axis", "历史峰谷轴向", {A: "A 轴", H: "H 轴", V: "V 轴"}, "", "有需要时录入"),
      localField("observed_trough_mm_s", "历史谷值 (mm/s)", {type: "number", min: .01, step: "any"}),
      localField("observed_peak_mm_s", "历史峰值 (mm/s)", {type: "number", min: .01, step: "any"})));
  newPriors.append(el("details", {}, el("summary", {}, "链传动与往复基线"),
    el("div", {className: "grid three"},
      localField("chain_rpm", "链轮轴实测转速 (r/min)", {type: "number", min: .01, step: "any"}),
      localField("chain_teeth", "该链轮齿数", {type: "number", min: 2, step: 1}),
      localField("chain_links", "整链链节数", {type: "number", min: 2, step: 1}),
      localCheck("chain_grinding", "确认波形采集于链传动稳定负荷阶段"),
      localCheck("recip_baseline_confirmed", "确认往复事件相对同工况基线新增"))));
  const xyInput=el("input",{type:"file",accept:".csv"});
  xyInput.addEventListener("change",()=>{shaftXY=xyInput.files[0] ?? null;check();});
  const xySummary=el("span",{className:"help"},shaftXY?.name ?? "");
  newPriors.append(field("可选：同步正交轴位移 CSV（time_s、x_um、y_um）",xyInput),xySummary);
  xyInput.addEventListener("change",()=>{xySummary.textContent=shaftXY?.name ?? "";});
  newPriors.append(button("清除位移文件",()=>{shaftXY=null;xyInput.value="";xySummary.textContent="";check();},"small"));
  form.append(
    el("div", {className: "card-head"}, el("h2", {}, "数据与参数")),
    el("div", {className: "form-group"}, el("h3", {}, "选择设备或模板"),
      el("div", {className: "grid"}, field("模糊搜索", device.search), field("匹配设备", device.select)),
      el("div", {className: "grid three"}, localField("asset_id", "设备编码", {maxLength: 180}),
        localField("equipment_name", "设备名称", {maxLength: 180}), localField("point_name", "测点名称", {maxLength: 180}))),
    el("div", {className: "form-group"}, el("h3", {}, "输入通道"), uploadGrid, feedback),
    stop, advanced, newPriors, el("div", {className: "actions end"}, run));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (analysisPending || lastCheck?.blocked) return;
    if (!FORM.template_id) { status("请先在匹配设备中选择设备或模板。", true); device.search.focus(); return; }
    const payload = uploadForm();
    const cleaned = Object.fromEntries(Object.entries(FORM).filter(([, value]) => value !== null && value !== ""));
    payload.append("params", JSON.stringify(cleaned));
    analysisPending = true; run.textContent = "正在分析并绘制预览…"; paint();
    try {
      session = await api("/api/diagnosis/analyze", {method: "POST", body: payload});
      final = null;
      go(container, "draft");
    } catch (error) {
      status(error.message, true);
    } finally { analysisPending = false; run.textContent = "执行诊断分析"; paint(); }
  });

  async function loadDemo(_, btn, scenario) {
    btn.disabled = true;
    try {
      shaftXY=null;xyInput.value="";xySummary.textContent="";
      const isFan = scenario === "hotfan";
      const chosenFiles = isFan ? HOTFAN_DEMO : DEMO;
      const loaded = await Promise.all(Object.entries(chosenFiles).map(async ([channel, name]) => {
        const response = await api(`/api/diagnosis/demo/${channel}?scenario=${scenario}`);
        return [channel, new File([await response.blob()], name)];
      }));
      for (const [channel, value] of loaded) { files[channel] = value; enabled[channel] = true; }
      const template = isFan ? 72 : 1;
      chosenKey = `template-${template}`;
      fillFromChoice({template_id: template, asset_id: isFan ? "DEMO-FAN-01" : "DEMO-PUMP-01",
        asset_name: isFan ? "合成热风机电机" : "演示循环水泵", point_name: "电机负载端",
        component_role: "motor", motor_drive: isFan ? "vfd" : "unknown"});
  Object.assign(FORM, {engine_version: "4.3", axes_synchronous: isFan, include_layer2: true,
        waveform_timestamp: isFan ? "2026-11-27T09:00:00" : "2026-11-27T15:49:28",
        observed_trend_axis: isFan ? "A" : ""});
      device.show(); syncForm(form); check();
      status(isFan ? "已载入合成热风机数据。分析后可查看时频、包络、竞争机理与补采提示。" :
        "已载入合成循环水泵数据。可取消通道勾选测试不同输入模式。");
    } finally { btn.disabled = false; }
  }

  container.replaceChildren(hero(container, loadDemo), steps(container), el("div", {className: "layout"},
    form, el("aside", {className: "stack"},
      el("section", {className: "card blue"}, el("h2", {}, "本次覆盖"), coverage, modeNote),
      el("section", {className: "card warm"}, el("h2", {}, "上传须知"),
        el("ul", {className: "checklist"}, el("li", {}, "同一测点的波形按实际 V / A / H 方向放入对应通道。"),
          el("li", {}, "核对采集时间与先验参数，额定转速仅在台账中留存。"),
          el("li", {}, "文件和报告保存在本机，可在确认后归档。"))))));
  paint();
  catalog = await api("/api/kb/equipment/choices");
  device.show();
}

function liveField(label, target, name, multiline = false, max = 180, full = false) {
  const factory = multiline ? area : input;
  return field(label, factory(target[name] ?? "", {maxLength: max, onInput: event => { target[name] = event.target.value; }}), full);
}

function listEditor(title, values, addCaption = "新增条目") {
  const block = el("div", {className: "list-editor"});
  function paint() {
    block.replaceChildren(el("h3", {}, title), ...values.map((text, i) => el("div", {className: "row-edit"},
      area(text, {"aria-label": `${title} 第 ${i + 1} 条`, maxLength: 4000, onInput: e => { values[i] = e.target.value; }}),
      button("删除", () => { values.splice(i, 1); paint(); }, "small"))),
      button(addCaption, () => { values.push(""); paint(); block.querySelector("textarea:last-of-type")?.focus(); }, "small"));
  }
  paint();
  return block;
}

function mechanismList(draft) {
  const list = el("div");
  function paint() {
    list.replaceChildren(...draft.candidates.map((candidate, i) => {
      const rank = el("select", {"aria-label": "候选可能性等级"});
      for (const [key, label] of Object.entries(tiers)) rank.append(el("option", {value: key}, label));
      rank.value = candidate.tier;
      rank.addEventListener("change", () => { candidate.tier = rank.value; });
      const move = offset => {
        [draft.candidates[i], draft.candidates[i + offset]] = [draft.candidates[i + offset], draft.candidates[i]];
        paint();
      };
      return el("div", {className: "candidate"}, el("div", {className: "card-head"},
        el("strong", {}, `顺位 ${i + 1}${candidate.hypothesis_id ? " · " + candidate.hypothesis_id : ""}`),
        el("div", {className: "actions"}, button("上移", () => move(-1), "small", {disabled: i === 0}),
          button("下移", () => move(1), "small", {disabled: i === draft.candidates.length - 1}),
          button("删除候选", () => { draft.candidates.splice(i, 1); paint(); }, "small danger"))),
        el("div", {className: "grid"}, liveField("机理名称", candidate, "hypothesis_name_zh"), field("可能性等级", rank),
          liveField("机理描述与传递路径", candidate.mechanism_record, "physical_mechanism", true, 4000, true)),
        listEditor("证据说明", candidate.measured_evidence, "新增证据"));
    }), button("新增人工判定机理", add, "small"));
  }
  async function add() {
    const {items} = await api("/api/kb/fault/list?size=500");
    const chooser = options(Object.fromEntries(items.map(item => [item.hypothesis_id, item.name_zh])), "", "自定义机理");
    const name = input("", {maxLength: 180});
    const text = area("", {maxLength: 4000});
    chooser.addEventListener("change", () => {
      const selected = items.find(row => row.hypothesis_id === chooser.value);
      name.value = selected?.name_zh ?? "";
      text.value = selected?.excitation_and_path ?? "";
    });
    const dialog = prompt("新增人工判定机理", [field("诊断知识库", chooser), field("机理名称", name), field("机理描述", text),
      button("添加", () => {
        if (!name.value.trim()) throw new Error("请填写机理名称。");
        const selected = items.find(row => row.hypothesis_id === chooser.value);
        draft.candidates.push({hypothesis_id: chooser.value, hypothesis_name_zh: name.value.trim(), tier: "WATCH_ITEM",
          mechanism_support_level: "人工判定", measured_evidence: [],
          mechanism_record: {physical_mechanism: text.value, applicable_scope: selected?.applicable_scope ?? "",
            discrimination_criteria: selected?.discrimination_tests ?? "", competing_explanations: selected?.competing_hypotheses ?? [],
            priority_change_criteria: selected?.priority_change_criteria ?? ""}});
        dialog.close(); paint();
      }, "primary")]);
  }
  paint();
  return list;
}

function renderDraft(container) {
  const draft = session.draft;
  draft.maintenance.retest ??= [];
  const graphOptions = el("div", {className: "chart-grid"}, Object.entries(session.panels).map(([key, url]) => {
    const option = draft.charts[key];
    const evidence = session.chart_review?.[key];
    return el("div", {className: "chart-tile"}, imageTile(option.title, url),
      evidence && el("div", {className: "stack", style: "overflow-x:auto"},
        el("p", {}, evidence.reading),
        table(evidence.headers, evidence.rows)),
      el("label", {className: "check"}, el("input", {type: "checkbox", checked: option.included,
        onChange: event => { option.included = event.target.checked; }}), "纳入最终报告"),
      liveField("子图标题", option, "title", false, 110), liveField("工程批注", option, "note", true, 1600));
  }));
  const decision = session.operating_decision;
  const review = options(reviewStates, draft.review.status);
    draft.report_mode ??= ["4.2", "4.2.1", "4.3", "4.4"].includes(session.engine_version) ? "executive" : "full_audit";
  const reportMode = options({executive: "管理摘要", full_audit: "完整归档"}, draft.report_mode);
  reportMode.addEventListener("change", () => { draft.report_mode = reportMode.value; });
  review.addEventListener("change", () => { draft.review.status = review.value; });
  const control = el("div", {className: "reviewbar"},
    el("span", {className: "subtext"}, `草稿版本 ${session.revision}`),
    el("div", {className: "actions"},
      button("保存草稿", async (_, btn) => {
        btn.disabled = true;
        try {
          const updated = await api(`/api/diagnosis/${session.session_id}/draft?revision=${session.revision}`, {method: "PUT", json: draft});
          if (final?.revision !== updated.revision) final = null;
          session = updated; renderDraft(container); status("草稿已保存。");
        } finally { btn.disabled = false; }
      }),
      button("确认并生成正式大图与 Word", async (_, btn) => {
        if (!draft.review.reviewer.trim()) throw new Error("请填写复核人后定稿。");
        btn.disabled = true; btn.textContent = "正在生成正式报告…";
        try {
          final = await api(`/api/diagnosis/${session.session_id}/finalize`, {method: "POST", json: {revision: session.revision, draft}});
          session.revision = final.revision;
          session.draft = final.draft;
          go(container, "output");
        } finally { btn.disabled = false; btn.textContent = "确认并生成正式大图与 Word"; }
      }, "primary")));
  container.replaceChildren(hero(container), steps(container), el("div", {className: "stack"},
    decision && card("现场处置建议", el("div", {className:"stack"},
      el("strong", {}, decision.status + "　|　严重程度：" + decision.severity),
      el("p",{},decision.action),el("small",{},decision.trip_basis),el("small",{},decision.basis))),
    card("基础信息与工况摘要",
      el("div", {className: "note"}, el("strong", {}, `V${session.engine_version ?? "3.6"} · ${modes[session.input_mode]}`), session.degraded_capabilities.length ?
        el("ul", {}, session.degraded_capabilities.map(item => el("li", {}, item))) : null),
      el("div", {className: "grid three", style: "margin-top:14px"}, liveField("设备编码", draft, "asset_id"),
        liveField("设备展示名", draft, "equipment_name"), liveField("测点名称", draft, "point_name"),
        liveField("抓拍上下文", draft, "capture_context_summary", true, 4000, true))),
    evidenceCard(session),
    card("工程图表预览与配置", graphOptions),
    card("诊断结论与候选机理", el("div", {className: "stack"},
      liveField("核心结论", draft, "headline_conclusion", true, 4000),
      session.input_mode !== "TREND_ONLY" && liveField("盲轴承筛查结论", draft, "bearing_screening_verdict", true, 4000),
      mechanismList(draft))),
    card("分级维保建议与待补证",
      el("div", {className: "grid"}, Object.entries(maintenanceLabels).map(([key, label]) => listEditor(label, draft.maintenance[key])),
        el("div", {className: "full"}, listEditor("待补证清单", draft.supplement_checklist)))),
    card("人工复核签注", el("div", {className: "grid"}, liveField("复核人", draft.review, "reviewer", false, 100),
      field("复核状态", review), field("报告模式", reportMode),
      liveField("复核备注", draft.review, "notes", true, 4000, true))),
    control));
}

async function renderOutput(container) {
  const output = final;
  const health = await api("/api/health");
  const archive = () => {
    const title = input(`${output.draft.equipment_name} · ${output.draft.point_name}`, {maxLength: 180});
    const tags = input("", {placeholder: "输入标签，以逗号分隔"});
    const reviewer = input(output.draft.review.reviewer, {maxLength: 100});
    const classic = el("input", {type: "checkbox"});
    const modal = prompt("归档至故障案例库", [
      field("案例标题", title), field("标签", tags), field("复核人", reviewer),
      el("label", {className: "check"}, classic, "标记为经典案例"),
      button("确认归档", async (_, btn) => {
        btn.disabled = true;
        try {
          const item = await api("/api/cases", {method: "POST", json: {
            session_id: output.session_id, revision: output.revision, title: title.value,
            tags: tags.value.split(/[,，、]/), reviewer: reviewer.value, is_classic: classic.checked,
          }});
          modal.close(); status("案例已归档。"); location.hash = `cases?case=${item.case_id}`;
        } finally { btn.disabled = false; }
      }, "primary")]);
  };
  container.replaceChildren(hero(container), steps(container), el("div", {className: "stack"},
    card("正式诊断报告", el("div", {className: "stack"},
      el("p", {className: "note"}, `复核人 ${output.draft.review.reviewer} · ${reviewStates[output.draft.review.status]} · ${output.confirmed_at.replace("T", " ").slice(0, 19)}`),
      el("div", {className: "actions"}, link("下载可编辑 Word", output.word, "primary"),
        output.evidence_json && link("下载结构化证据 JSON", output.evidence_json),
        health.desktop && button("打开输出文件夹", () => api(`/api/diagnosis/${output.session_id}/open-output?revision=${output.revision}`, {method: "POST"})),
        button("归档至故障案例库", archive)),
      el("p", {className: "help path"}, output.output_path))),
    card("诊断大图预览", reportGallery(output))));
}

export async function renderWorkbench(container) {
  if (step === "draft" && session) return renderDraft(container);
  if (step === "output" && final) return renderOutput(container);
  return renderInput(container);
}
