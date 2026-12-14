"""
统一报告字体与视觉主题治理模块 (CMS Font & Visual Theme Manager — v3.6)

功能：
1. 优先查找并注册 Microsoft YaHei（微软雅黑）常规与粗体；支持通过 `font_dir` 参数或环境变量 `CMS_FONT_DIR` 指定单位可部署字体目录；
2. 校验实际解析到的字体族名称与字重，向 matplotlib 全局 rcParams 统一应用（标题、刻度、图例、双纵轴、颜色条、表格、标注、诊断卡）；
3. 缺少微软雅黑时，自动降级至系统可用无衬线中文字体（Noto Sans CJK SC / Source Han Sans SC / WenQuanYi Zen Hei / PingFang SC / SimHei），
   并生成结构化字体核验报告（明确提示部署微软雅黑字体资源，标明预览实际使用的替代字体）；
4. 统一三轴（A 轴向 / V 垂直 / H 水平）稳定配色与命名规范，避免与面板编号混淆。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm

# 全局统一三轴稳定配色与命名（所有面板严格复用）
AXIS_STYLES: Dict[str, Dict[str, str]] = {
    "A": {"label": "A轴(轴向)", "short": "A(轴向)", "color": "#D97706", "dark": "#B45309", "bg": "#FFFBEB"},
    "V": {"label": "V轴(垂直)", "short": "V(垂直)", "color": "#2563EB", "dark": "#1D4ED8", "bg": "#EFF6FF"},
    "H": {"label": "H轴(水平)", "short": "H(水平)", "color": "#0D9488", "dark": "#0F766E", "bg": "#F0FDFA"},
}

TARGET_FONT_NAME = "Microsoft YaHei"

_YAHEI_FILE_CANDIDATES = (
    "msyh.ttc", "msyh.ttf", "msyhbd.ttc", "msyhbd.ttf",
    "MicrosoftYaHei.ttf", "MicrosoftYaHei-Regular.ttf",
    "MicrosoftYaHei-Bold.ttf", "Microsoft YaHei.ttf", "Microsoft YaHei Bold.ttf",
)

_FALLBACK_FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
)

_FALLBACK_FAMILIES = [
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Source Han Sans SC",
    "PingFang SC",
    "WenQuanYi Zen Hei",
    "SimHei",
    "DejaVu Sans",
]


@dataclass
class FontResolutionReport:
    target_font: str
    target_found: bool
    resolved_regular_family: str
    resolved_regular_weight: str
    resolved_regular_path: str
    resolved_bold_family: str
    resolved_bold_weight: str
    resolved_bold_path: str
    registered_custom_files: List[str]
    fallback_used: bool
    deployment_notice: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _match_font_info(family_names: Sequence[str], weight: str = "normal") -> Tuple[str, str, str]:
    prop = fm.FontProperties(family=list(family_names), weight=weight)
    try:
        fpath = fm.findfont(prop, fallback_to_default=True)
        resolved_prop = fm.FontProperties(fname=fpath)
        fam = resolved_prop.get_name()
        return fam, weight, str(fpath)
    except Exception:
        return "DejaVu Sans", weight, ""


def configure_cms_report_theme(
    font_dir: Optional[Union[str, Path]] = None,
    prefer_yahei: bool = True,
    simulate_missing_yahei: bool = False,
) -> FontResolutionReport:
    """
    在绘图入口统一配置报告字体与主题，返回实际解析的字体族、字重和部署提示。
    """
    registered: List[str] = []
    search_dirs: List[Path] = []

    if font_dir is not None:
        search_dirs.append(Path(font_dir))
    env_dir = os.environ.get("CMS_FONT_DIR")
    if env_dir:
        search_dirs.append(Path(env_dir))

    # 1. 注册配置目录中的字体文件（若提供）
    yahei_custom_families: List[str] = []
    other_custom_families: List[str] = []
    for d in search_dirs:
        if d.exists() and d.is_dir():
            for fp in sorted(d.glob("*")):
                if fp.suffix.lower() in (".ttf", ".ttc", ".otf"):
                    try:
                        fm.fontManager.addfont(str(fp))
                        registered.append(str(fp))
                        fam_nm = fm.FontProperties(fname=str(fp)).get_name()
                        if "yahei" in fam_nm.lower() or "msyh" in fp.name.lower() or "雅黑" in fam_nm:
                            if fam_nm not in yahei_custom_families:
                                yahei_custom_families.append(fam_nm)
                        else:
                            if fam_nm not in other_custom_families:
                                other_custom_families.append(fam_nm)
                    except Exception:
                        continue

    # 2. 注册系统常见中文字体路径（保证常规+粗体均注册）
    system_yahei_found = False
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    windows_candidates = (windows_fonts / "msyh.ttc", windows_fonts / "msyhbd.ttc") if os.name == "nt" else ()
    for cand in (*windows_candidates, *_FALLBACK_FONT_PATHS):
        p = Path(cand)
        if p.exists():
            is_yh = "msyh" in p.name.lower()
            if is_yh and simulate_missing_yahei:
                continue
            try:
                fm.fontManager.addfont(str(p))
                if is_yh:
                    system_yahei_found = True
            except Exception:
                pass

    # 检查字体管理器中是否存在 Microsoft YaHei
    installed_names = {f.name for f in fm.fontManager.ttflist}
    has_yahei = (
        not simulate_missing_yahei
        and prefer_yahei
        and (
            bool(yahei_custom_families)
            or system_yahei_found
            or any(nm.lower() in ("microsoft yahei", "microsoft yahei ui") or "微软雅黑" in nm for nm in installed_names)
        )
    )

    if has_yahei:
        priority_list = yahei_custom_families + ["Microsoft YaHei", "Microsoft YaHei UI"] + other_custom_families + _FALLBACK_FAMILIES
    else:
        priority_list = other_custom_families + _FALLBACK_FAMILIES

    # 去重保序
    seen = set()
    clean_families: List[str] = []
    for f in priority_list:
        if f and f not in seen:
            seen.add(f)
            clean_families.append(f)

    # 校验实际解析结果
    reg_fam, reg_wt, reg_path = _match_font_info(clean_families, weight="normal")
    bold_fam, bold_wt, bold_path = _match_font_info(clean_families, weight="bold")

    target_actually_resolved = (
        not simulate_missing_yahei
        and prefer_yahei
        and (
            "yahei" in reg_fam.lower()
            or "雅黑" in reg_fam
            or "msyh" in Path(reg_path).name.lower()
        )
    )

    # 统一写入 matplotlib rcParams（含数学文本、坐标轴、图例、标题）
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = clean_families
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["mathtext.fontset"] = "dejavusans"
    plt.rcParams["mathtext.default"] = "regular"
    plt.rcParams["axes.titlesize"] = 10.5
    plt.rcParams["axes.labelsize"] = 9.0
    plt.rcParams["xtick.labelsize"] = 8.2
    plt.rcParams["ytick.labelsize"] = 8.2
    plt.rcParams["legend.fontsize"] = 7.8

    if target_actually_resolved:
        notice = (
            f"字体核验通过：已加载目标字体 {reg_fam}（常规：{Path(reg_path).name}；粗体：{Path(bold_path).name}）。"
        )
    else:
        notice = (
            f"当前部署环境未检测到 Microsoft YaHei（微软雅黑），预览已自动降级使用替代字体 {reg_fam}"
            f"（常规：{Path(reg_path).name or '默认'}；粗体：{bold_fam}/{Path(bold_path).name or '默认'}）。"
            f"如需正式交付版微软雅黑效果，请将单位授权的 msyh.ttc/msyhbd.ttc 放入配置字体目录并设置 CMS_FONT_DIR 或 --font-dir 参数。"
        )

    return FontResolutionReport(
        target_font=TARGET_FONT_NAME,
        target_found=target_actually_resolved,
        resolved_regular_family=reg_fam,
        resolved_regular_weight=reg_wt,
        resolved_regular_path=reg_path,
        resolved_bold_family=bold_fam,
        resolved_bold_weight=bold_wt,
        resolved_bold_path=bold_path,
        registered_custom_files=registered,
        fallback_used=not target_actually_resolved,
        deployment_notice=notice,
    )


def get_word_font_name(font_report: Optional[FontResolutionReport] = None) -> str:
    """Word 文档中文字体优先使用微软雅黑，保留完整兼容。"""
    if font_report and font_report.target_found:
        return "微软雅黑"
    return "微软雅黑"
