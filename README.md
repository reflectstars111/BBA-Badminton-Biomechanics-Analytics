# BBA · Badminton Biomechanics Analytics

**把一段普通比赛视频，转化为可观看、可量化、可复核的羽毛球运动表现报告。**

手机端开发请先读 [前端交付说明](docs/mobile-handoff.md)（[初版 Word](docs/mobile-handoff.docx)）。[真实服务启动与联调](docs/mobile/README.md) 和 [OpenAPI](docs/mobile/openapi.json) 覆盖鉴权、上传、分析、复核与回放。无 GPU 开发环境可在仓库根目录运行 `python tools/mobile_mock.py` 使用[示例数据](docs/mobile/fixtures.json)。

[中文](README.md) · [English](README_EN.md) · [一页倡议书](BBA_INITIATIVE_ZH.md) · [项目简介与合作计划](PROJECT_BRIEF_ZH.md) · [羽毛球 AI 教练研发路线图](docs/bba-coach-roadmap.md)

BBA（Badminton Biomechanics Analytics）是一套面向羽毛球训练、科研与比赛复盘的本地视频分析系统。上传完整转播或已经裁切好的比赛片段，选择俯视角或低视角，确认一次球场标定，系统即可自动完成有效回合清洗、双端球员骨骼追踪、羽毛球轨迹分析、标准球场映射和数据报告生成。

无需把视频交给云端。分析、模型与结果默认都保留在你的计算机上，并可通过一个浏览器界面完成。

![BBA 俯视角双端骨骼、羽毛球轨迹与标准球场映射](assets/readme/analysis-overhead-china2018.png)

> 上图为 BBA 实际分析成片。橙色与蓝色分别表示球网两侧的 near / far 场地角色，绿色表示羽毛球轨迹，右侧小场地显示球员在标准球场中的位置。

## 现在已经可以做到什么

- **完整转播自动清洗**：从包含采访、回放、特写和切镜头的长视频中提取可用比赛回合。
- **双端球员与骨骼追踪**：使用 GPU 加速的 RTMPose，同时分析近端和远端球员的姿态与地面位置。
- **TrackNet 羽毛球追踪**：保留真实观测、短缺口插值和缺失状态，拒绝跨越大距离的错误插值。
- **真实球场坐标**：将球员落脚点投影到 6.10 m × 13.40 m 标准双打球场，生成移动轨迹、散点图与热力图。
- **俯视角与低视角**：覆盖常见标准转播视角，并提供针对低机位、强透视画面的实验配置。
- **一份可交付的结果集**：输出 H.264 分析视频、逐回合与全场指标、CSV、JSON、图表和可恢复的运行清单。

## 效果展示

### 俯视 / 标准转播视角

在常见转播机位下，BBA 可以同时呈现双端骨骼、球员框、羽毛球轨迹、完整球场边界和标准球场位置。

![2011 世界羽联总决赛俯视角分析](assets/readme/analysis-overhead-bwf2011.png)

### 低视角 / 侧面固定机位

低视角下，远端人物更小、遮挡更强，部分球场角点还会位于画面之外。BBA 使用独立的低视角配置与标准球场模型，仍可保留双端骨骼、球路和场地投影；自动结果不可靠时可由用户手动修正。

![BBA 低视角分析与结果界面](assets/readme/analysis-low-angle-lindan2026.png)

## 从上传视频到查看报告

1. **上传素材**：选择未裁切的完整转播，或已经裁切好的比赛片段。
2. **选择机位**：选择俯视 / 标准转播视角，或低视角 / 侧面固定机位。
3. **核对球场**：接受自动标定，或在代表帧上用标准球场模型手动修正。
4. **启动分析**：界面显示真实阶段、帧级进度、已运行时间和基于实际吞吐量计算的预计剩余时间。
5. **查看结果**：播放带骨骼和轨迹的分析视频，浏览全场与逐回合指标，并下载图表和原始数据。

<table>
  <tr>
    <td width="50%"><img src="assets/readme/webui-home.png" alt="BBA WebUI 首页与分析流程"></td>
    <td width="50%"><img src="assets/readme/webui-analysis-progress.png" alt="BBA WebUI 真实分析进度"></td>
  </tr>
  <tr>
    <td align="center">清晰的四步工作流</td>
    <td align="center">真实阶段、帧进度与动态 ETA</td>
  </tr>
</table>

## 12 月 2 日更新

### 球场标定

上传视频后，WebUI 从代表帧生成标定建议，直接在原画叠加 6.10 m × 13.40 m 标准双打场线。核对黄色投影与原白线贴合后，点「确认球场」即可开始分析。低机位画面可在「高级标定」中用可见场线推算画外角点。候选评分会在同一帧复用场线距离图，以缩短预览等待时间。

![低视角视频的黄色标准球场投影](assets/readme/court-calibration-yellow.png)

### 球种识别与 Qwen3.5-9B 微调

#### 数据来源与构建

我们以 [ShuttleSet](https://github.com/wywyWang/CoachAI-Projects/tree/main/ShuttleSet) 的逐拍标注和 [BST 项目](https://github.com/Va6lue/BST-Badminton-Stroke-type-Transformer) 提供的预处理样本为来源，构建了用于球种识别的三维球路数据。每条样本把原始球种标签、击球区间和二维羽毛球观测对齐，再用该比赛的相机标定重建一次出球。筛选会检查触球边界、有效二维观测、重投影误差（本数据集阈值为 12 px）及飞行端点与球员位置的一致性。

实验覆盖 40 场比赛和 33,481 个原始样本，筛选后保留 **8,579 拍、12 类球种**。按比赛隔离训练、验证和测试，避免同一场比赛的球路出现在多个集合中。

| 集合 | 比赛数 | 筛选前 | 筛选后 |
| --- | ---: | ---: | ---: |
| 训练 | 30 | 25,741 | 6,345 |
| 验证 | 5 | 4,241 | 1,343 |
| 测试 | 5 | 3,499 | 891 |

![ShuttleSet 各集合的重建与筛选结果](assets/readme/shuttleset-splits.png)

<details>
<summary>查看球种分布和样本筛选实例</summary>

![筛选前后的球种样本分布](assets/readme/shuttleset-class-distribution.png)

![高远球样本的二维观测与三维重投影，包含保留样本和三种淘汰情形](assets/readme/shuttleset-flight-examples.png)

</details>

#### 微调方法与训练 Loss

[Qwen3.5-9B](https://huggingface.co/Qwen/Qwen3.5-9B) 接收最多 12 个按时间选取的 `[t, x, y, z]` 球路点，并结合飞行最高点和早段速度，在 12 个选项中预测球种。我们在完整训练集上做了 **QLoRA 监督微调**。基础权重采用 4-bit NF4 量化，仅训练附加在注意力投影层上的 LoRA 参数（rank 8、alpha 16、dropout 0.05）。使用交叉熵、AdamW 和 `1e-4` 学习率，按验证集 Macro-F1 选择最佳适配器。训练在第 8 轮早停，测试使用第 5 轮适配器。

![Qwen3.5-9B QLoRA 训练交叉熵随批次变化](assets/readme/qwen35-9b-qlora-loss.png)

蓝线是最近记录区间的平均训练损失，橙线是当前轮的累计平均训练损失，竖虚线分隔训练轮次。

#### 与 BST 的对比

在同一批 **891 拍测试样本**上，两个模型都必须从相同的 12 类中选择一个球种。它们使用各自的输入，因此这组结果比较的是两套分类方案。

| 模型 | 输入 | 准确率 | Macro-F1 |
| --- | --- | ---: | ---: |
| Qwen3.5-9B（QLoRA） | 重建的三维羽毛球轨迹与飞行特征 | **76.88%**（685/891） | 61.60% |
| BST | 原始二维球坐标、球员姿态和站位 | 72.73%（648/891） | **69.49%** |

Qwen 的总体准确率高 4.15 个百分点，BST 的 Macro-F1 高 7.89 个百分点。Qwen 在测试集中只有 3 个样本的扑球类和 7 个样本的长发球类上均未识别正确。这是筛选后测试集的离线结果。WebUI 中的球种补判使用独立的推理配置。

### 单目羽毛球三维重建

BBA 的重建器按 [MonoTrack（CVPR Workshops 2022）论文 §4.5](https://cs.stanford.edu/people/paulliu/files/cvpr-2022.pdf) 的方法适配到现有分析管线。实现见 [`analysis/monotrack.py`](badmintondataprocess/src/badminton_data_process/analysis/monotrack.py)。

1. 用标准球场坐标和图像角点估计相机参数。有网柱顶部标注时可加入这两处已知高度的参考点。
2. 用羽毛球二维观测、帧时间和击球候选切出单次飞行。在重力和二次空气阻力约束下拟合三维位置及速度，并通过重投影检查拟合是否贴合原画球点。
3. 同一拍中，缺口前后的观测都支持同一个解时，可补全中间球位。整拍不满足条件时可只显示有观测支持的局部三维球路。WebUI 可选拍、旋转三维视角并同步视频时间。

以下为同一条低视角素材中两拍经人工核对切点和球种后的演示。左侧为原画叠加球员骨架与图像球路，右侧为对应的近似三维球路。

| 近端杀球（第 174 帧） | 远端杀球（第 834 帧） |
| --- | --- |
| ![近端杀球的二维观测与三维球路](assets/readme/reconstruction-near-smash.jpg) | ![远端杀球的二维观测与三维球路](assets/readme/reconstruction-far-smash.jpg) |

## 一键启动 WebUI

### Windows

安装 [Conda / Miniconda](https://docs.conda.io/projects/miniconda/en/latest/) 后，在克隆仓库的根目录打开 CMD，运行：

```cmd
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File .\start_webui.ps1
```

也可以双击 `start_webui.bat`。启动完成后访问：

```text
http://127.0.0.1:7860
```

项目统一使用已有的 `good-badminton` Conda 环境。WebUI 启动前会严格检查完整生产套件；若依赖不完整，会调用 `setup_runtime.ps1` 在这个环境内一次性同步 WebUI、CUDA、RTMPose、BST、统计评估和报告依赖，不会创建第二个环境。脚本还会准备并校验固定版本的 BST 上游源码与官方集成权重，避免换机后静默退回无分类。正式分析的耗时取决于视频长度、分辨率、帧率、显卡和可用回合数量。

## 单目低视角识别

[低机位模型安装、评测和训练说明](badmintondataprocess/docs/low_angle_weights.md) 包含球拍五关键点、远端球种复判、合成数据生成及回退方式。

在 WebUI 选择「低视角 / 侧面固定机位」。已裁切和未裁切视频的低机位配置都启用以下处理。请先核对球场线与画面的贴合情况。

- 对 RTMPose 检出的两侧球员联合分配场地角色。短时丢失时保留匹配历史，缺失帧不输出推测姿态。绿色场地上可利用鞋底与地面的可见边界估计支撑点，找不到可靠边界时沿用脚踝位置。米制位置另行检查半场、边界和帧间位移。
- 使用 TrackNet 时，同一帧在不同时间窗口中的热图取平均，再结合运动方向和前后帧的局部亮点筛选位置。快速飞行期间，两个模型观测之间可沿连续亮点找回球。轨迹 CSV 的 `observation_source` 区分 `tracknet`（模型热图）、`motion`（画面运动亮点）、`missing`（缺失）和 `interpolated`（配置允许时的推算点）。运动亮点的 `confidence` 是归一化对比度分数，不能当作模型概率。
- 击球候选结合球路转向、腕部运动和前臂朝向。事件表中的 `two_sided_flight` 表示入球和出球均有连续观测支持，`partial_flight` 表示一侧观测不足，另有腕部运动与原始转折证据。运动亮点触发的 `motion_contact` 需要来球、出球与腕部运动共同支持。推算点不参与击球识别。
- 低机位球种分类在击球前后窗口和偏向出球阶段的窗口分别运行 BST。第二个窗口满足数据条件时合并两次预测。出球轨迹线索 `lift_review` 和 `smash_review` 供复核使用，不直接计入球种统计。
- 模型与触球位置判断的击球方不一致时，球种复核列表会优先标出冲突。即使出球方向与模型提示的球种相符，也应先核对击球方。

## AI 技战术复盘

[教练工作台使用与验证](badmintondataprocess/docs/coach_workspace.md) 涵盖音画核对、连续三拍与五拍复核、换边画像、按击球时刻对齐的双画面对照、独立盲标和双机位实验。

单打视频分析完成后，打开「AI 技战术复盘」。页面按近端和远端汇总移动速度、球种数量与占比，以及每种出球后对手的回球分布。换边前后请分段分析。球种占比按各端已分类候选计算，未识别的候选分开列出。保存球种纠正后，复盘同步更新。

系统从连续对拍中查找控网抢攻、拉吊突击、杀上网和平抽相持。相同组合出现在至少两个回合时，按涉及回合数标出主要倾向。组合次数不代表得分次数。两拍片段可以用来练习衔接，不据此判断全场打法。

在「视频与核心指标」选择纠错拍次，可查看原回合击球前、中、后三帧。列表包含缺少三维轨迹的有效击球候选，优先显示核对后有机会补全连续对拍的片段。备选球种供复核，不直接计入统计。纠正记录与原始分类分开保存。

默认通过 `http://127.0.0.1:11439` 调用 Ollama 的 `qwen3.5:9b`，可用 `BBA_QWEN_OLLAMA_URL` 设置服务地址，用 `BBA_TACTICS_MODEL` 指定支持结构化输出的本地对话模型。技战术模块将统计和候选球路发给模型，由模型为两端各选一项复盘重点及配套练习。模型不可用时自动按规则选择。

在已安装当前版本的环境中，可用 `bdp report tactics <运行目录>/webui_report.json --offline` 复盘已有结果。请保留原运行目录中的逐拍数据和人工纠正记录。去掉 `--offline` 即可启用模型。

旧版报告没有内嵌击球事件时，可追加 `--events <运行目录>/outputs/biomechanics_validation/bst_validation/action_events_bst.csv`，从同次运行载入分类结果。

## 得到的不只是一段标注视频

| 输出 | 可以回答的问题 |
| --- | --- |
| 双端骨骼与球路分析视频 | 球员在什么时候移动、起跳、降低重心，球经过了哪里？ |
| 全场与逐回合球员指标 | 移动距离、平均 / 最高速度、追踪覆盖率、骨骼有效率分别是多少？ |
| 重心与站位分布 | 平均重心相对高度如何？前场、中场、后场的占比是多少？ |
| 标准球场轨迹、散点图与热力图 | 球员最常出现在哪些区域？不同回合的移动模式有何差异？ |
| 羽毛球观测与图像平面速度 | 哪些帧真正观测到球？轨迹是否连续？图像中的速度变化如何？ |
| 骨骼动作细节分析 | 击球候选、准备 / 加速 / 接触窗 / 随挥 / 恢复阶段、二维关节角、稳定性与步法描述如何？ |
| CSV、JSON 与 Run Manifest | 如何复核结果、继续研究、制作自己的统计或恢复中断任务？ |

骨骼动作细节分析基础版已经接入一键管线与 WebUI。系统使用多证据门槛生成击球候选，缺失或低置信数据会保留拒绝原因；结果页可一键导出带骨骼的三帧复核图、待审核 CSV 和 ZIP 复核包。可选的 BST 击球分类后端需要单独配置作者发布的官方权重，详见 [BST 配置说明](badmintondataprocess/docs/bst_setup.md)。

## 为什么 BBA 适合作为研究与训练工具

- **先验证，再计算**：只有通过质量检查的球场标定才能产生正式米制指标。
- **自动化但允许人工接管**：手动标定使用标准球场模型，角点可以自然延伸到视频画面之外。
- **结果可追溯**：每个阶段都记录输入、状态、质量摘要与产物，失败、无数据和成功不会混为一谈。
- **可恢复运行**：长视频中断后可继续处理；输入或配置发生变化时会拒绝混用旧结果。
- **本地 GPU 工作流**：生产配置支持 NVIDIA CUDA、RTMPose 与 TrackNet GPU 推理。

## 当前能力边界

BBA 已能完整演示从原始视频到分析报告的流程，但仍是持续发展的研究项目：

- 俯视 / 标准转播视角是当前主要验证范围；低视角、严重遮挡和频繁换机位仍属于实验场景。
- `near` / `far` 表示球网两侧的场地角色，不等同于跨回合保持不变的运动员身份。
- 单目三维球路与米制球速是实验估计，会随相机标定、击球切点和遮挡而变化。正式报告以图像平面速度和可见性为主。
- 击球候选与阶段分解仍需冻结人工标注集验证；当前稳定性和步法是二维描述符，不是医学诊断、三维关节测量或绝对动作优劣评分。

我们宁愿明确显示“数据不足”或“开发中”，也不会用看似精确的数字掩盖证据不足。

## 基于开源成果继续前进

BBA **并非从零开始**。本项目基于 [yo-WASSUP/Good-Badminton](https://github.com/yo-WASSUP/Good-Badminton) 继续开发，感谢上游作者 yo-WASSUP 与贡献者在球员姿态、羽毛球检测和球场映射方向提供的项目基础与探索。

在此基础上，BBA 进一步建设了统一且可恢复的 `badmintondataprocess/` 研究管线、完整转播清洗、质量门控、Run Manifest、批处理、标准球场手动校准、俯视 / 低视角配置以及面向普通用户的一键 WebUI。根目录旧版演示入口只保留用于兼容，不再承载新的算法开发。

同时感谢 RTMPose / RTMO / OpenMMLab、[rtmlib](https://github.com/Tau-J/rtmlib)、[Ultralytics](https://github.com/ultralytics/ultralytics) 与 [TrackNet](https://github.com/yastrebksv/TrackNet) 提供的算法和工程基础。

<details>
<summary><strong>面向开发者：环境、CLI 与运行产物</strong></summary>

### 手动安装

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup_runtime.ps1
conda run -n good-badminton bdp verify --profile production --strict --bst-repository .\third_party\BST-Badminton-Stroke-type-Transformer --bst-weights .\weights\bst\bst_AP_JnB_bone_train_partial_0p25_merged_2.pt
```

安装脚本只更新已有的 `good-badminton` 环境。完整直接依赖锁定在 `badmintondataprocess/requirements-runtime.txt`；RTMLib 会在保留 `onnxruntime-gpu` 的前提下单独安装，避免 CPU/GPU ONNX Runtime 混装。

### 一条命令分析完整转播

```powershell
bdp analyze F:\material\match.mp4 --run-id match_full_analysis
```

### 主要命令

```text
bdp analyze <video>             # 一键完整分析
bdp pipeline run / batch        # 分阶段 / 批量运行
bdp calibrate                   # 球场标定
bdp track players / shuttle     # 球员 / 羽毛球追踪
bdp render demo                 # 重渲染分析视频
bdp webui                       # 启动浏览器界面
bdp verify --profile production --strict  # 完整生产环境自检
```

每次运行的核心产物位于 `badmintondataprocess/runs/<run-id>/`，包括 `manifest.json`、`analysis_summary.json`、CSV 轨迹、图表和 `outputs/demo/badminton_full_analysis.mp4`。

当前自动化测试套件包含 **176 项测试**。

</details>

## License

本项目沿用上游的 [Apache License 2.0](LICENSE)。使用、修改或再发布前，请同时保留许可证与上游归属说明。
