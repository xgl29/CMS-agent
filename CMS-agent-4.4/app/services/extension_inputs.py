"""Parse the multi-channel formats shared by the extension workbench and API."""

from array import array
import csv
import io
import json
from pathlib import Path

import numpy as np


MAX_FILE_BYTES = 192 * 1024 * 1024
MAX_VALUES = 16_000_000
TIME_COLUMNS = {"time_s": 1.0, "time_ms": .001, "时间(s)": 1.0, "时间(ms)": .001}


def json_object(raw, label):
    value = json.loads(raw) if raw else {}
    if not isinstance(value, dict):
        raise ValueError(f"{label}须为 JSON 对象。")
    return value


def numeric_series(values, label, *, allow_empty=False):
    try:
        result = np.asarray(values, dtype=float)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label}只能包含数值。") from exc
    if result.ndim != 1 or (not allow_empty and not len(result)) or not np.isfinite(result).all():
        raise ValueError(f"{label}须为一维有限数值序列。")
    return result


def number(raw, label, *, positive=False):
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label}须为数值。") from exc
    if isinstance(raw, bool) or not np.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{label}超出有效范围。")
    return value


def signal_channels(source):
    if not isinstance(source, dict) or not 1 <= len(source) <= 64:
        raise ValueError("signals 须为包含 1 至 64 个通道的对象。")
    if any(not isinstance(key, str) or not key or len(key) > 80 for key in source):
        raise ValueError("检查通道标识，长度须为 1 至 80 个字符。")
    if sum(len(values) for values in source.values() if isinstance(values, (list, np.ndarray))) > MAX_VALUES:
        raise ValueError("波形样点总数超限，请按工况缩小采集窗。")
    return {key: numeric_series(values, key) for key, values in source.items()}


def scada_values(source):
    if not isinstance(source, dict):
        raise ValueError("SCADA 须为数值字段组成的 JSON 对象。")
    metadata={"equipment_id","event_id","timestamp","healthy_at","health","bearing_id","channel_id","direction",
              "calibration_id","config_version","metric","unit","band_hz","processing_version",
              "alarm","maintenance","sensor_change","temperatures"}
    return {key:(raw if key in metadata else number(raw, f"SCADA {key}", positive=(key=="rpm")))
            for key,raw in source.items() if raw is not None}


def _read_csv(stream):
    reader = csv.reader(stream)
    columns = [cell.strip() for cell in next(reader, [])]
    if not 1 <= len(columns) <= 67 or len(set(columns)) != len(columns) or "" in columns:
        raise ValueError("CSV 首行须为唯一通道名，可包含 time_s / time_ms 及 rpm 列。")
    fields = [array("d") for _ in columns]
    for line, row in enumerate(reader, 2):
        if not row:
            continue
        if len(row) != len(columns) or line * len(columns) > MAX_VALUES:
            raise ValueError(f"CSV 第 {line} 行列数不一致或样点总数超限。")
        try:
            for values, cell in zip(fields, row):
                values.append(float(cell))
        except ValueError as exc:
            raise ValueError(f"CSV 第 {line} 行含非数值内容。") from exc
    data = {key: np.asarray(values) for key, values in zip(columns, fields)}
    timestamps = [key for key in TIME_COLUMNS if key in data]
    if len(timestamps) > 1:
        raise ValueError("CSV 只能包含一列采样时间。")
    time_s = data.pop(timestamps[0]) * TIME_COLUMNS[timestamps[0]] if timestamps else None
    return {"signals": data, "time_s": time_s, "rpm_series": data.pop("rpm", None)}


def uploaded_record(upload):
    if upload.size is not None and upload.size > MAX_FILE_BYTES:
        raise ValueError("波形文件超过 192 MiB，请按工况拆分。")
    suffix = Path(upload.filename or "").suffix.casefold()
    if suffix==".cms":
        from .continuous import read
        return read(upload.file)
    if suffix not in {".csv", ".json"}:
        raise ValueError("波形文件须为 UTF-8 的 CSV 或 JSON。")
    text = io.TextIOWrapper(upload.file, encoding="utf-8-sig", newline="")
    try:
        if suffix == ".csv":
            return _read_csv(text)
        record = json.load(text)
        if not isinstance(record, dict):
            raise ValueError("波形 JSON 须为包含 signals 的对象。")
        return record
    finally:
        text.detach()


def waveform_record(record, fs_override=None):
    from .continuous import ContinuousBatch
    signals = record["signals"] if isinstance(record,ContinuousBatch) else signal_channels(record.get("signals"))
    fs = number(record.get("fs_hz"), "波形采样率", positive=True)
    if record.get("time_s") is not None:
        stamps = numeric_series(record["time_s"], "采样时间")
        steps = np.diff(stamps)
        if len(stamps) < 2 or any(len(wave) != len(stamps) for wave in signals.values()) or np.any(steps <= 0):
            raise ValueError("时间列须递增并与每个通道同长。")
        period = (stamps[-1] - stamps[0]) / (len(stamps) - 1)
        if np.max(abs(steps / period - 1)) > .02:
            raise ValueError("波形时间网格不均匀或存在丢样。")
        measured = 1.0 / period
        if fs is not None and abs(fs / measured - 1) > .02:
            raise ValueError("波形采样率与时间列冲突。")
        fs = measured
    supplied = number(fs_override, "录入采样率", positive=True)
    if supplied and fs and abs(supplied / fs - 1) > .02:
        raise ValueError("录入采样率与文件采样率冲突。")
    fs = fs or supplied
    if fs is None or fs > 1_000_000:
        raise ValueError("请提供有效采样率 Hz，或在波形内提供采样时间。")
    if fs >= 1 and abs(fs - round(fs)) < 1e-4:
        fs = float(round(fs))
    return signals, fs
