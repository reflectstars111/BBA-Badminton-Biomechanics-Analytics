# 用户上传比赛的第三拍练习

Android 团队可直接打开[我的比赛](https://bba-api.reflectstars.dev/api/v1/practice/play?mine=1)。已登录后可在同一页面切换个人比赛与公开标注题。也可将查询参数换成 `?analysis=任务ID`，打开当前账号有权读取的已完成任务。令牌不能放进 URL。

基址为 `https://bba-api.reflectstars.dev/api/v1/`。下表路径相对基址，R 代表 `analyses/{id}`。所有请求带同一账号 Bearer 令牌。[OpenAPI](openapi.json) 含完整参数。现有上传、标定和异步分析流程无需更改，等待 report_ready。新任务在 worker 完成前提取站位特征。历史任务首次读取时补算并缓存，视频过期后不再可用。

## Android 接入顺序

|请求|用途|
|---|---|
|GET R/identity|读身份图、变化区间及待确认回合。旧 report 的身份字段为历史快照，以同 revision 的身份图为准。|
|GET R/training|一次返回 profile、settings、candidates、records、windows、questions 和成绩。没有题目时展示 reasons，保留可用的基线和站位编辑。|
|PUT R/training/identity|整份替换 settings，保存两个选手名、场次及少数回合的近端修正。返回重算后的单场结果。|
|GET R/training?against=另一个任务ID|对照同账号两场已绑定的比赛，返回两场基线和 A/B 题。若不是相同对阵的独立场次，显示 reasons。|
|GET questions[].clips[].preview_url|按站点根路径解析，保留查询参数。支持单段 Range。预览物理截到第二拍，播放器播完各段再允许选择。|
|POST R/training/{qid}/answer|请求体为 `{"choice":"ACTIVE"}` 等。跨场题在该地址也附加原来的 `?against=任务ID`。返回完整成绩和已答题的 result。|
|GET result.clips[].replay_url|答题后解锁三拍视频。clip_ms 用于片内跳转，source_frames 为对应分析任务的规范化原片帧号，从零起算。|

### 选手和换边

仅支持双端单打。默认按第一回合的近端、远端分别记为选手 1、选手 2。每回合分九段抽取双侧非插值追踪结果，利用肩髋关键点或人体框中部统计球衣颜色。两侧各至少四次稳定采样才参与外观匹配。程序同时比较站位保持与交换。机位切换也可能引起画面站位交换，因此 changes 表示相邻可辨认回合的近端发生变化。边界为前一回合结束至后一回合开始，单位是帧，不推断空档中的精确时刻。缺少特征或证据冲突的后续回合列入 unresolved_rallies，不进入选手统计。首回合按位置建立匿名参考，无法从球衣识别真实姓名。

method 为 appearance、user、catalog 或 unavailable。profile.players 将选手 ID 映射到昵称。profile.rallies 按 rally_id 提供 near、far 和原片区间。catalog 的 raw_start_frame、raw_end_frame 对应完整源片，其余对应上传原片。profile.fps 支持小数。手动保存示例：

```json
{
  "revision": 1,
  "profile_version": 0,
  "players": ["阿青", "小李"],
  "match": "校队联赛 12月21日 第一场",
  "near_by_rally": {"003": 2}
}
```

保存前从最新 settings 读取两个版本号。名字按第一回合的选手编号填写，near_by_rally 的键为真实回合 ID，值 1 或 2 为该回合的近端选手编号。删除某项恢复自动判断。players 为 null、match 为空字符串、near_by_rally 为空对象时恢复匿名模式。catalog 和 unavailable 不允许改绑。换账号不可沿用昵称 ID、题目或视频缓存。

### 自动出题与跨场关联

- 单场即可出题。每题一个片段，选择 ACTIVE、EVEN、PRESSURED 或 UNSURE。主动和半主动合并为主动，被动和半被动合并为受压。系统从当前报告中筛选通过标定、质量为 good 或 review、双方交替、原始事件和证据连续一致、球种和档位已知的三拍。过滤已人工改写或已标注压力的击球。同一题组不重复使用同一拍，最多 30 题。
- 同账号的历史任务按双侧外观提示 appearance_candidate，按同名组合提示 confirmed_pair。reversed_ends 表示参考服装左右两组在近远端是否颠倒。候选提示不能证明真实姓名或独立场次。对照入口应允许选取历史任务，并在无法出题时说明原因。
- 对照需双方昵称在两场中一致、站位完整、场次标识不同。昵称在本账号中用于关联，请为同名选手设置不同昵称。一个比赛的所有剪辑填同一场次名。对照时另校验源文件摘要和近似画面指纹，拦截同源及相同时间段的常见重编码。不同时间段的同场剪辑仍依赖正确的场次标识。合格样本自动按同一选手、对手、场端、起手档、前两拍球种、两段拍间隔各相差不超过 200 ms、第三拍主动与受压相反的规则配对。跨场题选择 A、B 或 UNSURE。
- 个人练习 method 为 upload_estimate_v1。成绩反映与分析系统的估计一致程度，和公开题库的 annotated_three_shot_v1 分开。profile.scoring_allowed 保留给独立核验题，不控制个人估计题，个人入口看 questions。counted 不含待核，分母为零显示“尚无计分题”。账号、任务、对照任务及 bank_id 共同标识本次练习。
- 首次提交锁定，同答案重发幂等。未取预览提交返回 409 PREVIEW_REQUIRED，答前索取完整片段返回 403 ANSWER_REQUIRED，改答返回 409 ALREADY_ANSWERED。服务器检查预览请求，播放完成由客户端判断。报告复核和身份修改使关联练习进度失效。409 TRAINING_CHANGED 或旧题 404 时重新加载，不能自动覆盖新映射。上传删除时级联清理，跨账号返回 404。视频按需生成，生成时请显示加载状态。

### 统计展示

records 按 match_id、player_id、k 关联。统计按人跨端汇总，分母为合格三拍窗口数，允许窗口重叠。连续施压 keep、创造机会 create、守转攻 escape 采用[公开题库的同口径计算](practice.md)。分母为零时省略该项，显示“无样本”。day 是任务创建的 UTC 日期。每份报告独立统计，不应把重复上传的记录直接相加。

## 联调验收示例

团队联调账号的历史记录中可按以下文件名检索。账号凭据和任务 ID 单独交付。示例受服务器上传保留期约束。

|上传文件|应观察到的结果|
|---|---|
|change-ends.mp4|三个识别回合，近端依次为选手 1、选手 2、选手 2。换边区间在第 552 至 764 帧之间。无符合连续性要求的三拍时显示原因，不填零分。|
|single-practice-13s.mp4|匿名外观关联，三个有效窗口，去重后两道单场题，选手 1 有一条创造机会基线。样本量为一，不用于概括选手水平。|

第一份是从同一场比赛换边前后截取的两个片段，拼接后的时间不可用于推断真实换边耗时。第二份是另一场的连续回合。两者选手不同，不应相互组为 A/B 题。跨场验证应使用同一对选手的不同场次。
