"""独立生成演示波形与趋势。数据不取自客户 CSV。"""
from datetime import datetime, timedelta
from pathlib import Path
import math

import numpy as np
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "workbench_demo"
FS = 26640.65
SHAFT = 18.17
ENV_HZ = 73.16
MID = 9 * ENV_HZ
T0 = datetime(2026, 11, 27, 9)


def waveforms():
    n = 32768
    t = np.arange(n) / FS
    drift = 1 - .026 * np.maximum(.445 - t, 0) / .445
    phase_t = np.cumsum(drift) / FS
    config = {
        "V": (4.62, 1.06, 0., 4030., 5.9, .88),
        "A": (1.22, .61, .38, 4350., 4.66, 1.12),
        "H": (4.38, .53, math.radians(-177.), 4185., 3.65, .49),
    }
    rng = np.random.default_rng(411)
    for axis, (v1, v2, phase, center, hf, mid) in config.items():
        one = 2*np.pi*SHAFT*phase_t
        a1 = v1 * 2*np.pi*SHAFT / 1000
        a2 = v2 * 4*np.pi*SHAFT / 1000
        low = a1 * np.cos(one + phase) + a2 * np.cos(2*one + phase + .6)
        low += .105 * np.sin(2*np.pi*23.65*phase_t + phase)
        if axis == "H":
            low += .145 * np.sin(2*np.pi*70.95*phase_t)
        narrow = mid * (1 + .30*np.cos(one)) * np.sin(2*np.pi*MID*phase_t + phase)
        if axis == "A":
            narrow += .24 * np.cos(2*np.pi*438.96*phase_t) + .21 * np.sin(2*np.pi*585.28*phase_t)
        envelope_phase = 2*np.pi*ENV_HZ*phase_t
        envelope = 1 + .48*np.cos(envelope_phase) + .21*np.cos(2*envelope_phase - .5)
        for i, amplitude in enumerate((.17, .14, .12, .09), 3):
            envelope += amplitude * np.cos(i*envelope_phase + .12*i)
        carrier = np.sin(2*np.pi*center*t + 1.55*np.sin(2*np.pi*89.0*t+phase)
                         + .58*np.sin(2*np.pi*151.*t))
        resonant = envelope * carrier
        resonant *= hf / np.std(resonant)
        yield axis, t, low + narrow + resonant + rng.normal(0, .13, n)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for axis, t, x in waveforms():
        with (OUT / f"demo_hotfan_26641Hz-{axis}.csv").open("w", encoding="utf-8-sig", newline="") as file:
            file.write("序号(Index),时间_毫秒(Time_ms),幅值(Amplitude_m/s^2)\n")
            file.writelines(f"{i},{tm*1000:.10f},{value:.7f}\n" for i, (tm, value) in enumerate(zip(t, x)))
    wb = Workbook()
    sheet = wb.active
    sheet.title = "合成热风机趋势"
    sheet.append(["设备编码：DEMO-FAN-01 | 测点位置：电机负载端"])
    sheet.append(["采集时间", "温度", "速度-V", "速度-A", "速度-H", "高频加速度-V", "高频加速度-A", "高频加速度-H"])
    levels = [1.50, 2.45, 4.25, 6.6, 9.2, 10.8]
    for i in range(576):
        a = levels[i % 6] + .10 * np.sin(i * .22)
        sheet.append([T0 + timedelta(minutes=5*i), 50. + .3*a, 3.35+.19*(a-1.5), a, 2.95+.13*(a-1.5),
                      6.0+.45*a, 4.7+.51*a, 3.8+.41*a])
    wb.save(OUT / "演示_热风机温振趋势.xlsx")


if __name__ == "__main__":
    main()
