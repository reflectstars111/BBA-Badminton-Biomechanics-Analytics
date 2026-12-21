# Android 真实联调指南

标定完成后请按[整场比赛分析与进度联调](match-analysis.md)提交一次任务，保留 analysis_id，等 report_ready 后读取报告。双卡调度由服务器完成。

**上传完成后立即跟进 [视频准备与标定](video-preparation.md)**。complete 后前 5 次每隔 1 秒查询状态，之后间隔 5 秒。ready 时立即取 upload.upload_id 请求标定预览。兼容视频会保留原视频流，界面统一显示“正在准备视频”。

**公网加速已上线**。建会话和查询进度时解析 `edge_permit` 与 `parallelism`。有凭据时使用 [加速 PUT](edge/openapi.json)，最多 12 路，并为 OkHttp 配置足够的单主机并发数。无凭据或加速失败时保留相同片号，降到 3 路标准 PUT。不要仅把原 URL 的并发数调高。

**先接入 [大文件分片上传](resumable-upload.md)**。公网视频走 `transfers`，以 状态为 `ready` 时的 `upload` 的内容对接原有标定。可用 [浏览器](https://bba-api.reflectstars.dev/api/v1/upload) 或 [命令行](upload.py) 验证。Android 参考 [ResumableUpload.kt](ResumableUpload.kt)。

**用户上传比赛**请优先接入[个人预判、自动换边与比赛基线](personal-training.md)。[浏览器联调入口](https://bba-api.reflectstars.dev/api/v1/practice/play?mine=1) 默认选择已完成的个人比赛。标定、任务、报告接口保持兼容。

0.9.3+ 新增[真实预判、选手换边及比赛基线](practice.md)。可以先用手机访问[在线练习](https://bba-api.reflectstars.dev/api/v1/practice/play)。登录后先看两段、再作答解锁第三拍。普通报告单独读取 `GET analyses/{id}/identity`，切勿从近远端直接推断选手身份。

竞赛联网构建可在 android-client 运行 `.\gradlew.bat :app:assembleRelease "-PbbaReleaseApiUrl=https://bba-api.reflectstars.dev/api/v1/"`，由团队签名并真机验收。当前联调与竞赛配置共用服务。

## 连接与验收

Test 地址为 `https://bba-api.reflectstars.dev/api/v1/`。末尾斜杠参与构建校验。在 `android-client` 目录执行下方命令，安装后到“我的”切换 Test。Debug 默认的 Offline Demo 使用独立样例，不能据此判断服务器是否在线。

```powershell
.\gradlew.bat :app:assembleDebug "-PbbaTestApiUrl=https://bba-api.reflectstars.dev/api/v1/"
```

从电脑访问[健康检查](https://bba-api.reflectstars.dev/api/v1/health)。公网分片上限 10 GiB，旧版整包上限 90 MiB，会话 24 小时，视频及报告按 30 天策略清理。自助注册关闭，账号由团队私发。健康检查反映 API 存活。GPU 和教练推理通过下文的真实任务及问答验证。

在 Python 3.10 及以上版本执行 `python -X utf8 check_api.py 账号A 任务A 账号B 任务B`，按提示输入密码。脚本不依赖第三方包，检查两个账号的访问隔离、媒体分段读取、回合质量、图表、双向跳转、教练问答和令牌撤销。选用两条各自账号有权查看、成片与报告齐全的成功任务。若示例过期，从 `GET /analyses` 重新获取或新建任务。

[OpenAPI](openapi.json) 的路径已经包含 `/api/v1`。下文业务路径相对 API Base URL。登录后携带 `Authorization: Bearer <access_token>`。媒体地址用返回值相对站点根域名解析，不重复拼前缀。图片和播放器也带同一账号的请求头，切换账号清除私有缓存。未登录返回 401，跨账号读取返回 404。

## 改动对照

| 原有接口或字段 | 新增数据 | Android 建议 |
|---|---|---|
| `POST /analyses/{id}/questions` | `engine`、`model`、`fallback_reason` | 用 engine 判定是否实际调用模型 |
| `GET /analyses/{id}/report` | `timeline` | 本地缓存片段表，切换播放器时定位 |
| `GET /analyses/{id}/seek` | 新接口，支持两个方向 | 按需查询目标时间，不逐帧请求 |
| `charts` | 同级 `chart_metadata[]` | 继续兼容旧的图表字典 |
| `rallies[]` | 每个回合的 `quality` | 标注可用性、覆盖率和具体原因 |

原来的 `answer`、`mode`、`evidence_ids`、`charts` 和媒体字段继续返回。新字段建议在 Kotlin DTO 中设为可空或提供默认值，兼容旧缓存和离线样例。保持 `rally_id` 为字符串，保留前导零。收到复核响应后用新 revision 刷新报告，避免把旧证据跳到新版本。

## 教练问答

```http
POST /api/v1/analyses/{id}/questions
Content-Type: application/json

{"side":"near","query":"网前小球后对手怎么回？"}
```

`mode=coach|report` 表示检索路径。`engine=llm` 表示本机 Qwen2.5-VL-3B-Instruct 在证据允许的范围内选择了训练方案，并生成回看问题，`model` 是所用模型。模型读取结构化片段、问题和报告摘要，视频不发给模型。具体动作处方来自训练库。原始统计、引用、样本量和版本由服务端保留。建议供训练参考，候选球种需要复核。

`engine=rules` 时仍显示 answer。若 `fallback_reason` 为 `no_evidence`，显示“没有匹配证据”。`busy`、`timeout`、`model_unavailable` 和 `invalid_output` 分别表示忙、超时、模型不可用和输出未通过检查。模型关闭时该字段可为空。使用本次响应内的 `evidence` 解析 `evidence_ids`，无证据时隐藏跳转。练习卡片按 `coach_cards[].drill` 和同卡 `evidence_ids` 关联。

## 两条时间轴

原片指服务器准备好的 `media_url`。成片指 `analysis_video_url`。事件原片毫秒数为 `rally.source_start_ms + event.time_ms`。仅在 `timeline.status=verified` 时启用联动。每个 `segments[]` 记录回合 ID 以及原片和成片的开始、结束帧及毫秒数，所有区间左闭右开。以源侧命中的区间为准，按区间比例换算后取整，最大值限制在目标终点前 1 ms。反向交换两个区间。无需用整场总时长推算。

```http
GET /api/v1/analyses/{id}/seek?from_track=source&time_ms=5000
GET /api/v1/analyses/{id}/seek?from_track=analysis&time_ms=1000
```

返回 `mapped`、`rally_id`、`source_ms`、`analysis_ms` 和 `reason`。未映射时返回 HTTP 200、`mapped=false` 和原因，保留当前播放器位置。不要跳到零秒或最近回合。未完成任务返回 409，参数错误返回 422。无成片、渲染记录不完整或校验失败时，显示原片和原因。旧报告只在单回合、帧率和帧数相符时补建映射。

## 图表归属和回合质量

`chart_metadata[]` 含 `key`、`url`、`metric`、`scope`、`side`、`rally_id`。按 key 关联 `charts`。scope 为 `match`、`rally` 或 `unknown`。全场统计的回合 ID 为空。side 为 `near`、`far`、`both`、`none`（球等非选手指标）或 `unknown`。近远端表示场地角色。未知归属在整体报告中展示。动作阶段按 `rallies[].rally_id` 和 `phases[].side` 关联。

`quality.coverage` 中 near、far、shuttle 各自取有效原始观测帧数除以本回合帧数，不计补插。标定通过且三项齐全时，`score` 为最低覆盖率乘 100 向下取整。80 分及以上为 good，50 到 79 为 review，低于 50 为 poor。缺标定或统计时为 unavailable，分数为空。始终展示 `reasons`。任务层的 reason 继续表示整项任务状态。

`confidence` 是观测完整性的经验等级。对应 high、medium、low 和 unknown，短于 3 秒的有效片段一律降为 low。它不能用作球种正确概率或比赛水平评分。

## 部署与历史数据

先备份 SQLite，并等待队列空闲。旧部署执行 `python -m badminton_data_process.mobile upgrade-reports` 补充已完成报告，再运行一次应返回 0。命令保持任务、媒体、复核版本和清理时间不变。

Linux 教练进程单独安装 `mobile` 和 `coach` 依赖及兼容 CUDA 的 PyTorch。配置 `BBA_COACH_MODEL_DIR` 和私有目录内的 `BBA_COACH_SOCKET`，执行 `python -m badminton_data_process.mobile.coach_server`。API 设置相同 socket 路径并开启 `BBA_COACH_AI=1`。单进程串行推理，繁忙或超过约 7 秒时由 API 返回有依据的检索结果。模型文件受 [Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct/blob/main/LICENSE) 约束。模型权重和获准参赛展示的录像均不随公开仓库分发。
