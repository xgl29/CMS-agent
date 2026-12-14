"""将实测图上的标记与可编辑表格绑定。绘图时创建，定稿时复用。"""
from matplotlib import pyplot as plt
from PIL import Image
import numpy as np


def record(pipeline, key, headers, rows, reading, *, capture=()):
    pipeline.setdefault("chart_review", {})[key] = {
        "headers": headers, "rows": rows, "reading": reading, "capture": list(capture),
    }


def label_peaks(ax, points):
    """圆点落在峰坐标，数字排在固定栏位，临近峰的标签也能区分。"""
    if not points:
        return
    points = sorted(points, key=lambda p: p[0])
    ax.margins(y=.34)
    for i, (x, y, label, color) in enumerate(points):
        ax.plot(x, y, "o", ms=4, color=color)
        ax.annotate(label, xy=(x, y), xytext=((i+.5)/len(points), .98),
                    textcoords="axes fraction", ha="center", va="top", fontsize=8,
                    color=color, bbox=dict(facecolor="white", edgecolor="none", alpha=.92, pad=1),
                    arrowprops=dict(arrowstyle="-", color=color, lw=.7))


def review_page(path, title, evidence, note, conclusion, pipeline):
    """每张工程图一页，按原图比例和文字长度安排所需空间。"""
    from diagnosis_report_visualizer import _wrap_cjk
    with Image.open(path) as image:
        raster = np.asarray(image.convert("RGB"))
    from operating_decision import operating_decision
    decision = pipeline.get("operating_decision") or operating_decision(pipeline)
    actions = _wrap_cjk(decision["action"], 56)
    titles = _wrap_cjk(title, 50)
    identity = _wrap_cjk(f"{conclusion.equipment_name}　·　{conclusion.point_name}　·　{conclusion.asset_id}", 62)
    reading = _wrap_cjk(evidence.get("reading", ""), 63)
    if evidence.get("capture"):
        reading.extend(["抓拍与趋势峰值", *[line for item in evidence["capture"] for line in _wrap_cjk(item, 63)]])
    notes = _wrap_cjk("审核批注　" + note, 63) if note else []
    height_img = min(7.5, 9.5 * raster.shape[0] / raster.shape[1])
    headers, rows = evidence.get("headers", []), evidence.get("rows", [])
    height_table = .32*(len(rows)+1) if headers else 0
    start = .26*len(identity) + .36*len(titles) + .48
    start += .33 + .23*len(actions)
    height = start + height_img + height_table + .26*(len(reading)+len(notes)) + .85
    fig = plt.figure(figsize=(10.5, height), facecolor="white")
    def put(y, line, size=11, color="#183c51", bold=False):
        fig.text(.055, 1-y/height, line, va="top", fontsize=size, color=color,
                 weight="bold" if bold else "normal")
    y = .2
    for line in identity:
        put(y,line,10,"#48667a")
        y += .26
    put(y, f"{decision['status']}　|　严重程度：{decision['severity']}",13,
        "#9d3139" if decision["severity"] in {"高","紧急"} else "#785020",True)
    y += .33
    for line in actions:
        put(y,line,10)
        y += .23
    for line in titles:
        put(y,line,16,bold=True)
        y += .36
    ax = fig.add_axes([.055, 1-(start+height_img)/height,.89,height_img/height])
    ax.imshow(raster); ax.axis("off")
    y = start+height_img+.08
    if headers:
        ax = fig.add_axes([.055, 1-(y+height_table)/height,.89,height_table/height])
        ax.axis("off")
        table = ax.table(cellText=[headers, *rows], cellLoc="center", bbox=[0,0,1,1])
        table.auto_set_font_size(False); table.set_fontsize(9)
        for (r,_), cell in table.get_celld().items():
            cell.set_facecolor("#215973" if r==0 else ("#edf4f6" if r%2 else "white"))
            cell.set_edgecolor("#d6e3e7")
            if r==0: cell.set_text_props(color="white",weight="bold")
        y += height_table+.13
    for line in reading+notes:
        put(y,line,10)
        y += .26
    return fig
