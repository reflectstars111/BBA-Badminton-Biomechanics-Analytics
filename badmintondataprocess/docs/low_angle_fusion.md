# 低机位球种联合识别与转播评测

研究目标是改善单目低视角下的逐拍复核。离线分类实验与正式技战术统计分开。近端和远端是画面中的场地角色。

## 使用自有低机位数据

在 badmintondataprocess 目录运行。轨迹和候选来自同一次处理，标注来自人工复核导出的 CSV。设备和依赖见[权重说明](low_angle_weights.md)。

```powershell
$d = "runs/low_angle_eval"
$c = "$d/contacts"
bdp biomechanics train-low-angle reviewed_strokes.csv "$c/players.csv" "$c/shuttles.csv" "$d/review_v2.json" --events "$c/events.csv" --estimator extra_trees
$env:BBA_LOW_ANGLE_STROKES = (Resolve-Path "$d/review_v2.json").Path
```

重新运行低机位分析时，训练回合以外且分数达到 0.60 的结果可出现在复核建议中。分数未经概率校准。建议不改变 BST 分类、击球方和统计资格。不设置环境变量即可沿用原流程。旧的球路模型仍可读取。不传 `--events` 时使用旧版球路训练，传入后支持 logistic 和 extra_trees 两种估计器。

- 按视频、回合、角色、帧号对齐。使用实测球点与人体框，跳过插帧。用身体高度归一化位移。姿态包含腕肩相对高度、伸臂程度、躯干和步幅、触球前后约 100 毫秒的手腕变化。
- 球拍来源为 RacketVision 或椭圆与拍杆匹配。拍头要靠近球点，持拍手须与选定手腕一致。人工修正角色或帧号后，按修正后的键查找，缺失时跳过该路。
- 球路窗口不足时可依靠姿态与触球点。姿态不足时可依靠完整球路。两者均不足或触球点缺失时不预测。缺失特征使用训练折均值填充，训练折观测少于两次的列停用。模型输入排除标签和 BST 预测。
- 同回合样本一起留出。每折重新计算均值、类别权重和分类器。树模型使用 96 棵极端随机树，最小叶节点样本数为 3，随机种子 42，类别权重取训练计数的平方根倒数。JSON 保存节点与叶分布。
- UI 只接受来源为 accepted 的模型。助手草稿通过 `--assistant-draft` 单独训练，来源为 assistant_draft。研究数据、合成数据和草稿均不得作为复核建议来源。

## 转播数据与复现

数据源为 Tianyu Wang、Junjie Wu、Jingquan Gao、Shishuo Li 的 [Fine-Badminton](https://zenodo.org/records/20292976)（2026）。遵循压缩包内 LICENSE 和 README 的[非商业许可](https://creativecommons.org/licenses/by-nc/4.0/)及视频使用条件。实验使用抽样后的比赛帧、动作区间和场地角色，将细粒度标签归为六类。原视频与派生研究权重留在本地 runs 目录，不随应用发布。

| 研究类别 | 原标注 |
| --- | --- |
| 挑球 | Lift |
| 高远球组 | High Clear, Flat Clear |
| 平抽 | Drive |
| 网前小球 | Net Shot, Soft Net Shot |
| 吊球 | Drop Shot |
| 杀球 | Smash(Full-length), Short Smash, Jump Smash |

其余标签不参与。标注给定动作区间和上下半场。TrackNet 八帧模型在 32 帧窗口中提取球点，RTMLib 给出人体框和姿态，在区间中点前 10 帧到后 4 帧内结合手腕距离和球路转折选择候选，限制在标注区间内。触球帧没有独立真值。本评测度量给定区间和角色时的球种分类，不能推导全场触球检出率、角色识别准确率或低视角精度。

本地已将视频和对应的 videoN_dataframe.csv 分别命名为 vN.mp4 和 officialN.csv。重新提取时使用新的输出路径，脚本会保护现有 JSONL。需要 RTMLib、ONNX Runtime、PyTorch、OpenCV 和 scikit-learn。评测使用 balanced 人体模型与 RacketVision。

```powershell
$d = "runs/low_angle_eval/fusion"
$o = "$d/repeat"
New-Item -ItemType Directory -Path $o
python scripts/extract_fine_badminton.py "$d/v5.mp4" "$d/official5.csv" "$o/batch5.jsonl" --match 5
python scripts/extract_fine_badminton.py "$d/v8.mp4" "$d/official8.csv" "$o/batch8.jsonl" --match 8 --limit 220
python scripts/extract_fine_badminton.py "$d/v10.mp4" "$d/official10.csv" "$o/batch10.jsonl" --match 10 --limit 300
python scripts/evaluate_stroke_fusion.py "$o/batch5.jsonl" "$o/batch8.jsonl" "$o/batch10.jsonl" --output $o --contacts runs/low_angle_eval/contacts
python scripts/extract_fine_badminton.py "$d/v8.mp4" "$d/official8.csv" "$o/independent8.jsonl" --match 8 --skip 240 --limit 150
python scripts/evaluate_stroke_fusion.py "$o/batch5.jsonl" "$o/independent8.jsonl" "$o/batch10.jsonl" --output "$o/check"
```

## 本机结果

第 5、8、10 场分别选取映射后的 526、220、300 个区间。共 1,046 个，712 个有可用观测，680 个有完整球路，141 个通过球拍对齐。分类器选型使用这三场的交叉验证。每次整场留出，用另两场训练。下表在相同的 680 拍上比较。

| 输入 | 近端命中 / 340 | 远端命中 / 340 | 总命中 / 680 | 命中率 |
| --- | --- | --- | --- | --- |
| 球路 | 168 | 208 | 376 | 55.3% |
| 球路和姿态 | 200 | 208 | 408 | 60.0% |
| 球路、姿态和球拍 | 200 | 209 | 409 | 60.1% |

联合模型在全部可用观测上命中 425/712，六类宏平均召回率 48.1%。网前小球 174/230，挑球 120/172，杀球 61/89，吊球 51/111，平抽 17/74，高远球组 2/36。高远球组与平抽需要更多多视角实拍样本。公开模型来源固定为 fine_badminton_research。

追加验证在选型后取第 8 场第 241 至 390 个可映射区间。查看 check/held_out.csv 中 match 为 8 的记录，这一折用第 5 和第 10 场训练。150 个区间中 86 个有可用观测，三方案的共同 84 拍分别命中 52、59、58 拍。追加片段与早期样本同属一场比赛。姿态是稳定增益来源，球拍贡献随片段变化。

林丹杯 8 个低机位回合共 45 拍候选，姿态可用 44 拍，球路可用 40 拍，球拍特征可用 6 拍。45 拍均能输出研究候选，其中 2 拍达到 0.60。未取得独立人工标签，不能计算该机位命中率。使用 runs/low_angle_eval/fusion/report.html 浏览画面，在原标注页复核。后续优先采集远端高远球和平抽，保留完整比赛作为独立测试。
