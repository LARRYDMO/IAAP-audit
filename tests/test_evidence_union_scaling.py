"""Large root-cause groups retain exact evidence without quadratic recopying."""

from copy import deepcopy

import pytest

from a11y_audit.decision import fingerprint as fp


def _findings(count):
    return [
        {
            "id": index + 1,
            "public_id": f"A11Y-{index + 1}",
            "rule_id": "image-alt",
            "wcag_criterion": "1.1.1",
            "selector": f"img:nth-of-type({index + 1})",
            "url": f"https://example.test/page-{index}",
            "page_id": index + 1,
            "status": "OPEN",
            "dom_snippet": '<img src="/images/logo.svg" alt="">',
            "all_evidence": [{"id": "preface", "content": f"preface-{index}"}],
            "evidence": [
                {"id": "shared", "content": f"first wins {index}"},
                {"id": index + 10, "content": f"own {index}",
                 "metadata": {"values": [index, 99]}},
                {"evidence_type": "html", "content": "anonymous identical evidence"},
            ],
        }
        for index in range(count)
    ]


@pytest.mark.parametrize("count", (1, 12, 48))
def test_grouped_evidence_keeps_first_order_every_target_and_input_bytes(count):
    source = _findings(count)
    before = deepcopy(source)
    groups = fp.group_findings_by_root_cause(source)
    assert len(groups) == 1
    result = groups[0]
    evidence = result["all_evidence"]
    assert len(evidence) == count + 3
    assert [row.get("id") for row in evidence] == [
        "preface", "shared", 10, None, *range(11, count + 10),
    ]
    assert evidence[0]["content"] == "preface-0"
    assert evidence[1]["content"] == "first wins 0"
    assert result["occurrence_count"] == count
    assert result["page_count"] == count
    assert {row["page_url"] for row in result["occurrences"]} == {
        row["url"] for row in source
    }
    assert source == before
    evidence[2]["metadata"]["values"][0] = "changed output"
    assert source == before
    assert result["occurrences"][0]["evidence"][1]["metadata"]["values"][0] == 0


@pytest.mark.parametrize("count", (12, 48))
def test_union_work_scales_with_recorded_inputs_instead_of_growing_prefixes(monkeypatch, count):
    source = _findings(count)
    visited = 0
    original = fp._evidence_union

    def measured(*collections):
        nonlocal visited
        visited += sum(len(collection) for collection in collections)
        return original(*collections)

    monkeypatch.setattr(fp, "_evidence_union", measured)
    result = fp.group_findings_by_root_cause(source)
    assert len(result[0]["all_evidence"]) == count + 3
    recorded_inputs = sum(len(row["all_evidence"]) + len(row["evidence"]) for row in source)
    # Allows multiple bounded passes. No wall-clock or exact-call-count assertion.
    assert visited <= recorded_inputs * 4
