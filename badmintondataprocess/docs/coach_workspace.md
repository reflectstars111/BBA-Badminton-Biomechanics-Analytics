# 教练工作台使用与验证

本页对应 [BBA 研发路线图](../../docs/bba-coach-roadmap.md)。在战术开发工作树的 badmintondataprocess 目录中使用 good-badminton 环境。代码随这份工作树提供，视频、模型、复核记录和本机示例由 runs 或 weights 目录单独保存。

## 启动

在 WebUI 上传试拍视频，可先检查帧率、画面亮度和清晰度。确认球场后再次自检，还会核对角点出画、底线倾斜和远端底线宽度。这是基于抽帧的拍摄提示，遮挡和实际运动员大小需要目测。

新任务完成后进入「比赛分析结果 → 教练工作台」，点击「载入比赛并定位优先复核帧」。载入已有报告时可直接运行以下命令。命令行参数接受受信任的本机报告，仅支持本机监听且关闭分享。

```powershell
$env:PYTHONPATH = "src"
python -m badminton_data_process webui --port 7862 --coach-report runs/low_angle_eval/coach_demo/webui_report.json
```

### 下一拍训练页

在教练工作台核对首段站位和换边，再生成「下一拍」训练页。它使用当前报告中的连续三拍，提供转折检索、两段预判、训练记录与双机位对时。三拍窗口允许重叠。机位敏感、补查、新机位待核及页面修订题不计分，其他题显示首次选择与模型判断的一致性。页面复核保存在当前浏览器，正式纠正请回到工作台提交。

有可信本机报告时，也可以在 `badmintondataprocess` 目录启动预览。把示例路径换成本次分析实际生成的报告。视频和报告保留在原目录，导出的 HTML 通过本机文件路径引用它们。

```powershell
$env:PYTHONPATH = "src"
python -m badminton_data_process.webui.next_shot --reports runs/EXAMPLE/webui_report.json --output runs/EXAMPLE/next_shot --serve 7872
```

此服务绑定回环地址，提供页面和注册视频。未建立身份映射时可按近端、远端回看，需在工作台确认归属后才能生成个人对照。盲标任务不生成预测页。

### 第一次复核

1. 看连续对拍覆盖。只在同一回合内计算连续交替的三拍和五拍，优先展示一次操作能补全更多窗口的候选。重建球路优先按记录的下一触球帧衔接，其余候选按不超过 3 秒的间隔连接。分母是通过连接检查的候选窗口，允许重叠。
2. 在第 007 回合第 352 帧点击「回看该帧前后 4 秒」。触球时刻对齐到第 1 秒，回合边界以静帧补齐。对帧号有疑问时用「精确查看输入帧」或「播放完整回合」。
3. 点击「分析本回合音轨」。程序优先按原片回合时间切出声音，也可读取自带声音的片段。可输入声音相对画面的延迟，正数表示声音偏晚。自动估计需至少三个一致的视觉锚点，否则使用原始时钟。两路数据在 ±65 毫秒内一对一匹配。瞬态声可能来自隔壁场地，不能单独确认触球。
4. 选择确认或改方、补拍、排除误检或只标主动权。选择「无法判定」可保留断点。纠错帧需要移动时，先排除原帧再补拍。工作台会重算统计、三拍和五拍覆盖、回球分布及战术组合。撤销按本次运行的保存顺序执行。
5. 查看「至下拍 / 接球方位移」。前者是两候选的时间差，后者是接球球员在两时刻的地面直线位移。要有已验证的米制标定和两个实测脚下位置才显示位移。主动权曲线上的橙色点来自对方下一拍的处境估计，青色点来自人工。选择「无法判断」可屏蔽本拍估计，「未标注」恢复推断。见[单打主动权与过渡复盘](singles_initiative.md)。
6. 检索“放网后对手怎么回”“杀球后如何衔接”“杀上网”等。选择 A 和 B 生成并排原片。前两拍相同、第三拍不同的片段优先配对。可用时附回位时间、击球后位移和膝角差。只有起始触球时间对齐，起始站位、对手和来球条件需人工比较。
7. 确认本方首回合角色，按回合列表左侧序号填写每次换边后第一回合，导出个人及对手画像。用同一代号导入其他运行的画像，可比较球种占比。样本量和对手不同，不能直接推断水平变化。

### 数据与模型

工作台从同一运行的 annotations/shuttle_tracks.csv 和 annotations/player_tracks.csv 读取原始球点与姿态。缺少观测时保留人工记录，不调用平滑轨迹填空。分析音轨时，系统还会在相邻同侧候选之间寻找被漏掉的对手击球。候选菜单中的「疑似漏拍」需逐帧检查后手工补拍。

- 工作台从原报告及旧面板已保存的纠正开始。新复核操作保存在每次运行的 outputs/coach/review.json，时间轴、统计和画像在工作台内同步更新。原报告、三维轨迹和既有分类保持原样。多人同时写入时，较旧的会话需重新载入。
- 轨迹交替推理使用动态规划筛选可能的重复或漏拍，参考人工确认、球种、拍头及声画匹配。时序提示和声音不直接写入球种或正式战术计数。指导意见不等于得分推断。
- 勾选 AI 检索后，配置的 Ollama 接收问题文本，从球种和工具白名单中选择。各工具只从现有记录取数。选择训练方案时沿用原有结构化统计与备选练习。可用 BBA_COACH_OLLAMA_URL 单独配置地址，默认沿用 BBA_QWEN_OLLAMA_URL。模型名由 BBA_TACTICS_MODEL 指定。
- 服务不可用时先匹配关键词。语义补充检索使用 [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) 与本地问题样例，匹配不清时要求用户明确球种。安装 biomechanics 可选依赖并运行 `python scripts/setup_coach_search.py` 下载和校验固定版本。未安装时仍能按明确球种检索。

## 独立盲标与连续评测

使用另一场比赛的素材。正常分段成功时指定该次运行的 manifest.json。对于剪辑视频，可用下面的脚本生成候选切点，使用局部亮度变化筛选，解码后核对每段帧数。输出目录需要是新目录。

```powershell
python scripts/prepare_blind_review.py match.mp4 runs/new_blind
python -m badminton_data_process webui --port 7863 --coach-report runs/new_blind/manifest.json
```

本机已准备 runs/coach_blind_zhao_wang/manifest.json。源片摘要保存在文件内。37 个片段共 21,185 帧，逐段还需核实有无切镜、多个回合或残缺开头。原管线拒绝记录另存于 runs/coach_holdout_zhao_wang。切点不自动获得可用回合资格。

盲标不读模型候选。按回合内从 0 开始的帧号补拍，确认双方角色与球种。逐帧看完后，勾选完整核对并标记完成。确认没有击球的负样本可以空段提交。再次编辑会取消完成状态。仅导出已完成片段，标记为 exhaustive 和 holdout，训练程序拒绝将其用于拟合。

```powershell
python -m badminton_data_process biomechanics evaluate predictions.csv labels.csv result.json --tolerance-frames 3
```

模型预测与独立标注必须使用相同的片段、video_stem、rally_id 和帧坐标。按时间单调一对一匹配，先最大化配对数，再最小化帧差。continuous_strokes 以人工连续三拍或五拍为分母，要求全段时间、击球方和球种匹配，内部不允许插入额外候选。样本不足返回空值。普通工作台导出的 prediction_seeded 纠正记录不用于计算召回率和连续命中率。

## 双机位实验

```powershell
python -m badminton_data_process stereo triangulate left.csv right.csv cameras.json points.json
```

两份 CSV 各含同一回合的单路去畸变球点，需要 video_stem、rally_id、frame_id、timestamp（秒）、x、y、visibility、confidence 和 is_interpolated。相机 JSON 的 left、right 为同一米制世界坐标下两台相机的 3×4 投影矩阵。units 填 m，validated 为布尔真，right_delay_ms 填右路相同时刻比左路晚多少毫秒。需先独立完成相机标定和时钟对齐，不能使用球场平面单应矩阵替代。

按时间就近配对且右路点不重复使用，默认容差 8 毫秒。过滤插值、相机后方、视差角小于 1.5 度或最大重投影误差超过 4 像素的结果。输出为实验性三维坐标和逐点拒绝原因。已用合成相机几何测试，尚待真实双机位同步录像验证。

## 本机验收记录

林丹杯样本 45 拍，7 组满足时间与角色条件的三拍候选中，1 组标签齐全，5 组缺一拍。3 组五拍中有 2 组缺一拍。第 007 回合第 352 帧涉及 3 组三拍和 2 组五拍，附近声音比画面候选早约 12 毫秒。8 个回合共 14 拍在默认窗口内匹配瞬态声。以上为复核线索，不代表检出率或分类准确率。
