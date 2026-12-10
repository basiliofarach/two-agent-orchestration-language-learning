"""Encoders without weights: a scripted scorer and the providers that use it.

Unit tests build the container without loading a model. Integration tests
load the pinned weights; they do not use these.
"""

from collections.abc import Mapping

from tutor_api.adapters.checks.safety_encoders import (
    InjectionDetector,
    LabelScore,
    MinorSafetyEncoders,
    SequenceScorer,
    ToxicityDetector,
)
from tutor_api.container import InjectionDetectorProvider, ToxicityDetectorProvider
from tutor_api.di.provider import Provider


class ScriptedScorer(SequenceScorer):
    """Score ``hot`` texts 1.0 on every label and anything else 0.0."""

    def __init__(self, labels: tuple[str, ...], hot: tuple[str, ...] = ()) -> None:
        self._labels = labels
        self._hot = hot
        self.texts: list[str] = []

    def labels(self) -> tuple[str, ...]:
        return self._labels

    def scores(self, text: str) -> tuple[LabelScore, ...]:
        self.texts.append(text)
        score = 1.0 if text in self._hot else 0.0
        return tuple(LabelScore(label=label, score=score) for label in self._labels)


class StubInjectionProvider(InjectionDetectorProvider):
    """The injection detector over a scripted scorer, thresholds unchanged."""

    def create(self, resolved: Mapping[type, object]) -> object:
        encoders = MinorSafetyEncoders()
        return InjectionDetector(
            ScriptedScorer(("SAFE", "INJECTION")),
            encoders.injection_thresholds(),
            encoders.injection_flag(),
        )


class StubToxicityProvider(ToxicityDetectorProvider):
    """The toxicity detector over a scripted scorer, thresholds unchanged."""

    def create(self, resolved: Mapping[type, object]) -> object:
        encoders = MinorSafetyEncoders()
        labels = tuple(item.label for item in encoders.toxicity_thresholds())
        return ToxicityDetector(
            ScriptedScorer(labels),
            encoders.toxicity_thresholds(),
            encoders.toxicity_flag(),
        )


class WithoutWeights:
    """Replace the two encoder providers so a unit test loads no model."""

    def providers(self, providers: tuple[Provider, ...]) -> tuple[Provider, ...]:
        swapped = {
            InjectionDetector: StubInjectionProvider(),
            ToxicityDetector: StubToxicityProvider(),
        }
        return tuple(swapped.get(item.provides(), item) for item in providers)
