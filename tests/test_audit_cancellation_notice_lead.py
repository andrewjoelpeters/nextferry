import hashlib
import json
from datetime import datetime

import pytest

from backend.service_post_history import POST_PREFIX
from scripts.audit_cancellation_notice_lead import audit, reviewed_slots


def test_review_uses_first_indexed_post_for_exact_slot_and_rejects_changed_revision(
    tmp_path,
):
    stamp = "2025-12-01T16:00:00-08:00"
    posts, manifest = [], []
    text = "Sea/BI - Cancellation for the 4 p.m. Bainbridge sailing"
    for name, indexed in (
        ("first", "2025-12-01T23:00:00.123Z"),
        ("later", "2025-12-01T23:05:00.123Z"),
    ):
        uri = POST_PREFIX + name
        posts.append(
            dict(
                uri=uri,
                cid=name,
                indexedAt=indexed,
                record=dict(text=text, createdAt=indexed),
            )
        )
        manifest.append(
            dict(
                uri=uri,
                cid=name,
                indexed_at=indexed,
                text_sha256=hashlib.sha256(text.encode()).hexdigest(),
                slots=[[3, 7, stamp]],
            )
        )
    path = tmp_path / "posts.jsonl"
    path.write_text("\n".join(json.dumps(post) for post in reversed(posts)))
    reviewed, coverage = reviewed_slots(manifest, [path])
    assert len(reviewed) == 1 and next(iter(reviewed.values()))[1].endswith("/first")
    assert coverage == {"cancellation_topic_posts": 2, "reviewed_exact_posts": 2}

    manifest[0]["slots"][0][2] = "2025-12-02T16:00:00-08:00"
    with pytest.raises(ValueError, match="outside the post's Pacific date"):
        reviewed_slots(manifest, [path])
    manifest[0]["slots"][0][2] = stamp

    revision_path = tmp_path / "revision.jsonl"
    revision_path.write_text(
        json.dumps({**posts[0], "indexedAt": "2025-12-01T23:00:00.124Z"})
    )
    with pytest.raises(ValueError, match="Reviewed post changed"):
        reviewed_slots(manifest, [path, revision_path])

    revision_path.write_text(
        json.dumps({**posts[0], "record": {"text": "Sea/BI - Service restored"}})
    )
    for files in ([path, revision_path], [revision_path, path]):
        with pytest.raises(ValueError, match="Reviewed post changed"):
            reviewed_slots(manifest, files)


def test_audit_keeps_cutoff_reading_independent_of_later_departure_record():
    scheduled = datetime.fromisoformat("2025-12-01T16:00:00-08:00").timestamp()
    slot = (3, 7, scheduled)
    cutoff = scheduled - 900
    fleet = {
        cutoff - 10: {"Wenatchee": (cutoff - 10, True, *slot, None, None)},
        cutoff + 1: {"Tacoma": (cutoff + 1, True, *slot, None, None)},
    }
    archive = (
        {slot},
        fleet,
        sorted(fleet),
        {},
        [],
        {slot: {("Wenatchee", scheduled + 60)}},
    )
    result = audit({slot: (int(cutoff * 1000), "official")}, archive, archive)
    assert result["totals"]["announced_at_least_15m_before"] == 1
    assert result["totals"]["announced_and_unique_assignment_at_15m"] == 1
    assert result["slots"][0]["recorded_vessel"] == "Wenatchee"
    assert result["slots"][0]["archive_outcome"] == "recorded_after_notice"
    after_cutoff = audit({slot: (int(cutoff * 1000) + 1, "official")}, archive, archive)
    assert after_cutoff["totals"]["announced_at_least_15m_before"] == 0
    assert after_cutoff["slots"][0]["assignments_at_15m_if_timely"] is None

    archive[-1][slot] = {("", scheduled + 60)}
    anonymous = audit({slot: (int(cutoff * 1000), "official")}, archive, archive)
    assert anonymous["slots"][0]["archive_outcome"] == "missing_or_ambiguous"
    assert anonymous["slots"][0]["recorded_departure"] is None


def test_cutoff_does_not_turn_an_unknown_competing_assignment_into_a_unique_one():
    from scripts.audit_cancellation_notice_lead import evidence_at

    slot = (3, 7, 3000)
    space = {900: {slot: {"Wenatchee", ""}}}
    assert evidence_at(slot, 900, {}, [], space, [900]) is None
    assert evidence_at(slot, 1600, {}, [], space, [900]) == 0
