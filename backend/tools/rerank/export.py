"""Export a fine-tuned cross-encoder to ONNX and quantise it to int8.

The output directory is what RERANKER_MODEL points at: model.onnx and tokenizer.json.
Needs libraries that are not in the backend lock. Install them on the export machine:

    pip install sentence-transformers torch onnx onnxruntime

    python -m tools.rerank.export --model models/rerank --out models/rerank-int8
"""

import argparse
from pathlib import Path

import torch
from onnxruntime.quantization import QuantType, quantize_dynamic  # type: ignore[import-untyped]
from sentence_transformers import CrossEncoder

MAX_LENGTH = 512
INPUTS = ("input_ids", "attention_mask", "token_type_ids")


class Logits(torch.nn.Module):
    # ONNX export needs a plain tensor out, not the transformers output object.
    def __init__(self, model: torch.nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        token_type_ids: torch.Tensor,
    ) -> torch.Tensor:
        output = self.model(
            input_ids=input_ids,
            attention_mask=attention_mask,
            token_type_ids=token_type_ids,
        )
        return output.logits


def export(model_dir: Path, out_dir: Path) -> None:
    encoder = CrossEncoder(str(model_dir), max_length=MAX_LENGTH)
    wrapper = Logits(encoder.model).eval()
    sample = encoder.tokenizer(
        ["a question"], ["a passage"], padding="max_length", return_tensors="pt"
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    float_path = out_dir / "model.float.onnx"
    axes = {name: {0: "batch", 1: "sequence"} for name in INPUTS}
    torch.onnx.export(
        wrapper,
        tuple(sample[name] for name in INPUTS),
        str(float_path),
        input_names=list(INPUTS),
        output_names=["logits"],
        dynamic_axes={**axes, "logits": {0: "batch"}},
        dynamo=False,
    )
    quantize_dynamic(
        str(float_path), str(out_dir / "model.onnx"), weight_type=QuantType.QInt8
    )
    float_path.unlink()
    encoder.tokenizer.backend_tokenizer.save(str(out_dir / "tokenizer.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export a re-ranker to ONNX int8.")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    export(args.model, args.out)
    print(f"wrote {args.out / 'model.onnx'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
