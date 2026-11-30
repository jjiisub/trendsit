"""관련성 리랭커: (관심사 정의, 글) 쌍마다 "정의에 맞는가"의 yes 확률(0~1).

- 실제: sentence-transformers CrossEncoder + Qwen3-Reranker(`embed` 선택 묶음, 모델 카드의 사용법). 지시문은 설정에서
- 모의: 단어 겹침 비율. 네트워크와 큰 의존성 없이 테스트에서 쓴다
- 첫머리에서 torch·sentence-transformers를 import하지 않는다(쓰는 함수 안에서만)
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Protocol


class Reranker(Protocol):
    model_id: str
    device: str

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[float]: ...


_TOKEN = re.compile(r"[A-Za-z0-9]+|[가-힣]+")


def _grams(text: str) -> set[str]:
    out: set[str] = set()
    for tok in _TOKEN.findall(text.lower()):
        out.update([tok] if tok.isascii() else ([tok[i:i + 2] for i in range(len(tok) - 1)] or [tok]))
    return out


class MockReranker:
    """모의 리랭커: 질의 토막 중 글에 있는 비율을 로지스틱으로 0~1에 편다."""

    model_id = "mock/overlap"
    device = "cpu"

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        out = []
        for q, d in pairs:
            qg, dg = _grams(q), _grams(d)
            r = len(qg & dg) / len(qg) if qg else 0.0
            out.append(round(1 / (1 + math.exp(-12 * (r - 0.25))), 6))
        return out


class CrossEncoderReranker:
    """실제 리랭커(`uv sync --extra embed`). 장치는 mps → cuda → cpu 순으로 자동."""

    def __init__(self, model_id: str, instruction: str, device: str | None = None, batch_size: int = 8,
                 max_length: int = 1024, dtype: str = "float32"):
        try:
            import torch
            from sentence_transformers import CrossEncoder
        except ImportError as e:
            raise RuntimeError("리랭커 묶음 없음: `uv sync --extra embed` 후 다시 실행(개발용은 mock)") from e
        if device is None:
            device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
        self.model_id, self.device, self.batch_size = model_id, device, batch_size
        self._sigmoid = torch.nn.Sigmoid()
        self.dtype = dtype if device != "cpu" else "float32"  # 반정밀도는 GPU(MPS·CUDA)에서만
        self._model = CrossEncoder(model_id, device=device, max_length=max_length,
                                   prompts={"relevance": instruction}, default_prompt_name="relevance",
                                   model_kwargs={"dtype": getattr(torch, self.dtype)})

    def score(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        if not pairs:
            return []
        s = self._model.predict(list(pairs), batch_size=self.batch_size, activation_fn=self._sigmoid,
                                show_progress_bar=False, convert_to_numpy=True)
        return [round(float(x), 6) for x in s]


def make_reranker(kind: str, model_id: str, instruction: str, device: str | None = None,
                  batch_size: int = 8, max_length: int = 1024, dtype: str = "float32") -> Reranker:
    if kind == "mock":
        return MockReranker()
    return CrossEncoderReranker(model_id, instruction, device=device, batch_size=batch_size, max_length=max_length,
                                dtype=dtype)
