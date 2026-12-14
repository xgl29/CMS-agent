import sys

# PyInstaller 的 Windows 便携启动器在载入应用前设置冻结路径。
if hasattr(sys, "_MEIPASS"):
    sys.frozen = True
    sys.dont_write_bytecode = True
    if sys.stdout is None or sys.stderr is None:
        import os
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")

from app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
