"""读取原工程的现场实例能力台账，保留来源和未知参数。"""
import re
from openpyxl import load_workbook


def ledger_assets(path, profiles):
    profiles = list(profiles)
    exact = {name: p for p in profiles for name in (
        p["raw_type"], p["normalized_type"], *p.get("aliases", []),
    )}
    book = load_workbook(path, read_only=True, data_only=True)
    items, errors = [], []
    try:
        sheet = book["现场实例能力"]
        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            asset_id, name, template, _, indicator, _, _, _, _, supplement = row[:10]
            if not asset_id:
                continue
            profile = exact.get(template)
            if profile is None:
                profile = exact.get(re.sub(r"[0-9]+$", "", str(template or "")).strip())
            if not profile:
                errors.append({"sheet": sheet.title, "row": row_number, "message": f"{asset_id} 找不到设备模板：{template}"})
                continue
            point = re.split(r"[-－–—]", str(indicator or ""), maxsplit=1)[0].strip()
            items.append({
                "asset_id": str(asset_id).strip(), "asset_name": str(name).strip(),
                "template_id": profile["template_id"], "point_name": point,
                "rated_rpm": None, "blade_count": None, "bearing_model": "", "location": "",
                "notes": f"工程台账第 {row_number} 行，测点及铭牌参数待现场核验。{supplement or ''}",
            })
    finally:
        book.close()
    return items, errors
