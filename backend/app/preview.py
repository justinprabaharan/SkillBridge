import re

from .models import AnalysisResponse, Chunk, ScoredRequirement


_WORDS = re.compile(r"[A-Za-z][A-Za-z0-9+#.]*")
_COMMON = {
    "and", "the", "with", "for", "from", "using", "experience", "development",
    "developer", "engineer", "required", "preferred", "skills", "skill", "work",
    "working", "strong", "knowledge", "ability", "build", "applications", "application",
    "years", "role", "responsibilities", "requirements", "including", "such", "have",
}


def lexical_preview(resume_chunks: list[Chunk], job_text: str, resume_id: str, job_id: str) -> AnalysisResponse:
    lines = [line.strip() for line in job_text.splitlines() if line.strip()]
    marked = [line for line in lines if re.match(r"^(?:[-*•]|\d+[.)])\s+", line)]
    candidates = marked or [line for line in lines if len(line.split()) >= 2]
    requirements: list[ScoredRequirement] = []
    seen: set[str] = set()
    for line in candidates[:50]:
        description = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line).strip()
        key = description.casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        terms = [
            word.group() for word in _WORDS.finditer(description)
            if len(word.group()) >= 3 and word.group().casefold() not in _COMMON
        ]
        evidence = None
        for term in terms:
            pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
            for chunk in resume_chunks:
                match = pattern.search(chunk.text)
                if match:
                    evidence = match.group()
                    break
            if evidence:
                break
        requirements.append(ScoredRequirement(
            skill=description,
            normalized_skill=key,
            importance="required",
            weight=2,
            description=description,
            classification="partial" if evidence else "missing",
            evidence=evidence,
            explanation=(
                "A word appears in both documents; this does not establish proficiency or experience."
                if evidence else
                "No comparable word was found by this limited text check; review the documents manually."
            ),
        ))
    if not requirements:
        description = job_text.strip()
        requirements.append(ScoredRequirement(
            skill=description, normalized_skill=description.casefold(), importance="required",
            weight=2, description=description, classification="missing", evidence=None,
            explanation="The text check could not identify comparable requirements; review manually.",
        ))
    return AnalysisResponse(
        resume_id=resume_id, job_id=job_id, alignment_score=None,
        requirements=requirements, resume_recommendations=[], skills_to_develop=[], mode="mock",
    )


def preview_answer(analysis: AnalysisResponse) -> str:
    matched = [item.skill for item in analysis.requirements if item.evidence]
    unmatched = [item.skill for item in analysis.requirements if not item.evidence]
    return (
        "Local mock preview (not AI analysis): this text check cannot assess experience or answer "
        "the question reliably. Verify each requirement against the resume manually.\n\n"
        f"Job lines with a shared word: {('; '.join(matched) or 'none')}.\n"
        f"Job lines without a shared word: {('; '.join(unmatched) or 'none')}.\n\n"
        "For interview preparation, review the job requirements and prepare examples only from "
        "experience actually documented in your resume. Missing words do not prove missing skills."
    )
