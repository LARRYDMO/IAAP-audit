"""Root causes retain measured nodes, independent lifecycle and complete evidence."""

import json

import pytest

from a11y_audit.checks._common import persist_result, persist_scan_result
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.fingerprint import (
    group_findings_by_root_cause,
    merge_same_element_duplicates,
    share_root_cause,
)
from a11y_audit.decision.lifecycle import get_finding_history, transition_finding
from a11y_audit.decision.occurrences import (
    get_finding_redirect,
    load_finding_occurrence_data,
    transfer_finding_occurrences,
)
from a11y_audit.report.integrity import finalize_findings


def _item(identifier, selector, url="https://example.test/", **changes):
    return {
        "id": identifier,
        "public_id": f"A11Y-{identifier}",
        "rule_id": "image-alt",
        "selector": selector,
        "url": url,
        "wcag_criterion": "1.1.1",
        "status": "OPEN",
        "dom_snippet": '<img src="/images/logo.svg" alt="">',
        "occurrence_count": 1,
        "evidence": [{"id": identifier, "evidence_type": "html", "content": selector}],
        **changes,
    }


def test_criterion_does_not_imply_shared_fix_mechanism():
    assert not share_root_cause("link-name", "link-distinguishable", "2.4.4", "2.4.4")
    assert not share_root_cause("keyboard-reachable", "keyboard-trap", "2.1.1", "2.1.1")
    assert not share_root_cause("label", "label-in-name", "3.3.2", "3.3.2")


def test_distinct_nodes_survive_same_page_duplicate_merging_and_grouping():
    findings = [_item(1, "img:nth-of-type(1)"), _item(2, "img:nth-of-type(2)")]
    assert len(merge_same_element_duplicates(findings)) == 2
    grouped = group_findings_by_root_cause(findings)
    assert len(grouped) == 1
    assert grouped[0]["occurrence_count"] == 2
    assert grouped[0]["affected_selectors"] == ["img:nth-of-type(1)", "img:nth-of-type(2)"]
    assert len(grouped[0]["all_evidence"]) == 2
    assert findings[0].get("occurrences") is None  # No mutation of source observations.


def test_asset_basename_and_shared_criterion_cannot_merge_unrelated_repairs():
    findings = [
        _item(1, "img.logo", dom_snippet='<img src="/first/logo.svg">'),
        _item(2, "img.logo", dom_snippet='<img src="/second/logo.svg">'),
        _item(3, "img.logo", root_cause_mechanism="poor_image_alt"),
    ]
    assert len(group_findings_by_root_cause(findings)) == 3


def test_different_lifecycle_states_do_not_merge():
    findings = [_item(1, "#logo"), _item(2, "#logo", finding_status="CONFIRMED")]
    assert len(merge_same_element_duplicates(findings)) == 2
    assert len(group_findings_by_root_cause(findings)) == 2


def test_radio_values_keep_distinct_roots_source_ids_and_observations() -> None:
    """Equal group names cannot move the second input's checks onto the first."""
    inputs = []
    for index, value in enumerate(("1", "2", "3", "4", "5", "6", "mr", "mrs"), 1):
        name = "res" if index <= 6 else "t"
        selector = f'input[value="{value}"]'
        inputs.append(_item(
            index, selector, rule_id="label", wcag_criterion="1.3.1",
            dom_snippet=f'<input type="radio" name="{name}" value="{value}">',
            occurrences=[
                {"page_id": 4, "selector": selector, "page_url": "https://example.test/",
                 "check_result_id": index + offset, "detail": {"selector_match_count": 1},
                 "evidence": [{"id": index + offset}]}
                for offset in (766, 777)
            ],
        ))
    merged = merge_same_element_duplicates(inputs)
    assert len(merged) == len(inputs)
    roots = finalize_findings(group_findings_by_root_cause(merged), [], None)
    assert len({root["root_cause_id"] for root in roots}) == len(inputs)
    for index, (root, original) in enumerate(zip(roots, inputs, strict=True), 1):
        assert root["source_finding_ids"] == [original["public_id"]]
        assert root["selector"] == original["selector"]
        assert root["occurrence_count"] == 1
        occurrence = root["occurrences"][0]
        assert {o["check_result_id"] for o in occurrence["observations"]} == {
            index + 766, index + 777,
        }
        assert {e["id"] for e in occurrence["evidence"]} == {index + 766, index + 777}
        assert "related_finding_ids" not in original


@pytest.mark.parametrize("snippet", [
    '<input name="res">',
    '<input data-id="shared">',
    '<input title=" id=shared ">',
    '<input id="shared" id="ambiguous">',
    '<select name="res"><option id="shared">Choice</option></select>',
])
def test_only_the_target_own_id_can_link_different_locators(snippet: str) -> None:
    """Neither a shared name nor an ID on another element proves a common target."""
    rows = [_item(index, f"#option-{index}", rule_id="label", dom_snippet=snippet)
            for index in (1, 2)]
    assert len(merge_same_element_duplicates(rows)) == 2


def test_name_only_locator_retains_ambiguous_occurrences() -> None:
    rows = [
        _item(i, 'input[name="res"]', rule_id="label",
              dom_snippet=f'<input name="res" value="{i}">')
        for i in (1, 2)
    ]
    merged = merge_same_element_duplicates(rows)
    assert len(merged) == 2
    grouped = group_findings_by_root_cause(merged)
    assert len(grouped) == 1 and grouped[0]["occurrence_count"] == 2
    assert grouped[0]["related_finding_ids"] == ["A11Y-1", "A11Y-2"]


def test_same_id_and_cross_page_merges_preserve_every_member_once() -> None:
    snippet = '<select name="service" id="services"></select>'
    first = _item(
        1, "#services", rule_id="form-field-no-name", dom_snippet=snippet,
        related_finding_ids=["A11Y-1", "A11Y-earlier"],
    )
    second = _item(
        2, "select#services", rule_id="select-name", dom_snippet=snippet,
        source_finding_ids=["A11Y-2", "A11Y-imported"],
    )
    third = _item(
        3, "select#services", url="https://example.test/another",
        rule_id="select-name", dom_snippet=snippet,
    )
    merged = merge_same_element_duplicates([first, second, third])
    assert len(merged) == 2 and merged[0]["rule_id"] == "select-name"
    expected = ["A11Y-1", "A11Y-earlier", "A11Y-2", "A11Y-imported"]
    assert merged[0]["related_finding_ids"] == expected
    assert {e["id"] for e in merged[0]["evidence"]} == {1, 2}
    grouped = group_findings_by_root_cause(merged)
    assert len(grouped) == 1 and grouped[0]["page_count"] == 2
    assert grouped[0]["related_finding_ids"] == [*expected, "A11Y-3"]
    final = finalize_findings(grouped, [], None)
    assert final[0]["source_finding_ids"] == [*expected, "A11Y-3"]
    assert {e["id"] for e in final[0]["all_evidence"]} == {1, 2, 3}


def test_same_control_image_and_button_share_one_mechanism_but_keep_all_evidence():
    image = _item(
        1,
        "#menu img",
        root_cause_selector="#menu",
        root_cause_mechanism="missing_control_name",
        evidence=[{"evidence_type": "html", "content": "image evidence without ID"}],
    )
    button = _item(
        2,
        "#menu",
        rule_id="button-name",
        root_cause_selector="#menu",
        root_cause_mechanism="missing_control_name",
        dom_snippet='<button id="menu"><img></button>',
        evidence=[{"evidence_type": "html", "content": "button evidence without ID"}],
    )
    grouped = group_findings_by_root_cause(merge_same_element_duplicates([image, button]))
    assert len(grouped) == 1
    assert grouped[0]["occurrence_count"] == 1
    assert len(grouped[0]["all_evidence"]) == 2
    occurrence = grouped[0]["occurrences"][0]
    assert occurrence["selectors"] == ["#menu", "#menu img"] or set(
        selector
        for observation in occurrence["observations"]
        for selector in observation.get("selectors", [])
    ) == {"#menu", "#menu img"}


def test_persisted_repeated_findings_keep_exact_html_check_and_evidence(tmp_path):
    conn = init_db(tmp_path / "occurrences.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test/")
    results = []
    for index in (1, 2):
        selector = f"img:nth-of-type({index})"
        results.append(
            persist_result(
                conn,
                page,
                rule_id="image-alt",
                result="FAIL",
                selector=selector,
                criterion="1.1.1",
                dom_snippet=f'<img src="/same.svg" data-observed="{index}">',
                detail={
                    "title": "Missing image alt",
                    "html": f'<img data-observed="{index}">',
                    "root_cause_mechanism": "missing_image_alt",
                },
            )
        )
    assert results[0]["finding_id"] == results[1]["finding_id"]
    data = load_finding_occurrence_data(conn, results[0]["finding_id"])
    assert len(data["occurrences"]) == 2
    assert {entry["selector"] for entry in data["occurrences"]} == {
        "img:nth-of-type(1)",
        "img:nth-of-type(2)",
    }
    assert {entry["html"] for entry in data["occurrences"]} == {
        '<img src="/same.svg" data-observed="1">',
        '<img src="/same.svg" data-observed="2">',
    }
    assert all(len(entry["evidence"]) == 1 for entry in data["occurrences"])
    assert {entry["check_result_id"] for entry in data["occurrences"]} == {
        entry["check_result_id"] for entry in results
    }
    assert conn.execute("SELECT occurrence_count FROM findings").fetchone()[0] == 2
    conn.close()


def test_template_coverage_is_not_counted_as_observed_defects(tmp_path):
    conn = init_db(tmp_path / "templates.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test/")
    conn.execute("UPDATE pages SET template_id = 'shared' WHERE id = ?", (page,))
    conn.execute(
        "INSERT INTO template_clusters (scan_id, template_id, cluster_size, sampled_count, urls) "
        "VALUES (?, 'shared', 3, 1, ?)",
        (
            scan,
            json.dumps(
                [
                    "https://example.test/",
                    "https://example.test/uninspected",
                    "https://example.test/other",
                ]
            ),
        ),
    )
    persist_result(
        conn,
        page,
        rule_id="link-name",
        result="FAIL",
        selector="#link",
        detail={"title": "No name"},
    )
    row = conn.execute("SELECT occurrence_count, affected_urls FROM findings").fetchone()
    assert row["occurrence_count"] == 1
    assert json.loads(row["affected_urls"]) == ["https://example.test/"]
    conn.close()


def test_cross_page_occurrences_have_their_own_page_evidence(tmp_path):
    conn = init_db(tmp_path / "cross-page.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    urls = ["https://example.test/a", "https://example.test/b"]
    for url in urls:
        repo.create_page(conn, scan, url)
    result = persist_scan_result(
        conn,
        scan,
        rule_id="consistent-navigation",
        result="FAIL",
        criterion="3.2.3",
        detail={
            "title": "Inconsistent navigation",
            "affected_pages": urls,
            "page_items": [{"url": url, "title": url[-1]} for url in urls],
        },
    )
    data = load_finding_occurrence_data(conn, result["finding_id"])
    assert len(data["occurrences"]) == 2
    for occurrence in data["occurrences"]:
        assert len(occurrence["evidence"]) == 1
        assert json.loads(occurrence["evidence"][0]["content"])["url"] == occurrence["page_url"]
    conn.close()


def test_observed_query_distinct_host_pages_keep_identity_after_url_redaction(tmp_path):
    conn = init_db(tmp_path / "shared-pdf.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    results = []
    page_ids = []
    for index in range(16):
        page_id = repo.create_page(conn, scan, f"https://example.test/policy-viewer?id={index}")
        page_ids.append(page_id)
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id="pdf-tagged",
                result="FAIL",
                selector="document:root",
                criterion="1.3.1",
                detail={"title": "Untagged PDF", "document_resource_key": "one-pdf"},
            )
        )
    finding_id = results[0]["finding_id"]
    assert {entry["finding_id"] for entry in results} == {finding_id}
    stored = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    assert stored["occurrence_count"] == 16
    assert json.loads(stored["affected_urls"]) == ["/policy-viewer"]
    data = load_finding_occurrence_data(conn, finding_id)
    grouped = group_findings_by_root_cause(
        [{**dict(stored), "url": "https://example.test/policy-viewer", **data}]
    )[0]
    assert grouped["occurrence_count"] == grouped["page_count"] == 16
    assert grouped["unique_display_url_count"] == 1
    assert {entry["page_id"] for entry in grouped["occurrences"]} == set(page_ids)
    assert all(len(entry["evidence"]) == 1 for entry in grouped["occurrences"])
    conn.close()


def test_current_scan_consolidation_retains_original_proof_history_and_redirect(tmp_path):
    conn = init_db(tmp_path / "transfer.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test/")
    check = repo.add_check_result(conn, page, "pdf-tagged", "FAIL")
    source = repo.add_finding(conn, "original", "Original PDF issue", check_result_id=check)
    target = repo.add_finding(conn, "grouped", "Grouped PDF issue", check_result_id=check)
    evidence = repo.add_evidence(
        conn, "unknown_legacy_proof", finding_id=source, content="Original proof"
    )
    original_history_id = get_finding_history(conn, source)[0]["id"]
    result = transfer_finding_occurrences(conn, [source], target)
    assert result["moved_occurrences"] == result["moved_evidence"] == 1
    conn.execute("DELETE FROM findings WHERE id = ?", (source,))
    conn.commit()
    assert (
        conn.execute("SELECT finding_id FROM evidence WHERE id = ?", (evidence,)).fetchone()[0]
        == target
    )
    history = get_finding_history(conn, target)
    assert len(history) == 3
    snapshot = json.loads(history[-1]["previous_state"])
    assert snapshot["source_finding"]["id"] == source
    assert snapshot["source_history_ids"]["finding_lifecycle_events"] == [original_history_id]
    assert get_finding_redirect(conn, source)["canonical_finding_id"] == target
    with pytest.raises(ValueError, match=f"use finding ID {target}"):
        transition_finding(
            conn, source, finding_status="CONFIRMED", actor="auditor", reason="Old ID"
        )
    assert (
        conn.execute("SELECT finding_status FROM findings WHERE id = ?", (target,)).fetchone()[0]
        == "OPEN"
    )
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_generic_selector_keeps_each_observed_element_and_its_evidence(tmp_path):
    conn = init_db(tmp_path / "generic-elements.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test/")
    results = [
        persist_result(
            conn,
            page,
            rule_id="target-size",
            result="FAIL",
            criterion="2.5.8",
            selector="button.small-target",
            detail={"title": "Target too small", "observed_index": index},
        )
        for index in range(3)
    ]
    finding_id = results[0]["finding_id"]
    row = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    grouped = group_findings_by_root_cause(
        [
            {
                **dict(row),
                "url": "https://example.test/",
                **load_finding_occurrence_data(conn, finding_id),
            }
        ]
    )[0]
    assert row["occurrence_count"] == grouped["occurrence_count"] == 3
    assert len(grouped["all_evidence"]) == 3
    assert {item["check_result_id"] for item in grouped["occurrences"]} == {
        result["check_result_id"] for result in results
    }
    assert all(len(item["evidence"]) == 1 for item in grouped["occurrences"])
    conn.close()


def test_consolidation_refuses_different_states_and_historical_scans(tmp_path):
    conn = init_db(tmp_path / "guard.db")
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test/")
    check = repo.add_check_result(conn, page, "pdf-tagged", "FAIL")
    source = repo.add_finding(conn, "original", "Original", check_result_id=check)
    target = repo.add_finding(conn, "grouped", "Grouped", check_result_id=check)
    transition_finding(
        conn, source, finding_status="CONFIRMED", actor="auditor", reason="Confirmed"
    )
    with pytest.raises(ValueError, match="lifecycle"):
        transfer_finding_occurrences(conn, [source], target)
    assert len(get_finding_history(conn, source)) == 2
    repo.create_scan(conn, ["https://other.test"], {}, "unused")
    with pytest.raises(ValueError, match="current-scan"):
        transfer_finding_occurrences(conn, [source], target)
    conn.close()
