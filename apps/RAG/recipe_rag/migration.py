"""Versioned, checked JSONL snapshots, portable between Milvus deployments."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Annotated, Literal

from pydantic import Field

from .models import Digest, Model, RecipeDocument, RagError
from .providers import validate_vector
from .store import RecipeStore


class Manifest(Model):
    kind: Literal["agentfridge-recipe-snapshot-v1"]
    embedding_profile: Digest
    embedding_model: str
    embedding_revision: str
    dimension: int


class SnapshotRow(Model):
    document: RecipeDocument
    vector: list[Annotated[float, Field(strict=True, allow_inf_nan=False)]]


def manifest(settings):
    return Manifest(kind="agentfridge-recipe-snapshot-v1", embedding_profile=settings.embedding_profile,
                    embedding_model=settings.embedding_model, embedding_revision=settings.embedding_revision, dimension=settings.embedding_dim)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def export_snapshot(settings, destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise RagError("SNAPSHOT_EXISTS", "Snapshot already exists; choose a new filename", 409)
    destination.parent.mkdir(parents=True, exist_ok=True)
    store = RecipeStore(settings)
    temporary = None
    try:
        count, checksum = 0, hashlib.sha256()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(manifest(settings).model_dump_json() + "\n")
            for row in store.export_rows():
                document = RecipeDocument.model_validate(row["document"])
                if row["embedding_profile"] != settings.embedding_profile:
                    raise RagError("SNAPSHOT_PROFILE_CONFLICT", "Collection contains another embedding profile", 409)
                snapshot_row = SnapshotRow(document=document, vector=validate_vector(row["embedding"], settings.embedding_dim))
                line = encode(snapshot_row.model_dump(mode="json"))
                checksum.update(line.encode("utf-8"))
                stream.write(line)
                count += 1
            stream.write(encode({"kind": "end", "rows": count, "sha256": checksum.hexdigest()}))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        return {"exported": count, "path": str(destination), "profile": settings.embedding_profile}
    finally:
        store.close()
        if temporary is not None and temporary.exists():
            temporary.unlink()


def validate_snapshot(settings, stream):
    try:
        header = Manifest.model_validate_json(stream.readline())
        if header != manifest(settings):
            raise RagError("SNAPSHOT_PROFILE_CONFLICT", "Snapshot embedding model, endpoint, revision or dimension differs", 409)
        checksum, count, ids = hashlib.sha256(), 0, set()
        for line in stream:
            item = json.loads(line)
            if item.get("kind") == "end":
                if item != {"kind": "end", "rows": count, "sha256": checksum.hexdigest()} or stream.read().strip():
                    raise ValueError("Snapshot footer mismatch")
                return count
            row = SnapshotRow.model_validate(item)
            validate_vector(row.vector, settings.embedding_dim)
            if row.document.recipe_id in ids:
                raise ValueError("Duplicate recipe identity")
            ids.add(row.document.recipe_id)
            checksum.update(encode(row.model_dump(mode="json")).encode("utf-8"))
            count += 1
        raise ValueError("Snapshot is truncated")
    except (ValueError, KeyError, TypeError) as exc:
        raise RagError("SNAPSHOT_INVALID", "Snapshot is invalid, incomplete or has a checksum mismatch", 422) from exc


def import_snapshot(settings, source):
    # Validate the entire file before opening or mutating the target collection.
    with Path(source).open(encoding="utf-8") as stream:
        count = validate_snapshot(settings, stream)
        stream.seek(0)
        stream.readline()
        store = RecipeStore(settings)
        try:
            for _ in range(count):
                row = SnapshotRow.model_validate_json(stream.readline())
                store.upsert(row.document, row.vector)
            return {"imported": count, "rows": store.count(), "profile": settings.embedding_profile}
        finally:
            store.close()
