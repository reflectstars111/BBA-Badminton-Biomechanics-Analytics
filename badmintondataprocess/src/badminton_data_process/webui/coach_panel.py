"""Gradio bindings for the post-match coaching workspace."""
from __future__ import annotations

from html import escape
from pathlib import Path
from uuid import uuid4

from badminton_data_process.core.io import read_json
from badminton_data_process.tactics import coach_tools as tools
from badminton_data_process.tactics import rally_review, player_coach, turns as turn_tools
from badminton_data_process.tactics.agent import SIDES
from .coach_media import cut_video, full_video, metadata
from .stroke_review import contact_preview
from .coach_session import CoachSession, PRESSURE, TYPES, UNKNOWN, label
from .stroke_fallback import _write_atomic
from .tactical_review import render_review


def summary(session):
    pieces = []
    for size, row in session.coverage["windows"].items():
        pieces.append(f"{size} 拍齐全 {row['complete']}/{row['total']} 组，差一拍 {row['one_missing']} 组")
    caution = ("**预标注复核**　球种提示须回看确认，自动建议不进入正式球种统计。"
               if session.report.get("native04_provisional") else "")
    if session.report.get("exchange_version") and not session.blind:
        groups = rally_review.find(session,"near","连续回合")
        longest = max((len(w) for _,_,w in groups),default=0)
        caution += f"\n\n**连续片段候选**　{len(groups)} 组，最长 {longest} 拍。下列齐全数按已定球种统计。\n\n"
    mapping = session.report.get("player_map")
    if mapping and not session.blind:
        a,b = map(escape,mapping["names"])
        if session.report.get("initiative_view_model"):
            caution += f"**机位校正 V5**　输入「{a}的改判」或「{b}的敏感拍」查看幅度和原片。\n\n"
        assigned = sum(x["index"] is not None for x in mapping["by_stem"].values())
        turns = "、".join(mapping["turns"]) or "未检出"
        caution += (f"**首段近端 {a}　首段远端 {b}**　服装归人 {assigned}/{len(mapping['by_stem'])} 段。"
                    f"换边后首段 {turns}。可问「{a}的训练计划」「{b}的对手怎么应对」。\n\n")
    return (caution + f"**{escape(session.run.name)}**　" + "。".join(pieces)
            + f"。工作台已保存 {len(session.actions)} 次操作。候选窗口可重叠。")


def _preferred(session):
    if session.gaps:
        stem, rally, frame = next(iter(session.gaps))
        return session.keys.index((stem, rally)), frame
    return next(((i, g[0].frame) for i, g in enumerate(session.groups.values()) if g), (0, 0))


def install(gr, report_state, initial_report=None):
    blind = initial_report is not None and Path(initial_report).name == "manifest.json"
    state = gr.State(None)
    results = gr.State([])
    if not blind:
        gr.Markdown("### 教练工作台\n取当前报告和已保存的球种纠正作为起点。工作台独立保存复核版本，"
                    "不会改写模型输出。换场分析或在原面板改标签后请重新载入。")
    load = gr.Button("载入待标注片段" if blind else "载入比赛并定位优先复核帧", variant="primary")
    archives = {}
    if initial_report and not blind:
        root = Path(initial_report).resolve().parent.parent
        if root.name in ("validated_experiments", "contact_v2", "rally_v3", "profiles_v4", "profiles_v5"):
            archives = {tag:root/tag/"webui_report.json" for tag in ("v1","v2","v3","v4")
                        if (root/tag/"webui_report.json").is_file()}
    sequences = bool(archives) and root.name in ("rally_v3", "profiles_v4", "profiles_v5")
    personal = bool(archives) and root.name in ("profiles_v4", "profiles_v5")
    if archives:
        with gr.Row():
            source = gr.Radio(list(archives), value=Path(initial_report).parent.name, label="原片编号")
            switch = gr.Button("切换到所选原片")
    if blind:
        gr.Markdown("**独立标注模式**　固定使用启动时指定的片段，不读取模型候选。先核实画面是连续完整回合，"
                    "用补拍记录每次触球。跨切镜或残缺片段不要标记完成。")
    status = gr.Markdown()
    with gr.Group(visible=False) as panel:
        if not blind:
            with gr.Accordion("下一拍 · 攻防复盘、预判练习与训练记录", open=True):
                gr.Markdown("基于本次载入和已保存的复核生成独立页面。已有选手映射时直接生成。"
                            "其他比赛默认按站位复盘，确认身份和换边后才会自动配对。")
                with gr.Accordion("自行指定选手与换边（选填）", open=False):
                    with gr.Row():
                        trainee = gr.Textbox(label="选手代号")
                        opening = gr.Radio([("近端","near"),("远端","far")],value="near",label="首段站位")
                        swaps = gr.Textbox(label="换边后首个回合序号，以逗号分隔")
                    override = gr.Checkbox(label="确认此代号、站位与换边，仅用于此次生成")
                with gr.Row():
                    prepare = gr.Button("生成下一拍训练页")
                    page = gr.File(label="下载后用本机浏览器打开，视频仍从本地读取",interactive=False)
        with gr.Row():
            rally = gr.Dropdown(label="回合（序号用于确认换边）", interactive=True)
            selected = gr.Dropdown(label="候选帧（按可补全窗口数排序）", interactive=True)
            jump = gr.Button("定位最优先候选", visible=not blind)
        with gr.Row():
            lag = gr.Number(label="声音相对画面延迟（毫秒，留空自动估计）", value=None)
            listen = gr.Button("分析本回合音轨")
        audio = gr.Markdown()
        if not blind:
            gr.Markdown("**触球处境**　按相对肩高、躯干倾斜、横向伸展和可用步法证据估计。"
                        " **出球后主动权**　根据对手下一拍回看推断。橙色为估计，青色为人工。"
                        "选择“无法判断”可屏蔽推断，选“未标注”可恢复。")
        table = gr.Dataframe(headers=["帧", "击球方", "球种", "来源", "可补三拍 / 五拍", "音差 ms",
                                      "至下拍 / 接球方位移", "触球处境", "出球后主动权", "判断依据与复核提示"],
                             interactive=False, wrap=True, datatype=["str"]*10, label="回合时间轴",
                             elem_classes=["report-table"])
        timeline = gr.HTML()
        with gr.Row():
            frame = gr.Number(label="回合内帧号（可输入漏拍位置）", precision=0, minimum=0)
            watch = gr.Button("回看该帧前后 4 秒")
            full = gr.Button("播放完整回合")
        still = gr.Image(label="指定帧与前后画面（修改帧号后点击查看）", interactive=False)
        preview = gr.Button("精确查看输入帧")
        playback = gr.Video(label="回合回看", interactive=False)
        playback_note = gr.Markdown()
        with gr.Row():
            side = gr.Radio([("近端", "near"), ("远端", "far")], label="击球方")
            stroke = gr.Dropdown(list(TYPES), label="核对球种", interactive=True)
            pressure = gr.Dropdown(list(PRESSURE), value=PRESSURE[0], label="本拍之后的主动权", interactive=True)
        with gr.Row():
            operation = gr.Radio([("确认或改方", "confirm"), ("补拍", "add"), ("排除误检", "exclude"),
                                  ("只标主动权", "pressure")], value="confirm", label="复核操作")
            save = gr.Button("保存并重算", variant="primary")
            undo = gr.Button("撤销上一步")
        with gr.Row():
            export = gr.Button("导出复核 CSV")
            csv_file = gr.File(label="本次复核结果", interactive=False)
        with gr.Row(visible=blind):
            checked = gr.Checkbox(label="我已完整核对当前回合的所有触球（空回合表示确认无击球）")
            finish = gr.Button("标记本回合完成")
        with gr.Accordion("工作台版技战术报告", open=False):
            recommend = gr.Button("请本地 AI 从已有证据中选择练习")
            report_text = gr.Markdown()
        gr.Markdown("### 球路检索与对照剪辑\n按问题中的球种或战术检索。优先配对前两拍相同、第三拍不同的案例。")
        if not blind:
            gr.Markdown("也可以问“哪些过渡后摆脱了被动”“哪一拍丢掉主动权”“高点击球就一定主动吗”。"
                        "这些问题直接查本地羽毛球知识库和逐拍记录。")
            if archives:
                if sequences:
                    gr.Markdown("**连续回合**　“连续回合”和“补拍复核”覆盖双方。检索控网抢攻、拉吊突击或防守反击时，"
                                "先选发起方。首拍在第 1 秒，剪辑保留至末拍后 1 秒，边界不足时用静帧补齐。")
                if personal:
                    gr.Markdown("**跨换边查人**　输入本场姓名或首段近端、首段远端，可查个人画像、训练计划、"
                                "主动权得失、对手应对或战术片段。点名时自动跟随换边，忽略发起方选项。")
                if root.name in ("contact_v2","rally_v3") or personal:
                    gr.Markdown("**重点复核**　输入“局部复检”“遮挡复核”“轻拨复核”或“易混球复核”，"
                                "选中片段 A 后可定位到逐帧复核区。")
                gr.Markdown("试试“哪些球让对手被动”“哪些进攻后反而被动”“疑似吊球”“哪些地方漏拍”。"
                            "复核时请按画面选择近端或远端，换边后同一端的球员会改变。")
        use_model = gr.Checkbox(label="AI 检索（向配置的 Ollama 发送问题文本，不可用时按关键词或本机语义匹配）")
        with gr.Row():
            who = gr.Radio([("近端", "near"), ("远端", "far")], value="near", label="发起方")
            query = gr.Textbox(label="复盘问题", value="首段近端的训练计划" if personal else
                               "连续回合" if sequences else
                               "哪些球让对手被动？" if archives else "放网后对手怎么回？")
            ask = gr.Button("查找证据")
        if personal:
            gr.Examples(examples=[[q] for q in ["首段近端的攻防转折","首段近端的下一拍","首段远端施压后受压",
                        "首段近端连续施压","首段远端守转攻"]],inputs=[query],label="按选手查三拍")
        if sequences:
            gr.Examples(examples=[[q] for q in rally_review.GUIDE],inputs=[query],label="连续片段与战术线索")
        reply = gr.Markdown()
        with gr.Row():
            left = gr.Dropdown(label="片段 A", interactive=True)
            right = gr.Dropdown(label="片段 B（可选）", interactive=True)
            cut = gr.Button("生成单段或并排视频")
            focus = gr.Button("定位片段 A 到逐帧复核区")
        explanation = gr.Markdown()
        comparison = gr.Video(label="原片对照（第 1 秒为起始击球）", interactive=False)
        with gr.Accordion("确认换边并对比历史画像", open=False):
            with gr.Row():
                alias = gr.Textbox(label="球员代号")
                initial = gr.Radio([("近端", "near"), ("远端", "far")], label="本方首回合场地角色")
                turns = gr.Textbox(label="每次换边后第一回合的序号，例如 8,15。未换边留空")
            confirmed = gr.Checkbox(label="已确认球员身份和换边记录")
            history = gr.File(label="该球员上一次的画像（选填）", type="binary", file_types=[".json"])
            profile = gr.Button("生成双方画像")
            portrait = gr.Markdown()
            snapshot = gr.File(label="导出本次画像", interactive=False)

    def require(s):
        if not s:
            raise gr.Error("请先载入比赛。")
        return s

    def safe(fn):
        from functools import wraps
        @wraps(fn)
        def wrapped(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
                raise gr.Error(str(exc)) from exc
        return wrapped

    def fields(s, idx, f):
        key = require(s).index(idx)
        hit = next((v for v in s.groups[key] if v.frame == f), None)
        return (f if f is not None else 0, hit.side if hit and hit.side in SIDES else None,
                hit.label if hit and hit.label in TYPES else UNKNOWN,
                s.pressure.get((*key, f), PRESSURE[0]), "confirm" if hit else "add", None, False, "")

    def show(s, idx, preferred=None):
        key = require(s).index(idx)
        group = s.groups[key]
        def gain(hit):
            return sum(s.gaps.get((*key, hit.frame), (0, 0)))
        ordered = sorted(group, key=lambda hit: -gain(hit))
        choices = [(f"第 {hit.frame} 帧　{label(hit)}" + (f"　涉及 {gain(hit)} 组" if gain(hit) else ""),
                    hit.frame) for hit in ordered]
        f = preferred if preferred in {h.frame for h in group} else (ordered[0].frame if ordered else None)
        sound = s.sound.get(key, {})
        note = sound.get("note", "可按需读取原片音轨。声音不自动计为击球。")
        for hit in sound.get("missing", []):
            choices.append((f"疑似漏拍　第 {hit['frame']} 帧　{SIDES[hit['side']]}待核", hit["frame"]))
            note += (f"　**疑似漏拍**　第 {hit['left']} 与 {hit['right']} 帧之间，"
                     f"请从候选帧中选择第 {hit['frame']} 帧，核对{SIDES[hit['side']]}是否击球。"
                     f"球路转折 {hit['angle']}°，音差 {hit['audio_ms']:+d} ms。")
        if s.blind:
            note = ("本回合已核完。" if key in s.finished else "本回合尚未核完。") + note
        if sound.get("extra"):
            note += "　远离已有候选的声音帧（前 12 个）　" + "、".join(map(str, sound["extra"][:12]))
        return (gr.update(choices=choices, value=f), note, s.table(idx), tools.pressure_chart(s, key),
                *fields(s, idx, f))

    def refresh(s, idx=None, f=None):
        if idx is None:
            idx, f = _preferred(s)
        choices = [(f"{i+1}　{'片段' if s.blind else '回合'} {k[1]}（{len(s.groups[k])} 拍）"
                    + ("　已核完" if k in s.finished else ""), i) for i, k in enumerate(s.keys)]
        reset = gr.update(choices=[], value=None)
        return (s, summary(s), gr.update(visible=True), gr.update(choices=choices, value=idx), *show(s, idx, f),
                render_review(s.tactics()), [], "", reset, reset, None, "", None, "", None)

    def load_report(current):
        if blind:
            return refresh(CoachSession({"run_dir": str(Path(initial_report).resolve().parent),
                                         "blind_annotation": True}))
        if not current:
            if not initial_report:
                raise ValueError("完成分析后再载入，或启动时指定已有报告。")
            path = Path(initial_report).resolve()
            current = dict(read_json(path), run_dir=str(path.parent))
        return refresh(CoachSession(current))

    def change(s, idx, f, op, role, kind, marker):
        require(s).edit(idx, f, op, role, kind, marker)
        return refresh(s, idx, f)

    def revert(s):
        require(s).undo()
        return refresh(s)

    def inspect(s, idx, offset):
        require(s).listen(idx, offset)
        return s, *show(s, idx)

    def complete(s, idx, ok):
        require(s).finish(idx, ok)
        return refresh(s, idx)

    def lookup(s, idx, f):
        import json
        stem, rid = require(s).index(idx)
        _, count = metadata(s.clip(idx)["path"])
        if f is None or not 0 <= int(f) < count:
            raise ValueError(f"回合帧范围为 0 到 {count-1}。")
        return contact_preview(s.report, json.dumps([stem, rid, "", int(f), 0]))

    def search(s, role, question, ai):
        text, cases = tools.answer(require(s), role, question or "", use_model=ai)
        from badminton_data_process.tactics.reply_review import hint_for
        player = player_coach.request(s, question or "")
        sequence = player or (s.report.get("exchange_version") and rally_review.intent(question or ""))
        views = {}
        def caption(n, hit):
            key = s.index(n)
            group = s.groups[key]
            if sequence:
                if n not in views:
                    views[n] = {step.hit.frame:step for step in rally_review.steps(s,key)}
                step = views[n][hit.frame]
                if player:
                    mapping = s.report["player_map"]
                    who = mapping["names"][mapping["by_stem"][key[0]]["index"] ^ int(step.side=="far")]
                    view = s.evidence.get(key,{}).get(hit.frame,{}).get("exchange",{}).get("view")
                    if view and hit.source!="人工纠正" and view["before"]!=step.level:
                        return who+" "+step.caption()+f"（原{view['before']}）"
                    return who+" "+step.caption()
                return (("补查·" if step.review else "")+("疑似" if step.shot and not hit.label else "")
                        +(step.shot or SIDES.get(step.side,"待核")))
            contrast = hint_for(s,key,group,group.index(hit),contrast=True)
            if contrast:
                return f"待核 {contrast['top']} / {contrast['second']}"
            hint = hint_for(s, key, group, group.index(hit))
            if hint:
                return "疑似" + hint["suggestion"]
            if not hit.label and s.evidence.get(key, {}).get(hit.frame, {}).get("proposal") == "zoom_contact":
                if not s.evidence[key][hit.frame].get("role_hint"):
                    return "复检 · 击球方未知"
                return "局部复检"
            if not hit.label and s.evidence.get(key, {}).get(hit.frame, {}).get("proposal") == "audio_velocity":
                return "疑似漏拍"
            return label(hit)
        choices = [(f"回合 {w[0].rally}　第 {w[0].frame} 帧　" + (f"{len(w)} 拍 · " if sequence else "")
                    + " → ".join(caption(n,x) for x in w), i)
                   for i, (n, w) in enumerate(cases)]
        if turn_tools.intent(question or "")=="pair" and len(cases)>=2:
            a,b = 0,1
        elif turn_tools.intent(question or ""):
            a,b = 0,None
        else:
            a, b = tools.compare_pair(cases)
        return (cases, text, gr.update(choices=choices, value=a if cases else None),
                gr.update(choices=[("不对照", -1), *choices], value=b if b is not None else -1), None, "")

    def focus_case(s, cases, a):
        if a is None or not cases:
            raise ValueError("请先检索并选择片段 A。")
        idx, window = cases[a]
        key = require(s).index(idx)
        group = s.groups[key]
        if window[0] not in group or group[group.index(window[0]):group.index(window[0])+len(window)]!=window:
            raise ValueError("候选已更新，请重新检索。")
        f = window[0].frame
        message = f"已定位到回合 {escape(key[1])} 第 {f} 帧。请到上方逐帧复核区核对击球方和球种。"
        video = cut_video(s.run,[(s.clip(idx),f)],last_frames=[window[-1].frame])
        return (idx, *show(s, idx, f), video, message, message)

    def clips(s, cases, a, b):
        if a is None or not cases or a == b:
            raise ValueError("请选择片段，双画面需选择两段不同录像。")
        samples, lines, ends = [], [], []
        for n in ([a] if b in (None, -1) else [a, b]):
            idx, w = cases[n]
            key = s.index(idx)
            group = s.groups[key]
            if ((w[0].stem, w[0].rally) != key or w[0] not in group or
                    group[group.index(w[0]):group.index(w[0])+len(w)]!=w):
                raise ValueError("候选已更新，请重新检索。")
            samples.append((s.clip(idx), w[0].frame))
            ends.append(w[-1].frame)
            if s.report.get("exchange_version") and len(w)>=3:
                view = {e.hit.frame:e for e in rally_review.steps(s,key)}
                lines.append(f"回合 {escape(w[0].rally)} · {len(w)} 拍　"+" → ".join(
                    f"{hit.frame} {view[hit.frame].caption()}" for hit in w))
            else:
                lines.append(f"回合 {escape(w[0].rally)}，第 {w[0].frame} 帧。"+tools.context(s, key, w[0].frame))
        return cut_video(s.run, samples, last_frames=ends), "\n\n".join(lines)

    def picture(s, name, role, changes, ok, prev):
        data = tools.profile(require(s), name, role, changes, ok)
        text = tools.describe_profile(data, prev)
        path = s.folder / f"profile-{uuid4().hex[:8]}.json"
        _write_atomic(path, data)
        return text, str(path)

    inputs = [state, rally]
    edits = [frame, side, stroke, pressure, operation, playback, checked, playback_note]
    row = [selected, audio, table, timeline, *edits]
    all_out = [state, status, panel, rally, *row, report_text, results, reply, left, right,
               comparison, explanation, csv_file, portrait, snapshot]
    def bind(event, fn, ins, outs):
        event(safe(fn), ins, outs, api_name=False, concurrency_id="coach", concurrency_limit=1)
    bind(load.click, load_report, [report_state], all_out)
    if not blind:
        from .next_shot import export_page
        def make_page(s, name, side, changes, ok):
            return export_page(require(s), name, side, changes, ok)
        bind(prepare.click, make_page, [state,trainee,opening,swaps,override], [page])
        def reset_page():
            return None, "", "near", "", False
        for event in ([load.click,report_state.change]+([switch.click] if archives else [])):
            event(reset_page, [], [page,trainee,opening,swaps,override], api_name=False)
        for event in (save.click,undo.click):
            event(lambda:None, [], [page], api_name=False)
    if archives:
        def load_archive(tag):
            path = archives[tag]
            data = read_json(path)
            if not data.get("native04_provisional") or data.get("run_id") != tag:
                raise ValueError("原片编号与报告不一致。")
            return (*load_report(dict(data,run_dir=str(path.parent))), None, "", None, False)
        bind(switch.click, load_archive, [source], [*all_out, playback, playback_note, still, confirmed])
    bind(rally.input, lambda s, i: show(s, i), inputs, row)
    bind(selected.input, fields, [*inputs, selected], edits)
    bind(jump.click, lambda s: refresh(require(s)), [state], all_out)
    bind(watch.click, lambda s, i, f: (require(s).preview(i, f), "指定帧位于第 1 秒，片段边界以静帧补齐。"),
         [*inputs, frame], [playback, playback_note])
    bind(full.click, lambda s, i: full_video(require(s).run, s.clip(i)), inputs, [playback, playback_note])
    bind(preview.click, lookup, [*inputs, frame], still)
    frame.change(lambda: None, [], still, api_name=False)
    rally.change(lambda: None, [], still, api_name=False)
    bind(finish.click, complete, [*inputs, checked], all_out)
    bind(listen.click, inspect, [*inputs, lag], [state, *row])
    bind(save.click, change, [*inputs, frame, operation, side, stroke, pressure], all_out)
    bind(undo.click, revert, [state], all_out)
    bind(recommend.click, lambda s: render_review(require(s).tactics(True)), [state], report_text)
    bind(export.click, lambda s: require(s).export(), [state], csv_file)
    bind(ask.click, search, [state, who, query, use_model], [results, reply, left, right, comparison, explanation])
    bind(cut.click, clips, [state, results, left, right], [comparison, explanation])
    bind(focus.click, focus_case, [state, results, left], [rally, *row, playback, playback_note, explanation])
    bind(profile.click, picture, [state, alias, initial, turns, confirmed, history], [portrait, snapshot])
    report_state.change(lambda: (None, gr.update(visible=False), "", [], False),
                        [], [state, panel, status, results, confirmed], api_name=False)
