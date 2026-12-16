# Native 04 · 球轨迹与击球复核

下一阶段的对照实验、球种提示、漏拍复核与教练工作台操作见[球种建议、漏拍复核和主动权检索](native4_validation.md)。

本机结果位于 badmintondataprocess/runs/native4_v1/provisional。打开此目录的 index.html 查看球点与击球卡片，v1_015_review.mp4 和 v4_009_review.mp4 是两段无声半速样例。原速带音轨片段仍在上级各场 rallies 文件夹。所有自动结果均为待复核预标注，与原有盲标目录分开。使用独立评测集的标注员不应先看本页的候选、卡片或样片。

## 结果和口径

|源|分组|帧数|球点检出|音画与手腕支持|画面与手腕支持|其余待核|三拍窗口|五拍窗口|
|---|---|---:|---:|---:|---:|---:|---:|---:|
|v1|训练|44,022|32,447|409|113|410|130|24|
|v2|训练|33,408|24,507|222|144|366|78|18|
|v3|验证|25,086|17,299|183|68|251|58|11|
|v4|测试|37,470|27,294|243|62|453|47|6|
|合计| |139,986|101,547|1,057|387|1,480|313|59|

- tracking_gate.csv 保留原有筛选结果、片段摘要和姿态支持。310 段都通过了主视角稳定、两侧运动、时长、双人姿态及解码检查，可用于离线预标注。完整回合边界仍待确认。另存的 34 段侧拍和可能慢放的素材不参加时间及战术统计。
- tracks 每个文件对应一个片段，v1 至 v4 的 annotations/shuttle_tracks.csv 分场汇总。TrackNetV3 使用中位背景和八帧一组的输入。热图局部峰值经过运动关联和静止干扰过滤。不是每个球点都代表飞行中触球。缺测时坐标和模型分数留空，visibility 为 0 表示未检出。坐标属于导出视频，非原片像素。灰场 1280 × 796 在推理时居中裁至 720 行，回写坐标已加回 38 行。原片帧号为 source_frame，片段内从零开始的帧号为 frame_id。
- events.csv 保存 2,924 个候选。主检测根据触球前后局部速度与方向突变形成 2,380 个线索，另用折返极值补查出 544 个线索。仅将有原始球点、同帧手腕支持、离拍后继续飞行且无明显同侧冲突的候选纳入连续片段。点位拟合只用于回看，绝不写入球轨迹。发生中段遮挡、异常跳变或额外折返时切断连续性。三拍与五拍可重叠，未要求球种已确认。
- 逐片段用至少三处相互接近的音画偏移估计延迟，锚点不足保留原时钟。校正后在 ±65 毫秒内一对一匹配。未匹配的击球可以有视觉证据，匹配到的声音也可能是鞋声或掌声。candidate_score 是候选排序分数。
- 1,343 拍有相对肩高等触球处境估计。220 处粗粒度球种提示来自轨迹时长、高度变化和接球条件，包含挑球、发球、高远球、杀球与平抽。正式球种字段均留空。事件总数、检出覆盖和模型一致性都不能换算成识别准确率。
- coverage.csv 逐片段记录数量，summary.json 汇总。evidence 与 extra 中的双侧姿态仅在候选帧计算，不能用于连续步速统计。原始主视角为转播镜头，不能从该组结果外推手机低机位精度。

## 复核流程

在浏览页切换比赛与片段，点击右侧卡片定位，逐帧核对。暂停后选择「点选球心」并在画面上单击，也可标为不可见。导出 JSON 后再关闭页面。脚本校验帧号、尺寸、坐标和分组，输出稀疏纠正记录，拒绝覆盖已有输出。若导出后有多批修正，先分别保留原始 JSON，避免隐式合并冲突。

```powershell
$env:PYTHONPATH = "src"
$d = "runs/native4_v1"
python -m scripts.native4_edits $d "$HOME/Downloads/native04_edits.json" "$d/point_review_01"
python -m scripts.native4_windows $d --corrections "$d/point_review_01"
```

在 badmintondataprocess 目录启动带提示的教练工作台，可切换到其他场次的 webui_report.json。主动权和过渡结果会随人工确认重新计算。盲标入口使用上一级 v1 至 v4 下的 manifest.json，二者请勿混用。

```powershell
python -m badminton_data_process webui --host 127.0.0.1 --port 7865 --coach-report runs/native4_v1/provisional/v1/webui_report.json
```

## 训练与重建

windows 目录按整场隔离为 4,321 个训练、1,070 个验证、1,428 个测试窗口。每组连续八帧，至少六帧有模型分数达到 0.75 的实测候选或用户标记。窗口内缺测、插值与低分帧的损失权重为 0，模型点为 0.5，明确人工标记为 1。只有明确不可见才作为全零负样本。加载器返回 27 通道输入、8 帧目标热图、8 个权重和帧区间信息。损失须按权重求和后除以有效权重总和。验证与测试中的预标注供一致性检查，正式评测需另行独立标注。旧模型生成的目标不适合作为模型升级的验收依据。

```python
from pathlib import Path
from scripts.native4_windows import samples
x, heatmaps, weights, meta = next(samples(Path("runs/native4_v1"), "train"))
```

在已有 Native 04 数据集上依次执行下列命令。需要本地 TrackNetV3 concat 八帧权重、YOLOX-m 与 RTMPose-m。球轨迹和事件提取支持断点续跑。变更输入或算法版本时应使用新的数据集输出目录，避免重用原有缓存。

```powershell
$env:PYTHONPATH = "src"
$d = "runs/native4_v1"
python -m scripts.native4_track $d
python -m scripts.native4_contacts $d
python -m scripts.native4_contacts $d --supplement
python -m scripts.native4_package $d
python -m scripts.native4_windows $d
```
