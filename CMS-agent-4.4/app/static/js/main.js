import {api, button, el, prompt, status} from "./api.js";
import {renderWorkbench} from "./workbench.js";
import {renderKB} from "./kb_manager.js";
import {renderCases} from "./case_library.js";
import {renderExtensions} from "./extensions.js";

const mount = document.querySelector("#main");
const nav = [...document.querySelectorAll("nav a")];
let generation = 0;
async function navigate() {
  const current = ++generation;
  const [route, params = ""] = location.hash.slice(1).split("?");
  const page = nav.some(a => a.dataset.page === route) ? route : "workbench";
  for (const link of nav) {
    if (link.dataset.page === page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const staging = el("div");
  mount.replaceChildren(staging);
  try {
    if (page === "workbench") await renderWorkbench(staging);
    else if (page === "extensions") await renderExtensions(staging);
    else if (page === "cases") await renderCases(staging, new URLSearchParams(params).get("case"));
    else await renderKB(staging, page);
  } catch (error) {
    if (generation === current) status(error.message, true);
  }
}
window.addEventListener("hashchange", navigate);
navigate();

api("/api/health").then(health => {
  const quit = document.querySelector("#quit");
  quit.hidden = !health.can_exit;
  quit.addEventListener("click", () => {
    const dialog = prompt("退出工作台", [el("p", {}, "如正在编辑草稿，请先保存本次修改。"),
      button("退出工作台", async () => {
        await api("/api/shutdown", {method: "POST"});
        dialog.close();
        mount.replaceChildren(el("section", {className: "card"}, el("h2", {}, "工作台已退出"), el("p", {}, "可以关闭此窗口。")));
      }, "primary")]);
  });
}).catch(error => status(error.message, true));
