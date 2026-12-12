"""用浏览器执行断网验收，仅接受本机服务请求。

安装 playwright 后可用已有 Chromium（CMS_TEST_CHROMIUM）或 Playwright 安装的 Chromium。
工作台依赖位于另一环境时，通过 CMS_TEST_PYTHON 指定该环境的解释器。
"""
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def verify(page, workdir):
    page.get_by_role("button", name="载入热风机演示").click()
    expect(page.get_by_text("温振＋完整三轴波形", exact=True)).to_be_visible(timeout=12000)
    page.get_by_role("button", name="执行诊断分析").click()
    expect(page.get_by_role("heading", name="V4.2.1 诊断证据")).to_be_visible(timeout=30000)
    expect(page.get_by_text("轨道 B", exact=True).first).to_be_visible()
    expect(page.get_by_text("保留轴承与 4 极 2fL 的竞争解释")).to_be_visible()
    expect(page.get_by_role("button", name="放大H–V 同步壳体速度轨迹")).to_be_visible()
    expect(page.get_by_text("已在连续稳态段重算精细谱", exact=False).first).to_be_attached()
    expect(page.get_by_text("逐轴包络解调谐波",exact=True)).to_be_attached()
    expect(page.get_by_role("button",name="放大低频速度与高频包络阶次谱")).to_be_visible()
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="下载结构化证据 JSON").click()
    assert downloaded.value.suggested_filename == "evidence_v40.json"
    page.get_by_label("核心结论", exact=True).fill("V4 热风机人工定稿")
    page.get_by_label("复核人", exact=True).fill("离线验收工程师")
    expect(page.get_by_label("报告模式", exact=True)).to_have_value("executive")
    plot_card = page.locator(".chart-tile").filter(has=page.get_by_role("button", name="放大中频主峰、边带与跨带关联"))
    expect(page.get_by_role("heading", name="现场处置建议")).to_be_visible()
    expect(plot_card.get_by_role("columnheader", name="距主峰 Hz")).to_be_visible()
    plot_card.get_by_label("工程批注", exact=True).fill("658 Hz 中频图由现场复核")
    page.get_by_role("button", name="确认并生成正式大图与 Word").click()
    expect(page.get_by_role("heading", name="正式诊断报告")).to_be_visible(timeout=45000)
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="下载可编辑 Word").click()
    from zipfile import ZipFile
    with ZipFile(downloaded.value.path()) as archive:
        content = archive.read("word/document.xml").decode("utf-8")
    assert all(text in content for text in ("V4 热风机人工定稿", "658 Hz 中频图由现场复核", "三轴定量速览", "候选机理与证据"))
    page.locator(".steps").get_by_role("button", name=re.compile("数据与参数")).click()
    summaries = [
        ("温振＋完整三轴波形", []), ("仅波形", ["trend", "A", "H"]), ("仅温振趋势", ["V", "A", "H"]),
    ]
    for index, (mode, turn_off) in enumerate(summaries, 1):
        if index > 1:
            page.locator(".steps").get_by_role("button", name=re.compile("数据与参数")).click()
        page.get_by_role("button", name="载入循环水泵演示").click()
        expect(page.get_by_text("温振＋完整三轴波形", exact=True)).to_be_visible(timeout=12000)
        for channel in turn_off:
            page.locator(f"#enable-{channel}").uncheck()
        expect(page.get_by_text(mode, exact=True)).to_be_visible()
        page.get_by_role("button", name="执行诊断分析").click()
        expect(page.get_by_text("工程图表预览与配置", exact=True)).to_be_visible(timeout=30000)
        page.get_by_label("核心结论", exact=True).fill(f"浏览器复核定稿 {index}")
        page.get_by_label("复核人", exact=True).fill("浏览器验收工程师")
        page.get_by_label("复核状态", exact=True).select_option("amended")
        if index == 1:
            page.get_by_label("报告模式", exact=True).select_option("full_audit")
        page.get_by_label("复核备注", exact=True).fill("浏览器填写的复核记录")
        page.get_by_label("子图标题", exact=True).first.fill("现场确认子图")
        page.get_by_label("工程批注", exact=True).first.fill("浏览器确认图注")
        if page.get_by_label("纳入最终报告", exact=True).count() > 1:
            page.get_by_label("纳入最终报告", exact=True).nth(1).uncheck()
        if page.get_by_role("button", name="上移", exact=True).count() > 1:
            page.get_by_role("button", name="上移", exact=True).nth(1).click()
        online = page.locator(".list-editor").filter(has=page.get_by_role("heading", name="在线复核动作", exact=True))
        online.get_by_role("button", name="新增条目").click()
        online.locator("textarea").last.fill("浏览器填写维保建议")
        page.get_by_role("button", name="确认并生成正式大图与 Word").click()
        expect(page.get_by_role("heading", name="正式诊断报告")).to_be_visible(timeout=30000)
        with page.expect_download() as downloaded:
            page.get_by_role("link", name="下载可编辑 Word").click()
        assert downloaded.value.suggested_filename.endswith(".docx")
        if index == 1:
            with ZipFile(downloaded.value.path()) as archive:
                assert "波形指标与规则证据" in archive.read("word/document.xml").decode("utf-8")
        page.get_by_role("button", name="归档至故障案例库").click()
        page.get_by_label("案例标题").fill(f"浏览器验收案例 {index}")
        page.get_by_role("button", name="确认归档").click()
        expect(page.get_by_role("heading", name="算法初判与人工定稿")).to_be_visible(timeout=15000)
        expect(page.get_by_text(f"浏览器复核定稿 {index}", exact=True)).to_be_visible()
        page.get_by_role("button", name="关闭", exact=True).click()
        page.get_by_role("link", name="诊断工作台", exact=True).click()
    for title in ("设备库", "诊断知识库", "维保建议库"):
        page.get_by_role("link", name=title, exact=True).click()
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        with page.expect_download() as download:
            page.get_by_role("link", name="下载标准模板").click()
        assert download.value.suggested_filename.endswith(".xlsx")
        with page.expect_download() as exported:
            page.get_by_role("link", name="全量导出").click()
        assert exported.value.suggested_filename.endswith(".xlsx")
        file = workdir / f"{title}.xlsx"
        exported.value.save_as(file)
        page.locator("input[type=file]").set_input_files(file)
        expect(page.get_by_role("heading", name="批量导入预校验")).to_be_visible()
        page.get_by_role("button", name="确认导入并备份旧库").click()
        expect(page.get_by_role("heading", name="批量导入预校验")).not_to_be_visible()
    page.get_by_role("link", name="故障案例库", exact=True).click()
    page.get_by_label("关键词").fill("浏览器验收案例")
    page.get_by_role("button", name="筛选", exact=True).click()
    expect(page.get_by_role("button", name="查看详情").last).to_be_visible()


def main():
    with tempfile.TemporaryDirectory(prefix="cms-workbench-browser-") as directory:
        folder = Path(directory)
        shutil.copytree(ROOT / "data", folder / "data", ignore=shutil.ignore_patterns(".*", "case_assets", "kb_backups"))
        (folder / "design").mkdir()
        for file in (ROOT / "design").glob("*.xlsx"):
            shutil.copy2(file, folder / "design")
        process = subprocess.Popen(
            [os.getenv("CMS_TEST_PYTHON", sys.executable), str(ROOT / "launch_workbench.py"), "--serve-only"],
            cwd=ROOT, env={**os.environ, "CMS_WORKBENCH_HOME": str(folder)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        with process:
            try:
                line = process.stdout.readline()
                if "http://127.0.0.1:" not in line:
                    raise RuntimeError(f"Unable to start local server: {line} {process.stderr.read()}")
                home = line.split()[-1]
                attempted_external = []
                errors = []
                with sync_playwright() as pw:
                    chromium = os.getenv("CMS_TEST_CHROMIUM")
                    args = ["--disable-background-networking", "--no-proxy-server"]
                    if chromium:
                        args += ["--no-zygote", "--single-process", "--use-gl=angle", "--use-angle=swiftshader", "--in-process-gpu"]
                    browser = pw.chromium.launch(executable_path=chromium, headless=True, args=args)
                    ctx = browser.new_context(viewport={"width": 1366, "height": 930}, accept_downloads=True)
                    def offline(route):
                        if route.request.url.startswith(home):
                            route.continue_()
                        else:
                            attempted_external.append(route.request.url)
                            route.abort()
                    ctx.route("**/*", offline)
                    page = ctx.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(home)
                    expect(page.get_by_role("heading", name="旋转设备故障诊断")).to_be_visible()
                    if os.getenv("CMS_TEST_SCREENSHOT"):
                        page.screenshot(path=os.environ["CMS_TEST_SCREENSHOT"], full_page=True)
                    verify(page, folder)
                    assert not errors, errors
                    assert not attempted_external, attempted_external
                    browser.close()
            finally:
                process.terminate()
                process.wait(timeout=15)
    print("离线浏览器验收通过：热风机 V4.2.1 证据和 JSON、两种报告模式、三种输入编辑定稿、案例归档、三大知识库导入。")


if __name__ == "__main__":
    main()
