"""诊断参数、人工确认稿与导出请求。"""
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Text = Annotated[str, StringConstraints(max_length=4000)]
Label = Annotated[str, StringConstraints(max_length=180)]
Tier = Literal["PRIMARY_CANDIDATE", "SECONDARY_CANDIDATE", "WATCH_ITEM"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class InputConfig(Model):
    template_id: int = Field(ge=1)
    asset_id: Label = ""
    equipment_name: Label = ""
    point_name: Label = ""
    bearing_model: Label = ""
    rated_rpm: float | None = Field(default=None, gt=0, le=300000)
    rpm: float | None = Field(default=None, gt=0, le=300000)
    blades: int | None = Field(default=None, ge=1, le=10000)
    waveform_timestamp: str = Field(default="", max_length=50)
    include_layer2: bool = True
    reference_value: float = Field(default=2.8, gt=0, le=1000)
    reference_source: Text = ""
    reference_machine: Label = ""
    reference_condition: Label = ""
    site_calibrated: bool = False
    stop_mode: Literal["unknown", "trip", "field_stop", "single_window"] = "unknown"
    stop_source: Label = ""
    stop_axis: Literal["V", "A", "H"] | None = None
    stop_limit: float | None = Field(default=None, gt=0)
    engine_version: Literal["4.4", "4.3", "4.2.1", "4.2", "4.1", "4.0", "3.6"] = "4.3"
    trend_contract: dict[str, Any] | None = None
    axes_synchronous: bool = False
    component_role: Literal["motor", "bearing", "coupling", "drive_input", "drive_output", "gear", "belt",
                            "fluid", "screw", "recip", "structure", "unspecified"] = "unspecified"
    motor_drive: Literal["unknown", "vfd", "fixed"] = "unknown"
    motor_poles: int | None = Field(default=None, ge=2, le=48)
    vfd_output_hz: float | None = Field(default=None, gt=0, le=1000)
    bearing_type: Literal["unknown", "rolling", "fluid_film", "none"] = "unknown"
    bearing_bpfo_order: float | None = Field(default=None, gt=0, le=60)
    bearing_elements: int | None = Field(default=None, ge=3, le=120)
    rolling_diameter_mm: float | None = Field(default=None, gt=0, le=3000)
    pitch_diameter_mm: float | None = Field(default=None, gt=0, le=10000)
    bearing_contact_angle_deg: float | None = Field(default=None, ge=0, le=90)
    gear_teeth: int | None = Field(default=None, ge=1, le=5000)
    slot_count: int | None = Field(default=None, ge=1, le=10000)
    mains_hz: float = Field(default=50, ge=40, le=70)
    mains_freq_hz: float | None = Field(default=None, ge=40, le=70)
    drive_type: Literal["direct", "belt", "gear", "magnetic", "hydraulic", "chain", "unknown"] | None = None
    observed_trend_axis: Literal["V", "A", "H"] | None = None
    observed_trough_mm_s: float | None = Field(default=None, gt=0, le=1000)
    observed_peak_mm_s: float | None = Field(default=None, gt=0, le=1000)
    chain_rpm: float | None = Field(default=None, gt=0, le=300000)
    chain_teeth: int | None = Field(default=None, ge=2, le=5000)
    chain_links: int | None = Field(default=None, ge=2, le=100000)
    chain_grinding: bool = False
    recip_baseline_confirmed: bool = False

    @field_validator("motor_poles")
    @classmethod
    def even_poles(cls, value):
        if value is not None and value % 2:
            raise ValueError("电机极数须为偶数。")
        return value


    @field_validator("waveform_timestamp")
    @classmethod
    def timestamp_format(cls, value):
        if value:
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("波形采集时间须为有效的日期和时间。") from exc
        return value


class ChartOption(Model):
    included: bool = True
    title: Annotated[str, StringConstraints(min_length=1, max_length=110)]
    note: Annotated[str, StringConstraints(max_length=1600)] = ""


class Candidate(Model):
    hypothesis_id: Label = ""
    hypothesis_name_zh: Annotated[str, StringConstraints(min_length=1, max_length=180)]
    tier: Tier = "WATCH_ITEM"
    mechanism_support_level: Label = "人工判定"
    measured_evidence: list[Text] = Field(default_factory=list, max_length=70)
    mechanism_record: dict[str, Any] = Field(default_factory=dict)


class Review(Model):
    reviewer: Annotated[str, StringConstraints(max_length=100)] = ""
    status: Literal["confirmed", "amended", "pending"] = "pending"
    notes: Text = ""


class Maintenance(Model):
    online: list[Text] = Field(default_factory=list, max_length=180)
    shutdown: list[Text] = Field(default_factory=list, max_length=180)
    spares: list[Text] = Field(default_factory=list, max_length=180)
    redlines: list[Text] = Field(default_factory=list, max_length=180)
    retest: list[Text] = Field(default_factory=list, max_length=180)


class EditableReportDraft(Model):
    report_mode: Literal["executive", "full_audit"] = "executive"
    asset_id: Label = ""
    equipment_name: Label = Field(min_length=1)
    point_name: Label = Field(min_length=1)
    capture_context_summary: Text = ""
    headline_conclusion: Text = Field(min_length=1)
    bearing_screening_verdict: Text = ""
    charts: dict[str, ChartOption] = Field(default_factory=dict)
    candidates: list[Candidate] = Field(default_factory=list, max_length=150)
    maintenance: Maintenance = Field(default_factory=Maintenance)
    supplement_checklist: list[Text] = Field(default_factory=list, max_length=180)
    review: Review = Field(default_factory=Review)


class FinalizeRequest(Model):
    revision: int = Field(ge=0)
    draft: EditableReportDraft | None = None
