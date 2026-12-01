import json
from pathlib import Path


DATASET = Path(__file__).parent / "fixtures" / "analysis_evaluation.json"


def test_synthetic_evaluation_dataset_is_complete_and_independent() -> None:
    cases = json.loads(DATASET.read_text(encoding="utf-8-sig"))

    assert len(cases) == 18
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        assert case["category"] in {"deterministic", "bedrock-dependent"}
        assert case["scenario"]
        assert case["resume"]
        assert case["job"]
        assert case["expected_rationale"]
        expected = case["expected"]
        assert expected["requirements"]
        assert 0 <= expected["score"] <= 100
        assert expected["recommendations"]
        for requirement in expected["requirements"]:
            if requirement["classification"] == "missing":
                assert requirement.get("evidence") is None
            else:
                assert requirement.get("evidence") in {
                    "selected-resume",
                    "selected-resume-only",
                    "one-verified-chunk",
                }


def test_three_bedrock_pilot_cases_keep_the_adjudicated_expected_outcomes() -> None:
    cases = json.loads(DATASET.read_text(encoding="utf-8-sig"))
    pilot = {case["id"]: case for case in cases if case["id"] in {
        "aws-services-professional",
        "generic-ai-api",
        "bedrock-personal-project",
    }}

    assert set(pilot) == {
        "aws-services-professional",
        "generic-ai-api",
        "bedrock-personal-project",
    }
    professional = pilot["aws-services-professional"]
    assert professional["resume"] == (
        "Professional experience: Built services using AWS Lambda and S3."
    )
    assert professional["expected"]["requirements"] == [
        {
            "skill": "AWS",
            "classification": "full",
            "evidence": "selected-resume",
        }
    ]
    assert professional["expected"]["recommendations"] == "no-aws-gap"

    generic_api = pilot["generic-ai-api"]
    assert generic_api["expected"]["requirements"] == [
        {"skill": "AWS", "classification": "missing", "evidence": None}
    ]
    assert generic_api["expected"]["recommendations"] == "aws-development-gap"

    personal_project = pilot["bedrock-personal-project"]
    assert personal_project["expected"]["requirements"] == [
        {
            "skill": "AWS",
            "classification": "partial",
            "evidence": "selected-resume",
        }
    ]
    assert personal_project["expected"]["recommendations"] == "scope-limited-aws"
