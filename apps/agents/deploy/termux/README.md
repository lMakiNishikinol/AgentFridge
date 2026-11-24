# Termux 夜间偏好纯聚合包

本包把⑤夜间偏好中的确定性 DTO 校验和聚合打分放到手机运行，只依赖 Python、
Pydantic 与只读复制的 `agentfridge-bridge-contracts`，不安装 LangChain、LangGraph，
也不包含证据读取、模型提取、handler、T07 写回或云端调度。

> **未在真机实测。** 当前只完成 Windows 离线一致性测试和打包脚本检查；Termux
> 安装、cron、锁屏运行与实际手机资源占用仍须真机验收。

认证与更新组件仅供离线试验：令牌服务必须显式配置至少 32 字节的独立密钥，
不能使用示例密钥；更新地址需显式配置 HTTPS，且不接受重定向。客户端持有共享
签名密钥时可以伪造其他设备身份，因此它尚不能作为设备身份认证方案；正式接入前
须设计独立设备凭据并验证全链路 TLS，当前不应对公网开放。
离线试验 authd 时还须将 `night_local/auth.py` 与 `server/authd.py` 放在同一目录；
两端使用相同的 `AF_MEMORY_SECRET`。不要将该密钥放进安装包或版本库。

## 安装

在仓库内可直接运行：

```sh
cd apps/agents/deploy/termux
bash install.sh
```

也可先在 Linux/Git Bash 生成一键包，传到手机后解压安装：

```sh
bash apps/agents/deploy/termux/bundle.sh ./agentfridge-termux-bundle.tar.gz
scp agentfridge-termux-bundle.tar.gz <termux-user>@<phone-ip>:~/
```

手机端：

```sh
tar -xzf ~/agentfridge-termux-bundle.tar.gz -C ~
cd ~/agentfridge-termux-bundle
bash install.sh
```

Termux 已由 Android 应用沙箱隔离，本包直接执行 `pip install -e .`，便于替换源码后
立即生效，并避免额外 venv 的解释器路径、存储和升级维护成本。

## 用法

```sh
python -m night_local.cli --batch input.json --out result.json
```

输出只包含 `effective_days`、`maturity_factor` 和 `candidates`；所有十进制值序列化为
字符串。批次文件由可信调用方生成，本包不读取 PostgreSQL，也不自动上传结果。

定时执行示例（先运行 `crond`）：

```cron
0 2 * * * cd "$HOME/agentfridge-termux-bundle" && python -m night_local.cli --batch input.json --out result.json
```

## 常见问题

- `pkg` 或 pip 下载慢：重新运行 `install.sh`；脚本已配置国内 PyPI 镜像。
- `ModuleNotFoundError: fridge_bridge`：确认从完整 bundle 解压目录运行安装脚本，且
  `packages/bridge-contracts` 未被删除。
- 相机权限：本包不访问相机；相机授权属于边缘视觉程序范围。
- 后台保活和电池优化：不属于本包范围，需按手机系统和 Termux 运行策略单独配置。
- cron 未触发：确认 `crond` 已启动，并用绝对路径或先 `cd` 到解压目录。
