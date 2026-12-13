"""Grace-period 'moved' interstitial for the old (Railway) origin."""

NEW_ORIGIN = "https://nextferry.example.workers.dev"


def test_pages_serve_app_when_not_configured(client, monkeypatch):
    monkeypatch.delenv("NEXTFERRY_MOVED_TO", raising=False)
    response = client.get("/")
    assert response.status_code == 200
    assert "has moved" not in response.text


def test_page_routes_show_interstitial(client, monkeypatch):
    monkeypatch.setenv("NEXTFERRY_MOVED_TO", NEW_ORIGIN)
    monkeypatch.delenv("NEXTFERRY_MOVED_UNTIL", raising=False)
    for path in ("/", "/map", "/drive-on"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "Next Ferry has moved" in response.text
        assert f'href="{NEW_ORIGIN}{path}"' in response.text
        # Reinstall + re-enable-alerts instructions for both platforms.
        assert "Add to Home Screen" in response.text
        assert "Install app" in response.text
        assert "turn its arrival alert back on" in response.text


def test_interstitial_preserves_deep_link_query(client, monkeypatch):
    monkeypatch.setenv("NEXTFERRY_MOVED_TO", NEW_ORIGIN)
    response = client.get("/?trip=3-7-1767225600")
    assert response.status_code == 200
    assert f'href="{NEW_ORIGIN}/?trip=3-7-1767225600"' in response.text


def test_page_routes_redirect_after_grace_period(client, monkeypatch):
    monkeypatch.setenv("NEXTFERRY_MOVED_TO", NEW_ORIGIN)
    monkeypatch.setenv("NEXTFERRY_MOVED_UNTIL", "2020-01-01")
    response = client.get("/map?trip=3-7-1767225600", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == f"{NEW_ORIGIN}/map?trip=3-7-1767225600"


def test_non_page_routes_unaffected(client, monkeypatch):
    monkeypatch.setenv("NEXTFERRY_MOVED_TO", NEW_ORIGIN)
    health = client.get("/health/ready")
    assert health.status_code in (204, 503)  # 503 without a collector snapshot
    assert "has moved" not in health.text
    assert client.get("/sw.js").status_code == 200
    assert client.get("/live/outlook.json").status_code == 503
