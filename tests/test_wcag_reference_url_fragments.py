"""Keep normative criterion links without retaining arbitrary URL fragments."""

from pathlib import Path

import pytest
import yaml

from a11y_audit import url_utils


def _inventory_sources():
    config = Path(__file__).resolve().parents[1] / "config"
    sources = []
    for name in ("wcag22_criteria.yaml", "wcag22_aaa_criteria.yaml"):
        sources.extend(row["source_url"] for row in yaml.safe_load(
            (config / name).read_text(encoding="utf-8"),
        )["criteria"])
    return sources


def test_all_recorded_wcag_references_keep_their_exact_criterion_anchor():
    for source in _inventory_sources():
        base, fragment = source.split("#", 1)
        assert url_utils.sanitize_url(source) == source
        assert url_utils.sanitize_url(f"{base}?token=private#{fragment}") == source


def test_normative_anchor_survives_text_and_html_attribute_redaction():
    source = "https://www.w3.org/TR/WCAG22/#use-of-color"
    private = "https://www.w3.org/TR/WCAG22/?token=private#use-of-color"
    assert url_utils.sanitize_text(f"Compare {private}") == f"Compare {source}"
    assert url_utils.sanitize_html_snippet(f'<a href="{private}">Criterion</a>') == (
        f'<a href="{source}">Criterion</a>'
    )


@pytest.mark.parametrize("url", [
    "http://www.w3.org/TR/WCAG22/#use-of-color",
    "https://w3.org/TR/WCAG22/#use-of-color",
    "https://www.w3.org.example.test/TR/WCAG22/#use-of-color",
    "https://www.w3.org@evil.example/TR/WCAG22/#use-of-color",
    "https://user:password@www.w3.org/TR/WCAG22/#use-of-color",
    "https://www.w3.org:443/TR/WCAG22/#use-of-color",
    "https://www.w3.org/TR/WCAG21/#use-of-color",
    "https://www.w3.org/TR/WCAG22/extra#use-of-color",
    "https://www.w3.org/TR/WCAG22/;private#use-of-color",
    "https://www.w3.org/TR/WCAG22/#unknown-criterion",
    "https://www.w3.org/TR/WCAG22/#token=private",
    "https://www.w3.org/TR/WCAG22/#use%2Dof%2Dcolor",
    "https://public.example/#use-of-color",
])
def test_untrusted_authorities_paths_and_unknown_fragments_are_removed(url):
    result = url_utils.sanitize_url(url)
    assert "#" not in result
    assert "password" not in result
    assert "private" not in result


@pytest.mark.parametrize("inventory", ["wcag22_criteria.yaml", "wcag22_aaa_criteria.yaml"])
@pytest.mark.parametrize("content", [
    None,
    "criteria: [",
    "criteria: []",
    "criteria: not-a-list",
    "criteria: [not-a-mapping]",
    "criteria: [{}]",
    "criteria: [{source_url: 'https://private.example/#use-of-color'}]",
    "criteria: [{source_url: 'https://www.w3.org/TR/WCAG22/?token=private#use-of-color'}]",
    "criteria: [{source_url: 'https://user@www.w3.org/TR/WCAG22/#use-of-color'}]",
    "criteria: [{source_url: 'https://www.w3.org:443/TR/WCAG22/#use-of-color'}]",
])
def test_unavailable_or_malformed_inventory_fails_closed(monkeypatch, inventory, content):
    original = Path.read_text

    def read_text(path, *args, **kwargs):
        if path.name == inventory:
            if content is None:
                raise FileNotFoundError(path)
            return content
        return original(path, *args, **kwargs)

    url_utils._wcag22_reference_fragments.cache_clear()
    try:
        with monkeypatch.context() as context:
            context.setattr(Path, "read_text", read_text)
            assert url_utils.sanitize_url(
                "https://www.w3.org/TR/WCAG22/#use-of-color",
            ) == "https://www.w3.org/TR/WCAG22/"
    finally:
        url_utils._wcag22_reference_fragments.cache_clear()


def test_inventory_is_cached_and_independent_of_working_directory(monkeypatch, tmp_path):
    original = Path.read_text
    reads = []

    def read_text(path, *args, **kwargs):
        if path.name in {"wcag22_criteria.yaml", "wcag22_aaa_criteria.yaml"}:
            reads.append(path.resolve())
        return original(path, *args, **kwargs)

    url_utils._wcag22_reference_fragments.cache_clear()
    try:
        with monkeypatch.context() as context:
            context.chdir(tmp_path)
            context.setattr(Path, "read_text", read_text)
            aa = "https://www.w3.org/TR/WCAG22/#use-of-color"
            aaa = "https://www.w3.org/TR/WCAG22/#contrast-enhanced"
            assert url_utils.sanitize_url(aa) == aa
            assert url_utils.sanitize_url(aaa) == aaa
            assert len(reads) == 2
            expected = Path(url_utils.__file__).resolve().parents[2] / "config"
            assert all(path.parent == expected for path in reads)
    finally:
        url_utils._wcag22_reference_fragments.cache_clear()
