# BBA Native 04 · 原生单打录像数据集 v1

后续产物见[球轨迹与击球复核](native4_tracks.md)。本机在数据集的 provisional 目录中打开 index.html，可回看带轨迹的全部 310 段候选。

2026 年 12 月 13 日。原片来自本机 F 盘「羽毛球视频」，只读处理，未上传。打开本机数据集根目录的 index.html 可直接选片、查看姿态和机位抽查样本。目录位于战术开发工作树的 badmintondataprocess/runs/native4_v1。原片和生成视频均未加入 Git。重新分发前需确认素材授权。

## 数据范围

四个源文件共 479,477 个视频帧，30 fps，按视频帧计约 4 小时 26 分 23 秒。按整场隔离所有派生样本，同一场的回放、姿态图和视角图跟随原片。前三场同场馆，第四场灰场录屏单独测试。该分组可用于跨场地检查，不能替代独立低机位手机实拍比赛。

|比赛（按画面记分牌）|分组|候选片段|其他角度|视角图|双人姿态图|
|---|---|---:|---:|---:|---:|
|v1　AN S.Y. / WANG Z.Y.|train|79|11|2042|322|
|v2　NARAOKA / LANIER|train|63|5|2110|276|
|v3　CHOCHUWONG / YAMAGUCHI|val|67|6|1400|260|
|v4　LIN C.Y. / VITIDSARN|test|101|12|1574|362|
|合计| |310|34|7126|1220|

## 使用方法与边界

- sources.csv 记录源路径、SHA-256、帧数、参考帧和粗略四角。四角基于 800 × 450 预览图，未作米制标定。v4 原分辨率为 2548 × 1584，保留黑边，视角图缩至 320 × 180。源帧按 0 开始，所有区间左闭右开。片段帧号加 start_frame 得到原片帧号。
- segments.csv 和 v1 至 v4 下的 rallies 目录包含 310 段带声 30 fps 视频，共 139,986 帧，约 77 分 46 秒。每 6 帧抽查一次，以参考画面、记分牌区域和两侧运动筛选，排除过短区间和明显静帧。decisions.csv 记录进入筛选的连续镜头及拒绝原因。每段仍可能包含准备、暂停或被截断的对打，状态均为 unverified_segment。不能直接把片段数当作总回合数。
- qc.csv 记录逐段解码帧数、音频时长、非静音检查、文件摘要及每 6 帧与原片缩略图的亮度差。所有片段解码帧数都与区间一致，音频与视频时长差小于 50 毫秒。转播声音可能自带延迟。audio.csv 记录 7,688 个未经证实的瞬态声，单独保留分析增益与音量。v4 音量低，分析增益上限为 30 倍。未将声音用作触球标签。
- views 采用 ImageFolder 结构，分 main 和 other。main 指底线后方的标准全场转播视角，含准备阶段。other 包含侧拍、特写、观众和转场。模板弱标注共 1,796 张 main 和 5,330 张 other，按文件哈希去重检查无完全重复图像。每场抽查 24 张，见 inspect_v1.jpg 等。相似帧和场馆背景可能造成偏差。
- pose 采用 YOLO Pose 图片与文本格式，配置见 pose/dataset.yaml。类别 0 是近端，1 是远端，均指画面角色。COCO 17 点按 x、y、可见性排列。坐标相对配套图片宽高归一化。2 表示预测分数达到 0.4 且在画内，0 表示不采用。YOLOX-m 和 RTMPose-m 从 1,496 张候选图中筛出 1,220 张双端姿态图，共 2,440 人次。每侧保留一个框，关键点平均分至少 0.48，至少 11 点达到 0.4。详见 pose.csv 和 pose_audit.csv。可用于弱监督与人工复核，不用同源预标注证明模型准确率。
- alternate.csv 记录从其他视角中逐图选出的 34 个低视角或侧面样本，含图片和短片。画面可能存在遮挡、慢放、切镜或同一球的重复转播。适合检查遮挡和远端识别，勿用于求实际速度或独立战术频率。
- 当前没有人工逐拍真值。盲标工作台不读机器预标注。必须逐段确认完整性，再标注触球方、球种和主动权。工作台现有的独立盲标导出默认按 holdout 保护，与本数据集图像训练分组分开管理。移动整套数据后应更新 pose/dataset.yaml 和各场 manifest 中的绝对路径。

## 在项目中使用

从战术开发工作树的 badmintondataprocess 目录，在 good-badminton 环境中执行。更换 v1 至 v4 可切换场次。

```powershell
$env:PYTHONPATH = "src"
python -m badminton_data_process webui --host 127.0.0.1 --port 7864 --coach-report runs/native4_v1/v1/manifest.json
```

重建时使用新的空输出路径。构建器限定上述四份原片的 SHA-256。使用已缓存的 rtmlib balanced 模型和 imageio-ffmpeg。加上 --cuvid 可用 NVIDIA 解码第四场。本次第四场的扫描用 CUVID，姿态推理用 CPU。不同硬件与模型运行库的结果可能有细小差异。

```powershell
$env:PYTHONPATH = "src"
python -m scripts.build_native4 "F:\羽毛球视频" runs/native4_rebuild --cuvid
```
