"""将同一组三轴合成波形经正式诊断入口逐一送入设备模板，记录适用性和缺参降级。"""
import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from fault_hypothesis_engine import FaultHypothesisKB,run_flexible_diagnosis_pipeline


def main(output):
    fs=8192
    t=np.arange(fs)/fs
    profiles=FaultHypothesisKB().profiles
    records=[]
    with TemporaryDirectory() as name:
        paths={}
        for i,axis in enumerate("VAH"):
            # 连续调幅载波，无轴承冲击。三轴幅相不同，输入无绝对时钟。
            envelope=1+.55*np.cos(2*np.pi*68*t)+.26*np.cos(2*np.pi*136*t)+.13*np.cos(2*np.pi*204*t)
            wave=(1+i*.25)*np.sin(2*np.pi*17*t+.4*i)+9*envelope*np.cos(2*np.pi*3200*t+i*.55)
            path=Path(name)/f"wave_8192Hz-{axis}.csv"
            np.savetxt(path,np.c_[t,wave],delimiter=",",fmt="%.9f",header="time_s,acc_m_s2",comments="")
            paths[axis]=path
        for profile in profiles:
            tid=profile["template_id"]
            out=run_flexible_diagnosis_pipeline(paths,tid,point_name="电机负载端",
                        asset_metadata={"component_role":"motor"}, include_v40_plot_series=False)
            x=out["diagnostic_v40"]; ranked=out["fault_hypothesis_inference"]["ranked_hypotheses"]
            sections=x["detail_sections"]
            assert x["component_routing"]["template_id"]==tid and len(sections)>=8
            assert set(x["refined_metrics"])==set("VAH") and not x["kinematics"]["orbit"]
            assert x["bearing_geometry_check"]["bpfo_match"] is None
            first=next(iter(ranked),{}).get("hypothesis_id")
            assert first not in {"HYP_BEARING_OUTER_OR_EDM","HYP_BEARING_OUTER_RACE","HYP_BEARING_FLUTING_EDM"},(tid,first)
            records.append([tid,profile["normalized_type"],profile["family"],"/".join(x["component_routing"]["scope_labels"]),len(sections),first or "无", "通过"])
    assert len(records)==len({r[0] for r in records})==122
    output.parent.mkdir(exist_ok=True,parents=True)
    with output.open("w",encoding="utf-8-sig",newline="") as file:
        writer=csv.writer(file);writer.writerow(["模板","设备","族群","部件范围","多域章节","纯调幅对照首候选","验收"]);writer.writerows(records)
    print(f"{len(records)} 类设备完成同一三轴波形端到端合成回归。")
if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("output",type=Path);main(parser.parse_args().output)
