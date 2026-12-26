"""Role guidance communicates structure, never document-controlled values."""

from scisvc.translation.roles import marker_guidance


def test_role_hints_come_only_from_closed_categories():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "2024",
                "[[V2]]": "9.47%",
                "[[V3]]": "80/20",
                "[[V4]]": "untrusted paragraph",
                "not a marker": "2023",
            }
        ]
    )
    assert all(t in guide for t in ("[[V1]]", "[[V2]]", "[[V3]]", "year", "ratio", "rate"))
    for value in ("2024", "9.47", "80/20", "[[V4]]", "untrusted", "not a marker", "2023"):
        assert value not in guide


def test_style_transitions_bind_only_the_connected_markers_in_a_row():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "<style id='1'>",
                "[[V2]]": "plain",
                "[[V3]]": "</style>{v28}<style id='12'>",
                "[[V4]]": "</style>{v31}<style id='13'>:</style>",
            },
            {"[[V5]]": "<b>", "[[V6]]": "</b>", "[[V7]]": "<i>italic</i>"},
        ]
    )
    assert "exact order" in guide
    assert "[[V1]] [[V4]] / [[V5]] [[V6]]" in guide
    assert "inline expressions" in guide and "[[V3]]" in guide
    for value in ("[[V2]]", "[[V7]]", "plain", "italic", "<style", "v28", "v31"):
        assert value not in guide
    assert marker_guidance([{"[[V1]]": "<b>confidential</b>"}]) == ""


def test_measurement_hint_keeps_style_order_without_revealing_the_numbers():
    guide = marker_guidance(
        [
            {
                "[[V1]]": "<style id='7'>",
                "[[V2]]": "0.981 (</style>{v17}<style id='18'>.3%)",
                "[[V3]]": "</style>",
            }
        ]
    )
    assert "measured results" in guide
    assert "[[V1]] [[V2]] [[V3]]" in guide
    for value in ("0.981", "v17", ".3%", "style"):
        assert value not in guide
