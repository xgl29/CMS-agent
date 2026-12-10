"""Rebuild the quantitative figures from the packaged inputs."""
import csv
import json
from collections import Counter
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from operators import envelope, spectrum
from replay import ROOT

F=ROOT/"figures"
F.mkdir(exist_ok=True)
font_names={f.name for f in font_manager.fontManager.ttflist}
for family in ["Microsoft YaHei","Noto Sans CJK SC","Noto Sans CJK JP","SimHei","PingFang SC"]:
    if family in font_names:
        plt.rcParams["font.family"]=family
        break
plt.rcParams.update({"axes.unicode_minus":False,"font.size":12,"axes.spines.top":False,
                     "axes.spines.right":False,"axes.edgecolor":"#b9cbd2","text.color":"#173349",
                     "axes.labelcolor":"#254257","xtick.color":"#465b6e","ytick.color":"#465b6e"})
navy,teal,amber="#174b67","#128783","#ba582c"


def canvas(title, note):
    fig,ax=plt.subplots(figsize=(12,6.4))
    fig.subplots_adjust(left=.12,right=.95,top=.77,bottom=.19)
    fig.text(.08,.90,title,fontsize=23,weight="bold")
    fig.text(.081,.828,note,fontsize=12,color="#536b7c")
    return fig,ax


def save(fig,name,caption):
    fig.text(.08,.045,caption,color="#536b7c",fontsize=10)
    fig.savefig(F/name,dpi=185,facecolor="white")
    plt.close(fig)


def main():
    with (ROOT/"data/cms_alarm_snapshots.csv").open(encoding="utf-8-sig") as fh:
        snapshots=list(csv.DictReader(fh))
    counts=Counter((r["设备类型"],r["报警等级"]) for r in snapshots)
    groups=sorted({r["设备类型"] for r in snapshots},key=lambda x: -sum(n for (g,k),n in counts.items() if g==x))
    fig,ax=canvas("待处理报警涉及哪些设备模板","历史导出  |  设备级摘要按 CMS 填报的类型累计，同一行可含多个指标")
    a=[counts[g,"三级报警"] for g in groups];b=[counts[g,"四级报警"] for g in groups]
    ax.barh(groups,a,label="三级",color=teal);ax.barh(groups,b,left=a,label="四级",color=navy)
    ax.invert_yaxis();ax.legend(frameon=False,loc="lower right");ax.set_xlabel("设备级摘要条数")
    for i,(u,v) in enumerate(zip(a,b)):ax.text(u+v+.13,i,str(u+v),va="center")
    ax.set_xlim(0,max(u+v for u,v in zip(a,b))+2)
    fig.subplots_adjust(left=.235)
    save(fig,"01_alarm_profile.png","来源  /  待处理报警-3级.xls、待处理报警-4级.xls。条数用于说明样本构成，不能推算故障率。")
    with (ROOT/"data/demo_trend.csv").open(encoding="utf-8-sig") as fh:
        trend=list(csv.DictReader(fh))
    records=json.loads((ROOT/"reports/replay.json").read_text(encoding="utf-8"))
    fig,ax=canvas("相近的振动值，可以对应不同的诊断能力","合成演示  |  泵组电机负载端 V 向速度 RMS；每个点相隔 20 分钟")
    v=[float(r["velocity_v_rms_mm_s"]) for r in trend]
    ax.plot(v,color=navy,lw=2,alpha=.65)
    for i,r in enumerate(records):
        clr=teal if r["features"] else amber if r["missing"] else "#678097"
        ax.scatter(i,v[i],color=clr,s=70,zorder=3)
        label=r["status"]
        if i==3:label="缺可信转速"
        if i==4:label="缺波形"
        ax.annotate(label,(i,v[i]),xytext=(0,13 if i!=3 else -24),textcoords="offset points",ha="center",color=clr)
    ax.set_xticks(range(len(trend)),[r["time"][11:16] for r in trend]);ax.set_ylabel("速度有效值（mm/s）");ax.set_ylim(-.4,max(v)*1.35);ax.grid(axis="y",alpha=.18)
    save(fig,"02_regimes.png","SIM-PUMP-01  /  工况来自演示运行反馈。高振动但缺少实测转速或波形时，报告列出待补证项。")
    ev=json.loads((ROOT/"data/events.json").read_text(encoding="utf-8"))[2]
    ft=records[2]["features"];wv=ev["wave"];fs=wv["fs"]
    with np.load(ROOT/"data"/wv["file"]) as data:
        f,p=spectrum(data["velocity_v"],fs)
        ef,ep,*_=envelope(data["acc_v"],fs,ev["demod_band"])
    h=ft["velocity_v"]["shares"]
    fig,ax=canvas("阶次占比以指定总频带为分母","合成演示  |  实测转速输入 2100 r/min，转频 35 Hz，比较 5–1000 Hz 内的速度功率")
    m=(f>=5)&(f<=350);ax.plot(f[m],p[m],color=navy,lw=1.2)
    for x,label in [(35,f'1X  {h["1"]:.1%}'),(70,f'2X  {h["2"]:.1%}'),(310,"310 Hz 非阶次分量")]:
        i=np.argmin(abs(f-x));ax.annotate(label,(x,p[i]),xytext=(0,7),textcoords="offset points",ha="center",color=teal)
    ax.set_xlabel("频率（Hz）");ax.set_ylabel("功率谱密度（(mm/s)²/Hz）");ax.set_ylim(0,max(p[m])*1.28)
    save(fig,"03_velocity_psd.png",f'DEMO-03  /  图示 5–350 Hz。总带内其余功率占 {ft["velocity_v"]["other_share"]:.1%}；没有把非阶次能量从分母移除。')
    fig,ax=canvas("包络谱能定位调制频率，根因仍需复核","合成演示  |  1650–2550 Hz 带通 • Hilbert 包络 • 0.5 Hz 频率分辨率")
    m=(ef>=5)&(ef<=210)
    ax.plot(ef[m],10*np.log10(np.maximum(ep[m],1e-14)),lw=1,color=navy)
    for label,r in ft["bearing"]["targets"].items():
        target=r["target_hz"];ax.axvline(target,lw=1,color=teal,ls="--",alpha=.7);ax.text(target,-5,label,rotation=90,va="top",ha="right",fontsize=10,color=teal)
    ax.set_ylim(-115,0);ax.set_xlabel("包络频率（Hz）");ax.set_ylabel("功率谱密度（dB，参考 1 (m/s²)²/Hz）")
    save(fig,"04_envelope.png","DEMO-03  /  105 Hz 是合成信号中人工加入的调制分量。轴承阶次为模拟参数，不能作为现场剥落标签。")

    from datetime import datetime
    import matplotlib.dates as mdates
    with (ROOT/"data/cms_velocity_excerpt.csv").open(encoding="utf-8-sig") as f:
        shown=list(csv.DictReader(f))
    times=[datetime.fromisoformat(r["time_local"]) for r in shown]
    values=[float(r["velocity_rms_mm_s"]) for r in shown]
    fig,ax=canvas("2 号高压机的速度在两次采样间明显回落","现场截图读数  |  电机负载端 · V（主轴）· 速度有效值，按采样时刻绘制")
    ax.scatter(times,values,s=52,color=teal,zorder=3)
    for i in [0,1,2,3]:
        ax.annotate(f"{values[i]:g}",(times[i],values[i]),xytext=(3,10),textcoords="offset points",color=navy)
    ax.xaxis.set_major_locator(mdates.DayLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax.set_ylabel("速度有效值（mm/s）")
    ax.set_ylim(-.8,17);ax.grid(axis="y",alpha=.2)
    save(fig,"05_field_velocity.png","来源  /  用户提供的趋势波形频谱截图。离散点之间的运行状态未知；低值段需与启停或加载反馈核对。")


if __name__=="__main__":
    main()
