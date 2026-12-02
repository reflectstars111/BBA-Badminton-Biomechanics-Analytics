# BBA 原生迁移：WFBARNet 能力

独立 WFBARNet 项目已由 BBA 内部模块替代。运行时仅使用 BBA 的 Python、源码和 `weights/wfbarnet/`，不调用独立仓库或解释器。

## 功能对应与验收范围

| 上游能力 | BBA 接入位置 | 验收 |
|---|---|---|
| TrackNetV3、多候选时序图、拒判 | WebUI 追踪方案、`bdp track shuttle --model wfbarnet` | GPU 180 帧实跑、逐帧 CSV/视频完整性 |
| CourtKeyNet 自动标定 | `bdp calibrate --detector courtkeynet`，管线配置 `court_calibration.detector` | GPU 实跑，5 个独立代表帧通过 BBA 质量门控 |
| ShuttleCourt、MonoTrack、OpenCV、CourtPose | 同一标定入口，`shuttlecourt_seg/monotrack/opencv/court_pose/learned_hybrid` | 模块迁入；不同模型与场馆尚需额外视频验证 |
| 人体姿态、俯视映射、移动轨迹 | 复用 BBA `yolo_pose/rtmpose`，新增 YOLO26 权重可选 | 246 条有效姿态，245 条合格二维运动学记录 |
| 回合、骨骼、BST、批处理、热力图 | 保留 BBA 原有实现；上游算法保留内部模块和测试 | BBA 全量回归；迁入 BST 25 类权重严格加载通过，未做分类准确率评估 |
| 轨迹事件与启停/连续移动统计 | `bdp report extended <run_dir>`，或 `tactical_analysis.extended_review: true` | HTML/JSON 实跑；候选事件不计入正式战术统计 |
| 同步动态骨骼/轨迹/俯视回放 | 扩展报告 HTML，下载 `outputs/extended_review.zip` | 文件生成和数据对齐通过，浏览器交互仍需人工体验验收 |
| 球速估计 | 扩展报告 `apparent_speed_samples` | 仅球场平面视觉投影速度，标记 experimental，不能解释为真实飞行速度 |
| 摄像头/视频流 | `bdp track live <camera_index_or_video>` | 视频模拟流 30 帧跑通；服务器无摄像头，未验收真实采集 |
| 本地训练报告、报告 API | 扩展 HTML；`bdp report ai ...`，API key 通过 `BBA_REPORT_API_KEY` | 离线数据/模板/API 模拟测试通过；未调用真实付费 API |
| TensorRT / MMPose 可选后端 | 迁入的内部模型模块 | 未安装 TensorRT/MMPose，不能声称 GPU 引擎验收通过；INT8 ONNX 文件并不代表上游默认代码已支持 ONNX 执行 |
| PyQt6 桌面壳 | 用 BBA WebUI 与 HTML 复盘承接功能 | 不迁移独立桌面壳，避免服务器 glibc/PyQt 兼容问题 |

## 运行

```bash
cd /media/dell/DATA4/yuqi/BBA/badmintondataprocess
CUDA_VISIBLE_DEVICES=1 ../venv/bin/python -m badminton_data_process.cli track shuttle /path/rally.mp4 --model wfbarnet --wfbarnet-weights ../weights/wfbarnet/model_best.pt --tracknet-device cuda --output runs/test/annotations/shuttle_tracks.csv --summary-csv runs/test/annotations/shuttle_tracking_summary.csv --debug-dir runs/test/outputs/shuttle_tracking_debug
../venv/bin/python -m badminton_data_process.cli report extended runs/test
CUDA_VISIBLE_DEVICES=1 ../venv/bin/python -m badminton_data_process.cli track live /path/video.mp4 --output-dir runs/live --max-frames 30 --device cuda:0
```

WebUI 选择“WFBARNet 追踪（实验）”会启用 BBA 原生追踪和扩展复盘。默认保持已有追踪方案。学习式标定可在配置中选择 `courtkeynet` 或 `learned_hybrid`；WebUI 原有场地确认流程继续有效。

离线全流程验收目录：`badmintondataprocess/runs/native_full_pose_acceptance/`。
回归和实跑日志：`BBA/migration_validation/`。

## 数据边界

只把候选选择出的测量点作为观测；拒判保留缺失，短缺口插值由 BBA 独立标记。
每帧检查帧号、置信度、有限性和图像边界。源码与权重指纹写入运行记录。
学习式球场模型仅提供候选，最终必须通过 BBA 的几何、白线支持与跨帧稳定性验证。
候选击球、落点、投影速度、AI 训练建议均未经实测准确性验证，不升级为正式测量或绝对动作评分。

## 许可与归属

迁入源码位于 `src/badminton_data_process/_vendor/wfbarnet/`，保留 Apache-2.0 LICENSE 和 NOTICE。
参考版本 `eafcb45fd60c4c8515352879edc62076de9476e1`，模型来源发布 `v0.0.2`。
上游：https://github.com/M-WhiteXFox/WFBARNet 。CourtKeyNet 模型的 MIT 许可证保留在其模型子目录。
删除的是独立部署目录，不删除依法需要保留的作者归属或许可证。
