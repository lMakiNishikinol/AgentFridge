# 边缘拍摄 + 计算工具（fridge-edge）

2026-12-02 职责更新：B 负责本目录程序及本地视频测试工具开发，A 提供设备并执行视频采集、人工标注、离线评测和真机验收。后端设备 worker、业务接口、数据库及 AgentArts 接线仍由 A 负责。见 [B 交接包](../../../docs/协作/B交接_20261202/README.md)。

**一句话边界**：持续读一路固定机位视频，判定独立物体的一次有效进出，从高清原帧裁出一张物体 JPEG，把事件与图片作为一个完整包原子写入本地待交付目录。

边缘常驻进程负责取流和本地单图事件包；独立 `upload` 命令通过设备 Bearer 将待交付包发送到已注册的 W04，收到持久受理回执后才 ACK。设备凭据、识图、食品分析和库存确认由后端承担。NPU 加速及多机位尚未接入。

依据：[设备侧进出事件](../../../docs/方案/智能体功能需求.md#edge-vision-requirements) · [跨业务契约 §10](../../../docs/接口规范/跨业务通信契约_v0.2.md#vision-reservation) · 边界冻结与落地方案见 `deliverables/智能冰箱/YOLO边缘视觉_边界冻结与落地方案_20261114.md`。

## 结构

```
edge/
├── edge/
│   ├── types.py        值类型（Box/Detection/Frame/Observation），零第三方依赖
│   ├── config.py       TOML 配置 + 启动即校验
│   ├── geometry.py     三区映射、裁剪框、边距
│   ├── letterbox.py    letterbox 参数与其逆变换（防"张量框当原图框"）
│   ├── zones.py        三区状态机（进出判定、去重、退避、超时）
│   ├── candidates.py   运动块 → 未知物体候选（YOLO 零框也不丢）
│   ├── select.py       选帧评分
│   ├── ring.py         有界帧缓冲
│   ├── threaded.py     采集线程：只留最新帧，积压即丢旧帧
│   ├── contract.py     单图契约投影、来源映射与字节校验
│   ├── publish.py      原子发布 + sqlite outbox + 容量上限
│   ├── pipeline.py     编排：帧 → 跟踪 → 区域 → 裁剪 → 事件包
│   ├── runtime.py      实时/回放循环、检测预算、热控降级、清理
│   ├── tracker.py      IouTracker（fallback）/ SupervisionTracker(ByteTrack) / Passthrough
│   ├── motion.py       MotionGate（纯逻辑）+ MOG2 运动块
│   ├── detector.py     YOLO ONNX（cv2.dnn）
│   ├── flow.py         检测种子之间的实际像素光流续跟；不创建新对象
│   ├── capture.py      opencv 取流/回放 + 重连
│   ├── imaging.py      cv2/numpy 惰性封装与裁剪器
│   ├── thermal.py      温度分档降级阶梯
│   ├── probe.py        M0 环境探测报告
│   ├── synthetic.py    自检用合成图片与裁剪器
│   ├── logs.py         JSONL 日志 + 轮转
│   ├── __main__.py     `python -m edge`
│   └── cli.py          probe / selftest / inspect / replay / run / upload
├── config.example.toml
├── pyproject.toml
└── tests/              规则测试无需视觉栈；像素/光流回归与 CLI replay 用例需 OpenCV、numpy
```

核心规则（状态机、选帧、契约、打包）**不依赖 numpy/opencv**；`capture/motion/detector/imaging/flow` 在运行时加载视觉栈。注意 `edge/cli.py` 的 `_run` 会无条件构造 `SparseObjectFlow`，所以未装 OpenCV 时 `replay`/`run` 无法启动，`tests/test_cli.py::test_replay_consumes_full_crossing_in_media_time` 也会失败（实测 167 通过 / 1 失败 / 5 跳过，装视觉栈后 172 全通过）。

### 2026-11-22 召回修复

MOG2 前按画面中位亮度补偿全局曝光变化，整幅闪变不作为独立运动物体。食品检测框被较大的手臂运动块包含时也具有运动证据。运动候选与检测/光流轨迹分开关联，避免未推理帧的手臂运动块抢占食品轨迹。

YOLO 保持全帧上下文检测。局部运动区域额外推理在实测中把空手、头部和空塑料袋误分类为非人体物体，已撤回，不纳入默认或正式链路。热控继续按原阶梯降频，critical 停止模型与光流。实际功耗与锁屏持续运行仍须在 Neo5 上测量。

光流只从真实非人体检测创建种子，通过双向 LK、RANSAC 内点及变换范围校验后提供当前帧的像素观测；种子超过三秒、取流间断超过 0.5 秒或像素失配即丢弃。四边形持续变换，避免连续旋转的外接框累计膨胀。门区状态机仍要求当前运动证据和完整跨区；纯运动候选保持本地待核实。裁剪始终来自未做亮度补偿的原帧，原帧摘要和裁剪坐标可独立复算。

已有 COCO 配置（`config.example.toml` 已默认带上）可在 `[detector]` 下设置 `review_only_class_ids = [26]`，将仅有手提包类证据的取放保留在本地；旧 `config.toml` 需要手动补这一行。更换模型时按新模型的类别表设置。启用待审类别时，`[publish].publish_motion_only` 必须保持 `false`。

## 判定规则（代码即口径）

| 规则 | 落地位置 |
| --- | --- |
| 只有"完整跨区 + 有运动证据 + 一张可用帧"才发布 | `zones.py`（状态机）、`pipeline.py`（发布前二次检查） |
| 人物框只作排除证据；人物覆盖的运动块也不得成为候选 | `pipeline.py` `person_class_ids` + `candidates.py` `person_containment_threshold` |
| 到门区又退回同一侧 = 撤回，不发布 | `zones.py` `retreat` |
| 无门区观测的跨区（遮挡/重连）= 不发布并写 `crossing_rejected` 日志 | `zones.py` `gate_missing` + `pipeline.step` |
| 一次跨越只报本次窗口；反向完整跨越（含冷却期内的快速反向）是新事件 | `zones.py` `_crossing_window` / `last_direction` |
| 同向重复（弹跳）不会被状态机产生；因此没有额外冷却，避免压掉真实反向跨越 | `zones.py` `_accept` 注释 |
| YOLO 零框但有运动 = 只写 `candidates/` 待核实，不伪造 confirmed 方向 | `pipeline.py` + `publish.write_candidate`（`publish_motion_only=true` 才升级为事件） |
| 一个物理物体只有一条轨迹：跨类别重叠框合并 + 检测框/膨胀运动块按包含关系合并 | `pipeline._merge_overlaps` + `candidates._same_object` |
| 默认只上传本次完整跨区中具有高置信度原始检测帧的事件。撤回、长间隔和发布失败后重新积累证据。弱检测及仅命中 `review_only_class_ids` 的轨迹保留为本地候选 | `pipeline.py`、`zones.py` |
| 大背景检测不吞掉小运动块。目标首次在门区被 YOLO 检出时，若同帧运动框与近期唯一运动轨迹高度吻合，可沿用真实起始侧，门区和终点重新确认 | `candidates.py`、`pipeline.py` |
| 采集与推理解耦，积压只留最新帧 | `threaded.py` + `ring.py` |
| 裁图只从仍在缓冲中的本次轨迹证据选取，使用同一帧的尺寸、坐标和评分 | `pipeline._publish` |
| 高温降级只降检测频率；> `critical_c` 停推理但仍记录运动候选 | `thermal.py` + `runtime.py` |
| 队列超限 = 字节写入 `failed/` 并继续采集（不丢包、不停机） | `pipeline._publish` + `runtime.py` `deferred`/`queue_overflow` |
| 崩溃后包与 outbox 双向对账；`events/`、`candidates/`、`failed/` 都有保留上限 | `publish.reconcile` / `prune_*` |

## 事件包

```
<data_dir>/events/<event_id>/
    metadata.json   # EdgeEventMetadata；frames 恰好一条，对应裁剪图
    <crop frame_id>.jpg
    source.json     # 原帧 ID、时间、尺寸、摘要、像素裁剪框和原帧检测证据
<data_dir>/candidates/<candidate_id>/   # 纯运动候选（不伪造方向）：candidate.json + 裁剪图
<data_dir>/failed/<event_id>/           # 发布失败但保留字节，等人工处理
<data_dir>/state.db                     # outbox：pending/acked/failed
```

发布顺序：校验 → 写 `.tmp-<uuid>` → fsync → rename → 插入 outbox（含字节数）→ fsync 父目录。崩溃后启动时 `reconcile()` 复核字节和来源记录。有包无行时将合法事件重新入队，有行无包时标记 `failed`。旧双图事件会按无效包处理并留存供核对。旧配置中的 `keep_origin` 可删除，输出固定为单图。

## 设备侧（Termux）

```bash
pkg install python python-pip python-numpy opencv ffmpeg termux-api
cd apps/backend/edge
python -m pip install --no-deps -e .          # pydantic 若缺失再单独装
# 可选：pip install --no-deps supervision==0.27.0   （否则用内置 IouTracker）
```

M0 探测（先跑这个，判据不过就别往下做）：

```bash
python -m edge probe --source "http://127.0.0.1:8080/video" --seconds 20 --out probe.json
python -m edge selftest --data-dir ~/edge-data    # 不需要相机/模型
python -m edge inspect --data-dir ~/edge-data
```

运行：

```bash
cp config.example.toml config.toml   # 按真机标定 gate_top/bottom、模型路径
python -m edge replay --video ./door.mp4 --config config.toml
python -m edge run --config config.toml
```

录像回放按顺序逐帧读取，使用视频时间戳做检测限频和轨迹过期判断。时间戳缺失或不递增时用录像帧率补齐。实时模式保留最新帧队列，推理滞后时会丢弃旧帧。`[source].read_timeout_s` 在 FFmpeg 打开实时流时同时设置连接打开和单次读取的超时，失败后按重连配置等待。

`probe.json` 的 `gate` 必须为 `passed: true`：源 >720p 且有效解码 ≥12 FPS。锁屏持续与 8h 稳定性只能真机验收，报告里不写。

## 测试

```bash
cd apps/backend/edge
python -m pytest -q     # 不需要相机和模型；光流像素回归与 CLI replay 用例需要 OpenCV 与 numpy
```

跨区与契约用例用 `PassthroughTracker`/`SingleTrackTracker` + `SyntheticCropper` 生成真实 PNG，检查 SHA-256、尺寸和媒体类型。安装 OpenCV 与 numpy 后才会运行光流与曝光补偿像素回归；未安装时 `tests/test_cli.py::test_replay_consumes_full_crossing_in_media_time` 会失败、`test_flow.py` 整体跳过（167 通过 / 1 失败 / 5 跳过），装上后 172 项全通过。测试使用工作树内的临时目录。

## 已知未做

- Neo5 真实机位、锁屏长时取流、温升和功耗验收；
- NPU 后端；
- 开机自启与无人值守拉起（用看门狗脚本另行处理）。
