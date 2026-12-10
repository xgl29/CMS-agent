"""
本地知识库自动自检与冷启动重建模块 (P2 工程健壮性优化)

职责：
1. 在加载 `data/fault_hypothesis_kb/` 或 `data/maintenance_kb/` 前自动检测文件完整性；
2. 若 `data/topology.json` 缺失，自动从 `design/工程台账与设备映射.xlsx`（Sheet `122类模板`）重建；
3. 若 122 类设备故障假设库或独立维保建议知识库缺失，自动调用构建脚本原地生成，避免打包精简后首次运行报 FileNotFoundError。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Union

import pandas as pd


def ensure_topology_json(root_dir: Optional[Union[str, Path]] = None) -> Path:
    root = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
    topo_path = root / "data" / "topology.json"
    if topo_path.exists():
        return topo_path

    ledger_path = root / "design" / "工程台账与设备映射.xlsx"
    if not ledger_path.exists():
        raise FileNotFoundError(f"缺失 data/topology.json 且未找到工程台账用于自动重建：{ledger_path}")

    df_tpl = pd.read_excel(ledger_path, sheet_name="122类模板")
    templates = []
    for _, row in df_tpl.iterrows():
        templates.append({
            "template_id": int(row["模板编号"]),
            "raw_type": str(row["CMS类型"]).strip(),
            "normalized_type": str(row["候选规范名"]).strip(),
            "family": str(row["旧包机理分类"]).strip(),
            "template_points": int(row["模板测点数"]) if pd.notna(row["模板测点数"]) else 0,
            "enabled": str(row["实例路由开启"]).strip() in ("是", "True", "true", "1", "开启"),
        })

    topo_path.parent.mkdir(parents=True, exist_ok=True)
    topo_path.write_text(
        json.dumps({"templates": templates}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return topo_path


def ensure_local_kbs(root_dir: Optional[Union[str, Path]] = None) -> None:
    root = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
    fkb_cat = root / "data" / "fault_hypothesis_kb" / "hypotheses_catalog.json"
    fkb_prof = root / "data" / "fault_hypothesis_kb" / "equipment_122_profiles.json"
    mkb_cat = root / "data" / "maintenance_kb" / "maintenance_recommendations_catalog.json"

    if not (fkb_cat.exists() and fkb_prof.exists()):
        ensure_topology_json(root)
        import build_fault_hypothesis_kb
        build_fault_hypothesis_kb.main()

    if not mkb_cat.exists():
        import build_maintenance_kb
        build_maintenance_kb.main()
