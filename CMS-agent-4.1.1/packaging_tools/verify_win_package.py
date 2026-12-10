"""对 Windows 便携目录执行 PE 架构、附载归档、依赖文件静态验证。"""
from collections import Counter
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pefile
from PyInstaller.archive.readers import CArchiveReader

SYSTEM_DLLS = set("""
advapi32 bcrypt bcryptprimitives cabinet comctl32 crypt32 gdi32 iphlpapi kernel32 mscoree msi ntdll
ole32 oleaut32 propsys psapi rpcrt4 shell32 user32 version winmm ws2_32
""".split())


def verify(directory):
    root = Path(directory)
    executable = root / "CMS_Diagnosis_Workbench.exe"
    entry = pefile.PE(str(executable))
    assert entry.FILE_HEADER.Machine == 0x8664 and entry.OPTIONAL_HEADER.Subsystem == 2
    assert entry.verify_checksum()
    entry.close()
    embedded = CArchiveReader(str(executable))
    assert "pyi-contents-directory _internal" in embedded.options
    assert embedded.toc["launch_workbench"][-1] == "s" and embedded.toc["PYZ.pyz"][-1] == "z"
    assert embedded.open_embedded_archive("PYZ.pyz").toc == {}
    internal = root / "_internal"
    needed = [
        ".",
        "python312.dll", "sqlite3.dll", "vcruntime140.dll", "vcruntime140_1.dll",
        "app/static/index.html", "app/static/js/main.js", "src/fault_hypothesis_engine.py",
        "matplotlib/mpl-data", "docx/templates/default.docx", "webview/lib/runtimes/win-x64/native/WebView2Loader.dll",
        "fonts/NotoSansCJKsc-Regular.otf", "fonts/NotoSansCJKsc-Bold.otf",
    ]
    assert all((internal / file).exists() for file in needed)
    with ZipFile(internal / "base_library.zip") as base:
        assert base.testzip() is None and "encodings/__init__.pyc" in base.namelist()
    assert all((root / folder).is_dir() for folder in ("data", "templates", "reports"))
    names = {path.name.casefold() for path in internal.rglob("*")}
    systems = set()
    architectures = Counter()
    for path in root.rglob("*"):
        if path.suffix.casefold() not in {".dll", ".pyd", ".exe"}:
            continue
        binary = pefile.PE(str(path), fast_load=True)
        architecture = binary.FILE_HEADER.Machine
        architectures[f"0x{architecture:04x}"] += 1
        if path.suffix.casefold() == ".pyd":
            assert architecture == 0x8664, path
        binary.parse_data_directories(directories=[1, 13])
        for kind in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for lib in getattr(binary, kind, []):
                dll = lib.dll.decode("ascii").casefold()
                if dll not in names and not dll.startswith(("api-ms-win-", "ext-ms-", "api-ms-onecore-")):
                    assert dll.removesuffix(".dll") in SYSTEM_DLLS, (path, dll)
                    systems.add(dll)
        binary.close()
    return {
        "entry": executable.name, "format": "PE32+ AMD64 GUI", "runtime": "CPython 3.12 x64",
        "pe_sections_architecture_counts": dict(architectures),
        "system_dlls_referenced": sorted(systems),
        "checked": "static", "clean_windows_execution": "pending",
    }


if __name__ == "__main__":
    print(json.dumps(verify(sys.argv[1]), ensure_ascii=False, indent=2))
