# 单目低机位模型与数据

本文的数字来自固定开发样本，描述定位和通过筛选的候选数。跨场馆准确率需另用独立标注评测。主流程的场地角色为近端和远端。

## 使用与回退

在已完成基础环境安装的项目根目录运行以下命令。脚本从原作者公开位置获取两份球拍权重及一份球种权重，核对固定 SHA-256，转换球拍权重为 safetensors。权重保存在本机的 weights 目录。请在参赛分发前逐项核对权重授权，尤其是没有独立模型许可说明的文件。

```powershell
conda run -n good-badminton python badmintondataprocess/scripts/setup_low_angle_weights.py
```

重新启动 WebUI，选择低视角并新建分析任务。默认使用已安装的 RacketVision 和远端 BST_0 复判。旧运行结果不会自动重算。

- `BBA_RACKETVISION_DIR` 可指定 safetensors 所在目录。设置为 `off` 时采用拍框椭圆及拍杆几何筛选。
- `BBA_BST_FALLBACK=off` 关闭低机位 WebUI 的远端复判。直接运行管线时用 `biomechanics_analysis.bst_fallback_weights` 指定 BST_0 文件，留空关闭。
- `BBA_POSE_MODE=performance` 让本地低机位 WebUI 使用 RTMLib 的 YOLOX-X 和 RTMPose-X。默认沿用 balanced。
- `BBA_LOW_ANGLE_STROKES` 指向人工确认数据训练出的 JSON 后，在待复核列表增加参考球种。模型不会对训练回合给出提示，草稿和模拟模型均被禁用。清除变量即可取消提示。

球拍位置在原图坐标中记录，`racket_source` 区分五关键点与几何候选。五点顺序为拍头顶、拍框底、拍柄、拍框左、拍框右。拍柄需要和手腕靠近，拍面需要和球靠近。手腕难以区分时持拍手留空。关键点只在击球候选帧检测，黄色圆圈表示拍头，绿色连线表示模型关键点。

远端 BST_0 复判依赖腕部运动，还需有拍头、持续出球轨迹，或连贯的交替球路及出球方向支持。复判只处理主模型的击球方冲突和低置信结果，要求两个时间窗口合并后满足至少 0.55 的阈值并通过动作检查。事件表保留 `primary_model_id`、`primary_rejection` 和 `primary_top2_json`。疑似重复触球和弧顶转向进入复核。

## 真实标注和训练

复核包的 CSV 中，使用 `accepted` 表示已核实，排除项写 `rejected`，待审保持 `pending`。以视频片段内从零开始的帧编号填写 reference_frame，同时核实近远端和球种。球种采用 BST 编码，如 clear、lift、slice、drive、net_drop。人工改动触球帧或击球方后，训练会从对应帧重新提取特征。使用同一次运行的轨迹，避免把 CSV 的回合编号转成不带前导零的数字。

```powershell
Set-Location badmintondataprocess
conda run -n good-badminton bdp biomechanics train-low-angle reviewed_strokes.csv runs/low_angle_eval/contacts/players.csv runs/low_angle_eval/contacts/shuttles.csv runs/low_angle_eval/review_model.json
```

用当前回合以外的样本拟合归一化和逻辑回归，轮流留出完整回合。训练检查重复标注、球员位置、球点和出球覆盖，排除插值。跨赛事评估还需按源比赛分组。现有低机位 45 拍中，助手根据画面填写的 10 个草稿可通过 `--assistant-draft` 独立试训。9 个满足特征条件，涉及挑球和网前小球，不能用于正式精度评价。

联合训练、三场公开比赛的分组评估和林丹杯离线复核见[球路、姿态与球拍联合识别](low_angle_fusion.md)。

## 生成合成样本

从 [ShuttleSet 原始目录](https://github.com/wywyWang/CoachAI-Projects/tree/45517f7d4cb936b03f3eabf939cc7959d39226fe/ShuttleSet) 读取 set 下的 homography.csv 和各局 CSV。程序从同一回合的连续两拍取球种与双方脚下位置，利用球场四角映射到场地，以脚下位置近似击球位置。飞行时间、起落高度、飞行弧线、相机参数和噪声都是模拟假设。不能据此测量实际速度、落点或评估实拍精度。

```powershell
conda run -n good-badminton python scripts/generate_low_angle_training.py runs/low_angle_eval/public/ShuttleSet/set runs/low_angle_eval/simulation --per-class 500 --seed 621
```

生成的压缩 CSV 保留来源、比赛局号、回合、拍序、模拟坐标和特征使用标记。训练五分类试验模型，用于检验特征和训练代码，模型来源固定为 synthetic。

## 检查记录

| 模块 | 本机验证 | 使用决定 |
| --- | --- | --- |
| [RacketVision](https://github.com/OrcustD/RacketVision) 的 [模型](https://huggingface.co/linfeng302/RacketVision-Models/tree/a3760773233a0988c9605259743fbdd87c59d3a3/checkpoints) | 林丹杯 45 个候选中有 8 个通过五点与手腕、球点联合筛选，另有 6 个几何候选 | 低机位按帧启用 |
| [BST](https://github.com/Va6lue/BST-Badminton-Stroke-type-Transformer) | 同一批 8 段视频，原近端 13、远端 1。新主模型筛选后共 12 拍，BST_0 再补 5 拍，最终近端 11、远端 6 | 主模型沿用 BST_AP，BST_0 处理远端疑难帧 |
| [RTMLib](https://github.com/Tau-J/rtmlib) | 45 帧中，按原位置匹配候选人后，置信度大于 0.6 的手腕点由 141 增至 153。不同模型置信度未经校准 | performance 供选用 |
| 八帧 TrackNet 与四帧 BallTrack | 在 27 个目测点中分别命中 23、20 个。公开测试前三片段 115 个可见点分别命中 109、106 个，35 个不可见帧各报 20、17 个球点 | 保留八帧跟踪 |
| [Court YOLO11n](https://huggingface.co/Huydinh1205/court_yolo11n_pose) | 45 帧里 28 帧给出大于等于 0.25 的球场候选，缺独立几何真值 | 保留原场地校准 |
| [VideoMAE](https://huggingface.co/yexter/videomae-base-Badminton_strokes-finetuned-stroke-classification_10) | 以击球人居中取 16 帧，45 拍中有 21 次输出吊球、20 次输出静默 | 保留 BST |

公开测试使用 [RacketVision 数据集](https://huggingface.co/datasets/linfeng302/RacketVision)。球点按 512 × 288 下距离不超过 5 像素计，取 badminton/info/test.json 的 match1、match10、match100，均使用低机位跟踪参数，视频含转播机位。球拍姿态用 info/test_pose_coco.json 的羽毛球部分 match2，给定标注框裁切，103 个可见点中 100 个在框长边 10% 的距离以内，中位误差 1.24 原图像素。这项检查不含自动检测框召回率。
