# 边缘拍摄 + 计算工具（fridge-edge）

**一句话边界**：持续读一路固定机位视频，判定独立物体的一次有效进出，从高清原帧裁出一张物体 JPEG，把事件与图片作为一个完整包原子写入本地待交付目录。

不做：HTTP 上传、设备鉴权、识图、营养/到期、库存入库、前端补录、NPU 加速、多机位。W04 路由当前未注册，所以首版必须在"没有服务端"的前提下自证。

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
│   ├── contract.py     两帧契约投影 + 字节级校验（含图片头嗅探，无需 Pillow）
│   ├── publish.py      原子发布 + sqlite outbox + 容量上限
│   ├── pipeline.py     编排：帧 → 跟踪 → 区域 → 裁剪 → 事件包
│   ├── runtime.py      实时/回放循环、检测预算、热控降级、清理
│   ├── tracker.py      IouTracker（fallback）/ SupervisionTracker(ByteTrack) / Passthrough
│   ├── motion.py       MotionGate（纯逻辑）+ MOG2 运动块
│   ├── detector.py     YOLO ONNX（cv2.dnn）
│   ├── capture.py      opencv 取流/回放 + 重连
│   ├── imaging.py      cv2/numpy 惰性封装与裁剪器
│   ├── thermal.py      温度分档降级阶梯
│   ├── probe.py        M0 环境探测报告
│   ├── synthetic.py    自检用合成图片与裁剪器
│   ├── logs.py         JSONL 日志 + 轮转
│   ├── __main__.py     `python -m edge`
│   └── cli.py          probe / selftest / inspect / replay / run
├── config.example.toml
├── pyproject.toml
└── tests/              不需要相机、模型、opencv 的单元与集成测试
```

核心规则（状态机、选帧、契约、打包）**不依赖 numpy/opencv**，所以在电脑、CI 和手机上是同一份代码路径；只有 `capture/motion/detector/imaging/threaded` 需要视觉栈。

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
| 弱检测（< `confidence`）只有被运动证据支撑才可作区域观测 | `pipeline.py` |
| 采集与推理解耦，积压只留最新帧 | `threaded.py` + `ring.py` |
| 选帧帧被环形缓冲淘汰时，回退到仍看到该轨迹的最新帧 | `pipeline._frame_with_track` |
| 高温降级只降检测频率；> `critical_c` 停推理但仍记录运动候选 | `thermal.py` + `runtime.py` |
| 队列超限 = 字节写入 `failed/` 并继续采集（不丢包、不停机） | `pipeline._publish` + `runtime.py` `deferred`/`queue_overflow` |
| 崩溃后包与 outbox 双向对账；`events/`、`candidates/`、`failed/` 都有保留上限 | `publish.reconcile` / `prune_*` |

## 事件包

```
<data_dir>/events/<event_id>/
    metadata.json   # EdgeEventMetadata；frames[0]=裁剪图，frames[1]=原帧（带原帧归一化检测框）
    <crop frame_id>.jpg
    <origin frame_id>.jpg
    source.json     # 本地来源记录：主轨迹、区域窗口、机位配置版本、契约校验模式
<data_dir>/candidates/<candidate_id>/   # 纯运动候选（不伪造方向）：candidate.json + 裁剪图
<data_dir>/failed/<event_id>/           # 发布失败但保留字节，等人工处理
<data_dir>/state.db                     # outbox：pending/acked/failed
```

发布顺序：校验 → 写 `.tmp-<uuid>` → fsync → rename → 插入 outbox（含字节数）→ fsync 父目录。半写包永远不可见；没有队列行的事件包会被回滚删除。崩溃后启动时 `reconcile()` 双向对账：有包无行 → 先按字节复核再入队；有行无包 → 标记 `failed`，不会把已投递事件重新入队。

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
python -m pytest -q     # 131 个用例，不需要相机/模型/opencv
```

测试不需要相机、模型或 opencv：跨区用例用 `PassthroughTracker`/`SingleTrackTracker` + `SyntheticCropper` 生成真实 PNG，因此契约校验（含 sha256/尺寸/媒体类型）跑的是真路径。注意 `pyproject.toml` 用 `-p no:tmpdir`：本机沙箱不允许列出 `tempfile` 那种 0700 目录，测试改用 `tests/conftest.py` 里的普通权限临时目录。

## 已知未做

- W04 上传与设备凭据（路由未注册，代码里没有）；
- ByteTrack 之外的跟踪优化、NPU 后端；
- 开机自启与无人值守拉起（用看门狗脚本另行处理）；
- 原帧长期归档策略（当前随事件保留 `origin.jpg`）。
