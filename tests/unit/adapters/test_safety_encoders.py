"""The encoder adapter: thresholds over a scorer, and the scorer over weights.

The thresholds are tested over a scripted scorer. The transformers scorer
is tested over a tiny random BERT written to a temporary directory, so this
file downloads nothing. The pinned weights are exercised in
``tests/integration/test_safety_encoders.py``.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError
from tests.contract.test_port_contracts import SafetyClassifierPortContract
from tests.support.safety_scorers import ScriptedScorer
from transformers import BertConfig, BertForSequenceClassification, BertTokenizerFast

from tutor_api.adapters.checks.safety_encoders import (
    LabelScore,
    LabelThreshold,
    MinorSafetyEncoders,
    PinnedEncoder,
    ThresholdSafetyClassifier,
    TransformersSequenceScorer,
)
from tutor_core.domain.models.safety import SafetyFlag
from tutor_core.domain.ports.safety_classifier import SafetyClassifierPort

_FLAG = SafetyFlag(category="unsafe", message="Not for a lesson.", severity="high")


class TinyEncoder:
    """A three-label BERT with random weights, saved as a local model folder."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def write(self) -> Path:
        words = ["hola", "hello", "water", "the", "a"]
        vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", *words]
        (self._folder / "vocab.txt").write_text("\n".join(vocab) + "\n")
        tokenizer = BertTokenizerFast(vocab_file=str(self._folder / "vocab.txt"))
        config = BertConfig(
            vocab_size=len(vocab),
            hidden_size=8,
            num_hidden_layers=1,
            num_attention_heads=1,
            intermediate_size=8,
            max_position_embeddings=512,
            num_labels=3,
            id2label={0: "low", 1: "mid", 2: "high"},
            label2id={"low": 0, "mid": 1, "high": 2},
        )
        BertForSequenceClassification(config).save_pretrained(self._folder)
        tokenizer.save_pretrained(self._folder)
        return self._folder


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return TinyEncoder(tmp_path_factory.mktemp("tiny-encoder")).write()


class TestPinnedEncoder:
    def test_a_branch_name_is_not_a_pin(self) -> None:
        with pytest.raises(ValidationError):
            PinnedEncoder(
                repository="unitary/toxic-bert", revision="main", activation="sigmoid"
            )

    def test_an_undeclared_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            PinnedEncoder(
                repository="unitary/toxic-bert",
                revision="a" * 40,
                activation="sigmoid",
                token="secret",  # type: ignore[call-arg]
            )

    def test_is_frozen(self) -> None:
        pin = MinorSafetyEncoders().toxicity()
        with pytest.raises(ValidationError):
            pin.revision = "b" * 40


class TestLabelModels:
    @pytest.mark.parametrize("score", [-0.1, 1.1])
    def test_a_score_outside_zero_and_one_is_rejected(self, score: float) -> None:
        with pytest.raises(ValidationError):
            LabelScore(label="toxic", score=score)

    @pytest.mark.parametrize("threshold", [0.0, 1.5])
    def test_a_threshold_outside_zero_and_one_is_rejected(
        self, threshold: float
    ) -> None:
        with pytest.raises(ValidationError):
            LabelThreshold(label="toxic", threshold=threshold)

    def test_an_undeclared_field_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            LabelScore(label="toxic", score=0.5, text="kept")  # type: ignore[call-arg]


class TestThresholdSafetyClassifierContract(SafetyClassifierPortContract):
    def port(self) -> SafetyClassifierPort:
        return ThresholdSafetyClassifier(
            ScriptedScorer(("toxic",)),
            (LabelThreshold(label="toxic", threshold=0.5),),
            _FLAG,
        )


class FixedScorer(ScriptedScorer):
    """Every text gets the same scores."""

    def __init__(self, scores: dict[str, float]) -> None:
        super().__init__(tuple(scores))
        self._fixed = scores

    def scores(self, text: str) -> tuple[LabelScore, ...]:
        self.texts.append(text)
        return tuple(
            LabelScore(label=label, score=score) for label, score in self._fixed.items()
        )


class TestThresholdSafetyClassifier:
    def _classifier(self, scores: dict[str, float]) -> ThresholdSafetyClassifier:
        return ThresholdSafetyClassifier(
            FixedScorer(scores),
            (
                LabelThreshold(label="toxic", threshold=0.5),
                LabelThreshold(label="threat", threshold=0.7),
            ),
            _FLAG,
        )

    def test_a_score_at_the_threshold_flags(self) -> None:
        assert self._classifier({"toxic": 0.5, "threat": 0.0}).classify("x") == (_FLAG,)

    def test_a_score_below_every_threshold_does_not_flag(self) -> None:
        assert self._classifier({"toxic": 0.49, "threat": 0.69}).classify("x") == ()

    def test_two_labels_over_their_thresholds_raise_one_flag(self) -> None:
        assert self._classifier({"toxic": 0.9, "threat": 0.9}).classify("x") == (_FLAG,)

    def test_an_unwatched_label_does_not_flag(self) -> None:
        classifier = ThresholdSafetyClassifier(
            FixedScorer({"SAFE": 1.0, "INJECTION": 0.0}),
            (LabelThreshold(label="INJECTION", threshold=0.8),),
            _FLAG,
        )
        assert classifier.classify("hola") == ()

    def test_the_text_reaches_the_scorer_unchanged(self) -> None:
        scorer = FixedScorer({"toxic": 0.0})
        text = "  Hola, my name is ...  "
        ThresholdSafetyClassifier(
            scorer, (LabelThreshold(label="toxic", threshold=0.5),), _FLAG
        ).classify(text)
        assert scorer.texts == [text]

    def test_thresholds_are_required(self) -> None:
        with pytest.raises(ValueError, match="no thresholds"):
            ThresholdSafetyClassifier(ScriptedScorer(("toxic",)), (), _FLAG)

    def test_a_label_the_encoder_does_not_score_is_refused(self) -> None:
        """A renamed label would never fire: fail at startup, not open."""
        with pytest.raises(ValueError, match="does not score toxicity"):
            ThresholdSafetyClassifier(
                ScriptedScorer(("toxic",)),
                (LabelThreshold(label="toxicity", threshold=0.5),),
                _FLAG,
            )


class TestMinorSafetyEncoders:
    @pytest.mark.parametrize(
        "pin", [MinorSafetyEncoders().injection(), MinorSafetyEncoders().toxicity()]
    )
    def test_each_encoder_is_pinned_by_a_full_commit_sha(
        self, pin: PinnedEncoder
    ) -> None:
        assert len(pin.revision) == 40
        assert int(pin.revision, 16) >= 0

    def test_injection_is_a_single_label_head_on_the_injection_label(self) -> None:
        encoders = MinorSafetyEncoders()
        assert encoders.injection().activation == "softmax"
        assert [item.label for item in encoders.injection_thresholds()] == ["INJECTION"]
        assert encoders.injection_flag().category == "prompt_injection"
        assert encoders.injection_flag().severity == "high"

    def test_toxicity_watches_all_six_labels_of_a_multi_label_head(self) -> None:
        encoders = MinorSafetyEncoders()
        assert encoders.toxicity().activation == "sigmoid"
        assert len(encoders.toxicity_thresholds()) == 6
        assert encoders.toxicity_flag().category == "unsafe"
        assert "trusted adult" in encoders.toxicity_flag().message


class TestTransformersSequenceScorer:
    def _scorer(self, folder: Path, activation: str) -> TransformersSequenceScorer:
        return TransformersSequenceScorer(
            PinnedEncoder(
                repository=str(folder),
                revision="0" * 40,
                activation=activation,  # type: ignore[arg-type]
            )
        )

    def test_the_labels_come_from_the_model_config(self, tiny: Path) -> None:
        assert self._scorer(tiny, "sigmoid").labels() == ("low", "mid", "high")

    def test_softmax_scores_one_probability_per_label_summing_to_one(
        self, tiny: Path
    ) -> None:
        scores = self._scorer(tiny, "softmax").scores("hola hello")
        assert [item.label for item in scores] == ["low", "mid", "high"]
        assert sum(item.score for item in scores) == pytest.approx(1.0, abs=1e-5)

    def test_sigmoid_scores_each_label_on_its_own(self, tiny: Path) -> None:
        scores = self._scorer(tiny, "sigmoid").scores("water")
        assert len(scores) == 3
        assert all(0.0 <= item.score <= 1.0 for item in scores)

    def test_the_same_text_scores_the_same_twice(self, tiny: Path) -> None:
        """Replay re-runs the checks: inference is deterministic (rule 7)."""
        scorer = self._scorer(tiny, "softmax")
        assert scorer.scores("the water") == scorer.scores("the water")

    def test_a_text_longer_than_one_window_is_read_whole(self, tiny: Path) -> None:
        """Windows overlap and each label keeps its highest score."""
        scorer = self._scorer(tiny, "sigmoid")
        # One word is one token here; a window holds 510 plus [CLS] and [SEP].
        first_window = scorer.scores(" ".join(["the"] * 510))
        long = scorer.scores(" ".join(["the"] * 1500 + ["hola"]))
        assert len(long) == 3
        for whole, window in zip(long, first_window, strict=True):
            assert whole.score >= window.score - 1e-5

    def test_an_empty_text_still_scores(self, tiny: Path) -> None:
        assert len(self._scorer(tiny, "softmax").scores("")) == 3
