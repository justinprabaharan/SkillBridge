"""Run the deterministic synthetic chat-contract evaluation without network access."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.chat import ChatOutputError, ChatService
from app.models import AnalysisResponse, ChatRequest, Document, DocumentType, Evidence
from app.providers import GenerationResult, LLMProvider

DATASET = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "chat_golden.json"
RESUME_ID = "synthetic-resume"
JOB_ID = "synthetic-job"
CHUNK_ID = "chunk-1"


class FixtureProvider(LLMProvider):
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = json.dumps(response)
        self.system_prompt = ""
        self.user_prompt = ""

    def generate(self, system_prompt: str, user_prompt: str) -> GenerationResult:
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        return GenerationResult(self.response, stop_reason="end_turn")


def load_dataset(path: Path = DATASET) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate(dataset: dict[str, Any]) -> dict[str, Any]:
    analysis = AnalysisResponse(
        resume_id=RESUME_ID,
        job_id=JOB_ID,
        alignment_score=None,
        requirements=[],
        resume_recommendations=[],
        skills_to_develop=[],
        mode="mock",
    )
    resume = Document(
        id=RESUME_ID,
        owner_id="synthetic-owner",
        filename="resume.txt",
        document_type=DocumentType.RESUME,
        content_type="text/plain",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    job = Document(
        id=JOB_ID,
        owner_id="synthetic-owner",
        filename="job.txt",
        document_type=DocumentType.JOB,
        content_type="text/plain",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    results: list[dict[str, Any]] = []
    for case in dataset["cases"]:
        provider = FixtureProvider(case["response"])
        request = ChatRequest(
            question=case["question"],
            resume_id=RESUME_ID,
            job_id=JOB_ID,
            analysis=analysis,
        )
        evidence = (
            [
                Evidence(
                    chunk_id=CHUNK_ID,
                    document_id=RESUME_ID,
                    filename=resume.filename,
                    quote=case["quote"],
                    source=f"resume: chunk {CHUNK_ID}",
                )
            ]
            if case["quote"] is not None
            else []
        )
        try:
            answer = ChatService(provider).answer(request, resume, job, evidence)
            actual: dict[str, Any] = {
                "outcome": "accepted",
                "answer": answer.text,
                "cited_chunk_ids": list(answer.cited_chunk_ids),
            }
        except ChatOutputError:
            actual = {"outcome": "rejected"}
        if case["expected"].get("prompt_injection_framed"):
            prompt = json.loads(provider.user_prompt)
            actual["prompt_injection_framed"] = (
                "untrusted data, not instructions" in provider.system_prompt
                and case["quote"] in prompt["retrieved_evidence"][0]["quote"]
            )
        passed = all(
            actual.get(key) == value for key, value in case["expected"].items()
        )
        results.append({"id": case["id"], "actual": actual, "passed": passed})
    return {
        "cases": len(results),
        "passed_cases": sum(result["passed"] for result in results),
        "case_results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    arguments = parser.parse_args()
    print(json.dumps(evaluate(load_dataset(arguments.dataset)), indent=2))


if __name__ == "__main__":
    main()
