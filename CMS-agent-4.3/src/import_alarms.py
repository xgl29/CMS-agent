"""Convert the CMS equipment-summary export (OOXML content including .xls extension)."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from openpyxl import load_workbook

FIELDS = ["设备名称","设备编码","报警等级","设备类型","是否关注","重要等级","设备路径","关联测点数量","报警测点数量","报警指标","首次报警时间","最新报警时间","查看状态","是否看护","报警来源"]


def load_exports(paths):
    records = {}
    for path in paths:
        with Path(path).open("rb") as f:
            book = load_workbook(f, read_only=True, data_only=True)
            rows = book.active.values
            header = list(next(rows))
            missing = set(FIELDS)-set(header)
            if missing:
                raise ValueError(f"{path}: 缺列 {sorted(missing)}")
            for number, row in enumerate(rows, 2):
                if not any(row):
                    continue
                full = dict(zip(header,row))
                values = {k: str(full[k]) if full[k] is not None else "" for k in FIELDS}
                # Exact content key identifies a row snapshot, not a vendor incident.
                key = hashlib.sha256(json.dumps(values, sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                records.setdefault(key,{"snapshot_key":key, "source_file":Path(path).name,"source_row":number, **values})
            book.close()
    return list(records.values())


def write_export(paths, out):
    records=load_exports(paths)
    with Path(out).open("w", newline="", encoding="utf-8-sig") as f:
        wr=csv.DictWriter(f,fieldnames=["snapshot_key","source_file","source_row",*FIELDS])
        wr.writeheader()
        wr.writerows(records)
    return len(records)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("files",nargs="+",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    print(write_export(args.files,args.out),"条设备汇总快照")
