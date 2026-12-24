from pathlib import Path

import numpy as np
from onnxruntime import InferenceSession
from tokenizers import Tokenizer

from app.providers import ProviderError


class CrossEncoder:
    """Score question–passage pairs with a local MiniLM ONNX model."""

    def __init__(self, path: Path):
        model, tokenizer = path / "model.onnx", path / "tokenizer.json"
        if not model.is_file() or not tokenizer.is_file():
            raise ProviderError(
                "The cross-encoder directory must contain model.onnx and tokenizer.json."
            )
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]") or 0)
        self.session = InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self.inputs = {item.name for item in self.session.get_inputs()}

    def score(self, question: str, passages: list[str]) -> list[float]:
        encoded = self.tokenizer.encode_batch(
            [(question, passage) for passage in passages]
        )
        features = {
            "input_ids": [item.ids for item in encoded],
            "attention_mask": [item.attention_mask for item in encoded],
            "token_type_ids": [item.type_ids for item in encoded],
        }
        inputs = {
            name: np.asarray(features[name], dtype=np.int64) for name in self.inputs
        }
        logits = self.session.run(None, inputs)[0]
        if logits.size != len(passages) or not np.isfinite(logits).all():
            raise ProviderError(
                "The cross-encoder did not return one finite score per candidate."
            )
        return (1.0 / (1.0 + np.exp(-np.clip(logits.ravel(), -60, 60)))).tolist()
