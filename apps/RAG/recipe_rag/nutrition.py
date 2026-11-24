"""Milvus index of food identities from agent2's reference catalog."""

import json

from pymilvus import DataType

from fridge_bridge.nutrition_rag import NutritionHit, NutritionIdentity, nutrition_catalog_id
from init_milvus import field_signature

from .models import RagError, digest
from .providers import Embeddings, validate_vector
from .store import open_milvus


STATE_NAMES = {"raw": "生", "cooked": "熟制", "packaged": "包装食品"}
IDENTITY_FIELDS = set(NutritionIdentity.model_fields)


def read_identities(path):
    catalog = json.loads(path.read_text(encoding="utf-8-sig"))
    if catalog.get("mode", "reference") != "reference":
        raise ValueError("Only a reference catalog can be indexed")
    records = [
        NutritionIdentity.model_validate({key: item[key] for key in IDENTITY_FIELDS if key in item})
        for item in catalog["nutrition"]
    ]
    if not records or len({record.record_id for record in records}) != len(records):
        raise ValueError("Nutrition catalog must have nonempty, unique record IDs")
    return records


class NutritionIndex:
    def __init__(self, settings, client):
        self.settings = settings
        self.client = client
        self.collection = settings.nutrition_collection
        self.profile = settings.profile_for("nutrition-identity-zh-v1")

    def ensure_schema(self, *, create=False):
        description = json.dumps({"schema": "nutrition-v1", "profile": self.profile}, sort_keys=True)
        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=False, description=description)
        schema.add_field("row_id", DataType.VARCHAR, max_length=64, is_primary=True)
        schema.add_field("catalog_id", DataType.VARCHAR, max_length=64)
        schema.add_field("record_id", DataType.VARCHAR, max_length=1020)
        schema.add_field("food_state", DataType.VARCHAR, max_length=16)
        schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=self.settings.embedding_dim)
        if not self.client.has_collection(self.collection):
            if not create:
                raise RagError("NUTRITION_INDEX_MISSING", "Index a reference nutrition catalog first")
            indexes = self.client.prepare_index_params()
            indexes.add_index(field_name="embedding", index_name="nutrition_vector", index_type="FLAT", metric_type="COSINE")
            properties = {"rag.profile": self.profile} if self.settings.local_milvus else {}
            self.client.create_collection(self.collection, schema=schema, index_params=indexes,
                                          consistency_level="Strong", properties=properties)
        current = self.client.describe_collection(self.collection)
        profile_ok = (current.get("properties", {}).get("rag.profile") == self.profile
                      if self.settings.local_milvus else current.get("description") == description)
        if not profile_ok or field_signature(current["fields"]) != field_signature(schema.to_dict()["fields"]):
            raise RagError("NUTRITION_SCHEMA_CONFLICT", "Nutrition collection schema or embedding profile changed", 409)
        index = self.client.describe_index(self.collection, "nutrition_vector")
        if index.get("metric_type") != "COSINE" or index.get("index_type") != "FLAT":
            raise RagError("NUTRITION_SCHEMA_CONFLICT", "Nutrition collection requires a FLAT COSINE index", 409)
        self.client.load_collection(self.collection)

    def count(self, catalog_filter):
        return self.client.query(self.collection, filter=catalog_filter, output_fields=["count(*)"])[0]["count(*)"]

    def import_catalog(self, records, embeddings):
        catalog_id = nutrition_catalog_id(records)
        catalog_filter = "catalog_id == " + json.dumps(catalog_id)
        if self.count(catalog_filter) != len(records):
            texts = ["，".join([item.food_name, *item.aliases, STATE_NAMES[item.food_state]]) for item in records]
            vectors = embeddings.encode(texts)
            rows = [
                {"row_id": digest([catalog_id, item.record_id]), "catalog_id": catalog_id,
                 "record_id": item.record_id, "food_state": item.food_state,
                 "embedding": validate_vector(vector, self.settings.embedding_dim)}
                for item, vector in zip(records, vectors, strict=True)
            ]
            self.client.upsert(self.collection, data=rows)
            self.client.flush(self.collection)
        count = self.count(catalog_filter)
        if count != len(records):
            raise RagError("NUTRITION_INDEX_INCOMPLETE", "Nutrition catalog was not fully indexed")
        return {"collection": self.collection, "catalog_id": catalog_id, "rows": count,
                "embedding_model": self.settings.embedding_model, "embedding_profile": self.profile}

    def search(self, request, embeddings):
        catalog_filter = "catalog_id == " + json.dumps(request.catalog_id)
        if self.count(catalog_filter) != request.catalog_size:
            raise RagError("NUTRITION_CATALOG_MISMATCH", "Request catalog version is missing or incomplete", 409)
        food_filter = catalog_filter
        query = request.query
        if request.food_state:
            food_filter += " and food_state == " + json.dumps(request.food_state)
            query += "，" + STATE_NAMES[request.food_state]
        vector = embeddings.encode([query], cache=False)[0]
        result = self.client.search(self.collection, data=[validate_vector(vector, self.settings.embedding_dim)],
                                    anns_field="embedding", filter=food_filter, limit=request.top_k,
                                    output_fields=["record_id"], search_params={"metric_type": "COSINE"})
        return [NutritionHit(record_id=hit["entity"]["record_id"], score=hit["distance"]) for hit in result[0]]


def index_nutrition(settings, path):
    records = read_identities(path)
    client = open_milvus(settings)
    try:
        index = NutritionIndex(settings, client)
        index.ensure_schema(create=True)
        embeddings = Embeddings(settings, profile=index.profile)
        try:
            return index.import_catalog(records, embeddings)
        finally:
            embeddings.close()
    finally:
        client.close()
