"""Render an offline evidence review from a CMS summary and manually transcribed screenshots."""
import csv
import hashlib
import os
from html import escape
from pathlib import Path
from urllib.parse import quote
from replay import ROOT, snapshot_cards, write_json


def render_evidence(root=ROOT, alarms=None, observations=None, out=None):
    observations = observations or root/"data/screen_observations.csv"
    alarms = alarms or root/"data/cms_alarm_snapshots.csv"
    out = out or root/"reports"
    with observations.open(encoding="utf-8-sig") as f:
        obs=list(csv.DictReader(f))
    grouped={}
    for row in obs:
        path=(root/row["image"]).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError("截图路径无效")
        row["sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
        grouped.setdefault(row["asset_id"],[]).append(row)
    cards=snapshot_cards(alarms)
    for card in cards:
        card["screen_evidence"]=grouped.get(card["asset_id"],[])
        card["link_scope"]="同设备资料；各采样时刻独立，与报警摘要首末时间分别显示"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out/"cms_review_cards.json",cards)
    parts=[]
    for card in sorted(cards,key=lambda c:(not bool(c["screen_evidence"]),c["asset_id"])):
        evidence=card["screen_evidence"]
        entries=[]
        for r in evidence:
            src=quote(Path(os.path.relpath(root/r["image"],out)).as_posix(),safe="/")
            cells=[escape(r[k]) for k in ("local_time","time_precision","direction","metric")]
            cells+=[escape(r["value"]+" "+r["unit"]),f'<a href="{src}">{escape(r["observation_id"])} · {escape(r["panel"])}</a>']
            entries.append("<tr>"+"".join(f"<td>{c}</td>" for c in cells)+"</tr>")
        if entries:
            detail='<table><tr><th>采样时刻</th><th>精度</th><th>方向</th><th>读数类型</th><th>屏幕数值</th><th>原图位置</th></tr>'+"".join(entries)+'</table><p>按各条记录的时间精度、轴向和指标分别核对。同一设备或同一分钟不构成同步采集的证明。</p>'
        else:
            detail="<p>本包没有绑定该设备的截图读数。下一步核实物理测点、实际工况及对应时刻的报警详情。</p>"
        parts.append(f'<details {"open" if evidence else ""}><summary>{escape(card["asset_id"])}　{escape(card["asset_name"])}　·　{escape(card["vendor_severity"])}</summary>'
                     f'<p>原厂设备模板　{escape(card["cms_type"])}<br>汇总首末　{escape(card["first_alarm"])} 至 {escape(card["last_alarm"])}<br>原厂指标　{escape(card["indicators"])}<br>导出来源　{escape(card["source_ref"])}</p>{detail}</details>')
    page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>报警复核卡</title><style>
    body{font:16px/1.7 'Microsoft YaHei',sans-serif;color:#19394d;background:#f1f5f5;margin:3% auto;max-width:1150px;padding:0 20px}h1{color:#0d4c60}a{color:#087871}details{background:white;margin:.7rem 0;padding:16px 20px;border:1px solid #d5e3e6}summary{cursor:pointer;font-weight:600}table{border-collapse:collapse;font-size:14px}td,th{text-align:left;border-bottom:1px solid #d5e3e6;padding:8px}
    </style><a href="../开始阅读.html">返回项目说明</a><h1>设备报警复核卡</h1><p>本地草稿 · 原厂设备级汇总与独立时刻的截图证据 · 工程师待审核</p>"""
    (out/"现场报警复核卡.html").write_text(page.replace("../开始阅读.html",quote(Path(os.path.relpath(root/"开始阅读.html",out)).as_posix(),safe="/"))+"".join(parts)+"</html>",encoding="utf-8")
    return cards


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--alarms",type=Path)
    parser.add_argument("--observations",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    render_evidence(alarms=args.alarms,observations=args.observations,out=args.out)
