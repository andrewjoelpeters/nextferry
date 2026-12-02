from contextlib import closing

from backend.database import get_connection, init_db
from backend.inbound_position import POSITION_SHADOW_VERSION
from scripts.score_position_eta_shadow import score
from tests.test_score_vessel_fill_shadow import BASE, A, B, archive, departure, iso, row


def test_position_score_uses_last_exact_issue_before_cutoff(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    scheduled = BASE + 1800
    cutoff = scheduled - 900
    prior = cutoff - 120
    original = dict(
        row(prior, scheduled, 10),
        departure=scheduled + 1200,
        position_eta_shadow=dict(
            version=POSITION_SHADOW_VERSION, departure=scheduled + 180
        ),
    )
    with closing(get_connection()) as db, db:
        archive(db, prior + 0.25, [original])
        archive(
            db, cutoff + 0.4, [dict(original, observed=cutoff, departure=scheduled)]
        )
        departure(db, scheduled, scheduled + 190.5)
        result = score(db, BASE, BASE + 2500)

    counts = result["total"]
    assert counts["issued"] == counts["scored"] == counts["scored_changed"] == 1
    assert counts["saved_over_10m_late"] == 1
    assert counts["candidate_over_10m_late"] == 0
    assert result["by_direction"]["12-8"] == counts


def test_position_score_keeps_unchanged_predictions_and_rejects_ambiguous_truth(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    with closing(get_connection()) as db, db:
        for offset, clock in ((1800, True), (2700, True), (3600, False)):
            scheduled = BASE + offset
            issue = scheduled - 960
            estimate = dict(row(issue, scheduled, 20), departure=scheduled + 600)
            archive(db, issue + 0.5, [estimate], record_clock=clock)
            departure(db, scheduled, scheduled + 0.5)
            if offset == 2700:
                db.execute(
                    """INSERT INTO sailing_events (
                        vessel_id, vessel_name, departing_terminal_id, arriving_terminal_id,
                        scheduled_departure, actual_departure, delay_minutes, day_of_week, hour_of_day
                    ) VALUES (2, 'Relief', ?, ?, ?, ?, 0, 0, 0)""",
                    (A, B, iso(scheduled), iso(scheduled + 0.75)),
                )
        report = score(db, BASE, BASE + 4000)
    counts = report["total"]
    assert counts["slots"] == 3
    assert counts["issued"] == 2
    assert counts["scored"] == counts["unresolved_departure"] == 1
    assert counts["no_exact_generation_clock"] == 1
    assert (
        counts["scored_changed"]
        == counts["saved_over_10m_late"]
        == counts["candidate_over_10m_late"]
        == 0
    )


def test_disagreement_score_joins_precise_private_issue_and_baseline(
    tmp_path, monkeypatch
):
    from backend.drive_on import save_replay
    from backend.position_disagreement_shadow import ARTIFACT, VERSION

    monkeypatch.setattr("backend.database.get_db_path", lambda: tmp_path / "ferry.db")
    init_db()
    scheduled = BASE + 1800
    issue = scheduled - 960
    archived = dict(row(issue, scheduled, 20), departure=scheduled + 1700)
    candidate = {
        key: archived[key] for key in ("origin", "destination", "scheduled", "vessel")
    }
    candidate.update(
        baseline=archived["departure"], departure=scheduled, reported_at=issue - 3
    )
    with closing(get_connection()) as db, db:
        archive(db, issue + 0.25, [archived])
        departure(db, scheduled, scheduled + 150)
        save_replay(
            db,
            ARTIFACT,
            issue,
            dict(
                generated=issue + 0.1,
                receipt=issue - 1,
                version=VERSION,
                candidates=[candidate],
            ),
        )
        unjoined = score(db, BASE, BASE + 2500, disagreement=True)["total"]
        assert unjoined["no_shadow_issue"] == 1
        assert unjoined.get("scored", 0) == 0
        save_replay(
            db,
            ARTIFACT,
            issue,
            dict(
                generated=issue + 0.25,
                receipt=issue + 1,
                version=VERSION,
                candidates=[],
            ),
        )
        assert (
            score(db, BASE, BASE + 2500, disagreement=True)["total"]["no_shadow_issue"]
            == 1
        )
        for proposals in (
            [],
            [dict(candidate, reported_at=issue)],
            [candidate, candidate],
            [dict(candidate, baseline=123)],
            [candidate],
        ):
            save_replay(
                db,
                ARTIFACT,
                issue,
                dict(
                    generated=issue + 0.25,
                    receipt=issue - 1,
                    version=VERSION,
                    candidates=proposals,
                ),
            )
            counts = score(db, BASE, BASE + 2500, disagreement=True)["total"]
            if not proposals:
                assert counts["shadow_issues"] == counts["scored"] == 1
                assert counts["scored_changed"] == 0
            elif proposals == [candidate]:
                assert counts["shadow_issues"] == counts["scored_changed"] == 1
                assert counts["saved_over_10m_late"] == 1
                assert counts["candidate_over_10m_late"] == 0
            else:
                assert counts["invalid_shadow"] == 1
                assert counts.get("scored", 0) == 0
