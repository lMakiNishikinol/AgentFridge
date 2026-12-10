"""持久任务与 worker 取用云端运行时的入口。

只提供可注入的调用点：真正的 worker 循环（按租约认领、恢复 R02 调用、写回）尚未启动，
本模块不创建任务、不调度、不写库，也不缓存运行时的第二份实例。
"""

from typing import Annotated

from fastapi import Depends, FastAPI, Request

from app.integration.ports import CloudRuntimePort


def get_cloud_runtime(request: Request) -> CloudRuntimePort:
    """FastAPI 依赖：返回 lifespan 装配的云端运行时端口。

    未启用时拿到的是 ``DisabledCloudRuntime``，调用会按既有方式返回
    ``CONTRACT_NOT_ENABLED``，因此调用方无需再判断开关。
    """
    return request.app.state.cloud_runtime


def cloud_runtime_for(app: FastAPI) -> CloudRuntimePort:
    """worker 协程等非请求路径取同一个实例；调用方负责保证已进入 lifespan。"""
    return app.state.cloud_runtime


CloudRuntime = Annotated[CloudRuntimePort, Depends(get_cloud_runtime)]

__all__ = ["CloudRuntime", "cloud_runtime_for", "get_cloud_runtime"]
