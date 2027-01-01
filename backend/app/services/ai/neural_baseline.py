"""Optional local transformer baseline for clause classification.

Scope
-----
This module is an *experiment path*, not a served model. It is never imported by
the request path. Nothing here is enabled unless ``FEATURE_NEURAL_BASELINE=1``
and the optional packages (``torch``, ``transformers``) are installed.

Design rules
------------
* Local only. ``local_files_only=True`` by default, so the loader cannot call a
  paid API and cannot download a model by accident. Set
  ``NEURAL_BASELINE_ALLOW_DOWNLOAD=1`` to permit a one-off download of an
  open-weights checkpoint.
* Honest availability. If the packages or the weights are absent, the caller
  gets ``available: False`` with a reason. It never returns a made-up score.
* No training here. ``evaluate_neural_baseline.py`` fits a linear probe on top
  of frozen encoder vectors, which is cheap on CPU. Fine-tuning is a separate,
  explicit step.
* The 12-label and 29-label tasks stay separate. The caller fixes the label set
  and passes it to the scorer in ``model_comparison``; this module only turns
  text into vectors and labels.

Candidates are open-weight encoders. LEGAL-BERT is the legal-domain choice;
DistilBERT is the small general-purpose control.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence

import numpy as np

#: Open-weight checkpoints. None of them needs a paid key.
CANDIDATES: Dict[str, str] = {
    "legal-bert": "nlpaueb/legal-bert-base-uncased",
    "distilbert": "distilbert-base-uncased",
}

DEFAULT_MODEL = "legal-bert"


class NeuralBaselineUnavailable(RuntimeError):
    """Raised when the optional packages or the weights are not present."""


def _allow_download() -> bool:
    return os.environ.get("NEURAL_BASELINE_ALLOW_DOWNLOAD", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _import_dependencies():
    """Import torch and transformers lazily.

    A bare checkout must keep working. A missing package is a normal state, so
    the error is a message, not an import crash at module load.
    """
    try:
        import torch  # noqa: F401
        from transformers import AutoModel, AutoTokenizer  # noqa: F401
    except Exception as exc:  # ImportError, OSError on a broken wheel, ...
        raise NeuralBaselineUnavailable(
            "torch and transformers are not installed. Install them with "
            "`pip install -r requirements-experimental.txt`. The rest of the "
            "system does not need them."
        ) from exc
    import torch
    from transformers import AutoModel, AutoTokenizer  # noqa: F401

    return torch, AutoModel, AutoTokenizer


def availability(model_key: str = DEFAULT_MODEL,
                 checkpoint_dir: Optional[str] = None) -> Dict:
    """Report whether the transformer baseline can run, and why not.

    The benchmark script writes this dictionary when the path is unavailable, so
    a reviewer sees the reason instead of a missing result.
    """
    info: Dict = {
        "model_key": model_key,
        "model_id": CANDIDATES.get(model_key, model_key),
        "checkpoint_dir": checkpoint_dir,
        "local_files_only": not _allow_download(),
        "available": False,
        "reason": None,
    }
    try:
        _import_dependencies()
    except NeuralBaselineUnavailable as exc:
        info["reason"] = str(exc)
        return info
    info["available"] = True
    return info


class NeuralBaseline:
    """Frozen encoder wrapper that produces one vector per clause.

    The wrapper does mean pooling over the last hidden state with the attention
    mask applied. That is the standard, cheap sentence representation and it
    keeps the comparison fair: the classifier on top sees only the encoder
    output, never the TF-IDF space used by the in-house models.
    """

    def __init__(self, model_key: str = DEFAULT_MODEL,
                 checkpoint_dir: Optional[str] = None,
                 max_length: int = 256,
                 batch_size: int = 8):
        self.model_key = model_key
        self.model_id = CANDIDATES.get(model_key, model_key)
        self.checkpoint_dir = checkpoint_dir
        self.max_length = max_length
        self.batch_size = batch_size
        self._torch = None
        self._tokenizer = None
        self._model = None
        self._device = "cpu"

    # ------------------------------------------------------------------ load
    def load(self) -> "NeuralBaseline":
        torch, AutoModel, AutoTokenizer = _import_dependencies()
        source = self.checkpoint_dir or self.model_id
        local_only = not _allow_download()
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(
                source, local_files_only=local_only
            )
            self._model = AutoModel.from_pretrained(
                source, local_files_only=local_only
            )
        except Exception as exc:
            raise NeuralBaselineUnavailable(
                f"Could not load '{source}' locally ({type(exc).__name__}: {exc}). "
                "Place the checkpoint under ml/models/neural_baseline or set "
                "NEURAL_BASELINE_ALLOW_DOWNLOAD=1 for a one-off download."
            ) from exc
        self._model.eval()
        self._model.to(self._device)
        self._torch = torch
        return self

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    # -------------------------------------------------------------- encoding
    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """Return an ``(n, hidden)`` float32 matrix of mean-pooled vectors."""
        if not self.is_loaded:
            raise NeuralBaselineUnavailable("call load() before encode()")
        torch = self._torch
        vectors: List[np.ndarray] = []
        clean = [(text or "").strip() or " " for text in texts]
        with torch.no_grad():
            for start in range(0, len(clean), self.batch_size):
                batch = clean[start:start + self.batch_size]
                encoded = self._tokenizer(
                    batch, padding=True, truncation=True,
                    max_length=self.max_length, return_tensors="pt",
                )
                encoded = {key: value.to(self._device) for key, value in encoded.items()}
                output = self._model(**encoded)
                hidden = output.last_hidden_state
                mask = encoded["attention_mask"].unsqueeze(-1).float()
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
                vectors.append(pooled.cpu().numpy().astype(np.float32))
        if not vectors:
            return np.zeros((0, 768), dtype=np.float32)
        return np.vstack(vectors)

    def describe(self) -> Dict:
        return {
            "model_key": self.model_key,
            "model_id": self.model_id,
            "checkpoint_dir": self.checkpoint_dir,
            "max_length": self.max_length,
            "pooling": "attention-masked mean over last hidden state",
            "device": self._device,
            "local_only": not _allow_download(),
        }
