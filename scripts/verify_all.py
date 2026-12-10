#!/usr/bin/env python3
"""一次性验证：云端入口探针 → 模拟安卓客户端全链路 → R01 识图。

顺序有依赖：R01 需要真实 media_ref，而它由 W04 事件上报产出，所以先跑 E2E。

    python scripts/verify_all.py

E2E 需要的环境变量见 e2e_android_client.py（AF_E2E_ACCOUNT/PASSWORD/DEVICE_TOKEN）。
输出直接打印，调用方负责 tee 到文件。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e2e_android_client as e2e  # noqa: E402
import probe_entries  # noqa: E402
import verify_night  # noqa: E402

PYTHON = os.environ.get("AGENTARTS_PY", sys.executable)


def run_e2e() -> tuple[dict, str | None]:
    env = dict(os.environ)
    env.setdefault("AF_E2E_BASE", "http://127.0.0.1:8000")
    env.setdefault("AF_E2E_ORIGIN", "http://<SERVER_HOST>")
    env.setdefault("AF_E2E_TIMEOUT", "240")
    result = subprocess.run(
        [PYTHON, str(HERE / "e2e_android_client.py")],
        capture_output=True,
        text=True,
        timeout=900,
        env=env,
    )
    print(result.stdout)
    if result.returncode not in (0, 2):
        print("[stderr]", result.stderr[-800:])
    frame = {}
    match = re.search(r'\[(?:PASS|FAIL)\] edge\.media_ref: (\{.*\})', result.stdout)
    if match:
        frame = json.loads(match.group(1))
    return frame, frame.get("media_ref")


def night_probe() -> bool:
    """night 用真实证据批：先取窗口内证据 id，再按同一批 id 调用。"""
    try:
        window, evidence = verify_night.fetch_evidence()
    except Exception as exc:  # 后端不可用时如实报错，不当通过
        print(f"[night] 证据批读取失败 {type(exc).__name__}: {str(exc)[:200]}")
        return False
    verify_night.describe(window, evidence)
    if not evidence:
        print("[night] 当前窗口没有证据，跳过")
        return False
    return probe_entries.invoke("night", verify_night.build_request(evidence))


def main() -> int:
    print("== 1. 云端入口：R02 query / R02 meal / night ==")
    meal = dict(probe_entries.r02("今晚吃什么，两个人，清淡一点"))
    meal["input"]["conditions"] = {"servings": 2, "meal_time": "晚餐", "excluded_foods": []}
    ok = all(
        [
            probe_entries.invoke("R02.query", probe_entries.r02("冰箱里有什么？")),
            probe_entries.invoke("R02.meal", meal),
            night_probe(),
        ]
    )

    print("== 2. 模拟安卓客户端全链路 ==")
    frame, media_ref = run_e2e()

    print("== 3. R01 识图 ==")
    digest = frame.get("sha256") or e2e.DIGEST
    if media_ref:
        ok &= probe_entries.invoke("R01", probe_entries.r01(media_ref, digest, "evt_probe"))
    else:
        print("跳过：E2E 没有拿到 media_ref")
        ok = False

    print("== 结果：", "全部通过" if ok else "有失败项", "==")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
