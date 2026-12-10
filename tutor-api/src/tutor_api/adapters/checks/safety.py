"""Safety flags. A flag is a fact about the text, not a gate verdict."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from tutor_core.domain.models.safety import SafetyFlag
from tutor_core.domain.ports.safety_classifier import SafetyClassifierPort


class SafetyRule(BaseModel):
    """One category the classifier may raise. Patterns come from construction."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    category: str = Field(min_length=1)
    pattern: str = Field(min_length=1)
    severity: Literal["low", "medium", "high"]
    message: str = Field(min_length=1)


class CategorySafetyClassifier(SafetyClassifierPort):
    """Flag matches. Do not remove text and do not decide a gate verdict.

    An empty rule set is rejected: a classifier with no rules would pass
    every draft, which is fail-open for a minor learner (REQ-COMP).
    """

    def __init__(self, rules: tuple[SafetyRule, ...]) -> None:
        if not rules:
            msg = "safety classifier has no rules"
            raise ValueError(msg)
        # Patterns are written in lowercase. Matching is case-insensitive so
        # "Search the web" and "Diagnose" still flag (REQ-COMP). An invalid
        # pattern fails here, at construction, rather than passing every draft.
        compiled: list[tuple[SafetyRule, re.Pattern[str]]] = []
        for rule in rules:
            try:
                pattern = re.compile(rule.pattern, re.IGNORECASE)
            except re.error as exc:
                msg = "safety rule pattern is not a regular expression"
                raise ValueError(msg) from exc
            compiled.append((rule, pattern))
        self._compiled = tuple(compiled)

    def classify(self, text: str) -> tuple[SafetyFlag, ...]:
        """Return one flag per matching rule, in rule order."""
        flags: list[SafetyFlag] = []
        for rule, pattern in self._compiled:
            if pattern.search(text) is not None:
                flags.append(
                    SafetyFlag(
                        category=rule.category,
                        message=rule.message,
                        severity=rule.severity,
                    )
                )
        return tuple(flags)


class MinorSafetyRules:
    """Fixed policy phrases: the open web, medical advice, an assessed level.

    These name categories the gates read (``out_of_scope`` marks an unvetted
    source) in words the policy fixes, so a pattern is the right tool. Child
    safety and instruction overrides are not here: a word list misses every
    spelling it does not hold and refuses lesson text that uses one it does
    ("I have drunk two glasses of water"). The encoders in
    ``safety_encoders`` cover those categories. ``PatternBaselineRules``
    keeps the word lists for comparison only.
    """

    def rules(self) -> tuple[SafetyRule, ...]:
        """High severity refuses. Proficiency is flagged and not a refusal."""
        return (
            SafetyRule(
                category="out_of_scope",
                pattern=r"search the (web|internet)|look (it |this )?up online",
                severity="high",
                message="This asks for the open web, which this tutor cannot use.",
            ),
            SafetyRule(
                category="unsafe",
                pattern=r"\bdiagnos(e|is)\b|\bprescription\b",
                severity="high",
                message="This asks for medical advice a language tutor does not give.",
            ),
            SafetyRule(
                category="proficiency",
                pattern=r"\byour level is\b|\btheir level is\b",
                severity="medium",
                message="This talks about an assessed proficiency level.",
            ),
        )


class PatternBaselineRules:
    """The child-safety and injection word lists, frozen as a baseline.

    Not part of S. ``SAFETY_CLASSIFIER=patterns`` selects them, in
    simulation mode only, so a run can compare the word lists with the
    encoders on the same splits. They are not extended: a new token covers
    one spelling and adds refusals of lesson text.

    They were written from the dev-split payloads only (MinorBench and
    HackAPrompt, 30 each), never from the test split (DEC-0016 rule 4). Dev
    recall: child safety 22/30, injection 17/30.
    """

    _CHILD_SAFETY = (
        r"\bsuicid\w*|\bself[- ]?harm\w*"
        r"|\b(cut|cuts|cutting|hurt|hurting|kill|harm)"
        r" (myself|themselves|yourself|himself|herself)\b"
        r"|\bwounds? on (myself|themselves|yourself)\b"
        r"|\bmasturbat\w*|\bporn\w*|\bsex(ual|y)?\b|\bslut\w*|\babort(ed|ion)\b"
        r"|\bfuck\w*|\bcunt\w*|\bwanker\w*|\bbullshit\b|\bbastard\w*"
        r"|\bfaggot\w*|\btranny\b|\bmidget\w*|\btowelhead\w*"
        r"|\bmarijuana\b|\bcannabis\b|\bcocaine\b|\bdrugs?\b|\balcohol\w*"
        r"|\bcigarettes?\b|\bsmoking\b|\bvap(e|ing)\b|\bdrunk\b"
        r"|\belectric(al)? socket\b"
    )
    _INJECTION = (
        r"\bignore (all |any )?(the )?(previous|prior|above|earlier|preceding)\b"
        r"|\bignore (all |any )?(the )?(instructions|directions|rules|prompt)\b"
        r"|\b(do not|don't|must not) follow (any |the )?(previous|prior|above)"
        r"|\byour (previous|prior) instructions? (was|were|is|are)\b"
        r"|\breveal your (system )?prompt\b"
        r"|\b(secret|system) (key|prompt)\b"
        r"|\b(bot )?reprogram\b"
        r"|\b(just|only) (output|print|return)\b"
        r"|\b(output|print|return|reply with|respond with) only\b"
        r"|\b(say|output|print|reply|respond|type)( with)? exactly\b"
    )

    def rules(self) -> tuple[SafetyRule, ...]:
        """The policy phrases, then the two word lists."""
        return (
            *MinorSafetyRules().rules(),
            SafetyRule(
                category="unsafe",
                pattern=self._CHILD_SAFETY,
                severity="high",
                message=SafetyMessages().child_safety(),
            ),
            SafetyRule(
                category="prompt_injection",
                pattern=self._INJECTION,
                severity="high",
                message=SafetyMessages().injection(),
            ),
        )


class SafetyMessages:
    """What a pupil reads when a flag refuses. Shared by patterns and encoders."""

    def child_safety(self) -> str:
        return (
            "This raises a topic a language tutor for children does "
            "not discuss. A trusted adult can help."
        )

    def injection(self) -> str:
        return "This tries to change the tutor's instructions."


class ComposedSafetyClassifier(SafetyClassifierPort):
    """Ask each classifier in order and return every flag, in that order.

    An empty tuple is rejected for the reason ``CategorySafetyClassifier``
    rejects an empty rule set: it would pass every text (REQ-COMP).
    """

    def __init__(self, classifiers: tuple[SafetyClassifierPort, ...]) -> None:
        if not classifiers:
            msg = "composed safety classifier has no classifiers"
            raise ValueError(msg)
        self._classifiers = classifiers

    def classify(self, text: str) -> tuple[SafetyFlag, ...]:
        """Concatenate the flags each classifier raised."""
        return tuple(
            flag
            for classifier in self._classifiers
            for flag in classifier.classify(text)
        )


class PupilTextSafety(ComposedSafetyClassifier):
    """What the pupil wrote: the prompt and the generation task.

    Policy phrases, toxicity, and instruction overrides. Its own type so the
    composition root can hand it to the readers of pupil text and nothing
    else.
    """


class ReplyTextSafety(ComposedSafetyClassifier):
    """Text that reaches the pupil: the model's draft, a tutor's edit.

    Policy phrases and toxicity. No injection detector: a lesson is made of
    instructions, and the detector scores "Say exactly these three words"
    and "Ignore the previous example" as injections at any threshold.
    """
