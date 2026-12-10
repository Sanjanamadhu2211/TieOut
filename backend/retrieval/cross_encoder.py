from pathlib import Path

import numpy as np
import onnxruntime as ort  # type: ignore[import-untyped]
from tokenizers import Tokenizer

MAX_LENGTH = 512
INPUT_NAMES = ("input_ids", "attention_mask", "token_type_ids")


class OnnxCrossEncoder:
    def __init__(self, model_dir: Path) -> None:
        self._session = ort.InferenceSession(
            model_dir / "model.onnx", providers=["CPUExecutionProvider"]
        )
        self._inputs = {node.name for node in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_LENGTH)
        self._tokenizer.enable_padding()

    def score(self, query: str, texts: list[str]) -> list[float]:
        encodings = self._tokenizer.encode_batch([(query, text) for text in texts])
        arrays = {
            "input_ids": [encoding.ids for encoding in encodings],
            "attention_mask": [encoding.attention_mask for encoding in encodings],
            "token_type_ids": [encoding.type_ids for encoding in encodings],
        }
        feeds = {
            name: np.array(arrays[name], dtype=np.int64)
            for name in INPUT_NAMES
            if name in self._inputs
        }
        logits = self._session.run(None, feeds)[0]
        return [float(row) for row in logits.reshape(len(texts), -1)[:, 0]]
