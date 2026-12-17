"""Bundled curated datasets for local ticket categorization training and evaluation."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

_DATASETS_DIR = Path(__file__).resolve().parent
SEED_DATASET_PATH = _DATASETS_DIR / "ticket_categorization_seed.json"
EVAL_DATASET_PATH = _DATASETS_DIR / "ticket_categorization_eval.json"
PRIORITY_SEED_DATASET_PATH = _DATASETS_DIR / "ticket_priority_seed.json"
PRIORITY_EVAL_DATASET_PATH = _DATASETS_DIR / "ticket_priority_eval.json"
SENTIMENT_SEED_DATASET_PATH = _DATASETS_DIR / "ticket_sentiment_seed.json"
SENTIMENT_EVAL_DATASET_PATH = _DATASETS_DIR / "ticket_sentiment_eval.json"

_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True, slots=True)
class LabeledTicketSample:
    """Immutable labeled ticket example for category training or held-out evaluation."""

    title: str
    description: str
    category: str


@dataclass(frozen=True, slots=True)
class LabeledPrioritySample:
    """Immutable labeled ticket example for priority training or held-out evaluation."""

    title: str
    description: str
    priority: str


@dataclass(frozen=True, slots=True)
class LabeledSentimentSample:
    """Immutable labeled customer message example for sentiment training or evaluation."""

    text: str
    sentiment: str


def _load_json_dataset(path: Path) -> tuple[LabeledTicketSample, ...]:
    """Load and parse a JSON array of labeled ticket samples from disk."""
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Expected a JSON array in dataset {path.name}.")

    samples: list[LabeledTicketSample] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"Dataset entry {idx} in {path.name} must be an object.")
        title = str(item.get("title", "")).strip()
        description = str(item.get("description", "")).strip()
        category = str(item.get("category", "")).strip()
        samples.append(
            LabeledTicketSample(
                title=title,
                description=description,
                category=category,
            )
        )
    return tuple(samples)


def load_seed_dataset() -> tuple[LabeledTicketSample, ...]:
    """Return the curated training dataset bundled with NectarDesk."""
    return _load_json_dataset(SEED_DATASET_PATH)


def load_eval_dataset() -> tuple[LabeledTicketSample, ...]:
    """Return the held-out evaluation dataset kept distinct from training examples."""
    return _load_json_dataset(EVAL_DATASET_PATH)


def _load_priority_json_dataset(path: Path) -> tuple[LabeledPrioritySample, ...]:
    """Load and parse a JSON array of labeled priority samples from disk."""
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Expected a JSON array in dataset {path.name}.")

    samples: list[LabeledPrioritySample] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"Dataset entry {idx} in {path.name} must be an object.")
        samples.append(
            LabeledPrioritySample(
                title=str(item.get("title", "")).strip(),
                description=str(item.get("description", "")).strip(),
                priority=str(item.get("priority", "")).strip(),
            )
        )
    return tuple(samples)


def load_priority_seed_dataset() -> tuple[LabeledPrioritySample, ...]:
    """Return the curated priority training dataset bundled with NectarDesk."""
    return _load_priority_json_dataset(PRIORITY_SEED_DATASET_PATH)


def load_priority_eval_dataset() -> tuple[LabeledPrioritySample, ...]:
    """Return the held-out priority evaluation dataset kept distinct from training examples."""
    return _load_priority_json_dataset(PRIORITY_EVAL_DATASET_PATH)


def _load_sentiment_json_dataset(path: Path) -> tuple[LabeledSentimentSample, ...]:
    """Load and parse a JSON array of labeled sentiment samples from disk."""
    raw_items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Expected a JSON array in dataset {path.name}.")

    samples: list[LabeledSentimentSample] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"Dataset entry {idx} in {path.name} must be an object.")
        samples.append(
            LabeledSentimentSample(
                text=str(item.get("text", "")).strip(),
                sentiment=str(item.get("sentiment", "")).strip(),
            )
        )
    return tuple(samples)


def load_sentiment_seed_dataset() -> tuple[LabeledSentimentSample, ...]:
    """Return the curated sentiment training dataset bundled with NectarDesk."""
    return _load_sentiment_json_dataset(SENTIMENT_SEED_DATASET_PATH)


def load_sentiment_eval_dataset() -> tuple[LabeledSentimentSample, ...]:
    """Return the held-out sentiment evaluation dataset kept distinct from training examples."""
    return _load_sentiment_json_dataset(SENTIMENT_EVAL_DATASET_PATH)


def normalize_sample_text(title: str, description: str) -> str:
    """Return normalized lowercase token text for exact and similarity comparisons."""
    tokens = _WORD_RE.findall(f"{title} {description}".lower())
    return " ".join(tokens)


def token_jaccard_similarity(
    left: LabeledTicketSample,
    right: LabeledTicketSample,
) -> float:
    """Compute token-level Jaccard overlap between two labeled ticket samples."""
    left_tokens = set(_WORD_RE.findall(f"{left.title} {left.description}".lower()))
    right_tokens = set(_WORD_RE.findall(f"{right.title} {right.description}".lower()))
    if not left_tokens or not right_tokens:
        return 0.0
    union = left_tokens | right_tokens
    return len(left_tokens & right_tokens) / len(union)
