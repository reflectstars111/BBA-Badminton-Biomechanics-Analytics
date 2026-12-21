# 标定后整场分析与 Android 联调

[联调总览](android-integration.md) · [标定预览](video-preparation.md) · [OpenAPI](openapi.json) · [部署单元](analysis-worker.conf)

## 客户端操作

正式前缀为 `https://bba-api.reflectstars.dev/api/v1`。沿用登录凭据、媒体鉴权和已有 v1 数据结构。GPU 编号、并行度和模型均由分析服务选择。

1. 拿到标定预览后，提交 `POST /analyses`。请求头带 `Authorization: Bearer <access_token>`、`Content-Type: application/json` 和 `Idempotency-Key`。一次确认生成一个 UUID，请求超时用相同请求体和键重试。修改角点或机位后使用新键。
2. 收到 202 后保存 `analysis_id`。前台每 2 秒查询一次 `GET /analyses/{analysis_id}`，避免请求重叠。退到后台可停止轮询，回到前台恢复同一任务。断网重连后先查询状态。
3. 以 `status` 和 `report_ready` 决定页面跳转。任务列表可用 `GET /analyses?limit=20` 找回。报告及视频地址通过 `GET /analyses/{analysis_id}/report` 获取。
4. `timeline.status=verified` 时支持双向定位。例如 `GET /analyses/{analysis_id}/seek?from_track=source&time_ms=394500`。回合区间含首帧、不含尾帧。原片中的特写和回放可能返回 `mapped=false`，此时保留原片播放。

以下坐标来自验收片的第 18,600 帧。实际 App 应填写当前预览的 ID 和用户确认后的四个角，按左上、右上、右下、左下的顺序归一化。请勿硬编码样例坐标。

```json
{
  "upload_id": "<upload_id>",
  "preview_id": "<preview_id>",
  "input_kind": "uncut",
  "view_kind": "overhead",
  "reference_points": [0.333324, 0.400926, 0.671219, 0.400926, 0.815266, 0.904630, 0.189180, 0.904630],
  "enable_shot_speed": true,
  "net_top_points": null
}
```

| 返回值 | 建议界面 |
| --- | --- |
| queued | 等待分析。不要重复提交。 |
| running | 使用 stage 和 progress_pct。eta_s 为空时隐藏倒计时。进度按阶段和工作量统计，完成百分比与剩余时间可能不成比例。 |
| success / partial 且 report_ready=true | 显示报告。partial 同时展示 reason 和可用指标。 |
| rejected / empty / failed | 展示 reason，分别引导检查标定、核对有效回合、重试或联系维护人员。 |

建议将 `main_view`、`rally_segmentation`、`court_calibration` 显示为“筛选主视角”“提取回合”“校验球场”。`player_tracking` 和 `shuttle_tracking` 显示为“跟踪球员”“跟踪羽毛球”。随后依次为轨迹平滑、图表、战术、动作、三维重建、成片与报告。并行处理中可能先完成后面的回合，客户端沿用报告的原始顺序。99% 时服务仍可能校验视频、关联选手和生成报告。

## 验收口径

本轮使用李美妙与山口茜的 51 分 40 秒整场录像。源文件为先前上传后保存在服务器上的标准化 MP4，1,687,579,541 字节，1920 × 1080、30 fps、93,000 帧，SHA-256 为 `31c9e2bfd4546abd6784d0a3380db0fef05e8873a495ac42319d718090771ff4`。测试基于这份文件，不能将另一种转码输出的计时直接相加。

旧版 `e2f5844` 与本版 `5df2f95` 的代码分别使用空的运行目录，调用移动端 worker 的 execute。两组都选 uncut、overhead、开启球速、相同角点和模型权重，从领取任务后开始计时，至分析成片、图表、身份特征及报告落库结束。不含原片上传、视频准备、人工标定、等待队列及客户端轮询。本版实测比旧版节省 **80 分 20 秒**。共享服务器两张卡还有其他任务运行，两次执行在时间上有重叠。旧版限制 6.5 核及单卡，新版为 10.5 核及双卡。数字反映整套配置在这场比赛的表现，不能单独归因于增加显卡，也不作其他视频的时限承诺。

| 阶段 | 旧版（秒） | 本版（秒） |
| --- | ---: | ---: |
| 主视角扫描 | 125.32 | 57.99 |
| 回合筛选与切片 | 208.51 | 42.00 |
| 球场校验 | 15.58 | 10.67 |
| 球员跟踪 | 3,488.63 | 182.65 |
| 羽毛球跟踪 | 845.55 | 129.28 |
| 平滑、图表、战术与动作 | 15.30 | 14.72 |
| 三维轨迹重建 | 224.31 | 35.75 |
| 球速与成片 | 284.99 | 39.14 |
| 其他开销，含报告与选手关联 | 140.24 | 15.94 |
| **总计** | **5,348.42** | **528.14** |

### 结果一致性

- 6,200 个主视角采样点、109 个主视角区间、101 段候选回合。两版的 101 份切片逐文件摘要相同，98 个回合通过标定，3 个被拒绝。
- 24 张 CSV 共 149,459 行。归一化文件路径并忽略未向移动端提供的调试视频地址后，所有字段相同。包括 32,528 条球员记录、16,438 条羽毛球记录、454 个动作候选，以及战术、三维轨迹和球速结果。模型输出与旧版一致，本轮没有使用独立人工标注、雷达或多机位真值来测量绝对准确率。
- 11 张图表逐文件相同。忽略任务 ID 和动态媒体 URL，手机报告与选手关联特征一致。两版均沿用当前服务器的接触事件规则，未加载可选 HitNet。三维与球速继续按实验性估计展示。
- 分析成片收录 98 个回合，合计 16,438 帧，547.93 秒。双卡成片在第 4,199、8,295、12,388 帧切段。已验证每帧时间戳、拼接点可解码性及 392 次回合首尾双向定位。
- H.264 成片从 156,745,992 字节增至 482,137,586 字节。手机播放器应携带登录令牌并使用单个字节范围请求，避免先把整场视频下载到内存。需要切换原片和成片时使用服务端时间轴。

### 正式服务复测

正式服务于 2026 年 12 月 22 日部署代码与配置 `f3a9e50`。另建隔离账号和上传记录，复用同一份已上传的完整原片。经公网重新请求第 18,600 帧预览、提交标定、跟进异步任务。重试同一幂等请求返回相同任务 ID。线上两张 4090 均参与球员和羽毛球跟踪，NVENC 输出四段后核验拼接。

- 任务 `updated_at - created_at` 为 **581 秒（9 分 41 秒）**。这是服务端建单至报告就绪的耗时，包含队列调度。客户端读到结果还需加上轮询和下载时间。
- `status=success`、`report_ready=true`、`timeline.status=verified`。公网复测的 24 张表、统计计数、选手关联和手机报告与隔离运行结果一致。
- 公网调用首、中、尾回合的 6 次双向跳转均通过。视频与图表使用 `Range: bytes=0-511`，两者都返回 206 和对应的 Content-Range。此测试通过 HTTPS 客户端完成。Android 仍需在真机确认播放器的鉴权、拖动定位和后台恢复。
- 一次性测试账号与记录已清理。前端可用已有联调账号上传自己的片源复验。

## 分析 worker 部署

上传 worker、教练服务和分析 worker 的设备配置独立。服务仍从持久化队列领取单个任务。工作进程使用原有 18 GiB 内存上限，CPU 配额上调至 10.5 核。安装示例采用 Linux user systemd 和两张按 PCI 顺序编号的 4090。

- 将 [analysis.env.example](analysis.env.example) 复制为 `~/.local/share/bba-mobile/private/analysis.env`，核对绝对路径和设备编号，权限设为 600。将 [analysis-worker.conf](analysis-worker.conf) 放在 `~/.config/systemd/user/bba-mobile-worker.service.d/analysis.conf`。
- 使用系统 FFmpeg、ffprobe 和 nvidia-smi。RTMPose 的加速图从线上相同权重离线提取。构建环境需安装 onnx 1.18.0。运行环境用原有 onnxruntime-gpu 和 rtmlib 0.0.16，无需把构建依赖装入线上虚拟环境。校验不通过时使用原检测图。
- 在有权重文件的服务器执行以下构建。每次更换权重使用新的目录，保留原模型以便回退。

```bash
H="$HOME/.local/share/bba-mobile"
cd "$H/current/badmintondataprocess"
python src/badminton_data_process/tracking/player/detector_split.py \
  "$H/runtime/.cache/rtmlib/hub/checkpoints/yolox_m_8xb8-300e_humanart-c2c7a14a.onnx" \
  "$H/models/analysis-yolox-v1"
# 等待队列空闲后切换服务
systemctl --user daemon-reload
systemctl --user restart bba-mobile-worker
journalctl --user -u bba-mobile-worker -n 60
```

| 阶段 | 实现与保护措施 |
| --- | --- |
| 读片与分段 | 一次顺序解码同时收集两套采样证据，按原顺序计算镜头稳定性。使用原回合边界和编码格式并行导出。拒绝原因同票时固定选择规则。 |
| 双卡跟踪 | 各卡独立模型进程，从长到短动态领取完整回合，按时间顺序写入结果。启用 PCI 排序时检查剩余显存，低于 5 GiB 的卡不加入并行池。没有两张可用卡时走单卡。进程失败时回退为主卡重跑该阶段。 |
| 球员识别 | 已校验的 YOLOX 图按原边界拆分，GPU 执行网络，CPU 执行同一后处理图。RTMPose 保留单人推理和原阈值，对整个姿态裁剪区域都无法触及球场的候选框跳过计算。 |
| 羽毛球识别 | 在原分辨率、原采样索引上分块求逐像素中值。显存紧张时改用临时文件与 CPU。同回合内复用重叠窗口的 FP32 输入，保持帧序和缺失处理。 |
| 物理拟合与成片 | 三维轨迹和球速逐回合并行拟合。长比赛按完整回合分给双卡 NVENC，核对每帧时间戳、总帧数和拼接点。失败依次回退到单路和软件编码。保留成片、图表、时间轴和分析数据，省去两套内部跟踪调试视频。 |
| 选手关联 | 复用同一回合内连续解码的邻近帧。仍按原有置信度和时间分桶选取样本。 |

回退时停用分析专用的 systemd 覆盖文件并恢复旧 release，执行 daemon-reload 后重启分析 worker。单独关闭加速可将 `BBA_ANALYSIS_FAST=0`，同时恢复原 `CUDA_VISIBLE_DEVICES`。避免在运行中的任务上修改配置。

## 复验

将同一视频、标定角点、分析模式和权重分别送入两份独立数据目录。比较程序只输出汇总数据，遇到差异以非零退出码结束。

```bash
python badmintondataprocess/scripts/compare_analysis_runs.py "$OLD_RUN" "$NEW_RUN"
```

对比程序逐行核对分析 CSV，保留文件名并去除运行目录差异，跳过调试视频地址。另核对回合片段的文件摘要与分析计数。客户端还需核验登录隔离、切后台后找回任务、报告加载、成片首尾与跨回合跳转。
