import argparse
import json
from pathlib import Path
import sys

from pydantic import ValidationError

from .config import Settings
from .crawler import SITES, crawl
from .migration import export_snapshot, import_snapshot
from .models import Recipe, RagError, SearchRequest, TASTE_LABELS
from .pipeline import index, summarize
from .service import RetrievalService
from .store import RecipeStore


def positive(value):
    number = int(value)
    if not 1 <= number <= 1000:
        raise argparse.ArgumentTypeError("Choose a limit between 1 and 1000")
    return number


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Public recipe collection → DeepSeek → Bailian → local Milvus")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preferences")
    commands.add_parser("schema")
    regional = commands.add_parser("regional-crawl")
    regional.add_argument("--per-cuisine", type=positive, default=60)
    regional.add_argument("--max-pages", type=positive, default=25)
    batch_process = commands.add_parser("batch-process")
    batch_process.add_argument("--workers", type=positive, default=4)
    batch_process.add_argument("--batch-size", type=positive, default=8)
    batch_process.add_argument("--follow", action="store_true")
    curate_parser = commands.add_parser("curate")
    curate_parser.add_argument("--apply", action="store_true")
    commands.add_parser("acceptance")
    international = commands.add_parser("international-crawl")
    international.add_argument("--max-pages", type=positive, default=12)
    commands.add_parser("international-merge")
    for name in ("crawl", "run"):
        command = commands.add_parser(name)
        command.add_argument("--sites", nargs="+", choices=list(SITES), default=list(SITES))
        command.add_argument("--limit-per-site", type=positive, default=3)
        command.add_argument("--refresh", action="store_true")
        command.add_argument("--urls-file", type=Path, help="Optional UTF-8 list of public HTTPS recipe URLs")
    for name in ("summarize", "index"):
        command = commands.add_parser(name)
        command.add_argument("--limit", type=positive)
    commands.add_parser("init")
    commands.add_parser("stats")
    nutrition = commands.add_parser("nutrition-index", help="Index the identities in an agent2 nutrition catalog")
    nutrition.add_argument("catalog", type=Path)
    query = commands.add_parser("search")
    query.add_argument("query")
    query.add_argument("--top-k", type=positive, default=5)
    query.add_argument("--cuisine")
    query.add_argument("--preference", nargs="+", choices=list(TASTE_LABELS), default=[])
    query.add_argument("--preference-match", choices=["any", "all"], default="any")
    query.add_argument("--min-score", type=float, default=-1)
    query.add_argument("--min-relevance", type=float, default=None,
                       help="Rerank relevance floor; 0 disables the gate")
    reindex = commands.add_parser("reindex", help="Re-embed another collection into the configured one")
    reindex.add_argument("--from", dest="source", required=True)
    for name in ("export", "import"):
        commands.add_parser(name).add_argument("path", type=Path)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8092)
    args = parser.parse_args()
    try:
        settings = Settings.from_env()
        if args.command == "preferences":
            result = TASTE_LABELS
        elif args.command == "schema":
            result = Recipe.model_json_schema()
        elif args.command == "regional-crawl":
            from .batch import RegionalCollector
            result = RegionalCollector(settings, args.per_cuisine, args.max_pages).run()
        elif args.command == "batch-process":
            from .batch_process import process
            result = process(settings, args.workers, args.batch_size, args.follow)
        elif args.command == "curate":
            from .curation import curate
            result = curate(settings, args.apply)
        elif args.command == "acceptance":
            from .inventory import acceptance
            result = acceptance(settings)
        elif args.command == "international-crawl":
            from .international import collect_international
            result = collect_international(settings, args.max_pages)
        elif args.command == "international-merge":
            from .international import merge_international
            result = merge_international(settings)
        elif args.command in {"crawl", "run"}:
            urls = [line.strip() for line in args.urls_file.read_text(encoding="utf-8-sig").splitlines() if line.strip() and not line.lstrip().startswith("#")] if args.urls_file else None
            result = {"crawl": crawl(args.sites, args.limit_per_site, settings.data_dir / "raw.jsonl", refresh=args.refresh, urls=urls)}
            if args.command == "run":
                result["summarize"] = summarize(settings)
                result["index"] = index(settings)
        elif args.command == "summarize":
            result = summarize(settings, args.limit)
        elif args.command == "index":
            result = index(settings, args.limit)
        elif args.command == "nutrition-index":
            from .nutrition import index_nutrition
            result = index_nutrition(settings, args.catalog)
        elif args.command in {"init", "stats"}:
            store = RecipeStore(settings)
            try:
                result = {"uri": settings.milvus_uri, "database": settings.database, "collection": settings.collection,
                          "rows": store.count(), "dimension": settings.embedding_dim, "profile": settings.embedding_profile}
            finally:
                store.close()
        elif args.command == "search":
            request = SearchRequest(query=args.query, top_k=args.top_k, cuisine=args.cuisine, preference=args.preference,
                                    preference_match=args.preference_match, min_score=args.min_score,
                                    min_relevance=args.min_relevance)
            service = RetrievalService(settings)
            try:
                result = service.search(request).model_dump(mode="json")
            finally:
                service.close()
        elif args.command == "reindex":
            from .reindex import reindex
            result = reindex(settings, args.source)
        elif args.command == "export":
            result = export_snapshot(settings, args.path)
        elif args.command == "import":
            result = import_snapshot(settings, args.path)
        elif args.command == "serve":
            import uvicorn
            uvicorn.run("recipe_rag.api:create_app", factory=True, host=args.host, port=args.port, workers=1, access_log=False)
            return 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == "regional-crawl" and not result["target_met"]:
            return 2
        if args.command == "batch-process" and result["failed_ids"]:
            return 2
        if args.command in {"crawl", "run"} and not result["crawl"]["collected"] and not result["crawl"]["skipped"]:
            return 2
        return 0
    except RagError as exc:
        print(json.dumps({"error": {"code": exc.code, "message": exc.message}}, ensure_ascii=False), file=sys.stderr)
    except ValidationError:
        print('{"error":{"code":"VALIDATION_ERROR","message":"Configuration or local data does not match its schema"}}', file=sys.stderr)
    except (OSError, ValueError):
        print('{"error":{"code":"LOCAL_DATA_ERROR","message":"Could not read or write local data; check paths and formats"}}', file=sys.stderr)
    except Exception:
        print('{"error":{"code":"RAG_INTERNAL_ERROR","message":"Operation failed; check Milvus availability and configuration"}}', file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
