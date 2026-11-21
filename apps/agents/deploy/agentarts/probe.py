"""只读探测：确认账号、区域、SWR 组织与控制面连通性。不创建、不修改任何资源。

用法（凭据只从环境变量读，不落盘、不打印明文）：

    export HUAWEICLOUD_SDK_AK=...
    export HUAWEICLOUD_SDK_SK=...
    export AGENTARTS_REGION=cn-southwest-2
    python probe.py
"""

import os
import socket
import sys
from urllib.parse import urlparse


def masked(value: str | None) -> str:
    if not value:
        return "(未设置)"
    return f"{value[:4]}…(len={len(value)})"


def check_tcp(host: str, port: int = 443, timeout: float = 8.0) -> str:
    try:
        socket.create_connection((host, port), timeout).close()
        return "ok"
    except OSError as exc:
        return f"FAIL {type(exc).__name__}: {exc}"


def main() -> int:
    region = os.environ.get("AGENTARTS_REGION", "cn-southwest-2").strip()
    ak = os.environ.get("HUAWEICLOUD_SDK_AK")
    sk = os.environ.get("HUAWEICLOUD_SDK_SK")
    token = os.environ.get("HUAWEICLOUD_SDK_SECURITY_TOKEN")
    print(f"region      = {region}")
    print(f"ak          = {masked(ak)}")
    print(f"sk          = {masked(sk)}")
    print(f"sts_token   = {masked(token)}")
    if not ak or not sk:
        print("\n缺少 HUAWEICLOUD_SDK_AK / HUAWEICLOUD_SDK_SK，无法探测账号资源。")
        return 2

    from agentarts.sdk.utils.constant import get_control_plane_endpoint

    endpoint = get_control_plane_endpoint(region)
    host = urlparse(endpoint).hostname or ""
    print(f"\n控制面 endpoint = {endpoint}")
    print(f"tcp 443         = {check_tcp(host)}")

    try:
        import httpx

        response = httpx.get(endpoint, timeout=10)
        print(f"https 状态      = {response.status_code}（401/403 属正常，说明服务可达）")
    except Exception as exc:  # noqa: BLE001 - 探测脚本需要报告任何异常
        print(f"https 状态      = FAIL {type(exc).__name__}: {exc}")

    print("\n--- SWR 组织（只读）---")
    try:
        from agentarts.sdk.service.swr_client import SWRClient
        from agentarts.toolkit.utils.swr_org import generate_swr_org_name

        expected = generate_swr_org_name(region)
        print(f"CLI 将使用的组织名 = {expected}")
        client = SWRClient(region)
        found = client.get_organization(expected)
        if found:
            print(f"组织已存在         = {found}")
        else:
            print("组织不存在         = 首次 launch 时由 CLI 创建（需要 SWR 创建权限）")
    except Exception as exc:  # noqa: BLE001
        print(f"SWR 探测失败       = {type(exc).__name__}: {str(exc)[:300]}")
        print("（若为权限类错误，请确认该 IAM 用户具备 SWR 读取与创建权限）")

    print("\n--- 镜像仓库端点（SWR）---")
    swr_host = f"swr.{region}.myhuaweicloud.com"
    print(f"{swr_host} = {check_tcp(swr_host)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
