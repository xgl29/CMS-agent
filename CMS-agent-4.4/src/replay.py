"""Replay offline evidence. An export snapshot and a waveform record use different paths."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import numpy as np
from operators import speed_context, harmonic_energy, bearing_metrics

ROOT = Path(__file__).resolve().parents[1]


def snapshot_cards(path):
    with path.open(encoding="utf-8-sig") as f:
        return [{"asset_id":r["设备编码"], "asset_name":r["设备名称"], "cms_type":r["设备类型"],
                 "source":"CMS历史报警汇总", "source_ref":f'{r["source_file"]} / Data / 第{r["source_row"]}行',
                 "snapshot_key":r["snapshot_key"],"first_alarm":r["首次报警时间"],"last_alarm":r["最新报警时间"],
                 "vendor_severity":r["报警等级"],"indicators":r["报警指标"],"read_state":r["查看状态"],
                 "status":"待补证","next_check":"关联该测点报警明细、同工况运行记录和对应采样窗口；核对传动链。"}
                for r in csv.DictReader(f)]


def analyze(record, base):
    result = {k:record[k] for k in ("event_id","asset_id","point_id","time","source","state")}
    result.update(features={}, evidence=[], missing=[], status="待补证", review="待工程师审核")
    state=record["state"]
    if state in {"off","transient","unloaded"}:
        result.update(status={"off":"停机","transient":"启停瞬态","unloaded":"卸载"}[state],
                      next_check="核对运行反馈与上次有效诊断，保留待处理事件；本示例仅在稳态负载下计算。")
        return result
    fr=speed_context(state,record.get("rpm"),record.get("rpm_source"))
    if fr is None:
        result["missing"].append("缺少稳态运行反馈或可信实测转速")
    wave=record.get("wave")
    if not wave:
        result["missing"].append("缺少对应的波形记录")
    elif any(wave.get(k)!=record[k] for k in ("asset_id","point_id","time")):
        result["missing"].append("波形与事件的设备、测点或时间不一致")
    elif fr:
        try:
            file=base/wave["file"]
            if hashlib.sha256(file.read_bytes()).hexdigest()!=wave["sha256"]:
                raise ValueError("波形文件校验失败")
            if wave.get("quality")!="validated":
                raise ValueError("采样质量未通过")
            result["evidence"].append({"wave":wave["file"],"sha256":wave["sha256"],"rpm_source":record["rpm_source"]})
            with np.load(file,allow_pickle=False) as arrays:
                if wave.get("velocity_unit")=="mm/s" and "velocity_v" in arrays:
                    result["features"]["velocity_v"]=harmonic_energy(arrays["velocity_v"],wave["fs"],fr,record["velocity_band"])
                else:
                    result["missing"].append("缺少单位已确认的V向速度")
                if wave.get("acc_unit")=="m/s²" and "acc_v" in arrays and record.get("bearing_orders") and record.get("demod_band"):
                    result["features"]["bearing"]=bearing_metrics(arrays["acc_v"],wave["fs"],fr,record["demod_band"],record["bearing_orders"])
                else:
                    result["missing"].append("缺少有单位的加速度、经核对的轴承阶次或解调频带")
        except (OSError,KeyError,ValueError,TypeError) as exc:
            result["missing"].append(str(exc))
    if result["features"]:
        result["status"]="部分特征可复核" if result["missing"] else "特征可复核"
    result["next_check"]="按相同转速和负载复测，核对邻点及工艺记录；由工程师区分振源与结构放大。" if result["features"] else "补齐上述证据，再执行相应算子。"
    return result


def write_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--input",type=Path,default=ROOT/"data/events.json")
    p.add_argument("--alarms",type=Path,default=ROOT/"data/cms_alarm_snapshots.csv")
    p.add_argument("--out",type=Path,default=ROOT/"reports")
    args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    events=json.loads(args.input.read_text(encoding="utf-8"))
    results=[analyze(r,args.input.parent) for r in events]
    write_json(args.out/"replay.json",results)
    cards=snapshot_cards(args.alarms)
    write_json(args.out/"cms_review_cards.json",cards)
    if args.alarms.resolve()==(ROOT/"data/cms_alarm_snapshots.csv").resolve() and args.out.resolve()==(ROOT/"reports").resolve():
        from evidence_cards import render_evidence
        render_evidence()
    print(f"{len(cards)} 条历史摘要，{len(results)} 个模拟窗口；输出目录 {args.out}")


if __name__=="__main__":
    main()
