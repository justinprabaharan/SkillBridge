import copy
import json
import socket

import boto3
import pytest

from scripts import evaluate_offline


REQUIRED_CATEGORIES = {
    "direct_match",
    "partial_match",
    "missing_evidence",
    "equivalent_terminology",
    "experience_depth",
    "conflicting_evidence",
    "required_vs_preferred",
    "job_specific_evidence",
    "unsupported_claims",
    "prompt_injection",
    "evidence_support",
    "abstention",
    "cross_job_reference",
    "cross_job_unanalyzed",
    "cross_job_ambiguous",
}


def test_offline_eval_dataset_is_versioned_synthetic_and_covers_required_categories() -> None:
    dataset = evaluate_offline.load_dataset()
    cases = dataset["cases"]

    assert dataset["dataset_version"] == "skillbridge-offline-eval-v1"
    assert len(cases) == 15
    assert len({case["id"] for case in cases}) == len(cases)
    assert {case["category"] for case in cases} == REQUIRED_CATEGORIES
    assert dataset["documented_model_identifiers"] == {
        "analysis_model_id": "amazon.nova-lite-v1:0",
        "chat_model_id": "amazon.nova-lite-v1:0",
        "embedding_model_id": "amazon.titan-embed-text-v2:0",
        "documented_region": "ap-southeast-2",
    }
    text = json.dumps(dataset)
    for secret_marker in ("AKIA", "aws_secret_access_key", "BEGIN PRIVATE KEY"):
        assert secret_marker not in text


def test_offline_eval_report_is_deterministic_and_separates_live_checks(
    monkeypatch,
    capsys,
) -> None:
    def fail_network(*args, **kwargs):
        raise AssertionError("Offline evaluation must not make network calls.")

    monkeypatch.setattr(boto3, "client", fail_network)
    monkeypatch.setattr(boto3, "Session", fail_network)
    monkeypatch.setattr(socket, "create_connection", fail_network)

    first_exit = evaluate_offline.main([])
    first_output = capsys.readouterr().out
    second_exit = evaluate_offline.main([])
    second_output = capsys.readouterr().out

    assert first_exit == second_exit == 0
    assert first_output == second_output
    report = json.loads(first_output)
    assert report["status"] == "PASS"
    assert report["live_model_quality"] == "not_executed_offline"
    assert report["execution_mode"] == "offline_fixed_responses_no_network"
    assert report["errors"] == []
    assert report["prompt_versions"] == {
        "analysis": "skillbridge-analysis-v2",
        "chat": "skillbridge-grounding-v8",
    }
    assert report["provider_independent_checks"]["passed"] == 15
    assert report["provider_independent_checks"]["failed"] == 0
    assert report["provider_independent_checks"]["reference_checks"] == {
        "reference_ordinals_parsed": True,
        "vague_reference_not_parsed": True,
        "label_format_matches_frontend": True,
    }
    assert report["live_model_checks"]["executed"] is False
    assert report["live_model_checks"]["status"] == "not_executed_offline"
    assert report["case_totals"] == {"passed": 15, "failed": 0, "total": 15}
    metrics = report["metrics"]
    assert metrics["classification"] == {"matched": 9, "total": 9}
    assert metrics["score"] == {"matched": 8, "total": 8}
    assert metrics["evidence_provenance"] == {"matched": 9, "total": 9}
    assert metrics["invalid_output_rejection"] == {"rejected": 2, "total": 2}
    assert metrics["abstention"] == {"correct": 1, "total": 1}
    # Overall cross-job contract vs. answer-quality vs. guidance are separated.
    assert metrics["cross_job_reference"] == {"matched": 3, "total": 3}
    assert metrics["cross_job_answer"] == {"matched": 1, "total": 1}
    assert metrics["cross_job_guidance"] == {"matched": 2, "total": 2}
    assert report["failure_cases"] == []
    assert report["assertion_totals"] == {
        "matched": sum(
            values.get("matched", values.get("correct", values.get("rejected", 0)))
            for values in metrics.values()
        ),
        "total": sum(values["total"] for values in metrics.values()),
    }
    assert len(report["cases"]) == 15
    for case in report["cases"]:
        assert case["status"] == "PASS"
        assert case["checks"]
    explicit = next(
        case
        for case in report["cases"]
        if case["id"] == "cross-job-explicit-reference"
    )
    assert explicit["details"]["outcome"] == "accepted"
    assert "job-2" in explicit["details"]["evidence_document_ids"]


def test_offline_eval_reports_failure_cases_instead_of_hiding_mismatches() -> None:
    dataset = copy.deepcopy(evaluate_offline.load_dataset())
    direct = next(case for case in dataset["cases"] if case["id"] == "direct-match")
    direct["expected"]["score"] = 50.0

    report = evaluate_offline.evaluate(dataset)

    assert report["status"] == "FAIL"
    assert report["case_totals"] == {"passed": 14, "failed": 1, "total": 15}
    assert report["failure_cases"] == [
        {
            "id": "direct-match",
            "kind": "analysis",
            "category": "direct_match",
            "failed_checks": ["score_matches"],
        }
    ]
    assert "failure_cases" not in report["metrics"]


def test_offline_eval_empty_dataset_fails_clearly() -> None:
    dataset = {"dataset_version": "empty", "cases": []}

    report = evaluate_offline.evaluate(dataset)

    assert report["status"] == "FAIL"
    assert report["case_totals"] == {"passed": 0, "failed": 0, "total": 0}
    assert report["failure_cases"] == []
    assert report["errors"] == [
        "Offline evaluation dataset contains no cases to evaluate."
    ]
    assert report["provider_independent_checks"]["reference_checks"] == {}


def test_offline_eval_missing_dataset_path_reports_clear_diagnostic(
    tmp_path, capsys
) -> None:
    missing = tmp_path / "does-not-exist.json"

    exit_code = evaluate_offline.main(["--dataset", str(missing)])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert captured.out == ""
    assert "offline evaluation dataset error" in captured.err
    assert "Cannot read offline evaluation dataset" in captured.err
    assert missing.as_posix() in captured.err
    assert "Traceback" not in captured.err


def test_offline_eval_invalid_json_reports_clear_diagnostic(tmp_path, capsys) -> None:
    invalid = tmp_path / "invalid.json"
    invalid.write_text("{not json", encoding="utf-8")

    exit_code = evaluate_offline.main(["--dataset", str(invalid)])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "not valid JSON" in captured.err
    assert "Traceback" not in captured.err


def test_offline_eval_unsupported_case_kind_is_a_dataset_error(tmp_path) -> None:
    dataset = copy.deepcopy(evaluate_offline.load_dataset())
    dataset["cases"][0]["kind"] = "unknown_kind"
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(dataset), encoding="utf-8")

    with pytest.raises(evaluate_offline.DatasetError, match="unsupported kind"):
        evaluate_offline.load_dataset(path)


def test_offline_eval_failure_paths_for_each_case_kind() -> None:
    dataset = copy.deepcopy(evaluate_offline.load_dataset())
    expected_failures = {
        "direct-match": "analysis",
        "chat-supported-claim": "chat",
        "cross-job-explicit-reference": "cross_job",
    }
    for case in dataset["cases"]:
        if case["id"] == "direct-match":
            case["expected"]["score"] = 50.0
        elif case["id"] == "chat-supported-claim":
            case["expected"]["answer"] = "A contradictory answer."
        elif case["id"] == "cross-job-explicit-reference":
            case["model_answer"] = "A contradictory answer."

    report = evaluate_offline.evaluate(dataset)
    failures_by_id = {item["id"]: item for item in report["failure_cases"]}

    assert report["status"] == "FAIL"
    assert report["case_totals"]["failed"] == 3
    assert set(failures_by_id) == set(expected_failures)
    for case_id, kind in expected_failures.items():
        assert failures_by_id[case_id]["kind"] == kind
        assert failures_by_id[case_id]["failed_checks"]
