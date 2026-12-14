"""离线工作台入口。所有 HTTP 请求仅通过本机回环地址。"""
from argparse import ArgumentParser
import logging
from logging.handlers import RotatingFileHandler
import os
import socket
import sys
import threading
import time
from urllib.parse import urlparse
import webbrowser
from zipfile import BadZipFile

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

from app import config
from app.api.case_routes import case_router
from app.api.diagnosis_routes import diagnosis_router
from app.api.extension_routes import extension_router
from app.api.kb_routes import kb_router
from app.services.case_repository import CaseRepository
from app.services.diagnosis_service import DiagnosisService, RevisionConflict
from app.services.kb_manager import KBManager
from engine_versions import CURRENT_ENGINE
from extensions.plugin_manager import PluginManager

LOGGER = logging.getLogger("cms-workbench")
SECURITY = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def create_app(exit_callback=None, data=None, sessions=None, design=None):
    config.initialize_paths()
    app = FastAPI(title="CMS-agent 故障诊断工作台", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    kb = KBManager(data, design)
    diagnosis = DiagnosisService(kb, sessions)
    cases = CaseRepository(kb.data / "case_assets")
    app.include_router(diagnosis_router(diagnosis))
    app.include_router(kb_router(kb))
    app.include_router(case_router(cases, diagnosis))
    app.include_router(extension_router(PluginManager(config.SOURCE_PATH / "extensions"), diagnosis))
    app.mount("/static", StaticFiles(directory=config.STATIC), name="static")

    @app.middleware("http")
    async def enforce_local_origin(req: Request, call_next):
        origin = req.headers.get("origin")
        site = req.headers.get("sec-fetch-site")
        host = req.headers.get("host")
        if req.url.path.startswith("/api/") and (
            site == "cross-site" or (origin and urlparse(origin).netloc != host)
        ):
            return JSONResponse({"detail": "请在工作台本地窗口执行此操作。"}, status_code=403)
        response = await call_next(req)
        for key, value in SECURITY.items():
            response.headers.setdefault(key, value)
        if req.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RevisionConflict)
    async def revision_error(req, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(FileNotFoundError)
    async def missing(req, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def validation(req, exc):
        issues = [{"field": ".".join(map(str, err["loc"])), "message": err["msg"].replace("Value error, ", "")}
                  for err in exc.errors()]
        return JSONResponse({"detail": "部分表单字段缺失或格式无效。", "issues": issues}, status_code=422)

    @app.exception_handler(ValueError)
    @app.exception_handler(BadZipFile)
    @app.exception_handler(InvalidFileException)
    @app.exception_handler(UnicodeError)
    async def invalid(req, exc):
        if isinstance(exc, (BadZipFile, InvalidFileException, UnicodeError)):
            detail = "文件格式或编码不正确。请检查文件是否损坏，以及 Excel 或 CSV 的保存格式。"
        else:
            detail = str(exc)
        return JSONResponse({"detail": detail}, status_code=400)

    @app.exception_handler(Exception)
    async def unexpected(req, exc):
        LOGGER.exception("本地操作失败：%s", req.url.path, exc_info=exc)
        return JSONResponse({"detail": "操作失败，详情见 reports/workbench.log。"}, status_code=500)

    @app.get("/")
    def home():
        return FileResponse(config.STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": CURRENT_ENGINE, "desktop": sys.platform == "win32", "can_exit": exit_callback is not None}

    @app.post("/api/shutdown")
    def shutdown():
        if exit_callback is None:
            return JSONResponse({"detail": "请从启动终端关闭工作台。"}, status_code=409)
        exit_callback()
        return {"stopped": True}

    return app


def configure_logging():
    config.initialize_paths()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(config.REPORTS / "workbench.log", maxBytes=3_000_000, backupCount=2, encoding="utf-8")],
    )


def has_webview2():
    if os.name != "nt":
        return False
    import winreg
    product = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    key = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{product}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for flag in (0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, key, 0, winreg.KEY_READ | flag) as handle:
                    version = winreg.QueryValueEx(handle, "pv")[0]
                    if version and version != "0.0.0.0":
                        return True
            except OSError:
                continue
    return False


def _notify_startup(message):
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "CMS-agent 工作台", 0x10)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)


def main(argv=None):
    parser = ArgumentParser(description=f"CMS-agent V{CURRENT_ENGINE} 故障诊断工作台")
    parser.add_argument("--browser", action="store_true", help="用本机默认浏览器打开")
    parser.add_argument("--serve-only", action="store_true", help="仅启动本地服务")
    parser.add_argument("--self-test", action="store_true", help="执行离线环境自检并记录结果")
    parser.add_argument("--port", type=int, default=0, help="回环端口（默认自动分配）")
    args = parser.parse_args(argv)
    configure_logging()
    if args.self_test:
        from app.services.self_test import run
        return run()
    server = None
    win = None

    def stop():
        if server is not None:
            server.should_exit = True
        if win is not None:
            try:
                win.destroy()
            except Exception:
                LOGGER.exception("退出桌面窗口失败")

    try:
        # 分配和使用同一个已绑定 socket，避免先搜索再绑定的端口竞争。
        with config.lock_workbench(), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", args.port))
            port = listener.getsockname()[1]
            url = f"http://127.0.0.1:{port}/"
            app = create_app(stop)
            uv_config = uvicorn.Config(app, log_config=None, access_log=False, loop="asyncio",
                                       http="h11", ws="none", proxy_headers=False)
            server = uvicorn.Server(uv_config)
            if args.serve_only:
                if sys.stdout is not None:
                    print(f"CMS-agent 诊断工作台 {url}", flush=True)
                server.run(sockets=[listener])
                return 0
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            for _ in range(250):
                if server.started or not thread.is_alive():
                    break
                time.sleep(.04)
            if not server.started:
                raise RuntimeError("本机诊断服务未能启动。")
            LOGGER.info("工作台地址 %s", url)
            if not args.browser and has_webview2():
                try:
                    import webview
                    from webview.platforms.winforms import is_chromium
                    if not is_chromium:
                        raise RuntimeError("当前系统未启用 WebView2 渲染器。")
                    webview.settings["ALLOW_DOWNLOADS"] = True
                    win = webview.create_window("CMS-agent · 故障诊断工作台", url, width=1470, height=920,
                                                min_size=(960, 680), background_color="#f0f4f8")
                    webview.start(gui="edgechromium")
                    server.should_exit = True
                except Exception:
                    win = None
                    LOGGER.exception("桌面窗口初始化失败，切换默认浏览器")
            if win is None and not server.should_exit:
                if not webbrowser.open(url):
                    _notify_startup(f"请在本机浏览器打开 {url}\n也可用页面右上角退出工作台。")
            try:
                while thread.is_alive():
                    thread.join(timeout=.5)
            except KeyboardInterrupt:
                server.should_exit = True
                thread.join(timeout=8)
        return 0
    except Exception as exc:
        LOGGER.exception("启动失败")
        notice = f"工作台启动失败：{exc}\n详情见 reports/workbench.log。"
        if args.serve_only and sys.stderr is not None:
            print(notice, file=sys.stderr)
        else:
            _notify_startup(notice)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
