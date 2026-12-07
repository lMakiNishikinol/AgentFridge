# Android 门区 M0

本工程包含原生相机会话和可独立运行的门区事件核心。手机开发机使用无预览的 CameraX 前台服务，把连续分析与 SD 录像绑定到同一个后置相机会话。测试界面提供开始、停止、诊断采样和会话导出。

在 App 点「导入 YOLOv8 ONNX 模型」，选择固定方形 NCHW 输入、输出 `[1,84,N]` 的 COCO 原始模型。实时路径使用 ONNX Runtime CPU，按检测框关联轨迹，再交共享门区规则确认。通过「设置门区」按实际机位填写阈值及方向，每次采集开始时固定本次配置。有效穿越保存确认帧裁图并进入 SQLite 队列。

会话 ZIP 包含录像、相机分析帧日志、事件清单及裁图。Windows 网页可从解压后的会话目录导入。录像和裁图各有摘要。相机分析帧和录像时间轴当前需要人工对齐。

`recording-clock.json` 记录 Camera2 时间戳来源、录像开始、约每秒的进度回调及最终时长。回调时钟用于与分析帧日志对照，录像内逐帧 PTS 仍需从原视频提取。会话报告同时记录起止电量。

「开始日常分析」只绑定相机分析，停止时封存事件、裁图和日志；「开始分析与录像」同时保存 MP4，用于 Windows 回放和标注。

应用按温控等级和实际分析耗时降频。系统报告严重高温时降低采样速率，达到临界温控等级时暂停推理。会话报告的 `live_inference` 分别记录模型摘要、推理尝试与失败、预算跳过、温控跳过、耗时及峰值温控等级。旧版 Android 的峰值温控等级为 null。

「发送待上传事件」接受测试后端的 HTTPS W04 地址和设备令牌。一次点击发送当前到期事件，重试沿用事件 ID。仅有效回执释放裁图。网络失败保留事件并记录退避时间，鉴权失败暂停队列，可填写新令牌后继续。设备令牌不落盘。

相机会话运行时，也可以在同一对话框选择「开启自动发送」。前台服务每隔 5 秒处理已到期事件，界面显示发送状态。「关闭自动发送」和结束采集都会停止后续发送。进程退出后队列仍在，下次录制需重新输入设备令牌开启发送。

## Windows 构建

使用 JDK 17、Gradle 8.11.1、Android SDK Platform 35 和 Build Tools 35.0.0。从当前目录执行。下列路径指向本项目内已准备好的工具，换电脑时按实际位置调整。

```powershell
$tool = 'F:/smart_yolo/.local/android-m0-toolchain'
$env:TEMP = "$tool/tmp"
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:JAVA_HOME = "$tool/jdk-17.0.21.1+2"
$env:ANDROID_HOME = "$tool/sdk"
$env:ANDROID_USER_HOME = "$tool/android-user"
$env:GRADLE_USER_HOME = "$tool/gradle-home"
$env:JAVA_TOOL_OPTIONS = "-Duser.home=$tool -Djava.io.tmpdir=$env:TEMP"
& "$tool/gradle-8.11.1/bin/gradle.bat" --no-daemon :app:assembleDebug
```

APK 输出到 `app/build/outputs/apk/debug/app-debug.apk`。

## 真机试跑

1. 安装 APK，打开应用并允许相机权限。开始录像，至少持续 15 秒。确认界面的录像期间分析帧计数继续增加。
2. 录制期间按一次「记录诊断事件与单帧裁图」。停止并等待录像封存，导出最近会话。
3. 打开 MP4 检查时长和播放；核对 `session.json` 的录像错误、时长、分析帧数与最大间隔。用 `analysis-frames.csv` 检查录制期间的帧时间戳是否持续增加，有无断档。
4. 核对诊断事件对应的 JPEG 及 SHA-256。该事件明确标记 `diagnostic_fixture`，方向来自共享核心的合成输入，裁图来自实际相机。另用实时物体穿越确认 SQLite 入队和 W04 回执。
5. 分别重复后台、锁屏、旋转和相机中断场景。按相同方法复核录像和分析记录。记录手机型号、系统、剩余电量和异常时刻。

相机时间戳与 MP4 PTS 的映射当前未建立，导出中标记 `unavailable`。Windows 端须保留这一状态。

## Windows 共享核心入口

`PassageTracker.observe` 接收已关联的稳定物体轨迹、门区、帧号和单调时间戳。同一来源轨迹按外侧、门区、内侧连续通过才产生入门事件，反向同理。撤回、断档和跨轨拼接不出事件。它与 Android API 无关。

```powershell
$classes = Join-Path $env:TEMP 'android-m0-core-classes'
New-Item -ItemType Directory -Force $classes | Out-Null
& "$env:JAVA_HOME/bin/javac.exe" --release 17 -d $classes (Get-ChildItem edge-core/src -Recurse -Filter *.java).FullName
& "$env:JAVA_HOME/bin/java.exe" -cp $classes fridge.edge.PassageTrackerCheck
@('0,0,object-1,OUTSIDE','1,100000000,object-1,GATE','2,200000000,object-1,INSIDE') |
    & "$env:JAVA_HOME/bin/java.exe" -cp $classes fridge.edge.PassageReplay 250000000
```

回放输入每行按 `frame,time_ns,track_id,zone` 排列。输出为 `track_id,direction,start_frame,end_frame`。后续 Windows 复验工具可以通过这个入口消费录像分析生成的门区观测。
