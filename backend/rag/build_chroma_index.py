"""Build or refresh the persistent Chroma index from notebook JSON exports."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from .rag_core import (
    DEFAULT_COLLECTION_NAME,
    DEFAULT_MODEL_NAME,
    build_chroma_index,
)

MODULE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = MODULE_DIR.parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json-dir",
        type=Path,
        default=Path(os.getenv("RAG_JSON_DIR", PROJECT_DIR / "notebooks")),
        help="Directory containing notebook_*.json exports (or set RAG_JSON_DIR).",
    )
    parser.add_argument(
        "--chroma-dir",
        type=Path,
        default=Path(os.getenv("CHROMA_DB_PATH", MODULE_DIR / "chroma_db")),
        help="Persistent Chroma directory (or set CHROMA_DB_PATH).",
    )
    parser.add_argument(
        "--model-name",
        default=os.getenv("JINA_MODEL_NAME", DEFAULT_MODEL_NAME),
        help="Sentence Transformers model name or local model path.",
    )
    parser.add_argument(
        "--collection-name",
        default=os.getenv("CHROMA_COLLECTION_NAME", DEFAULT_COLLECTION_NAME),
    )
    parser.add_argument("--batch-size", type=int, default=4)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = build_chroma_index(
        json_dir=args.json_dir,
        chroma_dir=args.chroma_dir,
        model_name=args.model_name,
        collection_name=args.collection_name,
        batch_size=args.batch_size,
    )
    print(f"Indexed {result['document_count']} notebook sections.")
    print(f"Exact tokenizer range: {result['min_tokens']}–{result['max_tokens']} tokens")
    print(f"Longest document: {result['longest_document']}")
    print(f"Embedding dimensions: {result['embedding_dimensions']}")
    print(f"Device: {result['device']}")
    print(f"Chroma collection: {args.collection_name}")
    print(f"Chroma path: {args.chroma_dir.resolve()}")


if __name__ == "__main__":
    main()
