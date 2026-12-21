# Android 0.9.3+ 真实第三拍预判与比赛基线

项目组可在手机或电脑打开[在线练习](https://bba-api.reflectstars.dev/api/v1/practice/play)，使用单独发放的账号。页面和原生客户端共享进度。接口基址为 `https://bba-api.reflectstars.dev/api/v1/`。除登录和网页外均带 Bearer 令牌。以下路径相对该基址，响应里的媒体路径则从站点根路径解析。[OpenAPI](openapi.json) 给出完整字段。

**个人上传支持已上线。** 请参阅[个人比赛训练 API](personal-training.md)。下文描述公开标注题库，两类成绩独立。

## 原生端接入

Android 0.9.2 的离线教学、普通报告观察题继续走原有逻辑。建议在训练页新增“真实对照”和“比赛基线”入口。服务器给出独立的标注对照题，`method=annotated_three_shot_v1`。不要在 Android 把标注题伪装成模型验证通过的 PairCandidate，或放宽 strictPracticePair。答题前没有第三拍信息，需单独建 DTO。题目按账号、bank_id 和 id 识别，切换账号清理播放器、答案与缓存。

|调用顺序|处理|
|---|---|
|GET practice|读 players、questions、correct、counted、skipped。未作答时 result 为空。可从第一道未答题继续。|
|分别 GET 两个 clips[].preview_url|原生播放器附带登录头，支持单段 Range。预览已物理裁到第二拍结束。first_two_ms 是片段内两次击球的时间。两段均播放到结束后启用选择，允许重播。|
|POST practice/{id}/answer|请求体为 `{"choice":"A"}`，可选 A、B 或 UNSURE。回答哪一段指定选手第三拍更主动。返回更新后的整份记分卡。网络超时可原样重试。|
|展示 result|answer 为参考答案，correct 为 true、false 或 null。按 clips[].replay_url 播完整三拍。clip_ms 用于片内定位，source_frames 用于追溯源视频。levels、strokes 按击球顺序排列。|
|GET practice/baselines|按 player_id 分组，再按 match_id 和 k 比较，禁止混入本地训练自记。sources 可按 match_id 关联赛事、换边和原始帧。|
|GET analyses/{id}/identity|普通报告按当前账号及任务读取身份图。先对齐 revision，再用 rally_id 关联。未确认身份时保留近远端称谓。|

每题每账号首次作答锁定。待核也会揭晓，不进入分母。正确率为 correct / counted，分母为零显示“尚无计分题”。后台记录两段预览请求，不能据此声称用户完整观看，播放完成由客户端判断。答前访问完整视频返回 403 ANSWER_REQUIRED。未取两段预览返回 409 PREVIEW_REQUIRED，修改已交答案返回 409 ALREADY_ANSWERED，应重新获取进度。跨账号题目或报告返回 404。题库未安装时返回 404 PRACTICE_UNAVAILABLE，可保留原来的单组观察。401 重新登录。

## 数据、身份和换边

使用 [FineBadminton-20K](https://huggingface.co/datasets/iLearn-Lab/Finebadminton-20K) 的公开标注和视频，固定版本 `72cae601e08c83ee8ec7e19f8fd7850e9158af7d`。来源为 He 等人的 FineBadminton（ACM Multimedia 2025）。[交手记录](https://lebadiste.fr/h2h/viktor-axelsen-25831-vs-lei-lan-xi-91673)与转播比分、场地、球衣及逐拍身份交叉核对。安赛龙为 viktor-axelsen，雷兰曦为 lei-lan-xi。以下使用源标注数组的零基索引，区间左闭右开。

|片源与场次|核对过的近端区间|纳入回合 / 有效三拍窗口|
|---|---|---|
|0003 · 2024-09-18 中国公开赛|[0,25) 安赛龙，[25,39) 雷兰曦，[39,45) 安赛龙，[45,50) 雷兰曦|50 / 345|
|0054 · 2024-11-14 熊本大师赛|[0,20) 雷兰曦，[20,38) 安赛龙|33 / 135|

熊本站 21 为特写，29、31、36 的站位标注与画面冲突，37 缺失姓名，均剔除。该源只覆盖前两局的部分回合。标注空档不推断站位。sources[].rallies 逐回合给出 game、near、far 和源帧半开区间，30 fps。source_id 为原文件 SHA-256。两侧的 match_id 和 source_id 都必须不同，重新编码不构成独立场次。另行核查的 0026 和 0055 为同场不同版本，未入库。

**已有报告**的身份映射按上传文件指纹匹配，覆盖原交付包 v1_027、v1_two_rallies、v2_044、v3_055、v4_009。旧任务按服务器规范化视频摘要识别。v1 两个剪辑共享同一个 match_id 和 source_id。changes 给出原片中换边前后两个已观察片段的帧边界和近端身份，不能在中间空档自行插值。raw_start_frame 和 raw_end_frame 为该回合在完整源片中的帧区间。历史 report 快照中的 identity_confirmed 保持原值，身份展示以同版本 identity 接口为准。已知姓名并不保证有独立对照片源，普通任务的 scoring_allowed 保持 false。未知文件、改名冒充、单端、未经核验的时间轴不授予身份。

## 预判与统计口径

首批 12 道题，每题来自两场不同比赛。要求同一选手及对手、同一场端、相同起手档和前两拍球种，两段各自相邻拍间隔差不超过 200 毫秒，第三拍分别主动和受压。题间按原始片源加击球帧去重。题目预览及揭晓视频分别编码，顺序按账号固定。计分衡量用户判断与标签规则的一致性。

战术档位根据原始击球类型及战术动作标注推导。杀球、扑球、高点抢网或拦截记主动 A，passive 或 defensive 记受压 P，其余已知球种未触发上述条件记中性 N。冲突标签、未知球种、挥空及时间不连续的三拍窗口剔除。中性是统计默认档。判断不等于该分胜负，也不是模型准确率。

比赛基线以有效连续三拍为样本，第一和第三拍为同一人。允许相邻窗口重叠。按每场每人返回三项指标，共 12 条记录。

|k|total 分母|success 分子|
|---|---|---|
|keep 连续施压|前两拍为 AP|第三拍仍为 A|
|create 创造机会|第一拍为 N 或 P|第二拍为 P|
|escape 守转攻|第一拍为 P|第三拍为 A|

验收例：安赛龙在中国公开赛的连续施压为 20/39，熊本为 4/8。显示次数和分母，避免把小样本差异概括成整体水平变化。此处统计来自标注覆盖区间，不代表全场全部回合。

## 运维复现

将上述数据集版本的 videos/0003.mp4、videos/0054.mp4、finebadminton-20K/0003_updated.json 和 0054_updated.json 放到同一私有目录。在 badmintondataprocess 运行下方命令。输出目录须为新目录。

```bash
PYTHONPATH=src python -m badminton_data_process.mobile.practice_bank /private/inputs /private/new-bank
```

校验输入摘要、站位、拍序、题目和视频帧数。将生成的 bank.json 和 48 段短片部署在 BBA_MOBILE_HOME/practice-v1，启动 API 时校验文件。保留旧包以便回滚，替换题库会改变 bank_id 和进度键。数据库新增 practice_progress，账号间隔离，题库与用户上传清理周期独立。公开仓库不包含视频、密码或令牌。新增赛事素材用于内部验证，未并入此前九段参赛展示确认范围。