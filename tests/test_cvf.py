import pytest

from paperdata.pipeline.acquire.cvf import apply_accepted_list, parse_index, program_metadata
from paperdata.pipeline.acquire.http import FetchError


def test_cvf_preserves_main_paper_metadata():
    index = """
      <dt class="ptitle"><br><a href="/content/CVPR2024/html/Example_paperOriginal.html">Learning &amp; Vision</a></dt>
      <dd><input type="hidden" name="query_author" value="Anne O&#39;Brien">
      <input type="hidden" name="query_author" value="李明"></dd>
      <dd><a href="/content/CVPR2024/papers/Example_paperOriginal.pdf">pdf</a>
      <a href="/content/CVPR2024/supplemental/Example.pdf">supp</a></dd>
    """
    (record,) = parse_index(index, "cvpr", 2024)
    assert record["id"] == "cvpr-2024-Example_paperOriginal"
    assert record["title"] == "Learning & Vision"
    assert record["authors"] == ["Anne O'Brien", "李明"]
    assert record["track"] == "Main"
    assert (
        record["pdf_url"]
        == "https://openaccess.thecvf.com/content/CVPR2024/papers/Example_paperOriginal.pdf"
    )
    assert record["abstract"] is None


def test_cvf_rejects_incomplete_proceedings_entry():
    with pytest.raises(FetchError, match="incomplete paper entry"):
        parse_index('<dt class="ptitle">unfinished', "iccv", 2025)


def test_cvf_uses_explicit_presentation_and_keeps_the_highest_rank():
    record = {
        "id": "test",
        "title": "Learning and Vision",
        "presentation": None,
        "url": "https://example.org/paper",
        "pdf_url": "https://example.org/pdf",
    }
    event = {
        "name": "Learning and Vision",
        "eventtype": "Poster",
        "decision": "Accept: Oral",
        "sourceurl": "https://openreview.net/group?id=thecvf.com/CVPR/2025/Conference",
    }
    program_metadata([event], [record], "cvpr", 2025)
    apply_accepted_list(
        """<tr><td><strong>Learning and Vision</strong><img title="Highlight"></td>
                        <td class="elc-where">Poster Location: A</td></tr>""",
        [record],
    )
    assert record["presentation"] == "Oral"
