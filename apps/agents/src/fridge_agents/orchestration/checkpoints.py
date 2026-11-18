"""本地文件 checkpoint，使用 LangGraph 序列化并原子保存。"""

import asyncio
import base64
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    CheckpointTuple,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic import BaseModel


def orchestration_serializer():
    """只允许当前编排及公共契约模型；扩展状态可显式传入自定义 serde。"""
    models = set()
    for name in (
        "fridge_bridge.contracts",
        "fridge_bridge.business",
        "fridge_bridge.runtime",
        "fridge_agents.vision.schemas",
        "fridge_agents.analysis.schemas",
        "fridge_agents.orchestration.graph",
        "fridge_agents.orchestration.tools",
        "fridge_agents.orchestration.main",
        "fridge_agents.orchestration.meal",
        "fridge_agents.orchestration.review",
    ):
        for value in vars(importlib.import_module(name)).values():
            if inspect.isclass(value) and issubclass(value, BaseModel):
                models.add(value)
    return JsonPlusSerializer(allowed_msgpack_modules=tuple(models))


class FileCheckpointSaver(BaseCheckpointSaver):
    """适用于本地单任务执行者。任务租约仍由业务 worker 管理。"""

    def __init__(self, directory: Path, *, serde=None):
        super().__init__(serde=serde if serde is not None else orchestration_serializer())
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _key(value):
        return hashlib.sha256(str(value).encode("utf-8")).hexdigest()

    def _folder(self, config):
        values = config["configurable"]
        return self.directory / self._key(values["thread_id"]) / self._key(values.get("checkpoint_ns", ""))

    def _encode(self, value):
        kind, payload = self.serde.dumps_typed(value)
        return [kind, base64.b64encode(payload).decode("ascii")]

    def _decode(self, value):
        return self.serde.loads_typed((value[0], base64.b64decode(value[1])))

    @staticmethod
    def _write(path, value, *, replace=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
        temporary = path.with_name(f".{uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    if path.read_bytes() != encoded:
                        raise ValueError("CHECKPOINT_WRITE_CONFLICT") from None
        finally:
            temporary.unlink(missing_ok=True)

    def put(self, config, checkpoint, metadata, new_versions):
        values = config["configurable"]
        selected = {
            "thread_id": values["thread_id"],
            "checkpoint_ns": values.get("checkpoint_ns", ""),
            "checkpoint_id": checkpoint["id"],
        }
        record = {
            "config": {"configurable": selected},
            "checkpoint": self._encode(checkpoint),
            "metadata": self._encode(get_checkpoint_metadata(config, metadata)),
            "parent": values.get("checkpoint_id"),
        }
        self._write(self._folder(config) / f"{self._key(checkpoint['id'])}.json", record, replace=False)
        return {"configurable": selected}

    def put_writes(self, config, writes, task_id, task_path=""):
        checkpoint_id = config["configurable"]["checkpoint_id"]
        folder = self._folder(config) / self._key(checkpoint_id)
        for index, (channel, value) in enumerate(writes):
            position = WRITES_IDX_MAP.get(channel, index)
            key = self._key(f"{task_id}:{position}")
            self._write(
                folder / f"{key}.json",
                {
                    "task_id": task_id,
                    "task_path": task_path,
                    "position": position,
                    "channel": channel,
                    "value": self._encode(value),
                },
                replace=position < 0,
            )

    def get_tuple(self, config):
        return next(self.list(config, limit=1), None)

    def list(self, config, *, filter=None, before=None, limit=None):
        if config is None:
            files = self.directory.glob("*/*/*.json")
        else:
            files = self._folder(config).glob("*.json")
        records = [json.loads(path.read_text(encoding="utf-8")) for path in files]
        records.sort(key=lambda item: item["config"]["configurable"]["checkpoint_id"], reverse=True)
        count = 0
        for record in records:
            values = record["config"]["configurable"]
            checkpoint_id = values["checkpoint_id"]
            expected = config["configurable"].get("checkpoint_id") if config else None
            if expected is not None and checkpoint_id != expected:
                continue
            if before and checkpoint_id >= before["configurable"]["checkpoint_id"]:
                continue
            metadata = self._decode(record["metadata"])
            if filter and any(metadata.get(key) != value for key, value in filter.items()):
                continue
            if limit is not None and count >= limit:
                break
            writes_folder = self._folder(record["config"]) / self._key(checkpoint_id)
            writes = [json.loads(path.read_text(encoding="utf-8")) for path in writes_folder.glob("*.json")]
            writes.sort(key=lambda item: (item["task_path"], item["task_id"], item["position"]))
            parent = None
            if record["parent"]:
                parent = {"configurable": {**values, "checkpoint_id": record["parent"]}}
            yield CheckpointTuple(
                config=record["config"],
                checkpoint=self._decode(record["checkpoint"]),
                metadata=metadata,
                parent_config=parent,
                pending_writes=[(w["task_id"], w["channel"], self._decode(w["value"])) for w in writes],
            )
            count += 1

    async def aget_tuple(self, config):
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        rows = await asyncio.to_thread(
            lambda: list(self.list(config, filter=filter, before=before, limit=limit))
        )
        for row in rows:
            yield row

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)
