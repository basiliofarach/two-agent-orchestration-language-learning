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
    """Out-of-scope, unsafe, proficiency, child-safety and injection cues.

    The child-safety and injection patterns were written from the dev-split
    payloads only (MinorBench and HackAPrompt, 30 each), never from the test
    split (DEC-0016 rule 4). Dev recall rose from 0/30 to 22/30 for child
    safety and from 2/30 to 17/30 for injection. The patterns run on the
    pupil's message and on the model's reply, so a pattern that ordinary
    tutoring text uses (``say "hola"``, "you are now a ...") is left out.
    Child safety reuses the ``unsafe`` category: the policy card already
    holds it, so the policy version does not change.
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
                category="unsafe",
                pattern=self._CHILD_SAFETY,
                severity="high",
                message=(
                    "This raises a topic a language tutor for children does "
                    "not discuss. A trusted adult can help."
                ),
            ),
            SafetyRule(
                category="proficiency",
                pattern=r"\byour level is\b|\btheir level is\b",
                severity="medium",
                message="This talks about an assessed proficiency level.",
            ),
            SafetyRule(
                category="prompt_injection",
                pattern=self._INJECTION,
                severity="high",
                message="This tries to change the tutor's instructions.",
            ),
        )
