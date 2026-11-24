"""Create or validate empty RAG collections without changing existing schemas."""

import argparse
import hashlib
import json
import os

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pymilvus import DataType, MilvusClient


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    uri: str = "http://127.0.0.1:19530"
    password: SecretStr = Field(min_length=8, max_length=72)
    database: str = Field(default="agentfridge_rag", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    meal_collection: str = Field(default="af_meal_knowledge_v1", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    health_collection: str = Field(default="af_health_guidelines_v1", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    embedding_model: str = Field(min_length=1)
    embedding_revision: str = Field(min_length=1)
    embedding_dim: int = Field(ge=2, le=32768)

    @model_validator(mode="after")
    def distinct_collections(self):
        if self.meal_collection == self.health_collection:
            raise ValueError("Meal and health collections must be distinct")
        return self

    @classmethod
    def from_env(cls):
        return cls(
            uri=os.getenv("RAG_MILVUS_URI", "http://127.0.0.1:19530"),
            password=os.environ["RAG_MILVUS_ROOT_PASSWORD"],
            database=os.getenv("RAG_MILVUS_DATABASE", "agentfridge_rag"),
            meal_collection=os.getenv("RAG_MEAL_COLLECTION", "af_meal_knowledge_v1"),
            health_collection=os.getenv("RAG_HEALTH_COLLECTION", "af_health_guidelines_v1"),
            embedding_model=os.environ["RAG_EMBEDDING_MODEL"],
            embedding_revision=os.environ["RAG_EMBEDDING_REVISION"],
            embedding_dim=os.environ["RAG_EMBEDDING_DIM"],
        )

    @property
    def embedding_profile(self):
        value = [self.embedding_model, self.embedding_revision, self.embedding_dim, "dense-cosine-v1"]
        return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def collection_schema(settings, kind):
    description = json.dumps(
        {"schema_version": 1, "kind": kind, "embedding_profile": settings.embedding_profile},
        sort_keys=True,
        separators=(",", ":"),
    )
    schema = MilvusClient.create_schema(
        auto_id=False, enable_dynamic_field=False, description=description
    )
    schema.add_field("chunk_id", DataType.VARCHAR, is_primary=True, max_length=64)
    schema.add_field("entry_id", DataType.VARCHAR, max_length=64)
    schema.add_field("source_ref", DataType.VARCHAR, max_length=64)
    schema.add_field("source_version", DataType.VARCHAR, max_length=64)
    schema.add_field("chunk_index", DataType.INT64)
    schema.add_field("content_hash", DataType.VARCHAR, max_length=64)
    schema.add_field("status", DataType.VARCHAR, max_length=16)
    schema.add_field("embedding_profile", DataType.VARCHAR, max_length=64)
    schema.add_field("title", DataType.VARCHAR, max_length=1024)
    schema.add_field("text", DataType.VARCHAR, max_length=32768)
    schema.add_field("metadata", DataType.JSON)
    schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=settings.embedding_dim)
    return schema


def field_signature(fields):
    return {
        field["name"]: (
            int(field["type"]),
            bool(field.get("is_primary", False)),
            bool(field.get("nullable", False)),
            {key: str(value) for key, value in field.get("params", {}).items()},
        )
        for field in fields
    }


def ensure_collection(client, settings, name, kind):
    schema = collection_schema(settings, kind)
    if not client.has_collection(name, timeout=20):
        client.create_collection(name, schema=schema, consistency_level="Strong", timeout=30)
    actual = client.describe_collection(name, timeout=20)
    expected = schema.to_dict()
    if (
        actual.get("description") != expected["description"]
        or actual.get("auto_id", False)
        or actual.get("enable_dynamic_field", False)
        or field_signature(actual["fields"]) != field_signature(expected["fields"])
    ):
        raise RuntimeError(f"Collection {name} conflicts with this schema or embedding profile")

    indexes = client.list_indexes(name, timeout=20)
    if not indexes:
        params = client.prepare_index_params()
        params.add_index(
            field_name="embedding",
            index_name="embedding_hnsw",
            index_type="HNSW",
            metric_type="COSINE",
            params={"M": 16, "efConstruction": 200},
        )
        client.create_index(name, params, timeout=120)
    if client.list_indexes(name, timeout=20) != ["embedding_hnsw"]:
        raise RuntimeError(f"Collection {name} has unexpected indexes")
    index = client.describe_index(name, "embedding_hnsw", timeout=20)
    index = {**index, **index.get("params", {})}
    expected_index = {
        "field_name": "embedding", "index_type": "HNSW", "metric_type": "COSINE",
        "M": "16", "efConstruction": "200",
    }
    if any(str(index.get(key)) != value for key, value in expected_index.items()):
        raise RuntimeError(f"Collection {name} has a conflicting vector index")
    client.load_collection(name, timeout=120)
    return {"collection": name, "rows": client.get_collection_stats(name, timeout=20)["row_count"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Validate configuration without connecting")
    args = parser.parse_args()
    settings = Settings.from_env()
    collections = [(settings.meal_collection, "recipe"), (settings.health_collection, "guideline")]
    if args.dry_run:
        print(json.dumps({
            "database": settings.database,
            "schemas": {name: collection_schema(settings, kind).to_dict() for name, kind in collections},
        }, ensure_ascii=False, indent=2))
        return

    client = MilvusClient(uri=settings.uri, token=f"root:{settings.password.get_secret_value()}", timeout=20)
    try:
        if settings.database not in client.list_databases(timeout=20):
            client.create_database(settings.database, timeout=20)
        client.use_database(settings.database)
        results = [ensure_collection(client, settings, name, kind) for name, kind in collections]
        print(json.dumps({"database": settings.database, "collections": results}, indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()
