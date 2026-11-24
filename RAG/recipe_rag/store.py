import json
from pathlib import Path

from pymilvus import DataType, MilvusClient
from init_milvus import field_signature

from .config import ROOT
from .models import Recipe, RecipeDocument, SearchData, SearchHit, Source, RagError
from .providers import validate_vector


def open_milvus(settings):
    if settings.local_milvus:
        path = Path(settings.milvus_uri)
        if not path.is_absolute():
            path = ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return MilvusClient(uri=str(path))
    client = MilvusClient(uri=settings.milvus_uri, token="root:" + settings.milvus_password.get_secret_value(), timeout=20)
    try:
        if settings.database not in client.list_databases(timeout=20):
            client.create_database(settings.database, timeout=20)
        client.use_database(settings.database)
        return client
    except Exception:
        client.close()
        raise


class RecipeStore:
    def __init__(self, settings):
        self.settings = settings
        try:
            self.client = open_milvus(settings)
            self.ensure_schema()
        except RagError:
            if hasattr(self, "client"):
                self.client.close()
            raise
        except Exception as exc:
            if hasattr(self, "client"):
                self.client.close()
            raise RagError("MILVUS_UNAVAILABLE", "Milvus could not be opened or initialized; check the endpoint or local database lock") from exc

    def close(self):
        self.client.close()

    def ensure_schema(self):
        description = json.dumps({"schema": "recipe-v1", "profile": self.settings.embedding_profile}, sort_keys=True)
        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=False, description=description)
        for name, length in (("recipe_id", 64), ("name", 1024), ("cuisine", 1024), ("content_hash", 64), ("embedding_profile", 64)):
            schema.add_field(name, DataType.VARCHAR, max_length=length, is_primary=name == "recipe_id")
        schema.add_field("recipe", DataType.JSON)
        schema.add_field("source", DataType.JSON)
        schema.add_field("document", DataType.JSON)
        schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=self.settings.embedding_dim)
        if not self.client.has_collection(self.settings.collection):
            indexes = self.client.prepare_index_params()
            indexes.add_index(field_name="embedding", index_name="recipe_vector", index_type="FLAT", metric_type="COSINE")
            properties = {"rag.profile": self.settings.embedding_profile} if self.settings.local_milvus else {}
            self.client.create_collection(self.settings.collection, schema=schema, index_params=indexes, consistency_level="Strong", properties=properties)
        current = self.client.describe_collection(self.settings.collection)
        matches_profile = current.get("properties", {}).get("rag.profile") == self.settings.embedding_profile if self.settings.local_milvus else current.get("description") == description
        if not matches_profile:
            raise RagError("MILVUS_SCHEMA_CONFLICT", "Collection schema or embedding profile changed; use a new collection", 409)
        if field_signature(current["fields"]) != field_signature(schema.to_dict()["fields"]):
            raise RagError("MILVUS_SCHEMA_CONFLICT", "Collection fields or dimension do not match", 409)
        index = self.client.describe_index(self.settings.collection, "recipe_vector")
        if index.get("metric_type") != "COSINE" or index.get("index_type") != "FLAT":
            raise RagError("MILVUS_SCHEMA_CONFLICT", "Collection index must be FLAT with COSINE distance", 409)
        self.client.load_collection(self.settings.collection)

    def existing(self, recipe_id):
        rows = self.client.get(self.settings.collection, ids=[recipe_id], output_fields=["content_hash", "source", "embedding_profile"])
        return rows[0] if rows else None

    def upsert(self, document, vector):
        recipe = document.recipe.model_dump(mode="json")
        source = document.source.model_dump(mode="json")
        metadata = document.model_dump(mode="json")
        for value in (recipe, source, metadata):
            if len(json.dumps(value, ensure_ascii=False).encode()) > 60000:
                raise RagError("MILVUS_JSON_LIMIT", "Recipe metadata exceeds the storage limit", 422)
        row = {
            "recipe_id": document.recipe_id, "name": document.recipe.name,
            "cuisine": document.recipe.cuisine or "", "recipe": recipe, "source": source,
            "content_hash": document.content_hash, "embedding_profile": self.settings.embedding_profile,
            "document": metadata,
            "embedding": validate_vector(vector, self.settings.embedding_dim),
        }
        self.client.upsert(self.settings.collection, data=[row])

    def search(self, request, vector, limit=None):
        filters = ["embedding_profile == " + json.dumps(self.settings.embedding_profile)]
        if request.cuisine is not None:
            filters.append("cuisine == " + json.dumps(request.cuisine, ensure_ascii=False))
        if request.preference:
            operator = "json_contains_all" if request.preference_match == "all" else "json_contains_any"
            filters.append(operator + '(recipe["preference"], ' + json.dumps([taste.value for taste in request.preference]) + ")")
        results = self.client.search(
            self.settings.collection, data=[validate_vector(vector, self.settings.embedding_dim)], anns_field="embedding",
            filter=" and ".join(filters), limit=limit or request.top_k,
            output_fields=["recipe_id", "recipe", "source"], search_params={"metric_type": "COSINE"},
        )
        hits = []
        for row in results[0]:
            if row["distance"] >= request.min_score:
                entity = row["entity"]
                hits.append(SearchHit(recipe_id=entity["recipe_id"], recipe=Recipe.model_validate(entity["recipe"]), source=Source.model_validate(entity["source"]), score=row["distance"]))
        return SearchData(items=hits, embedding_model=self.settings.embedding_model, embedding_profile=self.settings.embedding_profile)

    def count(self):
        return self.client.query(self.settings.collection, filter="", output_fields=["count(*)"])[0]["count(*)"]

    def export_rows(self):
        iterator = self.client.query_iterator(self.settings.collection, batch_size=100, output_fields=["*"])
        try:
            while True:
                batch = iterator.next()
                if not batch:
                    return
                yield from batch
        finally:
            iterator.close()
