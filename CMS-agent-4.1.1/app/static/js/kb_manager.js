import {
  api, button, card, el, field, link, options, pageHeader, pager, prompt, status, table, toQuery,
} from "./api.js";

const NAMES = {equipment: "设备库", fault: "诊断知识库", maintenance: "维保建议库"};
const INTRO = {
  equipment: "维护设备模板、现场设备编码、测点及诊断先验参数。",
  fault: "维护可复核的故障机理、触发规则和证据清单。",
  maintenance: "维护分级响应、复核动作和设备族群维保指南。",
};
const LABELS = {
  template_id: "模板编号", raw_type: "CMS 类型", normalized_type: "标准类型", family: "设备族群",
  template_points: "模板测点数", enabled_default: "默认启用", sub_domain_tags: "子域标签", aliases: "别名",
  applicable_hypothesis_ids: "适用机理编码", key_missing_prior_fields: "关键待补先验", template_risk_flags: "模板风险标记",
  asset_id: "设备编码", asset_name: "设备名称", point_name: "测点名称", rated_rpm: "额定转速 (RPM)",
  blade_count: "叶轮叶片数", bearing_model: "轴承型号", location: "安装位置", notes: "备注",
  hypothesis_id: "机理编码", name_zh: "中文名称", category: "类别", applicable_families: "适用族群",
  trigger_rules: "触发规则", evidence_checklist: "证据核对项", required_supplements: "必补证项",
  field_inspection_actions: "现场排查动作", anti_false_positive_notes: "防误报说明", applicable_scope: "适用范围",
  excitation_and_path: "激励与传递路径", expected_signatures: "预期特征清单 (JSON)",
  competing_hypotheses: "竞争解释", discrimination_tests: "判别复核动作", priority_change_criteria: "优先级变更判据",
  maintenance_id: "维保规程编码", urgency_primary: "首要可能响应时效", urgency_secondary: "次要可能响应时效",
  urgency_watch: "跟踪观察响应时效", possibility_basis_guide: "可能性判据", online_inspection_actions: "在线复核动作",
  scheduled_maintenance_actions: "计划停机措施", spare_parts_and_tools: "备件与工具", acceptance_criteria: "验收判据",
  safety_and_redlines: "维保红线", covered_equipment_examples: "覆盖设备举例",
  key_focus_points: "关键关注点", routine_pm_interval: "预防性维保周期",
  v40_component_scopes: "V4.0 部件范围编码", v40_evidence_focus: "V4.0 证据核对重点",
  v40_prior_fields: "V4.0 必补先验", v40_scope_note: "V4.0 设备族群适用边界",
  component_role: "测点部件编码", motor_drive: "驱动方式", motor_poles: "电机极数",
  bearing_type: "轴承形式", bearing_bpfo_order: "厂家 BPFO 阶次", gear_teeth: "该轴齿数",
  decisive_test_card: "判别试验卡 (JSON)",
};
const PRIMARY_FIELDS = {
  profiles: ["template_id", "normalized_type", "family", "template_points", "enabled_default"],
  assets: ["asset_id", "asset_name", "point_name", "rated_rpm", "bearing_model"],
  hypotheses: ["hypothesis_id", "name_zh", "category", "trigger_rules"],
  entries: ["maintenance_id", "name_zh", "category", "urgency_primary"],
  family_guides: ["family", "key_focus_points", "routine_pm_interval"],
};

function previewImport(result) {
  return [
    el("div", {className: "note"}, `新增 ${result.added || 0} · 修改 ${result.updated || 0} · 删除 ${result.deleted || 0} · 相同 ${result.unchanged || 0}`),
    result.errors?.length ? table(["工作表", "行号", "校验信息"], result.errors.map(x => [x.sheet, x.row || "—", x.message])) : null,
  ];
}

const LONG = new Set([
  "notes", "anti_false_positive_notes", "applicable_scope", "excitation_and_path", "expected_signatures", "discrimination_tests",
  "priority_change_criteria", "safety_and_redlines", "possibility_basis_guide", "acceptance_criteria", "key_focus_points",
  "decisive_test_card", "v40_scope_note",
]);

function recordForm(data, item, onSave) {
  const values = {};
  const labels = data.fields.map(key => {
    const value = item?.[key];
    const isList = data.list_fields.includes(key);
    const props = {required: data.required.includes(key), readOnly: !!item && data.key === key};
    let control;
    if (key === "enabled_default") {
      control = options({true: "是", false: "否"}, value ? "true" : "false");
    } else if (key === "motor_drive") {
      control = options({unknown: "待核实", vfd: "变频", fixed: "定频"}, value, "留空");
    } else if (key === "bearing_type") {
      control = options({unknown: "待核实", rolling: "滚动轴承", fluid_film: "滑动轴承", none: "非轴承位置"}, value, "留空");
    } else if (LONG.has(key) || isList) {
      const shown = key === "decisive_test_card" ? (value && Object.keys(value).length ? JSON.stringify(value, null, 2) : "") :
        key === "expected_signatures" ? JSON.stringify(value || [], null, 2) : Array.isArray(value) ? value.join("\n") : value ?? "";
      control = el("textarea", {value: shown, ...props});
    } else {
      control = el("input", {type: ["template_id", "template_points", "rated_rpm", "blade_count", "motor_poles", "bearing_bpfo_order", "gear_teeth"].includes(key) ? "number" : "text",
        step: ["rated_rpm", "bearing_bpfo_order"].includes(key) ? "any" : "1", value: value ?? "", ...props});
    }
    values[key] = control;
    return field(LABELS[key] || key, control, key === "expected_signatures");
  });
  const form = el("form", {className: "stack"},
    el("div", {className: "grid"}, labels),
    el("div", {className: "actions end"}, button("保存记录", null, "primary", {type: "submit"})));
  const dialog = prompt(item ? "编辑知识库记录" : "新增知识库记录", form);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      await onSave(Object.fromEntries(Object.entries(values).map(([k, control]) => [k, control.value])));
      dialog.close(); status("记录已保存。");
    } catch (error) { status(error.message, true); } finally { submit.disabled = false; }
  });
}

export async function renderKB(container, kind) {
  const base = `/api/kb/${kind}`;
  const filters = {sub_type: "", family: "", q: "", page: 1};
  const query = el("input", {type: "search", placeholder: "名称、编号或字段内容"});
  const sub = el("select");
  const family = el("select");
  let current;
  let generation = 0;
  const content = el("div");
  let debounce;

  async function load(page = 1) {
    const request = ++generation;
    filters.page = page;
    filters.q = query.value.trim();
    const data = await api(`${base}/list?${toQuery(filters)}`);
    if (request !== generation) return;
    if (data.total && (page - 1) * data.size >= data.total) return load(page - 1);
    current = data;
    if (!filters.sub_type) filters.sub_type = data.sub_types[0].key;
    sub.replaceChildren(...data.sub_types.map(row => el("option", {value: row.key}, row.name)));
    sub.value = filters.sub_type;
    family.replaceChildren(el("option", {value: ""}, "全部族群"), ...data.families.map(name => el("option", {value: name}, name)));
    family.value = filters.family;
    family.disabled = kind === "maintenance" && filters.sub_type === "entries";
    const columns = PRIMARY_FIELDS[filters.sub_type] || data.fields.slice(0, 4);
    const rows = data.items.map(item => [
      ...columns.map(key => Array.isArray(item[key]) ? item[key].join("、") :
        typeof item[key] === "boolean" ? (item[key] ? "是" : "否") : (item[key] ?? "—")),
      el("div", {className: "actions"}, button("编辑", () => edit(item), "small"),
        button("删除", () => remove(item), "small danger")),
    ]);
    content.replaceChildren(table([...columns.map(key => LABELS[key] || key), "操作"], rows), pager(page, data.total, data.size, load));
  }

  function edit(item) {
    const subType = filters.sub_type;
    recordForm(current, item, async values => {
      await api(`${base}/item?${toQuery({sub_type: subType})}`, {method: item ? "PUT" : "POST", json: values});
      await load(filters.page);
    });
  }

  function remove(item) {
    const subType = filters.sub_type;
    const key = current.key;
    const dialog = prompt("删除知识库记录", [
      el("p", {}, `确认删除 ${item[key]}？若存在其他条目引用，系统会拦截删除。`),
      button("确认删除", async () => {
        await api(`${base}/item?${toQuery({sub_type: subType})}`, {method: "DELETE", json: {[key]: item[key]}});
        dialog.close(); await load(filters.page); status("记录已删除。");
      }, "danger"),
    ]);
  }

  const picker = el("input", {type: "file", accept: ".xlsx", hidden: true});
  picker.addEventListener("change", async () => {
    const file = picker.files[0];
    picker.value = "";
    if (!file) return;
    const body = () => { const data = new FormData(); data.append("file", file); return data; };
    try {
      const result = await api(`${base}/import?dry_run=true`, {method: "POST", body: body()});
      const dialog = prompt("批量导入预校验", [el("p", {}, file.name), ...previewImport(result),
        !result.errors.length && button("确认导入并备份旧库", async (_, btn) => {
          btn.disabled = true;
          try {
            const applied = await api(`${base}/import?${toQuery({dry_run: false, token: result.token})}`, {method: "POST", body: body()});
            if (!applied.applied) { prompt("导入未生效", previewImport(applied)); return; }
            dialog.close(); await load(); status("导入成功。");
          } finally { btn.disabled = false; }
        }, "primary")], true);
    } catch (error) { status(error.message, true); }
  });

  async function initialize() {
    const result = await api(`${base}/initialize?dry_run=true`, {method: "POST"});
    const dialog = prompt("从原工程台账初始化", [
      el("p", {}, "导入匹配到模板的现场设备。已有设备保留当前值，未知铭牌参数留空。"),
      ...previewImport(result),
      button("导入匹配的设备", async () => {
        const response = await api(`${base}/initialize?dry_run=false`, {method: "POST"});
        dialog.close();
        filters.sub_type = "assets";
        await load();
        status(`已初始化 ${response.added} 条现场设备。`);
      }, "primary", {disabled: !result.added}),
    ], true);
  }

  function rollback() {
    const dialog = prompt("回滚上一版本", [
      el("p", {}, "恢复该库最近一次变更之前的记录。"),
      button("确认回滚", async () => {
        await api(`${base}/rollback`, {method: "POST"});
        dialog.close(); await load(); status("上一版本已恢复。");
      }, "danger"),
    ]);
  }

  query.addEventListener("input", () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => load().catch(error => status(error.message, true)), 200);
  });
  sub.addEventListener("change", () => {
    filters.sub_type = sub.value; filters.family = "";
    load().catch(error => status(error.message, true));
  });
  family.addEventListener("change", () => {
    filters.family = family.value; load().catch(error => status(error.message, true));
  });

  container.replaceChildren(pageHeader(NAMES[kind], INTRO[kind]), card("记录管理",
    el("div", {className: "toolbar"}, field("搜索", query), field("记录类型", sub), field("设备族群", family),
      button("新增记录", () => edit(null), "primary")),
    el("div", {className: "actions", style: "margin-bottom:16px"},
      link("下载标准模板", `${base}/template`), link("全量导出", `${base}/export`),
      button("预校验并导入", () => picker.click()), button("回滚上一版本", rollback),
      kind === "equipment" && button("从工程台账初始化", initialize), picker),
    content));
  await load();
}
