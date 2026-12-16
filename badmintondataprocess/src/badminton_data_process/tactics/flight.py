"""Observed 30 fps Native04 shuttle continuity checks."""
import math


def flight_break(tracks,first,end):
    """Do not infer a single exchange across a gap, hidden turn or camera jump."""
    if first<0 or end>=len(tracks) or first>=end:
        return "球路区间无效"
    if end-first>76:
        return "拍间隔偏长"
    valid=[(int(t["frame_id"]),float(t["x"]),float(t["y"])) for t in tracks[first:end+1]
           if t["visibility"]=="1"]
    if len(valid)<.60*(end-first+1):
        return "拍间球点稀疏"
    for (i,x,y),(j,u,v) in zip(valid,valid[1:]):
        if j-i>5 and (max(y,v)>95 or j-i>23):
            return "中段球点缺失"
        if math.hypot(x-u,y-v)/(j-i)>115:
            return "中段球点跳变"
    for i,x,y in valid:
        if not first+6<=i<=end-6:
            continue
        if (any(3<=i-j<=5 and y-v>28 for j,_,v in valid)
                and any(3<=j-i<=5 and y-v>28 for j,_,v in valid)):
            return "中途再次折返，核查漏拍"
    return ""
