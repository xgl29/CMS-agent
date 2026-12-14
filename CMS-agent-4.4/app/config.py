"""只读资源与便携目录的路径约定。"""
from contextlib import contextmanager
from pathlib import Path
import os
import sys

FROZEN = getattr(sys, "frozen", False)
SOURCE = Path(__file__).resolve().parents[1]
BUNDLE = Path(getattr(sys, "_MEIPASS", SOURCE))
HOME = Path(os.environ["CMS_WORKBENCH_HOME"]).resolve() if "CMS_WORKBENCH_HOME" in os.environ else (
    Path(sys.executable).resolve().parent if FROZEN else SOURCE
)
DATA = HOME / "data"
REPORTS = HOME / "reports"
TEMPLATES = HOME / "templates"
DESIGN = HOME / "design"
STATIC = BUNDLE / "app" / "static"
SESSIONS = REPORTS / "sessions"
SOURCE_PATH = BUNDLE / "src"
if str(SOURCE_PATH) not in sys.path:
    sys.path.insert(0, str(SOURCE_PATH))
os.environ.setdefault("MPLCONFIGDIR", str(DATA / ".matplotlib"))
FONT_DIR = BUNDLE / "fonts" if FROZEN else SOURCE / "assets" / "fonts"
if FONT_DIR.is_dir():
    os.environ.setdefault("CMS_FONT_DIR", str(FONT_DIR))



def initialize_paths():
    for path in (DATA, REPORTS, TEMPLATES, SESSIONS):
        path.mkdir(parents=True, exist_ok=True)

@contextmanager
def lock_workbench():
    """同一工作目录只由一个主进程修改。"""
    with (DATA / ".workbench.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("此目录已有工作台正在运行，请使用已打开的窗口。") from exc
        yield
