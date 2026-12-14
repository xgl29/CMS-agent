"""122 类设备按测点部件与传动链应用 V4.0 规则。"""
BASE_BEARING = "HYP_BEARING_OUTER_OR_EDM"
VERIFIED_OUTER = "HYP_BEARING_OUTER_RACE"
EDM = "HYP_BEARING_FLUTING_EDM"
VFD = "HYP_VFD_2FL_EM_ECCENTRICITY"

SCOPE_NAMES = {
    "motor": "电机轴与轴承座", "bearing": "轴承座", "coupling": "联轴器／传动两侧",
    "shaft": "主轴／转子", "drive_input": "传动输入轴", "drive_output": "传动输出轴",
    "gear": "齿轮啮合与箱体", "belt": "皮带主从动轮", "fluid": "流体机械叶轮／转子",
    "recip": "往复机构", "low_speed": "低速重载转动体", "multi": "多驱动分轴",
    "magnetic": "屏蔽／磁耦合驱动", "screw": "螺杆／容积转子",
    "structure": "机座／结构传递路径", "chain": "链传动",
}
COMPONENT_ROLES = {
    "motor": "电机轴／电机轴承座", "bearing": "滚动或滑动轴承座", "coupling": "联轴器两侧",
    "drive_input": "主机或传动输入端", "drive_output": "主机或传动输出端",
    "gear": "齿轮箱或啮合侧", "belt": "皮带传动端", "fluid": "叶轮／泵风机侧",
    "recip": "往复机构", "screw": "螺杆转子侧", "structure": "机座或固定结构", "unspecified": "待核验",
}
RULE_SHARED = ["短窗有效性与稳态门控", "频段能量及有效值", "同测点重复采集对比"]
FOCUS = {
    "motor": "复核转频、极数、VFD 实时电频与轴承几何，区分电频和滚道阶次。",
    "bearing": "核实该位置轴承形式及几何，区分周期冲击、连续调制和信号传递。",
    "coupling": "测量两侧同工况轴向 1X/2X 与相位，验证冷/热态对中和定向预载。",
    "gear": "每级使用对应轴转速，核对齿数、接触频率及啮合两侧的间隔。",
    "belt": "分开核验主从动轴实际转频、轮径与张力，区分滑差、邻机及结构传递。",
    "fluid": "核对叶片数、流量/压力或风门工况，核验叶频和流体激励。",
    "recip": "对照曲轴相位、缸数和阀门事件，给正常工艺冲击单列基线。",
    "low_speed": "采足低速轴多转周期，先用实测转速验证短窗覆盖；缺周期时补采长波形。",
    "multi": "分别识别驱动编号、各轴转速和负载分配，避免把双转频归于单一轴系。",
    "magnetic": "区分磁耦合／屏蔽结构和外置电机测点，先确认轴承形式及滑差链。",
    "screw": "核对主动／从动转子齿数、啮合阶次、加载卸载及 VFD 载波。",
    "shaft": "区分轴端、负载端和支撑端，关联同工况转速及频带。",
}

FAMILY_FOCUS = {
    "直联旋转流体机械族": "按电机、联轴器、转子与管路分别核验，共用 1X 前确认实际传动方式。",
    "齿轮变速传动族": "按电机、齿轮箱输入输出轴和工作部件分段建模。",
    "皮带与耦合器滑差族": "分开核验主动、从动轴的实测转速及滑差。",
    "多电机双驱协同机组": "独立采集每台电机和负载侧，区分各轴阶次。",
    "往复与冲击脉动族": "正常工艺事件与新增冲击分开，按曲轴/阀事件归因。",
    "单电机残缺模板族": "模板只给出电机侧入口，主机测点和传动链须补录。",
}

DRIVE_TYPES = {
    "direct": "direct", "direct_drive": "direct", "直联": "direct", "直连": "direct",
    "belt": "belt", "belt_drive": "belt", "皮带": "belt", "皮带传动": "belt",
    "gear": "gear", "gearbox": "gear", "gearbox_drive": "gear", "齿轮箱": "gear", "齿轮传动": "gear",
    "magnetic": "magnetic", "magnetic_coupling": "magnetic", "磁力耦合器": "magnetic",
    "hydraulic": "hydraulic", "hydraulic_coupling": "hydraulic", "液力耦合器": "hydraulic",
    "chain": "chain", "chain_drive": "chain", "链传动": "chain",
}


def confirmed_drive_type(profile, asset):
    """Only take a stated drive type or unambiguous physical profile wording."""
    for metadata, source in ((asset, "设备台账"), (profile, "设备画像")):
        if metadata.get("drive_type_confirmed") is False:
            return "unknown", "待核实"
        value = metadata.get("drive_type")
        if value is not None and str(value).strip():
            resolved = DRIVE_TYPES.get(str(value).strip().lower(), "unknown")
            if resolved != "unknown":
                return resolved, source
            return "unknown", "待核实"
    text = profile.get("normalized_type") or ""
    types = {
        drive for drive, names in {
            "belt": ("皮带传动", "（皮带）", "(皮带)"),
            "gear": ("齿轮箱", "变速箱", "减速机"),
            "magnetic": ("磁力耦合", "磁力泵"),
            "hydraulic": ("液力耦合",),
            "chain": ("链传动",),
            "direct": ("直联", "直连"),
        }.items() if any(name in text for name in names)
    }
    return (types.pop(), "设备画像明确标注") if len(types) == 1 else ("unknown", "待核实")


def default_profile_v40(profile):
    tags = set(profile.get("sub_domain_tags", []))
    text = profile.get("normalized_type", "")
    family = profile.get("family", "")
    scopes = {"motor", "bearing", "structure"}
    if "single_motor_incomplete" not in tags:
        scopes |= {"shaft", "coupling"}
    if "gearbox_drive" in tags or "传动箱" in text or "减速机" in text:
        scopes |= {"gear", "drive_input", "drive_output"}
    if "belt_slip_drive" in tags or "皮带" in text:
        scopes |= {"belt", "drive_input", "drive_output"}
    if tags & {"pump_fluid", "fan_blower", "vacuum_unit", "rotary_compressor"}:
        scopes.add("fluid")
    if "screw_compressor" in tags or "螺杆" in text:
        scopes.add("screw")
    if "reciprocating_impact" in tags:
        scopes.add("recip")
    if "low_speed_heavy_load" in tags:
        scopes.add("low_speed")
    if "chain_drive" in tags:
        scopes |= {"chain", "drive_input", "drive_output"}
    if "multi_drive_sync" in tags:
        scopes.add("multi")
    if "magnetic_drive" in tags or "屏蔽泵" in text:
        scopes.add("magnetic")
    if "联轴器" in text or "直连" in text:
        scopes.add("coupling")
    notes = [FOCUS[s] for s in sorted(scopes) if s in FOCUS]
    priors = ["实际测点部件／轴向及同窗同步声明", "本次实测转速及来源", "轴承形式／型号与几何"]
    additions = {
        "motor": "电机极数、驱动方式与实测 VFD 输出电频",
        "gear": "各级齿数、传动比和相应轴转速",
        "belt": "主从动轮径、实测双轴转速与张力",
        "fluid": "叶片数、稳定流量/压力或风门开度",
        "recip": "曲轴相位、缸数及动作周期",
        "low_speed": "最低转速、采样窗长度和负载阶段",
        "multi": "电机编号、传动链和各轴带载转速",
        "magnetic": "磁耦合链、隔离套结构与支承类型",
        "screw": "主从转子齿数、传动比和加载状态",
    }
    priors.extend(additions[s] for s in sorted(scopes) if s in additions)
    return {
        "v40_component_scopes": [s for s in SCOPE_NAMES if s in scopes],
        "v40_evidence_focus": [*RULE_SHARED, *notes],
        "v40_prior_fields": priors,
        "v40_scope_note": FAMILY_FOCUS.get(family, "按当前测点处的实际部件和测量条件应用算子。"),
    }


def component_context(profile, asset, point_name=""):
    profile = profile or {}
    scopes = profile.get("v40_component_scopes") or default_profile_v40(profile)["v40_component_scopes"]
    explicit = asset.get("component_role")
    if explicit and explicit != "unspecified":
        role = explicit
        source = "人工选择"
    else:
        text = str(point_name or "")
        rules = (("电机", "motor"), ("联轴器", "coupling"), ("齿轮箱", "gear"), ("减速箱", "gear"), ("减速机", "gear"),
                 ("皮带", "belt"), ("轴承", "bearing"), ("叶轮", "fluid"), ("压缩机机身", "recip"),
                 ("输入端", "drive_input"), ("输出端", "drive_output"), ("底座", "structure"))
        role = next((role for label, role in rules if label in text), "unspecified")
        source = "按测点名称提示" if role != "unspecified" else "待现场确认"
    note = profile.get("v40_scope_note") or default_profile_v40(profile)["v40_scope_note"]
    priors=list(profile.get("v40_prior_fields") or default_profile_v40(profile)["v40_prior_fields"])
    if "screw" in scopes:
        priors=[p for p in priors if "叶片数" not in p]
    routes = list(scopes)
    if explicit and explicit != "unspecified" and explicit not in routes:
        routes.append(explicit)
    drive_type, drive_type_source = confirmed_drive_type(profile, asset)
    return {
        "template_id": profile.get("template_id"), "equipment_family": profile.get("family", ""),
        "component_role": role, "component_name": COMPONENT_ROLES.get(role, role), "component_source": source,
        "scope_tags": routes, "scope_labels": [SCOPE_NAMES.get(s, s) for s in routes], "scope_note": note,
        "required_priors": priors,
        "drive_type": drive_type, "drive_type_source": drive_type_source,
        "vfd_confirmed": asset.get("motor_drive") != "fixed" and (
            asset.get("motor_drive") == "vfd" or bool(asset.get("vfd_output_hz"))
        ),
        "bearing_allowed": asset.get("bearing_type", "unknown") not in {"fluid_film", "none"} and role not in {"structure", "recip"},
        "electrical_pair_allowed": role == "motor" and "motor" in routes and asset.get("motor_drive") != "fixed",
        "gear_source_allowed": role in {"gear", "drive_input", "drive_output"} and "gear" in routes,
        "belt_source_allowed": role in {"belt", "drive_input", "drive_output", "motor"} and "belt" in routes,
    }
