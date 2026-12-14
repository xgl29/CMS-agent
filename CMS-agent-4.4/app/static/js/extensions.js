import {api, button, card, el, field, imageTile, link, options, pageHeader, table} from "./api.js";

const numeric = (value, digits = 3) => typeof value === "number" ? value.toFixed(digits) : "待补录";
const details = (label, ...children) => el("details", {className: "extension-details"}, el("summary", {}, label), ...children);
const grid = (...children) => el("div", {className: "extension-fields"}, ...children);

function readPath(root, path) {
  return path.split(".").reduce((value, segment) => value?.[segment], root);
}

function writePath(root, path, value) {
  const keys = path.split(".");
  const key = keys.pop();
  const parent = keys.reduce((item, segment, index) => {
    item[segment] ??= /^\d+$/.test(keys[index + 1] ?? key) ? [] : {};
    return item[segment];
  }, root);
  parent[key] = value;
}

function profileEditor(sections, profile, onChange) {
  function buildField(spec, row) {
    let control;
    const value = readPath(row, spec.key);
    if (spec.type === "select") {
      const choices = spec.choices ?? Object.fromEntries((readPath(profile, spec.choices_path) ?? [])
        .map(choice => [choice[spec.choice_key], choice.label ?? choice[spec.choice_key]]));
      control = options(choices, value);
    } else {
      const number = ["integer", "number"].includes(spec.type);
      control = el("input", {type: spec.type === "boolean" ? "checkbox" : number ? "number" : "text",
        value: value ?? "", checked: value === true, min: spec.min, max: spec.max,
        step: spec.type === "integer" ? "1" : number ? "any" : null});
    }
    control.addEventListener("input", () => {
      const value = control.type === "checkbox" ? control.checked :
        control.type === "number" ? (control.value === "" ? null : control.valueAsNumber) : control.value.trim();
      writePath(row, spec.key, value);
      onChange();
    });
    return field(spec.label, control);
  }
  return sections.map(section => {
    const content = section.path ? (readPath(profile, section.path) ?? []).map(row =>
      el("fieldset", {}, el("legend", {}, row[section.row_label] ?? section.label),
        grid(...section.fields.map(spec => buildField(spec, row))))) :
      grid(...section.fields.map(spec => buildField(spec, profile)));
    return el("section", {className: "extension-group"}, el("h3", {}, section.label), content);
  });
}

function kinematicsView(kinematics) {
  return table(["轴承", "FTF", "BPFO", "BPFI", "2×BSF", "几何依据"],
    Object.entries(kinematics).map(([id, row]) =>
      [row.label ?? id, ...["FTF", "BPFO", "BPFI", "2xBSF"].map(key => numeric(row.orders?.[key])), row.note ?? ""]));
}

function auditView(audit) {
  const rows = [
    ["采样率", audit.fs_hz == null ? "—" : `${audit.fs_hz} Hz`],
    ["采样时长", audit.duration_s == null ? "—" : `${audit.duration_s} 秒`],
    ["通道数", audit.channel_count ?? "—"],
    ["转数", audit.revolutions == null ? "—" : `${audit.revolutions} 转`],
  ];
  if (audit.min_revolutions_required != null) rows.push(["最低转数", `${audit.min_revolutions_required} 转`]);
  if (audit.missing_channels?.length) rows.push(["缺少", audit.missing_channels.join("、")]);
  if (audit.unknown_channels?.length) rows.push(["未映射", audit.unknown_channels.join("、")]);
  return el("div", {}, el("p", {className: audit.passed ? "extension-pass" : "extension-review"},
    audit.passed ? "R0 准入通过" : "R0 准入待复核"), table(["项目", "本次结果"], rows),
    (audit.warnings ?? []).map(note => el("p", {className: "muted"}, note)),
    !audit.passed && audit.reason && el("p", {}, audit.reason));
}

function hypothesesView(rows) {
  return table(["顺位", "候选机理", "目标部件", "分级", "依据"],
    rows.map((row, i) => [`#${row.rank ?? i + 1}`, row.name ?? row.id, row.target_bearing ?? "—",
      row.tier ?? "—", row.evidence ?? ""]));
}

function renderResult(result, manifest) {
  const nodes = [el("div", {className: "extension-outcome"}, el("div", {},
    el("strong", {}, result.risk_level), el("p", {}, result.summary)),
    link("下载 Word", result.word_url, "primary")), auditView(result.r0_audit)];
  if (result.per_bearing) nodes.push(link("下载证据 JSON", result.word_url.replace(/word$/, "records/evidence")));
  if (result.per_bearing) nodes.push(details("各支承证据与限制", el("pre", {}, JSON.stringify(result.per_bearing, null, 2))));
  if (Object.keys(result.kinematics).length) nodes.push(details("实际采用的轴承阶次", kinematicsView(result.kinematics)));
  if (result.wavefront_stats.wavefront_event_count != null) {
    const wavefront = result.wavefront_stats;
    nodes.push(el("p", {}, wavefront.coverage_note ??
      `波阵面同步事件 ${wavefront.wavefront_event_count} 次，掩码占比 ${wavefront.masked_sample_pct}%。`));
  }
  const regime = result.regime_assessment;
  if (regime.bin_status) {
    const state = {calibrated: "已取得同分箱历史基线", insufficient_history: "同分箱历史样本不足", power_unmeasured: "有功功率待补录"};
    nodes.push(details("转速与功率分箱", el("p", {}, state[regime.bin_status] ?? regime.bin_status),
      table(["主轴转速 (rpm)", "有功功率 (MW)", "同分箱样本数"],
        [[regime.rpm_bin, regime.power_bin_mw, regime.matched_history_count]])));
  }
  const charts = Object.entries(result.chart_urls ?? {});
  if (charts.length) {
    if (result.native_comparison?.chart_point) {
      nodes.push(el("p", {className: "muted"}, result.native_comparison.chart_point));
    }
    nodes.push(el("div", {className: "extension-charts"}, charts.map(([key, url]) => {
      const title = result.chart_labels?.[key] ?? manifest.chart_labels?.[key] ?? key;
      return el("figure", {}, imageTile(title, url), el("figcaption", {}, title));
    })));
  }
  if (result.hypotheses.length && result.mode_used !== "native_fallback") {
    nodes.push(el("h3", {}, "候选机理"), hypothesesView(result.hypotheses));
  }
  for (const stage of Object.values(result.maintenance_plan)) {
    if (stage?.label && stage.actions?.length) {
      nodes.push(details(stage.label, el("ul", {}, stage.actions.map(action => el("li", {}, action)))));
    }
  }
  const comparison = result.native_comparison;
  if (comparison) {
    const native = details(`V${comparison.engine_version} 原生引擎对照`, el("p", {}, comparison.summary),
      comparison.points.map(point => el("section", {className: "extension-group"},
        el("h3", {}, point.point_name), el("p", {}, point.risk_level), el("p", {className: "muted"}, point.windows),
        point.hypotheses.length ? hypothesesView(point.hypotheses) : el("p", {}, point.summary))));
    native.open = result.mode_used === "native_fallback";
    nodes.push(native);
  }
  return nodes;
}

export async function renderExtensions(mount) {
  const catalog = await api("/api/extensions?trial=true");
  mount.append(pageHeader("外挂设备诊断", "从设备预设载入参数，上传同窗多通道波形，查看专用诊断与原生对照。"));
  if (!catalog.length) {
    mount.append(card("扩展包", el("p", {}, "暂未发现可用扩展包。")));
    return;
  }
  const plugins = Object.fromEntries(catalog.map(({manifest}) => [manifest.plugin_id, manifest.display_name]));
  const selectPlugin = options(plugins, catalog[0].manifest.plugin_id);
  const selectPreset = el("select");
  const work = el("div");
  const result = el("div", {"aria-live": "polite"});
  mount.append(card("设备与预设", grid(field("扩展包", selectPlugin), field("设备预设", selectPreset))), work, result);
  let generation = 0;

  function configure() {
    const revision = ++generation;
    const {manifest, presets} = catalog.find(item => item.manifest.plugin_id === selectPlugin.value);
    const root = "/api/extensions/" + encodeURIComponent(manifest.plugin_id);
    const preset = presets.find(item => item.profile_id === selectPreset.value);
    const profile = structuredClone(preset?.config ?? {});
    const scope = el("div", {"aria-live": "polite"});
    let previewTimer, sequence = 0;
    function preview() {
      clearTimeout(previewTimer);
      const snapshot = ++sequence;
      previewTimer = setTimeout(async () => {
        try {
          const response = await api(root + "/preview", {method: "POST",
            json: {preset_id: preset?.profile_id, profile_override: profile}});
          if (snapshot === sequence && generation === revision && response.kinematics) {
            scope.replaceChildren(el("h3", {}, "理论阶次预览"), kinematicsView(response.kinematics));
          }
        } catch (error) {
          if (snapshot === sequence && generation === revision) scope.textContent = error.message;
        }
      }, 220);
    }
    const trial = profile.plugin_version === "1.1.0";
    const fields = trial ? [] : manifest.profile_editor ?? [];
    const contract = el("textarea", {rows: 18, style: "width:100%"});
    contract.value = JSON.stringify(profile, null, 2);
    contract.onchange = () => {
      try { Object.assign(profile, JSON.parse(contract.value)); preview(); }
      catch { scope.replaceChildren("配置 JSON 格式错误"); }
    };
    const editor = details("编辑轴承参数与通道拓扑", ...profileEditor(fields, profile, preview), scope);
    if (fields.length || trial) preview();
    const modeCards = el("div", {className: "extension-modes"}, (manifest.execution_modes ?? []).map((mode, index) =>
      el("label", {}, el("input", {type: "radio", name: "extension_mode", value: mode.mode, checked: index === 0}),
        el("span", {}, el("strong", {}, mode.label), el("small", {}, mode.description)))));
    const setup = manifest.input_contract ?? {};
    const scadaInputs = Object.fromEntries((setup.optional_scada_fields ?? []).map(key =>
      [key, el("input", {type: "number", step: "any"})]));
    const wave = el("input", {type: "file", accept: ".csv,.json,.cms"});
    const scadaFile = el("input", {type: "file", accept: ".json"});
    const rate = el("input", {type: "number", step: "any", min: "1"});
    const equipment = el("input", {type: "text", maxLength: 120});
    const message = el("p", {role: "status", className: "muted"});
    const actions = el("div", {className: "extension-actions"});
    async function run(action) {
      if (!wave.files.length) { message.textContent = "请选择多通道波形文件。"; return; }
      if (trial) {
        try { Object.assign(profile, JSON.parse(contract.value)); }
        catch { message.textContent = "请修正配置 JSON"; return; }
      }
      const form = new FormData();
      form.append("waveform", wave.files[0]);
      if (scadaFile.files.length) form.append("scada_file", scadaFile.files[0]);
      if (rate.value) form.append("fs_hz", rate.value);
      if (equipment.value.trim()) form.append("equipment_id", equipment.value.trim());
      if (preset) form.append("preset_id", preset.profile_id);
      form.append("profile_override", JSON.stringify(profile));
      form.append("mode", modeCards.querySelector(":checked")?.value ?? "extension_only");
      form.append("scada", JSON.stringify(Object.fromEntries(Object.entries(scadaInputs)
        .filter(([, input]) => input.value).map(([key, input]) => [key, input.valueAsNumber]))));
      message.textContent = action === "validate" ? "正在校验波形、转数和拓扑…" : "正在运行所选算法并生成报告…";
      for (const btn of actions.querySelectorAll("button")) btn.disabled = true;
      try {
        const data = await api(root + "/" + action, {method: "POST", body: form});
        if (generation === revision) {
          result.replaceChildren(action === "validate" ? card("输入校验", auditView(data)) :
            card("诊断结果", ...renderResult(data, manifest)));
          message.textContent = action === "validate" ? "输入校验完成。" : "诊断完成。";
        }
      } catch (error) {
        message.textContent = error.message;
      } finally {
        for (const btn of actions.querySelectorAll("button")) btn.disabled = false;
      }
    }
    actions.append(button("校验数据", () => run("validate")), button("运行诊断", () => run("diagnose"), "primary"));
    work.replaceChildren(...(trial ? [card("799LF 接线、校准与轴参考", el("p", {}, "请核实 chain_hz、calibration、sync 和 shaft_reference。用 JSON 或 CMS 文件提供脉冲索引。"), contract, scope)] : []), ...(fields.length ? [card("参数迁移", editor)] : []),
      card("算法与采集数据", modeCards,
        grid(field("设备编号（选填）", equipment), field("波形采样率 Hz（文件缺省时填写）", rate),
          field("多通道 CSV / JSON / CMS 波形", wave), field("SCADA JSON 文件（选填）", scadaFile)),
        el("p", {className: "muted"}, "CSV 可含 time_s / time_ms 和 rpm 列。通道列名须与预设映射一致，振动输入单位为 m/s²。"),
        ...(Object.keys(scadaInputs).length ? [details("录入 SCADA 工况", grid(...Object.entries(scadaInputs)
          .map(([key, input]) => field(setup.scada_labels?.[key] ?? key, input))))] : []),
        actions, message));
    result.replaceChildren();
  }

  function usePlugin() {
    const {manifest, presets} = catalog.find(item => item.manifest.plugin_id === selectPlugin.value);
    selectPreset.replaceChildren(...presets.map(preset => el("option", {value: preset.profile_id}, preset.display_name)));
    selectPreset.disabled = !presets.length;
    selectPreset.value = presets.find(preset => preset.path === manifest.default_preset)?.profile_id ?? presets[0]?.profile_id ?? "";
    configure();
  }
  selectPlugin.addEventListener("change", usePlugin);
  selectPreset.addEventListener("change", configure);
  usePlugin();
}
