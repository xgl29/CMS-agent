from pathlib import Path
import subprocess,sys
base=Path(__file__).resolve().parents[1]
repo=base
mode=sys.argv[1]
if mode not in {"fan", "screw"}: raise SystemExit("参数须为 fan 或 screw")
d = base / "实测案例" / ("热风机" if mode == "fan" else "YB020802")
case = base / "reports" / "replay_v41" / mode
case.mkdir(parents=True, exist_ok=True)
fan=mode=="fan"
cmd=[sys.executable,str(repo/"run_diagnosis.py"),"--engine","4.1","--equipment","72" if fan else "96","--component-role","motor","--point","电机负载端","--asset-id","热风机" if fan else "YB020802","--name","咖啡烘焙热风机" if fan else "2号低压螺杆式空压机"]
if fan:cmd+=["--axes-synchronous","--observed-range","A","1.5","11.5"]
else:cmd+=["--trend",str(next(d.glob("YB*.xlsx")))]
for a in "VAH":
 p=next(d.glob(("CMS_热风*" if fan else "CMS_Raw*")+f"Hz-{a}*.csv"));cmd+=["--"+a.lower(),str(p)]
for option,extension in [('fig','png'),('md','md'),('json','json'),('docx','docx')]:
 cmd+=["--out-"+option,str(case/("诊断报告."+extension))]
sys.exit(subprocess.run(cmd,cwd=repo).returncode)
