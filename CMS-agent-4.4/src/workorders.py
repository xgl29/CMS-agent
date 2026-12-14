"""Local draft intake and append-only technician feedback. Does not call CMS or EAM."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from replay import ROOT


def intake(db, cards):
    with db:
        for r in cards:
            db.execute("INSERT INTO alarm_snapshot VALUES (?,?,?,?) ON CONFLICT(snapshot_key) DO UPDATE SET payload=excluded.payload",
                       (r["snapshot_key"],r["asset_id"],r["source_ref"],json.dumps(r,ensure_ascii=False)))
            db.execute("INSERT OR IGNORE INTO review(snapshot_key) VALUES (?)",(r["snapshot_key"],))


def feedback(db, review_id, expected, state, reviewer, finding, evidence):
    if not all(x.strip() for x in (reviewer,finding,evidence)):
        raise ValueError("请记录审核人、检查事实及证据位置")
    with db:
        changed=db.execute("UPDATE review SET state=?,revision=revision+1 WHERE review_id=? AND revision=?",
                           (state,review_id,expected))
        if changed.rowcount!=1:
            raise ValueError("记录不存在或版本已更新")
        db.execute("INSERT INTO review_history VALUES (?,?,?,?,?,?,?)",
                   (review_id,expected+1,datetime.now(timezone.utc).isoformat(),reviewer,state,finding,evidence))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=ROOT/"reports/review.sqlite")
    sub=parser.add_subparsers(dest="action",required=True)
    inp=sub.add_parser("import");inp.add_argument("--cards",type=Path,default=ROOT/"reports/cms_review_cards.json")
    sub.add_parser("list")
    upd=sub.add_parser("feedback")
    upd.add_argument("id",type=int);upd.add_argument("revision",type=int)
    upd.add_argument("state",choices=["待补证","已复核","待审核"])
    for k in ("reviewer","finding","evidence"):
        upd.add_argument("--"+k,required=True)
    args=parser.parse_args()
    db=sqlite3.connect(args.db)
    try:
        db.executescript((ROOT/"design/schema.sql").read_text(encoding="utf-8"))
        if args.action=="import":
            intake(db,json.loads(args.cards.read_text(encoding="utf-8")))
        elif args.action=="feedback":
            feedback(db,args.id,args.revision,args.state,args.reviewer,args.finding,args.evidence)
        else:
            for row in db.execute("SELECT review_id,asset_id,state,revision,source_ref FROM review JOIN alarm_snapshot USING(snapshot_key) ORDER BY review_id"):
                print(*row,sep=" | ")
    finally:
        db.close()


if __name__=="__main__":
    main()
