"""从 Windows x64 CPython 运行时及 Windows 轮子组装 PyInstaller 目录包。

此入口用于没有原生 Windows 构建机的环境。依赖由官方的 Windows wheel 提供，
Windows PyInstaller 选项、归档结构与随包的 Windows 原生构建入口均可审查。
"""
import argparse
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

import pefile
from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.archive.writers import CArchiveWriter, ZlibArchiveWriter

from runtime_data import ROOT, copy_data

BUILD_ONLY = {"altgraph", "pefile", "pyinstaller_hooks_contrib", "pywin32_ctypes", "setuptools"}
EXE = "CMS_Diagnosis_Workbench.exe"


def copy_code(source, destination):
    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def install_wheel(wheel, directory):
    with ZipFile(wheel) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue
            path = Path(member.filename)
            if path.parts[0].endswith(".data"):
                if path.parts[1] not in {"purelib", "platlib"}:
                    continue
                path = Path(*path.parts[2:])
            destination = directory / path
            if not destination.resolve().is_relative_to(directory.resolve()):
                raise ValueError(f"Invalid wheel path: {path}")
            destination.parent.mkdir(exist_ok=True, parents=True)
            blob = archive.read(member)
            if destination.exists() and destination.read_bytes() != blob:
                raise ValueError(f"Duplicate wheel content: {destination}")
            destination.write_bytes(blob)


def assemble(runtime, wheels, output, license_file):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use CPython 3.12 for the 3.12 Windows archive.")
    output.mkdir(parents=True, exist_ok=False)
    internal = output / "_internal"
    internal.mkdir()
    with ZipFile(runtime) as archive:
        for name in archive.namelist():
            if name.endswith((".dll", ".pyd")):
                (internal / name).write_bytes(archive.read(name))
        (internal / "base_library.zip").write_bytes(archive.read("python312.zip"))
        (internal / "Python_License.txt").write_bytes(archive.read("LICENSE.txt"))

    bootloader = None
    for wheel in sorted(wheels.glob("*.whl")):
        name = wheel.name.split("-")[0]
        if name == "pyinstaller":
            with ZipFile(wheel) as archive:
                bootloader = archive.read("PyInstaller/bootloader/Windows-64bit-intel/runw.exe")
        elif name not in BUILD_ONLY:
            install_wheel(wheel, internal)
    if bootloader is None:
        raise ValueError("A PyInstaller Windows x64 wheel is required.")
    shutil.copy2(license_file, internal / "PyInstaller_Bootloader_License.txt")
    copy_code(ROOT / "app", internal / "app")
    copy_code(ROOT / "src", internal / "src")
    copy_code(ROOT / "assets" / "fonts", internal / "fonts")
    copy_data(output)
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        pyz = temp / "PYZ.pyz"
        pkg = temp / "on-dir.pkg"
        ZlibArchiveWriter(str(pyz), [])
        CArchiveWriter(str(pkg), [
            ("pyi-contents-directory _internal", "", False, "o"),
            ("launch_workbench", str(ROOT / "launch_workbench.py"), True, "s"),
            ("PYZ.pyz", str(pyz), False, "z"),
        ], "python312.dll")
        path = output / EXE
        path.write_bytes(bootloader + pkg.read_bytes())
        pe = pefile.PE(str(path))
        if pe.FILE_HEADER.Machine != 0x8664 or pe.OPTIONAL_HEADER.Subsystem != 2:
            raise ValueError("Expected a Windows AMD64 GUI bootloader.")
        pe.OPTIONAL_HEADER.CheckSum = pe.generate_checksum()
        path.write_bytes(pe.write())
        pe.close()
        archive = CArchiveReader(str(path))
        assert archive.options == ["pyi-contents-directory _internal"]
        assert archive.toc["launch_workbench"][-1] == "s" and archive.toc["PYZ.pyz"][-1] == "z"
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--wheels", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pyinstaller-license", required=True, type=Path)
    args = parser.parse_args()
    print(assemble(args.runtime, args.wheels, args.output, args.pyinstaller_license))
