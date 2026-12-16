import json
import logging
import re
from dataclasses import dataclass
from typing import Iterable

from pydantic import ValidationError

from .ingestion import classify_section_heading
from .models import (
    AnalysisResponse,
    Chunk,
    DevelopmentSuggestion,
    DocumentType,
    EvidenceReference,
    EvidenceSource,
    ModelAnalysis,
    RequirementAssessment,
    ScoredRequirement,
)
from .providers import GenerationResult, LLMProvider, SUCCESSFUL_STOP_REASONS
from .prompts import (
    ANALYSIS_PROMPT_VERSION,
    ANALYSIS_REPAIR_SYSTEM_PROMPT,
    ANALYSIS_SYSTEM_PROMPT,
)
from .scoring import WEIGHTS, calculate_alignment

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnalysisOutputDiagnostics:
    stop_reason: str | None
    output_tokens: int | None
    response_characters: int
    content_block_types: tuple[tuple[str, ...], ...]
    json_error_category: str
    expected_top_level_keys: tuple[str, ...]
    actual_top_level_keys: tuple[str, ...]


class AnalysisOutputError(ValueError):
    """The provider returned an invalid or ungrounded analysis."""

    def __init__(
        self,
        message: str = "Invalid analysis output.",
        *,
        diagnostics: AnalysisOutputDiagnostics | None = None,
    ) -> None:
        if diagnostics is not None and message == "Invalid analysis output.":
            message = f"Invalid analysis output: {diagnostics.json_error_category}."
        super().__init__(message)
        self.diagnostics = diagnostics


SYSTEM_PROMPT = ANALYSIS_SYSTEM_PROMPT


_EXPECTED_TOP_LEVEL_KEYS = tuple(sorted(ModelAnalysis.model_fields))
_PROMPT_OMITTED_REQUIREMENT_FIELDS = (
    "source_document_id",
    "chunk_id",
    "start_offset",
    "end_offset",
    "evidence_type",
    "evidence_source",
)
_DURATION_UNIT_PATTERN = (
    r"(?:years?|yrs?|months?|mos?|weeks?|wks?|days?|hours?|hrs?|"
    r"minutes?|mins?|seconds?|secs?)"
)
_VERSION_PREFIX = r"\s*(?:(?:version|versions|v\.?)\s*)?"
_TECH_VERSION_RANGE_PATTERN = re.compile(
    rf"^{_VERSION_PREFIX}(?P<start>\d+)(?:\.\d+)?\s*"
    r"(?:[-–—]|to|through|thru)\s*(?:v\.?\s*)?(?P<end>\d+)(?:\.\d+)?\b",
    re.IGNORECASE,
)
_TECH_VERSION_FLOOR_PATTERN = re.compile(
    rf"^{_VERSION_PREFIX}(?P<version>\d+)(?:\.\d+)?\s*"
    r"(?:or\s+(?:later|above|higher)|and\s+(?:above|up|later))\b",
    re.IGNORECASE,
)
_TECH_VERSION_PLUS_PATTERN = re.compile(
    rf"^{_VERSION_PREFIX}(?P<version>\d+)(?:\.\d+)?\s*\+",
    re.IGNORECASE,
)
_TECH_VERSION_SINGLE_PATTERN = re.compile(
    rf"^{_VERSION_PREFIX}(?P<version>\d+)(?:\.\d+)?\b",
    re.IGNORECASE,
)
# Any number used as a duration quantity, including hyphenated forms such as
# "18-month project" or "3-year migration", and dash variants.
_DURATION_SEPARATOR_PATTERN = r"\s*[-‐‑‒–—−]*\s*"
_DURATION_QUANTITY_PATTERN = re.compile(
    rf"\b(?P<number>\d+(?:\.\d+)?)\s*\+?\s*"
    rf"{_DURATION_SEPARATOR_PATTERN}{_DURATION_UNIT_PATTERN}\b",
    re.IGNORECASE,
)
# Words that turn a following number into a quantity or count, not a version.
_NON_VERSION_UNIT_NOUNS = frozenset({
    "microservice", "microservices", "project", "projects", "ticket",
    "tickets", "engineer", "engineers", "developer", "developers",
    "person", "people", "user", "users", "customer", "customers",
    "endpoint", "endpoints", "test", "tests", "sprint", "sprints",
    "iteration", "iterations", "release", "releases", "deployment",
    "deployments", "instance", "instances", "container", "containers",
    "cluster", "clusters", "table", "tables", "pipeline", "pipelines",
    "workflow", "workflows", "task", "tasks", "employee", "employees",
})
_GENERIC_EXPERIENCE_OWNERS = frozenset({
    "professional", "applied", "practical", "hands-on", "hands", "on",
    "work", "working", "industry", "commercial", "software", "engineering",
    "development", "technical", "production", "relevant", "total", "overall",
    "cumulative", "full-time", "full", "time", "solid", "strong", "extensive",
    "prior", "previous", "related", "demonstrated", "documented", "combined",
    "direct", "of", "in", "with", "the", "a", "an", "for", "at", "and",
    "year", "years", "month", "months",
})
_EXPERIENCE_DURATION_PATTERNS = (
    re.compile(
        r"\b(?P<years>\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b"
        r"[^.!?,;]{0,80}?\bexperience\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bexperience\b[^.!?]{0,40}?"
        r"\b(?P<years>\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b",
        re.IGNORECASE,
    ),
)
# Named technology families and their named sub-services.  The matching rule below
# is generic: any named technology required by the job must be named in the resume
# evidence, either directly or through a named sub-service listed for its family.
_TECHNOLOGY_SERVICE_ALIASES: dict[str, tuple[str, ...]] = {
    "aws": (
        "amazon web services", "aws", "amazon bedrock", "amazon s3",
        "aws lambda", "s3", "ec2", "rds", "dynamodb",
        "cloudwatch", "iam", "ecs", "eks", "sqs", "sns", "cloudformation",
        "amazon redshift", "redshift", "aws fargate", "fargate",
        "amazon api gateway", "api gateway", "aws ses", "amazon ses",
        "simple email service", "aws step functions", "step functions",
    ),
    "azure": (
        "microsoft azure", "azure", "azure functions", "azure kubernetes service",
        "azure blob storage", "azure sql", "cosmos db", "azure devops",
        "event hubs", "service bus", "aks",
    ),
    "gcp": (
        "google cloud platform", "google cloud", "gcp",
        "google kubernetes engine", "gke", "bigquery", "cloud run",
        "google cloud functions", "firestore", "pub/sub", "vertex ai",
    ),
}
_GENERIC_COMPOUND_TERMS = frozenset({
    "build", "maintain", "develop", "development", "design", "implement",
    "operate", "deploy", "create", "support", "test", "write", "use",
    "work", "learn", "production", "professional", "strong", "hands-on",
    "research", "engineering", "analysis", "operations", "systems",
    "applications", "services", "data", "software", "technical", "senior",
    "junior", "lead", "role", "job", "candidate",
})
_COMPOUND_LIST_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?P<list>[A-Za-z][A-Za-z0-9+#.]*"
    r"(?:\s*(?:(?:,|/|&|\band\b|\bor\b)\s*)+[A-Za-z][A-Za-z0-9+#.]*)+)"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_COMPOUND_SEPARATOR_PATTERN = re.compile(
    r"\s*(?:(?:,|/|&|\band\b|\bor\b)\s*)+",
    re.IGNORECASE,
)
_PERSONAL_CONTEXT_PATTERN = re.compile(
    r"\b(?:personal\s+(?:project|prototype)|side\s+project|prototype|hobby)\b",
    re.IGNORECASE,
)
_NON_APPLICATION_CONTEXT_PATTERN = re.compile(
    r"\b(?:while\s+learning|familiar(?:ity)?\s+with|"
    r"theoretical(?:ly)?|exposure\s+to|studied|coursework|tutorial|"
    r"training|read\s+about)\b",
    re.IGNORECASE,
)
_PROFESSIONAL_REQUIREMENT_PATTERN = re.compile(
    r"\b(?:professional|work|employment|commercial|industry)\s+"
    r"(?:(?:[A-Za-z0-9+#./-]+)(?:\s+(?:and|/)\s+[A-Za-z0-9+#./-]+)?\s+)?"
    r"(?:experience|history|background)\b|\b\d+(?:\.\d+)?\s*\+?\s*"
    r"(?:years?|yrs?)\b[^.!?]{0,80}\bexperience\b",
    re.IGNORECASE,
)
_PROFESSIONAL_CLAIM_PATTERN = re.compile(
    r"\b(?:candidate|applicant|you|they|he|she)\b[^.!?]{0,80}"
    r"\b(?:professional|work)\s+experience\b|"
    r"\b(?:has|have|had|worked|works)\s+professionally\b",
    re.IGNORECASE,
)
_APPLIED_EVIDENCE_PATTERN = re.compile(
    r"\b(?:applied(?!\s+for\b)|built|developed|implemented|created|designed|maintained|led|deployed|"
    r"integrated|used|using|worked|delivered|configured|automated|analyzed|"
    r"supported|engineered|migrated|tested|administered|operated|optimized|"
    r"managed|wrote|programmed|ran|run|exposed|sent|orchestrated|provisioned|"
    r"launched|monitored|streamed|processed)\b",
    re.IGNORECASE,
)
_DURATION_CLAIM_PATTERN = re.compile(
    r"\b(?P<duration>\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?|months?|mos?))\b",
    re.IGNORECASE,
)
_DATE_RANGE_PATTERN = re.compile(
    r"\b(?:19|20)\d{2}\s*(?:[-–—]|to)\s*(?:19|20)\d{2}\b",
    re.IGNORECASE,
)
_NEGATION_BEFORE_PATTERN = re.compile(
    r"\b(?:no|not|never|without|lack\w*|haven't|hasn't|didn't|don't)\b"
    r"(?:\s+[\w/-]+){0,8}\s*$",
    re.IGNORECASE,
)
_NEGATION_AFTER_PATTERN = re.compile(
    r"^\s*(?:,\s*[\w+#./-]+(?:\s*,\s*[\w+#./-]+)*"
    r"(?:\s*,?\s*and\s+[\w+#./-]+)?\s*)?"
    r"(?:(?:and|or)\s+[\w+#./-]+\s+)?"
    r"(?:(?:is|are|was|were|has|have|had)\s+)?"
    r"(?:not|never|absent|unlisted|undocumented)\b",
    re.IGNORECASE,
)
_CLAUSE_CONTRAST_PATTERN = re.compile(
    r"\b(?:but|however|yet|although|though|whereas|while)\b",
    re.IGNORECASE,
)
_ENDED_BEFORE_PATTERN = re.compile(
    r"\b(?:stopped|quit|ceased|finished|ended|retired|deprecated|"
    r"dropped|abandoned)\b(?:\s+[\w/-]+){0,4}\s*$",
    re.IGNORECASE,
)
_MIGRATED_FROM_PATTERN = re.compile(
    r"\b(?:migrated|moved|switched|transitioned|rehosted|relocated|exited)\b"
    r"[^.!?]{0,60}\bfrom\s*$",
    re.IGNORECASE,
)
_MIGRATED_TO_PATTERN = re.compile(
    r"^\s*(?:workloads?\s+)?to\s+(?:microsoft\s+)?"
    r"(?:azure|gcp|google\s+cloud|aws|amazon\s+web\s+services)\b",
    re.IGNORECASE,
)
_NOT_ONLY_AFTER_PATTERN = re.compile(
    r"^\W*(?:(?:is|are|was|were|has|have|had)\s+)?not\s+only\b",
    re.IGNORECASE,
)


def _sentence_or_bullet_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand a valid model span to readable boundaries in the same source chunk."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end_marker = text.find("\n", end)
    line_end = len(text) if line_end_marker == -1 else line_end_marker
    line = text[line_start:line_end].strip()
    if not line:
        return start, end
    if not re.search(r"\s", line):
        return start, end

    bullet = bool(re.match(r"(?:[-*•]|\d+[.)])\s+", line))
    if bullet or "." not in line and "!" not in line and "?" not in line:
        return line_start + len(text[line_start:line_end]) - len(text[line_start:line_end].lstrip()), line_end

    sentence_start = line_start
    for match in re.finditer(r"(?<=[.!?])\s+", text[line_start:start]):
        sentence_start = line_start + match.end()
    sentence_end = line_end
    punctuation = re.search(r"[.!?](?:\s|$)", text[end:line_end])
    if punctuation:
        sentence_end = end + punctuation.end() - (1 if punctuation.group().endswith(" ") else 0)
    return sentence_start, sentence_end


def select_evidence_excerpt(text: str, start: int, end: int) -> str:
    """Return a readable exact substring without crossing the supplied chunk."""
    if start < 0 or end <= start or end > len(text):
        raise ValueError("Evidence offsets are invalid.")
    excerpt_start, excerpt_end = _sentence_or_bullet_span(text, start, end)
    return text[excerpt_start:excerpt_end].strip()


def _technology_name(requirement: RequirementAssessment) -> str:
    return requirement.normalized_skill.split()[0].strip(".,:;()[]")


# Words that describe a category, a requirement phrasing, or a generic action rather
# than a named technology.  Anything else in a requirement is treated as a specific
# named technology whose name (or named sub-service) must appear in the evidence.
_GENERIC_REQUIREMENT_TERMS = frozenset({
    "a", "an", "the", "and", "or", "of", "in", "on", "to", "at", "from",
    "with", "for", "via", "per", "as", "is", "are", "be", "must", "have",
    "has", "you", "will", "etc", "around", "across", "within", "such",
    "including", "include", "includes", "plus", "later", "above", "higher",
    "minimum", "least", "level", "based", "well", "or", "nor", "but",
    "cloud", "database", "databases", "db", "backend", "frontend", "web",
    "mobile", "data", "software", "platform", "platforms", "infrastructure",
    "security", "networking", "devops", "api", "apis", "service", "services",
    "system", "systems", "application", "applications", "programming",
    "language", "languages", "framework", "frameworks", "tool", "tools",
    "technology", "technologies", "engineering", "development", "experience",
    "skill", "skills", "knowledge", "proficiency", "familiarity", "exposure",
    "background", "work", "working", "professional", "production", "hands-on",
    "strong", "solid", "extensive", "prior", "previous", "relevant", "related",
    "demonstrated", "practical", "applied", "commercial", "industry", "full-time",
    "candidate", "role", "job", "jobs", "position", "requirements", "required",
    "requires", "preferred", "ability", "abilities", "understanding", "concepts",
    "concept", "practices", "practice", "principles", "architecture", "design",
    "delivery", "build", "building", "maintain", "maintaining", "develop",
    "developing", "designing", "implement", "implementing", "operate", "operating",
    "deploy", "deploying", "create", "creating", "support", "supporting", "test",
    "testing", "write", "writing", "use", "using", "learn", "learning", "research",
    "researching", "analysis", "analyzing", "operations", "senior", "junior",
    "lead", "leading", "deliver", "delivering", "integrate", "integrating",
    "configure", "configuring", "automate", "automating", "monitor", "monitoring",
    "provision", "provisioning", "orchestrate", "orchestrating", "process",
    "processing", "stream", "streaming", "launch", "launching", "migrate",
    "migrating", "administer", "administering", "optimize", "optimizing", "manage",
    "managing", "run", "running", "runs", "expose", "exposing", "send", "sending",
    "year", "years", "month", "months", "week", "weeks", "day", "days",
    "nice", "good", "great", "excellent", "advanced", "basic", "intermediate",
    "expert", "deep", "familiar", "comfortable", "proficient", "experienced",
    "skilled", "versatile", "modern", "scalable", "reliable", "distributed",
    "cloud-native", "high-quality", "end-to-end", "cross-functional", "fast-paced",
    "agile", "team", "teams", "environment", "environments", "solution",
    "solutions", "product", "products", "customer", "customers", "business",
    "users", "user", "world-class", "large-scale", "mission-critical", "degree",
    "equivalent", "similar", "other", "any", "some", "all", "new", "existing",
    "cache", "caching", "storage", "message", "queue", "search", "auth",
    "authentication", "logging", "monitoring", "container", "containers",
    "server", "servers", "client", "clients", "network", "compute",
    "deployment", "pipeline",
})
_REQUIREMENT_TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9+#.-]*")


def _compound_technology_terms(requirement: RequirementAssessment) -> set[str]:
    """Return named technology terms stated by a requirement.

    The rule is generic: it does not key off any particular vendor.  Compound
    requirements contribute every term, and skill/description text contributes
    any token that is not a generic category or requirement phrase.
    """
    terms: set[str] = set()
    compound = _compound_requirement(requirement)
    if compound is not None:
        terms.update(compound.terms)
    technology = _technology_name(requirement)
    if technology:
        terms.add(technology)
    for source in (
        requirement.skill,
        requirement.normalized_skill,
        requirement.description,
    ):
        for match in _REQUIREMENT_TOKEN_PATTERN.finditer(source):
            terms.add(match.group().strip(".,:;()[]"))
    return {
        term
        for term in terms
        if term
        and term.casefold() not in _GENERIC_REQUIREMENT_TERMS
        and not term.isdigit()
    }


def _technology_family_aliases(term: str) -> tuple[str, ...]:
    folded = term.casefold()
    aliases: list[str] = []
    for family_aliases in _TECHNOLOGY_SERVICE_ALIASES.values():
        if any(alias.casefold() == folded for alias in family_aliases):
            aliases.extend(family_aliases)
    return tuple(aliases)


def _named_technology_mention(terms: set[str], text: str) -> tuple[int, int] | None:
    for term in terms:
        for candidate in (term, *_technology_family_aliases(term)):
            pattern = rf"(?<![A-Za-z0-9]){re.escape(candidate)}(?![A-Za-z0-9])"
            for match in re.finditer(pattern, text, re.IGNORECASE):
                if not _is_negated_mention(text, *match.span()):
                    return match.span()
    return None


def _is_calendar_year(number: int) -> bool:
    return 1900 <= number <= 2099


def _version_followed_by_duration(after: str, offset: int) -> bool:
    # Accept hyphenated and dash-separated durations so "React 18-month project",
    # "React 18–month project" and "React 3-year migration" are durations,
    # not versions.
    return bool(
        re.match(
            rf"{_DURATION_SEPARATOR_PATTERN}{_DURATION_UNIT_PATTERN}\b",
            after[offset:],
            re.IGNORECASE,
        )
    )


def _plausible_version_number(number: int, after: str, offset: int) -> bool:
    """Reject numbers that look like dates, durations or unrelated counts."""
    if _is_calendar_year(number):
        return False
    if _version_followed_by_duration(after, offset):
        return False
    tail = after[offset:]
    if re.match(r"\s*[/%:]", tail):
        return False
    following_word = re.match(r"\s+([A-Za-z][A-Za-z0-9-]*)", tail)
    if (
        following_word is not None
        and following_word.group(1).casefold() in _NON_VERSION_UNIT_NOUNS
    ):
        return False
    return True


def _version_numbers(text: str, technology: str) -> set[int]:
    """Return technology versions directly attached to a technology mention.

    Only numbers adjacent to the technology name (optionally through words such
    as ``version``) are considered.  This keeps "React services for 18 months",
    "React services in 2024", and unrelated quantities out of version evidence.
    """
    versions: set[int] = set()
    for match in re.finditer(rf"\b{re.escape(technology)}\b", text, re.IGNORECASE):
        after = text[match.end():match.end() + 80]
        range_match = _TECH_VERSION_RANGE_PATTERN.match(after)
        if range_match is not None:
            start = int(range_match.group("start"))
            end = int(range_match.group("end"))
            if (
                not (_is_calendar_year(start) or _is_calendar_year(end))
                and not _version_followed_by_duration(after, range_match.end())
            ):
                versions.update(range(start, end + 1))
            continue
        floor_match = _TECH_VERSION_FLOOR_PATTERN.match(after)
        if floor_match is not None:
            number = int(floor_match.group("version"))
            if _plausible_version_number(number, after, floor_match.end()):
                versions.add(number)
            continue
        plus_match = _TECH_VERSION_PLUS_PATTERN.match(after)
        if plus_match is not None:
            number = int(plus_match.group("version"))
            if _plausible_version_number(number, after, plus_match.end()):
                versions.add(number)
            continue
        single_match = _TECH_VERSION_SINGLE_PATTERN.match(after)
        if single_match is not None:
            number = int(single_match.group("version"))
            if _plausible_version_number(number, after, single_match.end()):
                versions.add(number)
    # A number used as a duration cannot also be version evidence:
    # "React 18 for 18 months" does not establish React 18.
    duration_numbers = {
        int(float(match.group("number")))
        for match in _DURATION_QUANTITY_PATTERN.finditer(text)
    }
    return versions - duration_numbers


def _required_version(text: str, technology: str) -> int | None:
    """Return an explicit technology-version floor, never an experience duration."""
    for match in re.finditer(rf"\b{re.escape(technology)}\b", text, re.IGNORECASE):
        after = text[match.end():match.end() + 80]
        floor_match = _TECH_VERSION_FLOOR_PATTERN.match(after)
        if floor_match is not None:
            if not _version_followed_by_duration(after, floor_match.end()):
                return int(floor_match.group("version"))
            continue
        plus_match = _TECH_VERSION_PLUS_PATTERN.match(after)
        if plus_match is not None:
            # "Python 3+ years" is an experience-duration requirement, not a
            # version floor for Python 3.
            if _version_followed_by_duration(after, plus_match.end()):
                continue
            return int(plus_match.group("version"))
    return None


def _experience_years(
    text: str, technology: str, allowed_terms: set[str] | None = None
) -> float | None:
    years = _technology_experience_duration_values(text, technology, allowed_terms)
    return max(years, default=None)


def _required_experience_years(text: str) -> float | None:
    """Extract a years-of-experience requirement, including compact phrasing.

    Requirement text such as ``5+ years of Python development`` or
    ``Python 3+ years`` expresses an experience duration even when it omits the
    word "experience".  Technology-version floors are excluded separately by
    ``_required_version``.
    """
    years = {
        float(match.group("years"))
        for match in re.finditer(
            r"\b(?P<years>\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b",
            text,
            re.IGNORECASE,
        )
    }
    return max(years, default=None)


def _experience_duration_values(text: str) -> set[float]:
    return {
        float(match.group("years"))
        for pattern in _EXPERIENCE_DURATION_PATTERNS
        for match in pattern.finditer(text)
    }


def _clause_span(text: str, start: int, end: int) -> tuple[int, int]:
    clause_start = 0
    for boundary in re.finditer(r"[;\n]|[.!?](?=\s|$)", text):
        if boundary.end() <= start:
            clause_start = boundary.end()
        elif boundary.start() >= end:
            return clause_start, boundary.start()
    return clause_start, len(text)


def _owner_before_experience(
    prefix: str, technology_terms: set[str]
) -> bool:
    """Return True when a different named technology owns the duration."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", prefix)
    if not words:
        return False
    owner = words[-1].casefold()
    if owner in _GENERIC_EXPERIENCE_OWNERS or owner in technology_terms:
        return False
    return True


def _technology_experience_duration_values(
    text: str, technology: str, allowed_terms: set[str] | None = None
) -> set[float]:
    """Return experience durations attributed to the requirement technology.

    Durations in another clause, or explicitly owned by a different technology
    (for example "6 years of Java experience; used Python"), do not count.
    """
    technology_terms = {technology.casefold()}
    if allowed_terms:
        technology_terms.update(term.casefold() for term in allowed_terms)
    values: set[float] = set()
    for index, pattern in enumerate(_EXPERIENCE_DURATION_PATTERNS):
        for match in pattern.finditer(text):
            start, end = match.span()
            clause_start, clause_end = _clause_span(text, start, end)
            clause = text[clause_start:clause_end]
            if not any(
                re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])",
                    clause,
                    re.IGNORECASE,
                )
                for term in technology_terms
            ):
                continue
            if index == 0:
                experience = re.search(
                    r"\bexperience\b", text[start:end], re.IGNORECASE
                )
                prefix = (
                    text[start:start + experience.start()]
                    if experience is not None
                    else ""
                )
            else:
                prefix = text[clause_start:start]
            if _owner_before_experience(prefix, technology_terms):
                continue
            values.add(float(match.group("years")))
    return values


def _section_type_at_evidence(
    source: str,
    evidence: str,
    section_type: str | None,
) -> str | None:
    if section_type is not None:
        return section_type
    position = source.find(evidence)
    if position < 0:
        return None
    active_section: str | None = None
    line_start = source.rfind("\n", 0, position) + 1
    line_end = source.find("\n", position)
    if line_end < 0:
        line_end = len(source)
    same_line_heading = classify_section_heading(source[line_start:line_end])
    if same_line_heading is not None:
        return same_line_heading[1]
    for line in source[:position].splitlines():
        classified = classify_section_heading(line)
        if classified is not None:
            active_section = classified[1]
    return active_section


def _is_skills_only_context(
    source: str,
    evidence: str,
    section_type: str | None = None,
) -> bool:
    return _section_type_at_evidence(source, evidence, section_type) == "skills"


def _is_personal_context(
    source: str,
    evidence: str,
    section_type: str | None = None,
) -> bool:
    if _section_type_at_evidence(source, evidence, section_type) == "personal_projects":
        return True
    position = source.find(evidence)
    if position < 0:
        return bool(_PERSONAL_CONTEXT_PATTERN.search(evidence))
    line_start = source.rfind("\n", 0, position) + 1
    line_end = source.find("\n", position + len(evidence))
    if line_end < 0:
        line_end = len(source)
    return bool(_PERSONAL_CONTEXT_PATTERN.search(source[line_start:line_end]))


def _requirement_term_present(requirement: RequirementAssessment, text: str) -> bool:
    return _requirement_span(requirement, text) is not None


def _clause_before(text: str) -> str:
    """Keep only the current clause so contrast terms do not leak negation."""
    boundaries = list(_CLAUSE_CONTRAST_PATTERN.finditer(text))
    return text[boundaries[-1].end():] if boundaries else text


def _is_negated_mention(text: str, start: int, end: int) -> bool:
    before = _clause_before(text[max(0, start - 80):start])
    after = text[end:min(len(text), end + 60)]
    if re.search(r"\bnot\s+only\s*$", before, re.IGNORECASE):
        return False
    if _NOT_ONLY_AFTER_PATTERN.search(after):
        return False
    if re.search(r"\bnon[-\s]*$", before, re.IGNORECASE):
        return True
    if (
        _ENDED_BEFORE_PATTERN.search(before)
        or _MIGRATED_FROM_PATTERN.search(before)
        or _MIGRATED_TO_PATTERN.search(after)
    ):
        return True
    return bool(
        _NEGATION_BEFORE_PATTERN.search(before)
        or _NEGATION_AFTER_PATTERN.search(after)
    )


@dataclass(frozen=True)
class _ProviderRule:
    providers: tuple[str, ...]
    mode: str = "all"  # "all" = mandatory combination, "any" = alternatives


@dataclass(frozen=True)
class _CompoundRule:
    terms: tuple[str, ...]
    mode: str = "all"  # "all" = every term required, "any" = alternatives


def _provider_mentions(text: str) -> list[tuple[str, int, int]]:
    mentions: list[tuple[str, int, int]] = []
    for provider, aliases in _TECHNOLOGY_SERVICE_ALIASES.items():
        pattern = "|".join(
            re.escape(alias) for alias in sorted(aliases, key=len, reverse=True)
        )
        for match in re.finditer(
            rf"(?<![A-Za-z0-9])(?:{pattern})(?![A-Za-z0-9])",
            text,
            re.IGNORECASE,
        ):
            mentions.append((provider, match.start(), match.end()))
    mentions.sort(key=lambda mention: (mention[1], -(mention[2] - mention[1])))
    deduped: list[tuple[str, int, int]] = []
    last_end = -1
    for mention in mentions:
        if mention[1] >= last_end:
            deduped.append(mention)
            last_end = mention[2]
    return deduped


def _providers_in_text(text: str) -> tuple[str, ...]:
    providers: list[str] = []
    for provider, _start, _end in _provider_mentions(text):
        if provider not in providers:
            providers.append(provider)
    return tuple(providers)


def _providers_are_alternatives(
    text: str, mentions: list[tuple[str, int, int]]
) -> bool:
    unique: list[tuple[str, int, int]] = []
    seen: set[str] = set()
    for mention in mentions:
        if mention[0] not in seen:
            unique.append(mention)
            seen.add(mention[0])
    for first, second in zip(unique, unique[1:]):
        between = text[first[2]:second[1]]
        if re.search(r"\bor\b|/", between, re.IGNORECASE):
            return True
    return False


def _provider_rule(requirement: RequirementAssessment) -> _ProviderRule | None:
    """Infer provider requirements, consulting the description for generic labels."""
    skill_text = f"{requirement.skill} {requirement.normalized_skill}"
    mentions = _provider_mentions(skill_text)
    text = skill_text
    if not mentions:
        text = requirement.description
        mentions = _provider_mentions(text)
    providers = _providers_in_text(text)
    if not providers:
        return None
    mode = (
        "any"
        if len(providers) > 1 and _providers_are_alternatives(text, mentions)
        else "all"
    )
    return _ProviderRule(providers, mode)


def _provider_requirement_key(requirement: RequirementAssessment) -> str | None:
    rule = _provider_rule(requirement)
    if rule is None or len(rule.providers) != 1:
        return None
    return rule.providers[0]


def _provider_span(provider: str, text: str) -> tuple[int, int] | None:
    pattern = "|".join(
        re.escape(alias)
        for alias in sorted(_TECHNOLOGY_SERVICE_ALIASES[provider], key=len, reverse=True)
    )
    for match in re.finditer(
        rf"(?<![A-Za-z0-9])(?:{pattern})(?![A-Za-z0-9])",
        text,
        re.IGNORECASE,
    ):
        if not _is_negated_mention(text, *match.span()):
            return match.span()
    return None


def _provider_rule_span(rule: _ProviderRule, text: str) -> tuple[int, int] | None:
    spans: list[tuple[int, int]] = []
    for provider in rule.providers:
        span = _provider_span(provider, text)
        if span is not None:
            spans.append(span)
    if rule.mode == "any":
        return spans[0] if spans else None
    if len(spans) == len(rule.providers):
        return min(start for start, _ in spans), max(end for _, end in spans)
    return None


def _requirement_span(
    requirement: RequirementAssessment,
    text: str,
) -> tuple[int, int] | None:
    for term in (requirement.skill, requirement.normalized_skill):
        if term.strip():
            matches = re.finditer(
                rf"(?<![A-Za-z0-9]){re.escape(term.strip())}(?![A-Za-z0-9])",
                text,
                re.IGNORECASE,
            )
            for match in matches:
                if not _is_negated_mention(text, *match.span()):
                    return match.span()
    provider_rule = _provider_rule(requirement)
    if provider_rule is not None:
        span = _provider_rule_span(provider_rule, text)
        if span is not None:
            return span
    compound_rule = _compound_requirement(requirement)
    if compound_rule is not None:
        return _compound_span(
            compound_rule.terms,
            text,
            require_all=compound_rule.mode == "all",
        )
    return None


def _compound_candidates(text: str) -> list[_CompoundRule]:
    candidates: list[_CompoundRule] = []
    for match in _COMPOUND_LIST_PATTERN.finditer(text.strip()):
        raw = match.group("list")
        terms = tuple(
            term.strip().rstrip(".,;:")
            for term in _COMPOUND_SEPARATOR_PATTERN.split(raw)
            if term.strip()
        )
        if len(terms) < 2:
            continue
        if any(term.casefold() in _GENERIC_COMPOUND_TERMS for term in terms):
            continue
        mode = "any" if re.search(r"\bor\b", raw, re.IGNORECASE) else "all"
        candidates.append(_CompoundRule(terms, mode))
    return candidates


def _compound_requirement(
    requirement: RequirementAssessment,
) -> _CompoundRule | None:
    candidates = _compound_candidates(requirement.skill)
    if not candidates:
        candidates = _compound_candidates(requirement.normalized_skill)
    if not candidates:
        return None
    rule = candidates[-1]
    description_candidates = _compound_candidates(requirement.description)
    if description_candidates:
        description_rule = description_candidates[-1]
        skill_terms = {term.casefold() for term in rule.terms}
        description_terms = {term.casefold() for term in description_rule.terms}
        if description_rule.mode == "any" and skill_terms & description_terms:
            rule = _CompoundRule(rule.terms, "any")
    return rule


def _compound_span(
    terms: tuple[str, ...], text: str, *, require_all: bool
) -> tuple[int, int] | None:
    for sentence in re.finditer(r"[^.!?\n]+(?:[.!?]|$)", text):
        spans = []
        for term in terms:
            for match in re.finditer(
                rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])",
                sentence.group(),
                re.IGNORECASE,
            ):
                start, end = sentence.start() + match.start(), sentence.start() + match.end()
                if not _is_negated_mention(text, start, end):
                    spans.append((start, end))
                    break
        if len(spans) == len(terms) or (spans and not require_all):
            return min(start for start, _ in spans), max(end for _, end in spans)
    return None


def _fallback_match(
    requirement: RequirementAssessment, chunks: list[Chunk]
) -> tuple[Chunk, tuple[int, int], bool] | None:
    compound_rule = _compound_requirement(requirement)
    matches: list[tuple[Chunk, tuple[int, int], bool]] = []
    for chunk in chunks:
        span = _requirement_span(requirement, chunk.text)
        complete = span is not None
        if span is None and compound_rule is not None:
            span = _compound_span(
                compound_rule.terms, chunk.text, require_all=False
            )
        if span is not None:
            matches.append((chunk, span, complete))
    if not matches:
        return None
    return max(
        matches,
        key=lambda match: (match[2], match[0].section_type == "professional_experience"),
    )


def _fallback_proves_professional_pair(
    requirement: RequirementAssessment,
    evidence: str,
    chunk: Chunk,
    complete: bool,
) -> bool:
    """Recover only strongly evidenced compound requirements; never invent usage."""
    section_type = _section_type_at_evidence(
        chunk.text, evidence, chunk.section_type
    )
    compound_rule = _compound_requirement(requirement)
    if (
        not complete
        or compound_rule is None
        or section_type != "professional_experience"
        or _NON_APPLICATION_CONTEXT_PATTERN.search(evidence)
        or not _APPLIED_EVIDENCE_PATTERN.search(evidence)
    ):
        return False
    return _compound_span(
        compound_rule.terms,
        evidence,
        require_all=compound_rule.mode == "all",
    ) is not None


def _requires_professional_experience(requirement: RequirementAssessment) -> bool:
    return bool(_PROFESSIONAL_REQUIREMENT_PATTERN.search(
        f"{requirement.skill} {requirement.description}"
    ))


def _source_metadata(chunk: Chunk, filename: str | None = None) -> EvidenceSource:
    return EvidenceSource(
        document_id=chunk.document_id,
        filename=chunk.filename or filename,
        page_number=chunk.page_number,
        section=chunk.section,
        section_type=chunk.section_type,
        chunk_id=chunk.id,
    )


def _refine_classification(
    requirement: RequirementAssessment,
    evidence: str,
    source: str,
    section_type: str | None = None,
) -> RequirementAssessment:
    classification = requirement.classification
    requirement_text = f"{requirement.skill} {requirement.description}"
    technology = _technology_name(requirement)
    section_type = _section_type_at_evidence(source, evidence, section_type)
    skills_only = _is_skills_only_context(source, evidence, section_type)
    personal = _is_personal_context(source, evidence, section_type)
    applied_evidence = bool(_APPLIED_EVIDENCE_PATTERN.search(evidence)) and not bool(
        _NON_APPLICATION_CONTEXT_PATTERN.search(evidence)
    )
    compound_rule = _compound_requirement(requirement)
    technology_terms = (
        set(compound_rule.terms) if compound_rule is not None else {technology}
    )
    named_technology_terms = _compound_technology_terms(requirement)
    named_technology_missing = (
        bool(named_technology_terms)
        and _named_technology_mention(named_technology_terms, evidence) is None
    )
    if named_technology_missing:
        classification = "missing"
    required_version = _required_version(requirement_text, technology)
    evidence_versions = _version_numbers(evidence, technology)
    required_experience_years = _required_experience_years(requirement_text)
    evidence_experience_years = _experience_years(
        evidence, technology, technology_terms
    )
    experience_duration_missing = (
        required_experience_years is not None
        and (
            evidence_experience_years is None
            or evidence_experience_years < required_experience_years
        )
    )
    if required_version is not None:
        if max(evidence_versions, default=0) >= required_version:
            classification = "full"
        elif evidence_versions or re.search(rf"\b{re.escape(technology)}\b", evidence, re.IGNORECASE):
            classification = "partial"

    if experience_duration_missing and classification == "full":
        classification = "partial"

    provider_rule = _provider_rule(requirement)
    if provider_rule is not None:
        if _provider_rule_span(provider_rule, evidence) is None:
            classification = "missing"
        elif skills_only:
            classification = "partial"

    if compound_rule is not None and classification == "full":
        if _compound_span(
            compound_rule.terms,
            evidence,
            require_all=compound_rule.mode == "all",
        ) is None:
            classification = "partial"

    if skills_only and classification == "full":
        classification = "partial"
    if personal and classification == "full":
        classification = "partial"
    if not applied_evidence and classification == "full":
        classification = "partial"
    if section_type in {"education", "certifications"} and classification == "full":
        classification = "partial"
    if (
        _requires_professional_experience(requirement)
        and section_type != "professional_experience"
        and classification == "full"
    ):
        classification = "partial"
    if (
        classification == requirement.classification
        and not (
            skills_only or personal or experience_duration_missing
            or not applied_evidence
            or section_type in {"education", "certifications"}
            or (
                _requires_professional_experience(requirement)
                and section_type != "professional_experience"
            )
        )
    ):
        return requirement
    updates: dict[str, object] = {
        "classification": classification,
        "evidence_type": "direct" if classification == "full" else "partial",
    }
    if classification == "missing":
        updates.update(
            {
                "evidence": None,
                "evidence_reference": None,
                "source_document_id": None,
                "chunk_id": None,
                "start_offset": None,
                "end_offset": None,
                "evidence_type": None,
            }
        )
        updates["explanation"] = "The cited resume passage does not demonstrate this requirement."
    elif skills_only:
        updates["explanation"] = "The skill is listed; this passage does not establish work experience."
    elif personal:
        updates["explanation"] = (
            "The cited passage is personal-project evidence and does not establish "
            "professional employment or its duration."
        )
    elif section_type in {"education", "certifications"}:
        updates["explanation"] = (
            f"The cited passage is from {section_type.replace('_', ' ')}, "
            "not professional employment evidence."
        )
    elif experience_duration_missing:
        updates["explanation"] = (
            "Technology-version and duration-of-experience evidence are assessed separately; "
            f"the cited passage does not establish the required "
            f"{required_experience_years:g} years of experience."
        )
    elif (
        _requires_professional_experience(requirement)
        and section_type != "professional_experience"
    ):
        updates["explanation"] = (
            "The cited passage does not establish professional employment experience."
        )
    elif not applied_evidence:
        updates["explanation"] = (
            "The cited passage mentions the skill but does not describe applied use."
        )
    elif classification != requirement.classification:
        updates["explanation"] = (
            "The cited resume passage meets the stated version requirement."
            if classification == "full"
            else "The cited resume passage provides limited evidence for this requirement."
        )
    if requirement.evidence_reference is not None and classification != "missing":
        updates["evidence_reference"] = requirement.evidence_reference.model_copy(
            update={"evidence_type": updates["evidence_type"]}
        )
    return requirement.model_copy(update=updates)


def _normalized_recommendation(text: str) -> str:
    return " ".join(text.casefold().split())


def _deduplicate_recommendations(
    recommendations: Iterable[str],
    skills_to_develop: Iterable[DevelopmentSuggestion],
    requirements: Iterable[RequirementAssessment],
) -> tuple[list[str], list[DevelopmentSuggestion]]:
    unique_resume: list[str] = []
    seen_resume: set[str] = set()
    for recommendation in recommendations:
        key = _normalized_recommendation(recommendation)
        if key not in seen_resume:
            seen_resume.add(key)
            unique_resume.append(recommendation)

    full_skills = {
        requirement.normalized_skill.casefold()
        for requirement in requirements
        if requirement.classification == "full"
    }
    unique_development: list[DevelopmentSuggestion] = []
    seen_skills: set[str] = set()
    for suggestion in skills_to_develop:
        skill_key = suggestion.skill.casefold().strip()
        if skill_key in full_skills or skill_key in seen_skills:
            continue
        seen_skills.add(skill_key)
        unique_development.append(suggestion)
    return unique_resume, unique_development


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def _extract_json_object(text: str) -> tuple[object, str]:
    decoder = json.JSONDecoder(object_pairs_hook=_unique_json_object)
    try:
        return decoder.decode(text), "plain_json"
    except json.JSONDecodeError as exc:
        stripped = text.lstrip()
        if not stripped or (stripped[0] in "{[" and exc.msg != "Extra data"):
            raise
        start = text.find("{")
        if start < 0:
            raise
        value, end = decoder.raw_decode(text, start)
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object.")
        surrounding_text = text[:start] + text[end:]
        if any(char in surrounding_text for char in "{}[]"):
            raise ValueError("Unexpected JSON-like text surrounds the response.")
        suffix = text[end:].strip()
        if suffix and (
            suffix[0] in '",:'
            or re.match(r"(?:true|false|null)(?:\s|$)|-?\d", suffix)
        ):
            raise ValueError("Unexpected JSON-like text follows the response.")
        if stripped.startswith("```") and not text.rstrip().endswith("```"):
            raise ValueError("Incomplete Markdown fence.")
        category = "markdown_fence" if text.strip().startswith("```") else "surrounding_text"
        return value, category


def _json_error_category(exc: ValueError) -> str:
    if isinstance(exc, json.JSONDecodeError):
        remainder = exc.doc[exc.pos:].strip()
        if (
            exc.msg.startswith("Unterminated string")
            or not remainder
            or (remainder and any(word.startswith(remainder) for word in ("true", "false", "null")))
        ):
            return "incomplete_json"
    return "invalid_json"


def _safe_top_level_keys(value: object) -> tuple[str, ...]:
    if not isinstance(value, dict):
        return ()
    keys = {
        key if isinstance(key, str) and key in _EXPECTED_TOP_LEVEL_KEYS else "<other>"
        for key in value
    }
    return tuple(sorted(keys))


def _diagnostics(
    result: GenerationResult,
    category: str,
    actual_top_level_keys: tuple[str, ...] = (),
) -> AnalysisOutputDiagnostics:
    stop_reason = result.stop_reason
    if stop_reason is not None and not re.fullmatch(r"[A-Za-z0-9_]{1,64}", stop_reason):
        stop_reason = "other"
    output_tokens = result.output_tokens
    if type(output_tokens) is not int or output_tokens < 0:
        output_tokens = None
    return AnalysisOutputDiagnostics(
        stop_reason=stop_reason,
        output_tokens=output_tokens,
        response_characters=len(result.text),
        content_block_types=result.content_block_types,
        json_error_category=category,
        expected_top_level_keys=_EXPECTED_TOP_LEVEL_KEYS,
        actual_top_level_keys=actual_top_level_keys,
    )


_REPAIRABLE_JSON_CATEGORIES = frozenset(
    {"invalid_json", "incomplete_json", "markdown_fence", "surrounding_text"}
)


def _repair_json_output(
    provider: LLMProvider,
    prompt: str,
    result: GenerationResult,
    category: str,
) -> GenerationResult | None:
    """One bounded repair call for a JSON syntax failure.

    The same prompt (and therefore the same selected documents and schema) is
    supplied, so the repair cannot introduce new sources.  Schema, policy and
    grounding failures are not repaired here; they still fail closed.
    """
    repair_prompt = json.dumps(
        {
            "repair_reason": category,
            "instruction": (
                "Fix only the JSON syntax of previous_response. Keep every "
                "requirement, classification, evidence reference and "
                "recommendation unchanged."
            ),
            "previous_response": result.text,
            "original_request": json.loads(prompt),
        },
        ensure_ascii=False,
    )
    repaired = provider.generate(ANALYSIS_REPAIR_SYSTEM_PROMPT, repair_prompt)
    logger.warning(
        "Analysis JSON repair attempted: original_request_id=%s "
        "repair_request_id=%s category=%s input_tokens=%s output_tokens=%s "
        "latency_ms=%s stop_reason=%s",
        result.request_id,
        repaired.request_id,
        category,
        repaired.input_tokens,
        repaired.output_tokens,
        repaired.latency_ms,
        repaired.stop_reason,
    )
    if repaired.stop_reason not in SUCCESSFUL_STOP_REASONS:
        return None
    return repaired


def analyze_documents(
    provider: LLMProvider,
    resume_text: str,
    job_text: str,
    resume_id: str,
    job_id: str,
    *, evidence_sources: list[str] | None = None,
    evidence_chunks: list[Chunk] | None = None,
    evidence_owner_id: str | None = None,
    evidence_filename: str | None = None,
    job_filename: str | None = None,
    enable_repair: bool = False,
) -> AnalysisResponse:
    if evidence_chunks is not None:
        chunk_ids = [chunk.id for chunk in evidence_chunks]
        if (
            not evidence_chunks
            or any(
                not chunk.id
                or chunk.document_id != resume_id
                or chunk.document_type != DocumentType.RESUME
                or (
                    evidence_owner_id is not None
                    and chunk.owner_id != evidence_owner_id
                )
                for chunk in evidence_chunks
            )
            or len(chunk_ids) != len(set(chunk_ids))
        ):
            raise AnalysisOutputError() from ValueError("Evidence source chunks are invalid.")
        resume_chunks = evidence_chunks
    else:
        resume_chunks = [
            Chunk(
                id=f"{resume_id}-{index}",
                document_id=resume_id,
                owner_id="analysis",
                document_type=DocumentType.RESUME,
                text=source,
                start_offset=0,
                end_offset=len(source),
            )
            for index, source in enumerate(evidence_sources or [resume_text], start=1)
        ]
    schema = ModelAnalysis.model_json_schema()
    requirement_properties = schema["$defs"]["RequirementAssessment"]["properties"]
    for field in _PROMPT_OMITTED_REQUIREMENT_FIELDS:
        requirement_properties.pop(field, None)
    prompt = json.dumps(
        {
            "prompt_version": ANALYSIS_PROMPT_VERSION,
            "schema": schema,
            "resume": resume_text,
            "resume_chunks": [
                {
                    "filename": chunk.filename or evidence_filename,
                    "document_id": chunk.document_id,
                    "chunk_id": chunk.id,
                    "page_number": chunk.page_number,
                    "section": chunk.section,
                    "section_type": chunk.section_type,
                    "text": chunk.text,
                    "start_offset": 0,
                    "end_offset": len(chunk.text),
                    "offset_coordinate": "chunk-local",
                }
                for chunk in resume_chunks
            ],
            "selected_documents": {
                "resume": {"document_id": resume_id, "filename": evidence_filename},
                "job": {"document_id": job_id, "filename": job_filename},
            },
            "job_description": job_text,
        },
        ensure_ascii=False,
    )
    result = provider.generate(SYSTEM_PROMPT, prompt)
    if result.stop_reason == "max_tokens":
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "token_limit_truncation"),
        )
    if result.stop_reason not in SUCCESSFUL_STOP_REASONS:
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "incomplete_response"),
        )
    parsed: object
    try:
        parsed, _ = _extract_json_object(result.text)
    except ValueError as exc:
        category = _json_error_category(exc)
        repaired = (
            _repair_json_output(provider, prompt, result, category)
            if enable_repair and category in _REPAIRABLE_JSON_CATEGORIES
            else None
        )
        if repaired is None:
            raise AnalysisOutputError(
                diagnostics=_diagnostics(result, category),
            ) from exc
        result = repaired
        try:
            parsed, _ = _extract_json_object(result.text)
        except ValueError as repair_exc:
            raise AnalysisOutputError(
                diagnostics=_diagnostics(
                    result, _json_error_category(repair_exc)
                ),
            ) from repair_exc

    actual_keys = _safe_top_level_keys(parsed)
    if result.content_block_types and any(block_types != ("text",) for block_types in result.content_block_types):
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "unexpected_content_blocks", actual_keys),
        )
    if isinstance(parsed, dict) and isinstance(parsed.get("requirements"), list) and any(
        isinstance(requirement, dict)
        and requirement.get("evidence_source") is not None
        for requirement in parsed["requirements"]
    ):
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "model_supplied_source_metadata", actual_keys),
        )

    if isinstance(parsed, dict) and isinstance(parsed.get("requirements"), list):
        for requirement in parsed["requirements"]:
            if (
                isinstance(requirement, dict)
                and isinstance(requirement.get("classification"), str)
                and requirement.get("classification") in {"full", "partial"}
                and requirement.get("evidence") is None
                and requirement.get("evidence_reference") is None
                and all(requirement.get(field) is None for field in _PROMPT_OMITTED_REQUIREMENT_FIELDS)
            ):
                requirement["classification"] = "missing"

    try:
        analysis = ModelAnalysis.model_validate(parsed)
    except ValidationError as exc:
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "schema_validation", actual_keys),
        ) from exc

    for item in analysis.requirements:
        if not _requirement_term_present(item, job_text):
            raise AnalysisOutputError(
                diagnostics=_diagnostics(result, "unsupported_job_requirement", actual_keys),
            ) from ValueError("The requirement does not occur in the selected job description.")

    resolved_requirements: list[RequirementAssessment] = []
    for item in analysis.requirements:
        if item.classification == "missing":
            match = _fallback_match(item, resume_chunks)
            if match is None:
                resolved_requirements.append(item.model_copy(update={
                    "explanation": "No supporting evidence was found in the selected resume.",
                }))
                continue
            chunk, (start, end), complete = match
            evidence = select_evidence_excerpt(chunk.text, start, end)
            full = _fallback_proves_professional_pair(item, evidence, chunk, complete)
            recovered = item.model_copy(update={
                "classification": "full" if full else "partial",
                "evidence": evidence,
                "evidence_source": _source_metadata(chunk, evidence_filename),
                "explanation": (
                    "The professional experience passage documents applied use of the "
                    "combined technologies."
                    if full else
                    "The resume mentions this skill, but the selected passage does not "
                    "establish demonstrated experience."
                ),
            })
            if full:
                recovered = _refine_classification(
                    recovered, evidence, chunk.text, chunk.section_type
                )
            if recovered.classification == "missing":
                resolved_requirements.append(item.model_copy(update={
                    "explanation": "No supporting evidence was found in the selected resume.",
                }))
            else:
                resolved_requirements.append(recovered.model_copy(update={
                    "evidence_source": _source_metadata(chunk, evidence_filename),
                }))
            continue

        reference = item.evidence_reference
        if (
            reference is None
            and item.source_document_id is not None
            and item.chunk_id is not None
            and item.start_offset is not None
            and item.end_offset is not None
        ):
            reference = EvidenceReference(
                document_id=item.source_document_id,
                chunk_id=item.chunk_id,
                start_offset=item.start_offset,
                end_offset=item.end_offset,
                evidence_type=item.evidence_type,
            )

        if reference is not None:
            if reference.document_id != resume_id:
                raise AnalysisOutputError(
                    diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
                ) from ValueError("Evidence document is not the selected resume.")
            matched_chunk = next(
                (
                    candidate for candidate in resume_chunks
                    if candidate.id == reference.chunk_id
                    and candidate.document_id == resume_id
                ),
                None,
            )
            if matched_chunk is None:
                raise AnalysisOutputError(
                    diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
                ) from ValueError("Evidence chunk is unknown or not in the selected resume.")
            chunk = matched_chunk
            offsets_valid = (
                type(reference.start_offset) is int
                and type(reference.end_offset) is int
                and 0 <= reference.start_offset < reference.end_offset
                and reference.end_offset <= len(matched_chunk.text)
            )
            quote = item.evidence if isinstance(item.evidence, str) else None
            quote_start = matched_chunk.text.find(quote) if quote else -1
            # Some models return document-global offsets although the prompt asks for
            # chunk-local ones. When the verbatim quote occurs exactly once in the
            # cited chunk, derive the offsets from it instead of rejecting valid,
            # grounded evidence that points at the wrong coordinate system.
            quote_is_unambiguous = (
                quote is not None
                and quote_start >= 0
                and matched_chunk.text.find(quote, quote_start + 1) < 0
            )
            if not offsets_valid:
                if quote is None or not quote_is_unambiguous:
                    raise AnalysisOutputError(
                        diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
                    ) from ValueError("Evidence offsets are invalid.")
                reference = reference.model_copy(
                    update={
                        "start_offset": quote_start,
                        "end_offset": quote_start + len(quote),
                    }
                )
            expected_type = "direct" if item.classification == "full" else "partial"
            if reference.evidence_type not in (None, expected_type):
                raise AnalysisOutputError(
                    diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
                ) from ValueError("Evidence type is invalid.")
            evidence = select_evidence_excerpt(
                matched_chunk.text, reference.start_offset, reference.end_offset
            )
        elif item.evidence is not None:
            matches = [
                candidate for candidate in resume_chunks
                if item.evidence in candidate.text
            ]
            if not matches:
                raise AnalysisOutputError(
                    diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
                ) from ValueError("Evidence is not present in the resume.")
            if len(matches) != 1:
                raise AnalysisOutputError(
                    diagnostics=_diagnostics(result, "ambiguous_evidence", actual_keys),
                ) from ValueError("Quote-only evidence does not identify one source chunk.")
            chunk = matches[0]
            start = chunk.text.index(item.evidence)
            end = start + len(item.evidence)
            evidence = select_evidence_excerpt(chunk.text, start, end)
        else:
            raise AnalysisOutputError(
                diagnostics=_diagnostics(result, "invalid_evidence", actual_keys),
            ) from ValueError("Evidence reference is missing.")

        cited_requirement = item.model_copy(update={"evidence": evidence})
        if not _requirement_term_present(item, evidence):
            alternative = _fallback_match(item, resume_chunks)
            if alternative is None:
                resolved_requirements.append(item.model_copy(update={
                    "classification": "missing",
                    "evidence": None,
                    "evidence_reference": None,
                    "evidence_source": None,
                    "source_document_id": None,
                    "chunk_id": None,
                    "start_offset": None,
                    "end_offset": None,
                    "evidence_type": None,
                    "explanation": (
                        "The cited passage does not support this requirement, and no "
                        "matching skill evidence was found in the selected resume."
                    ),
                }))
                continue
            chunk, (start, end), complete = alternative
            evidence = select_evidence_excerpt(chunk.text, start, end)
            cited_requirement = item.model_copy(update={
                "classification": item.classification if complete else "partial",
                "evidence": evidence,
                "explanation": (
                    "The supplied citation was unrelated; this assessment uses the "
                    "selected passage that matches the requirement."
                ),
                "evidence_reference": None,
                "source_document_id": None,
                "chunk_id": None,
                "start_offset": None,
                "end_offset": None,
                "evidence_type": None,
            })

        refined = _refine_classification(
            cited_requirement,
            evidence,
            chunk.text,
            chunk.section_type,
        )
        if (
            chunk.section_type == "professional_experience"
            and _PERSONAL_CONTEXT_PATTERN.search(refined.explanation)
        ):
            refined = refined.model_copy(update={
                "explanation": (
                    "The cited passage is in the Professional Experience section and "
                    "directly mentions this requirement."
                ),
            })
        elif (
            chunk.section_type != "professional_experience"
            and _PROFESSIONAL_CLAIM_PATTERN.search(refined.explanation)
        ):
            refined = refined.model_copy(update={
                "classification": (
                    "partial" if refined.classification == "full" else refined.classification
                ),
                "evidence_type": "partial",
                "explanation": (
                    "The cited passage is not identified as professional employment "
                    "evidence and does not establish professional experience."
                ),
            })
        duration_claim = _DURATION_CLAIM_PATTERN.search(refined.explanation)
        if (
            duration_claim
            and not _DURATION_CLAIM_PATTERN.search(evidence)
            and "does not establish the required" not in refined.explanation.casefold()
        ):
            refined = refined.model_copy(update={
                "classification": "partial",
                "explanation": (
                    "The cited passage does not explicitly state the claimed experience "
                    "duration; no duration is inferred from dates."
                ),
            })
        related_context = [
            candidate.text
            for candidate in resume_chunks
            if _requirement_term_present(item, candidate.text)
        ]
        stated_durations = {
            duration
            for context in related_context
            for duration in _technology_experience_duration_values(
                context, _technology_name(item)
            )
        }
        date_ranges = {
            match.group().casefold().replace(" ", "")
            for context in related_context
            for match in _DATE_RANGE_PATTERN.finditer(context)
        }
        if (
            _requires_professional_experience(item)
            and (len(stated_durations) > 1 or len(date_ranges) > 1)
        ):
            refined = refined.model_copy(update={
                "classification": "partial",
                "evidence_type": "partial",
                "explanation": (
                    "The resume contains conflicting or ambiguous dates or duration "
                    "statements for this requirement; tenure was not calculated."
                ),
            })
        if refined.classification != "missing":
            refined = refined.model_copy(update={
                "evidence_source": _source_metadata(chunk, evidence_filename),
            })
        resolved_requirements.append(refined)
    try:
        requirements = [
            ScoredRequirement(**item.model_dump(), weight=WEIGHTS[item.importance])
            for item in resolved_requirements
        ]
        score = calculate_alignment(requirements)
        resume_recommendations, skills_to_develop = _deduplicate_recommendations(
            analysis.resume_recommendations,
            analysis.skills_to_develop,
            requirements,
        )
        return AnalysisResponse(
            resume_id=resume_id,
            job_id=job_id,
            alignment_score=score,
            requirements=requirements,
            resume_recommendations=resume_recommendations,
            skills_to_develop=skills_to_develop,
        )
    except (ValidationError, ValueError) as exc:
        raise AnalysisOutputError(
            diagnostics=_diagnostics(result, "schema_validation", actual_keys),
        ) from exc
