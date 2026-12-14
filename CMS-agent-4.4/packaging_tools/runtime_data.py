"""将算法库、演示文件和可写目录部署到 Windows 发行目录。"""
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def copy_data(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("fault_hypothesis_kb", "maintenance_kb", "equipment_kb", "workbench_demo"):
        target = destination / "data" / name
        source = ROOT / "data" / name
        target.mkdir(parents=True, exist_ok=True)
        for file in source.iterdir():
            if file.is_file() and not (target / file.name).exists():
                shutil.copy2(file, target / file.name)
    design = destination / "design"
    design.mkdir(exist_ok=True)
    for file in (ROOT / "design").glob("*.xlsx"):
        shutil.copy2(file, design / file.name)
    for name in ("reports", "templates", "data/kb_backups", "data/case_assets/files"):
        folder = destination / name
        folder.mkdir(parents=True, exist_ok=True)
    for file in (ROOT / "templates").glob("*.xlsx"):
        if not (destination / "templates" / file.name).exists():
            shutil.copy2(file, destination / "templates" / file.name)
    validation = ROOT / "reports" / "v40_validation"
    if validation.is_dir():
        shutil.copytree(validation, destination / "reports" / "v40_validation", dirs_exist_ok=True)
    for folder in ("实测案例", "reports/v41_validation"):
        if (ROOT / folder).is_dir():
            shutil.copytree(ROOT / folder, destination / folder, dirs_exist_ok=True)
    for file in ("启动工作台.bat", "运行自检.bat", "工作台使用说明.md", "验收记录.md"):
        if (ROOT / file).exists():
            shutil.copy2(ROOT / file, destination / file)


if __name__ == "__main__":
    copy_data(sys.argv[1])
