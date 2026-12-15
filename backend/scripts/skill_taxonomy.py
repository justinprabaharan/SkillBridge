"""Controlled skill-label normalization for the live evaluation harness.

The live benchmark compares model output with hand-authored fixtures.  Exact
label equality is too brittle for one specific, observed failure: the model
returned the requirement name ``AWS cloud experience`` (a phrase from the job
description) instead of the canonical fixture label ``AWS``.  Two rules keep the
fix from weakening the evaluation:

* normalization is a *label* operation only.  It never changes a classification,
  a score, or evidence, so a wrong classification is still a failure;
* aliases are an explicit, reviewed table plus a small set of generic English
  qualifiers.  Unknown labels are compared as-is, so distinct technologies (for
  example Java and JavaScript) are never merged, and an alias that resolves to
  more than one requirement on either side is treated as ambiguous and does not
  match.

This module is evaluation-only; the application does not depend on it.
"""

from __future__ import annotations

import re

# Tokens that describe how a skill is held rather than which skill it is.
# They are dropped only as whole tokens, never as substrings.
_QUALIFIER_TOKENS = frozenset(
    {
        "and",
        "background",
        "developing",
        "development",
        "expert",
        "expertise",
        "experience",
        "experiences",
        "familiar",
        "familiarity",
        "in",
        "knowledge",
        "of",
        "proficiency",
        "proficient",
        "programming",
        "skill",
        "skills",
        "the",
        "use",
        "using",
        "with",
    }
)

# Reviewed aliases for the synthetic evaluation corpus.  Keys and values are
# canonical token strings produced by ``_tokens``.
_ALIASES: dict[str, str] = {
    "amazon aws": "aws",
    "amazon web services": "aws",
    "amazon web services aws": "aws",
    "aws cloud": "aws",
    "aws cloud computing": "aws",
    "aws services": "aws",
    "aws amazon": "aws",
    "web services aws": "aws",
    "amazon bedrock": "aws bedrock",
    "aws bedrock": "aws bedrock",
    "amazon lambda": "lambda",
    "aws lambda": "lambda",
    "amazon s3": "s3",
    "amazon ec2": "ec2",
    "aws ec2": "ec2",
    "js": "javascript",
    "ecmascript": "javascript",
    "ts": "typescript",
    "postgres": "postgresql",
    "nodejs": "node.js",
    "node js": "node.js",
    "k8s": "kubernetes",
    "golang": "go",
    "google cloud": "google cloud platform",
    "gcp": "google cloud platform",
}

# Provider-level requirements are supported by any named provider service.  A
# generic AI provider (or another cloud) is not.
_AWS_SERVICE_TOKENS = frozenset(
    {
        "aws",
        "amazon",
        "bedrock",
        "cloudwatch",
        "dynamodb",
        "ec2",
        "ecs",
        "eks",
        "iam",
        "lambda",
        "rds",
        "s3",
        "sqs",
        "sns",
    }
)

_TOKEN_PATTERN = re.compile(r"[a-z0-9+#.]+")


def _tokens(value: str) -> list[str]:
    return _TOKEN_PATTERN.findall(value.casefold().replace("&", " and "))


def canonical_skill_key(name: str) -> str:
    """Return a comparison key for a requirement label.

    Empty or all-qualifier labels fall back to the untouched token string so two
    different empty labels never collapse to the same key by accident.
    """
    tokens = _tokens(name)
    if not tokens:
        return ""
    kept = [token for token in tokens if token not in _QUALIFIER_TOKENS]
    if not kept:
        return " ".join(tokens)
    joined = " ".join(kept)
    return _ALIASES.get(joined, joined)


def evidence_mentions_skill(quote: str | None, skill: str) -> bool:
    """Deterministic lexical support check for a cited evidence quote.

    This is a *lexical* check, not proof of semantic entailment: it asks whether
    the quote contains the canonical skill or a recognized provider service.
    """
    if not quote:
        return False
    quote_tokens = set(_tokens(quote))
    key = canonical_skill_key(skill)
    if not key:
        return False
    if key == "aws":
        return bool(quote_tokens & _AWS_SERVICE_TOKENS)
    key_tokens = key.split()
    return all(token in quote_tokens for token in key_tokens)
