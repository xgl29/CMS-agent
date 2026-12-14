export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (val === null || val === undefined || val === false) continue;
    if (key.startsWith("on") && typeof val === "function") node.addEventListener(key.slice(2).toLowerCase(), val);
    else if (key === "className") node.className = val;
    else if (key in node && !key.startsWith("aria") && !key.startsWith("data")) node[key] = val;
    else node.setAttribute(key, val === true ? "" : val);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false) node.append(child);
  }
  return node;
}

export const modes = {
  FULL_TRIAXIAL: "温振＋完整三轴波形", PARTIAL_WAVEFORM: "温振＋部分波形",
  WAVEFORM_ONLY: "仅波形", TREND_ONLY: "仅温振趋势",
};
export const tiers = {PRIMARY_CANDIDATE: "首要可能", SECONDARY_CANDIDATE: "次要可能", WATCH_ITEM: "跟踪观察"};
export const reviewStates = {pending: "待现场补证", confirmed: "确认无误", amended: "人工修订后确认"};
export const maintenanceLabels = {online: "在线复核动作", shutdown: "计划停机维保措施", spares: "备件与工具", redlines: "防过度维修红线", retest: "同工况复测闭环"};
const fieldLabels = {
  template_id: "设备模板", asset_id: "设备编码", equipment_name: "设备名称", point_name: "测点名称",
  waveform_timestamp: "波形采集时间", rpm: "实测转速", rated_rpm: "额定转速", blades: "叶片数",
  headline_conclusion: "核心结论", reviewer: "复核人", reference_value: "速度参考线", capture_context_summary: "抓拍上下文",
};

export async function api(url, init = {}) {
  const request = {...init};
  if ("json" in request) {
    request.headers = {...request.headers, "Content-Type": "application/json"};
    request.body = JSON.stringify(request.json);
    delete request.json;
  }
  const response = await fetch(url, request);
  if (!response.ok) {
    let details;
    try { details = await response.json(); } catch { details = {}; }
    const issues = (details.issues || []).map(x => {
      const field = x.field.split(".").at(-1);
      return (fieldLabels[field] || field) + "：" + x.message;
    });
    throw new Error([typeof details.detail === "string" ? details.detail : "操作失败。", ...issues].join("\n"));
  }
  return response.headers.get("content-type")?.includes("application/json") ? response.json() : response;
}

export function toQuery(values) {
  return new URLSearchParams(Object.entries(values).filter(([, value]) => value !== "" && value !== null && value !== undefined)).toString();
}

let toastTimeout;
export function status(text, failure = false) {
  const toast = document.querySelector("#toast");
  toast.textContent = text;
  toast.classList.toggle("error", failure);
  toast.hidden = false;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => { toast.hidden = true; }, failure ? 8500 : 3600);
}

export function button(text, callback, variant = "", props = {}) {
  const btn = el("button", {type: "button", className: `button ${variant}`, ...props}, text);
  btn.addEventListener("click", async event => {
    if (!callback) return;
    try { await callback(event, btn); } catch (error) { status(error.message, true); }
  });
  return btn;
}

export function link(text, url, variant = "", download = true) {
  return el("a", {className: `button ${variant}`, href: url, ...(download ? {download: ""} : {})}, text);
}

export function field(label, control, full = false) {
  if (!control.hasAttribute("aria-label")) control.setAttribute("aria-label", label);
  return el("label", {className: `field ${full ? "full" : ""}`}, label, control);
}

export function options(items, selected, empty = null) {
  const select = el("select");
  if (empty !== null) select.append(el("option", {value: ""}, empty));
  for (const [key, label] of Object.entries(items)) select.append(el("option", {value: key}, label));
  select.value = String(selected ?? "");
  return select;
}

export function card(title, ...children) {
  return el("section", {className: "card"}, el("h2", {}, title), ...children);
}

export function pageHeader(title, intro) {
  return el("section", {className: "hero subhero"}, el("div", {}, el("h1", {}, title), el("p", {}, intro)));
}

export function prompt(title, content, wide = false) {
  const dialog = document.querySelector("#dialog");
  if (dialog.open) dialog.close();
  dialog.classList.toggle("wide", wide);
  dialog.replaceChildren(el("div", {className: "dialog-head"}, el("h2", {}, title),
    button("关闭", () => dialog.close(), "small")), el("div", {className: "dialog-body"}, content));
  dialog.setAttribute("aria-label", title);
  dialog.showModal();
  return dialog;
}

export function imageZoom(title, url) {
  const image = el("img", {src: url, alt: title});
  const zoom = el("input", {type: "range", min: "100", max: "280", value: "100", "aria-label": "图像缩放比例"});
  zoom.addEventListener("input", () => { image.style.width = `${zoom.value}%`; });
  prompt(title, [field("缩放", zoom), el("div", {className: "zoom-view"}, image), link("下载图片", url, "small")], true);
}

export function imageTile(title, url) {
  const thumbnail = el("button", {type: "button", className: "image-open", onClick: () => imageZoom(title, url), "aria-label": `放大${title}`},
    el("img", {src: url, alt: title, loading: "lazy"}));
  return thumbnail;
}

export function table(head, rows) {
  return el("div", {className: "table-wrap"}, el("table", {},
    el("thead", {}, el("tr", {}, head.map(h => el("th", {scope: "col"}, h)))),
    el("tbody", {}, rows.length ? rows.map(row => el("tr", {}, row.map(cell => el("td", {}, cell)))) :
      el("tr", {}, el("td", {colSpan: head.length}, "暂无记录")))));
}

export function pager(page, total, size, render) {
  return el("div", {className: "pager"}, el("span", {className: "muted"}, `共 ${total} 条 · 第 ${page} 页`),
    button("上一页", () => render(page - 1), "small", {disabled: page <= 1}),
    button("下一页", () => render(page + 1), "small", {disabled: page * size >= total}));
}

export async function saveResponse(response, fallback) {
  const disposition = response.headers.get("content-disposition");
  const encoded = disposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  const filename = encoded ? decodeURIComponent(encoded) : fallback;
  const url = URL.createObjectURL(await response.blob());
  const anchor = el("a", {href: url, download: filename});
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
