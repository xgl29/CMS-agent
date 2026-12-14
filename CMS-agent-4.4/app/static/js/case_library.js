import {
  api, button, card, el, field, imageTile, link, modes, options, pageHeader, pager, prompt, reviewStates,
  saveResponse, status, table, tiers, toQuery,
} from "./api.js";

const PATH_NAMES = {
  asset_id: "设备编码", equipment_name: "设备名称", point_name: "测点", capture_context_summary: "抓拍上下文",
  headline_conclusion: "核心结论", bearing_screening_verdict: "盲轴承筛查结论", charts: "子图配置",
  candidates: "候选机理", maintenance: "维保建议", supplement_checklist: "待补证",
  online: "在线复核", shutdown: "停机维保", spares: "备件与工具", redlines: "维保红线",
  review: "复核签注", reviewer: "复核人", status: "复核状态", notes: "备注",
  included: "纳入最终报告", title: "标题", note: "批注",
};

function showValue(value) {
  if (value === undefined || value === null || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) {
    if (value.length && typeof value[0] === "object" && "hypothesis_name_zh" in value[0]) {
      return value.map((c, i) => `${i + 1}. ${c.hypothesis_name_zh} · ${tiers[c.tier] || c.tier} · ${c.mechanism_support_level || ""}\n${c.measured_evidence?.join("\n") ?? ""}\n${c.mechanism_record?.physical_mechanism ?? ""}`).join("\n\n");
    }
    return value.map(showValue).join("\n");
  }
  if (typeof value === "object") return JSON.stringify(value, null, 2);
  return reviewStates[value] ?? value;
}

function exportCases(ids, format) {
  return api("/api/cases/export", {method: "POST", json: {case_ids: ids, format}})
    .then(response => saveResponse(response, `故障案例库.${format}`));
}

export async function renderCases(container, preopen) {
  const base = "/api/cases";
  const selected = new Set();
  const search = el("input", {type: "search", placeholder: "案例、设备、测点、标签"});
  const asset = el("input", {placeholder: "设备编号"});
  const template = options({}, "", "全部设备类型");
  const hypothesis = options({}, "", "全部故障机理");
  const mode = options(modes, "", "全部输入模式");
  const classic = options({true: "经典案例", false: "普通案例"}, "", "全部标记");
  const from = el("input", {type: "date"});
  const to = el("input", {type: "date"});
  const filterForm = el("form", {className: "toolbar"},
    field("关键词", search), field("设备编号", asset), field("设备类型", template), field("首位候选机理", hypothesis),
    field("输入模式", mode), field("经典标记", classic), field("开始日期", from), field("结束日期", to),
    button("筛选", null, "primary", {type: "submit"}));
  const stats = el("div", {className: "stats"});
  const rows = el("div");
  let page = 1;
  let request = 0;
  const exportBar = el("div", {className: "actions", style: "margin:0 0 15px"},
    button("导出台账 Excel", () => exportCases([...selected], "xlsx")),
    button("导出单案例 ZIP", () => exportCases([...selected], "zip")),
    button("导出数据集 JSONL", () => exportCases([...selected], "jsonl")));
  const selectedCount = el("span", {className: "help", role: "status"}, "已选 0 条");
  exportBar.append(selectedCount);

  function setSelected(id, value) {
    if (value) selected.add(id); else selected.delete(id);
    selectedCount.textContent = `已选 ${selected.size} 条`;
  }

  async function detail(identifier) {
    const result = await api(`${base}/${identifier}`);
    const item = result.item;
    const gallery = el("div", {className: "gallery"}, result.images.map((url, i) => imageTile(`归档诊断图第 ${i + 1} 页`, url)));
    const diff = result.edit_diff.map(change => el("section", {className: "stack"},
      el("strong", {}, `${change.path.map(k => PATH_NAMES[k] || k).join(" / ")} · ${change.op}`),
      el("div", {className: "diff"}, el("div", {}, showValue(change.before)), el("div", {}, showValue(change.after)))));
    const textDiff = el("div", {className: "stack"}, el("h3", {}, "算法初判与人工定稿"),
      el("div", {className: "diff"}, el("div", {}, "算法初判"), el("div", {}, "人工定稿")),
      ...(diff.length ? diff : [el("p", {className: "muted"}, "两份记录内容一致。")]));
    const actions = el("div", {className: "actions"}, link("下载 Word", result.word, "primary"),
      result.evidence_json && link("下载结构化诊断证据", result.evidence_json),
      button("下载完整资产 ZIP", () => exportCases([identifier], "zip")),
      ...result.raw_inputs.map(obj => link(obj.name, obj.url, "small")));
    const title = el("input", {value: item.title, maxLength: 180});
    const tags = el("input", {value: item.tags.join("，")});
    const flag = el("input", {type: "checkbox", checked: item.is_classic});
    const dialog = prompt(item.title, [
      el("p", {className: "note"}, `${item.asset_id || "无设备编码"} · ${item.equipment_name} · ${item.point_name} · ${modes[item.input_mode]} · ${reviewStates[item.review_status]}`),
      actions, gallery, textDiff,
      el("div", {className: "grid"}, field("案例标题", title), field("标签", tags), el("label", {className: "check"}, flag, "经典案例")),
      el("div", {className: "actions"},
        button("保存案例信息", async () => {
          if (!title.value.trim()) throw new Error("案例标题不能为空。");
          await api(`${base}/${identifier}`, {method: "PUT", json: {title: title.value, tags: tags.value.split(/[,，、]/), is_classic: flag.checked}});
          dialog.close(); await load(page); status("案例信息已更新。");
        }),
        button("删除案例", () => {
          const confirms = prompt("删除故障案例", [
            el("p", {}, `删除“${item.title}”及其归档副本？此操作无法撤销。`),
            button("确认删除", async () => {
              await api(`${base}/${identifier}`, {method: "DELETE"});
              setSelected(identifier, false); confirms.close(); await load(page); status("案例已删除。");
            }, "danger")]);
        }, "danger")),
    ], true);
  }

  async function load(next = 1) {
    const version = ++request;
    page = next;
    const query = toQuery({
      q: search.value.trim(), asset_id: asset.value.trim(), template_id: template.value, primary_hypothesis_id: hypothesis.value,
      input_mode: mode.value, is_classic: classic.value, from_date: from.value, to_date: to.value, page: next,
    });
    const data = await api(`${base}?${query}`);
    if (version !== request) return;
    if (data.total && (next - 1) * data.size >= data.total) return load(next - 1);
    stats.replaceChildren(...[["案例总数", data.stats.total], ["经典案例", data.stats.classic], ["覆盖设备类型", data.stats.equipment_types]]
      .map(([label, count]) => el("div", {className: "stat"}, el("span", {}, label), el("strong", {}, count))));
    const entries = data.items.map(item => {
      const tick = el("input", {type: "checkbox", checked: selected.has(item.case_id),
        "aria-label": `选择${item.title}`, onChange: () => setSelected(item.case_id, tick.checked)});
      return [
        tick, el("strong", {}, item.title, item.is_classic && " ★"), [item.asset_id, item.equipment_name].filter(Boolean).join(" · "),
        modes[item.input_mode] || item.input_mode, item.primary_hypothesis_name || "—", item.reviewer,
        item.confirmed_at.replace("T", " ").slice(0, 16), item.tags.join("、"),
        button("查看详情", () => detail(item.case_id), "small"),
      ];
    });
    rows.replaceChildren(table(["选择", "案例标题", "设备", "输入模式", "首位候选机理", "复核人", "确认时间", "标签", "操作"], entries),
      pager(next, data.total, data.size, load));
  }
  filterForm.addEventListener("submit", event => { event.preventDefault(); load().catch(error => status(error.message, true)); });
  container.replaceChildren(pageHeader("故障案例库", "按设备、工况和候选机理查找已归档的诊断记录。"), stats,
    card("案例检索", filterForm, exportBar, rows));
  const [equipment, fault] = await Promise.all([api("/api/kb/equipment/list?size=500"), api("/api/kb/fault/list?size=500")]);
  for (const item of equipment.items) template.append(el("option", {value: item.template_id}, item.normalized_type));
  for (const item of fault.items) hypothesis.append(el("option", {value: item.hypothesis_id}, item.name_zh));
  await load();
  if (preopen && /^[a-f0-9]{32}$/.test(preopen)) await detail(preopen);
}
