"""Export a read-only snapshot of the same sequences returned by the coach tools."""
import argparse
import json
from pathlib import Path

from scripts.build_native4 import read_rows,save,write_rows
from scripts.native4_zoom import read_json
from badminton_data_process.tactics import rally_review as rr
from badminton_data_process.webui.coach_session import CoachSession


def export(base):
    root = base/"rally_v3"
    clips = {Path(r["path"]).stem:r for r in read_rows(base/"segments.csv")}
    sources = {r["source_id"]:r["match"] for r in read_rows(base/"sources.csv")}
    records,counts = [],[]
    for tag in sources:
        s = CoachSession(read_json(root/tag/"webui_report.json"))
        for name in rr.GUIDE:
            for side in (("near",) if name in ("连续回合","补拍复核") else ("near","far")):
                found = rr.find(s,side,name)
                counts.append(dict(source=tag,query=name,side="both" if name in ("连续回合","补拍复核") else side,
                                   cases=len(found),matched=sum(kind=="球种组合" for _,kind,w in found)))
                if name=="补拍复核":
                    continue
                for n,kind,w in found:
                    key = s.index(n)
                    stem,rid = key
                    clip = clips[stem]
                    if s.clip(n)["path"].resolve()!=(base/clip["path"]).resolve():
                        raise ValueError("Clip does not match its segment")
                    items = []
                    for step in w:
                        raw = s.evidence[key].get(step.hit.frame,{}).get("exchange",{})
                        note = raw.get("reason","") if step.hit.source!="人工纠正" else ""
                        if name=="拉吊突击" and step.weak and not step.shot:
                            note += "。低分检索线索为"+step.weak+"，请核实"
                        items.append(dict(frame=step.hit.frame,side=step.side,level=step.level,shot=step.shot,
                                          review=step.review,source=step.source,observed=bool(step.hit.label),
                                          reason=note))
                    records.append(dict(tag=tag,stem=stem,rid=rid,video="../"+clip["path"],start=int(clip["start_frame"]),
                                        kind=kind,query=name,side="both" if name=="连续回合" else side,
                                        stop=w[-1].stop or "已到所选战术片段末拍",steps=items))
    records.sort(key=lambda r:-len(r["steps"]))
    payload = dict(sources=sources,guide=rr.GUIDE,records=records)
    page = Path(__file__).with_name("native4_exchanges.html").read_text(encoding="utf-8")
    encoded = json.dumps(payload,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    (root/"index.html").write_text(page.replace("__PAYLOAD__",encoded),encoding="utf-8")
    write_rows(root/"agent_cases.csv",counts)
    save(root/"review_index.json",payload)
    print(len(records),"search entries",flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,default=Path("runs/native4_v1"))
    export(parser.parse_args().base)
