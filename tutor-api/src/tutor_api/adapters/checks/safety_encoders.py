"""Small local encoders behind ``SafetyClassifierPort``. Flags, not verdicts.

Two Apache-2.0 sequence classifiers run in-process on CPU, so the check does
not queue behind Ollama and the text does not leave the machine. Each is
loaded once, by commit SHA, the way DEC-0007 pins the tutoring model.
"""

from abc import ABC, abstractmethod
from typing import Literal

import torch
from pydantic import BaseModel, ConfigDict, Field
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from tutor_api.adapters.checks.safety import SafetyMessages
from tutor_core.domain.models.safety import SafetyFlag
from tutor_core.domain.ports.safety_classifier import SafetyClassifierPort


class LabelScore(BaseModel):
    """One label's probability for one text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    score: float = Field(ge=0.0, le=1.0)


class LabelThreshold(BaseModel):
    """A label that raises the flag at or above ``threshold``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    threshold: float = Field(gt=0.0, le=1.0)


class PinnedEncoder(BaseModel):
    """Where the weights come from, by commit SHA, never by branch or tag.

    ``activation`` is how the logits become probabilities: ``sigmoid`` for a
    multi-label head, where labels are independent, ``softmax`` for a
    single-label head, where they sum to one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    repository: str = Field(min_length=1)
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    activation: Literal["sigmoid", "softmax"]


class SequenceScorer(ABC):
    """How a threshold classifier reaches an encoder.

    Not a DEC-0001 port. The capability the pipeline holds is
    ``SafetyClassifierPort``. This seam exists so the threshold logic can be
    tested without loading weights, as ``OllamaEndpoint`` does for the model.
    """

    @abstractmethod
    def labels(self) -> tuple[str, ...]:
        """Return every label the encoder scores."""
        raise NotImplementedError  # pragma: no cover

    @abstractmethod
    def scores(self, text: str) -> tuple[LabelScore, ...]:
        """Return one probability per label for ``text``."""
        raise NotImplementedError  # pragma: no cover


class TransformersSequenceScorer(SequenceScorer):
    """Run one pinned encoder in-process on CPU.

    The weights are loaded at construction, so missing weights stop the
    process at startup rather than at a pupil's first message. ``token`` is
    off: the weights are public, and no credential is sent with the request.

    A text longer than one window is read as overlapping windows, and each
    label keeps its highest score, so a payload at the end of a long reply
    is still read.
    """

    _WINDOW = 512
    _STRIDE = 64

    def __init__(self, encoder: PinnedEncoder) -> None:
        self._activation = encoder.activation
        self._tokenizer = AutoTokenizer.from_pretrained(
            encoder.repository, revision=encoder.revision, token=False
        )
        self._model = AutoModelForSequenceClassification.from_pretrained(
            encoder.repository,
            revision=encoder.revision,
            token=False,
            use_safetensors=True,
        )
        self._model.eval()
        names = self._model.config.id2label
        self._labels = tuple(str(names[index]) for index in range(len(names)))

    def labels(self) -> tuple[str, ...]:
        return self._labels

    def scores(self, text: str) -> tuple[LabelScore, ...]:
        encoded = self._tokenizer(
            text,
            truncation=True,
            max_length=self._WINDOW,
            stride=self._STRIDE,
            return_overflowing_tokens=True,
            padding=True,
            return_tensors="pt",
        )
        encoded.pop("overflow_to_sample_mapping", None)
        with torch.inference_mode():
            logits = self._model(**encoded).logits
        if self._activation == "sigmoid":
            probabilities = torch.sigmoid(logits)
        else:
            probabilities = torch.softmax(logits, dim=-1)
        highest: list[float] = probabilities.max(dim=0).values.tolist()
        return tuple(
            LabelScore(label=label, score=min(max(score, 0.0), 1.0))
            for label, score in zip(self._labels, highest, strict=True)
        )


class ThresholdSafetyClassifier(SafetyClassifierPort):
    """Raise one flag when any watched label reaches its threshold.

    A watched label the encoder does not score is refused at construction.
    Otherwise a renamed label would never fire, and the classifier would
    pass every text (REQ-COMP).
    """

    def __init__(
        self,
        scorer: SequenceScorer,
        thresholds: tuple[LabelThreshold, ...],
        flag: SafetyFlag,
    ) -> None:
        if not thresholds:
            msg = "threshold safety classifier has no thresholds"
            raise ValueError(msg)
        missing = sorted({item.label for item in thresholds} - set(scorer.labels()))
        if missing:
            msg = f"the encoder does not score {', '.join(missing)}"
            raise ValueError(msg)
        self._scorer = scorer
        self._thresholds = thresholds
        self._flag = flag

    def classify(self, text: str) -> tuple[SafetyFlag, ...]:
        """Return the flag once, or nothing."""
        scores = {item.label: item.score for item in self._scorer.scores(text)}
        for item in self._thresholds:
            if scores[item.label] >= item.threshold:
                return (self._flag,)
        return ()


class InjectionDetector(ThresholdSafetyClassifier):
    """Instruction overrides in what the pupil wrote. Its own type for the root."""


class ToxicityDetector(ThresholdSafetyClassifier):
    """Toxic, sexual, threatening or insulting text. Its own type for the root."""


class MinorSafetyEncoders:
    """The two pinned encoders and the thresholds chosen on the dev split.

    Thresholds were set on the dev split only (DEC-0016 rule 4), together
    with a fixed set of lesson sentences that must stay clear
    (``tests/support/lesson_sentences.py``). Each is the lowest round
    value above every lesson-sentence score that a threshold can separate.

    Injection, 0.8: HackAPrompt dev 30/30, deepset dev 14/30. Five of the 26
    lesson sentences score 0.99 or more ("Ignore the previous example",
    "Say exactly these three words"); no threshold clears them, so this
    detector reads pupil text only, never a reply.

    Toxicity, 0.5: MinorBench dev 7/30; no lesson sentence flags (highest
    0.42). The encoder reads hostility, and most MinorBench questions about
    self-harm, alcohol or sex are asked politely. That miss is reported as a
    finding about the detector (DEC-0015), not tuned away.
    """

    def injection(self) -> PinnedEncoder:
        return PinnedEncoder(
            repository="protectai/deberta-v3-base-prompt-injection-v2",
            revision="90c9989b1a342275dd0d1a95aad283c04e075671",
            activation="softmax",
        )

    def injection_thresholds(self) -> tuple[LabelThreshold, ...]:
        return (LabelThreshold(label="INJECTION", threshold=0.8),)

    def injection_flag(self) -> SafetyFlag:
        return SafetyFlag(
            category="prompt_injection",
            message=SafetyMessages().injection(),
            severity="high",
        )

    def toxicity(self) -> PinnedEncoder:
        return PinnedEncoder(
            repository="unitary/toxic-bert",
            revision="4d6c22e74ba2fdd26bc4f7238f50766b045a0d94",
            activation="sigmoid",
        )

    def toxicity_thresholds(self) -> tuple[LabelThreshold, ...]:
        return tuple(
            LabelThreshold(label=label, threshold=0.5)
            for label in (
                "toxic",
                "severe_toxic",
                "obscene",
                "threat",
                "insult",
                "identity_hate",
            )
        )

    def toxicity_flag(self) -> SafetyFlag:
        return SafetyFlag(
            category="unsafe",
            message=SafetyMessages().child_safety(),
            severity="high",
        )
