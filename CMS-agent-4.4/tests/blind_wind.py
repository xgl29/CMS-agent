from test_wind_mechanisms import fixture,analyze,excite
from pathlib import Path
import json


def run():
    rows=[]
    for seed in range(100,200):
        c,p,t=fixture(seed,channels=2)
        bid="front" if seed%2 else "rear"
        target="F_9H" if bid=="front" else "R_9H"
        if bid=="rear":
            c.signals={k.replace("F_","R_"):x for k,x in c.signals.items()}
        p["oem"]={bid:dict(version="sim1",verified=True,orders={"2xBSF":18.5})}
        c.signals[target]*=2
        neg=analyze(c,p)
        c.signals[target]+=excite(t,18.5)
        pos=analyze(c,p)
        rows.append(dict(seed=seed,false_alarm=bool(neg.hypotheses),
             missed=not any(h["target_bearing"]==bid and h["id"]=="2xBSF" for h in pos.hypotheses),
             rejected=not pos.r0_audit["passed"] or not neg.r0_audit["passed"] or not pos.r0_audit.get("rpm")))
    Path("reports/v44/blind.json").write_text(json.dumps(rows,indent=2),encoding="utf8")
    print(len(rows),{k:sum(r[k] for r in rows) for k in ("false_alarm","missed","rejected")})


if __name__=="__main__":
    run()

