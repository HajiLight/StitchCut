"""Times over 100 hours, labels and every documented separator."""

from __future__ import annotations

from stitchcut.core.time_utils import parse_range_list


def test_parser_handles_over_100_hours_labels_and_all_documented_separators() -> None:
    """A pasted list may mix separators, labels on both sides, and EOF tokens."""
    ranges, warnings = parse_range_list(
        "\n".join(
            [
                "105:00:00,500\t105:00:01.750\tZażółć gęślą jaźń",
                "Część 2: O'Connor | 105:00:02 — 105:00:03.250",
                "105:00:04 DO DO KOŃCA Finał ze spacjami",
            ]
        ),
        total_duration=400_000.0,
    )
    assert warnings == []
    assert len(ranges) == 3
    assert ranges[0].start_seconds == 378_000.5
    assert ranges[0].end_seconds == 378_001.75
    assert ranges[1].label == "Część 2: O'Connor"
    assert ranges[2].is_to_end is True
    assert ranges[2].label == "Finał ze spacjami"
