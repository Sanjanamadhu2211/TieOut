"""Fine-tune a small cross-encoder on the pairs written by make_pairs.py.

Needs libraries that are not in the backend lock. Install them on the training
machine only:

    pip install sentence-transformers torch

    python -m tools.rerank.train --pairs pairs.jsonl --out models/rerank
"""

import argparse
import json
from pathlib import Path

from sentence_transformers import CrossEncoder, InputExample
from torch.utils.data import DataLoader

BASE_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
MAX_LENGTH = 512


def load_examples(path: Path) -> list[InputExample]:
    examples: list[InputExample] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        question = record["question"]
        examples.append(
            InputExample(texts=[question, record["positive"]["text"]], label=1.0)
        )
        examples.extend(
            InputExample(texts=[question, negative["text"]], label=0.0)
            for negative in record["negatives"]
        )
    return examples


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fine-tune a re-ranker.")
    parser.add_argument("--pairs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base-model", default=BASE_MODEL)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args(argv)

    examples = load_examples(args.pairs)
    loader = DataLoader(examples, shuffle=True, batch_size=args.batch_size)
    model = CrossEncoder(args.base_model, num_labels=1, max_length=MAX_LENGTH)
    model.fit(
        train_dataloader=loader,
        epochs=args.epochs,
        warmup_steps=len(loader) // 10,
        output_path=str(args.out),
    )
    print(f"trained on {len(examples)} examples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
