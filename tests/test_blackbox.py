def test_blackbox_public_pages_and_assets(client):
    for route in ["/", "/applications", "/announcements", "/about", "/contact", "/login", "/register", "/forgot-password", "/health"]:
        resp = client.get(route)
        assert resp.status_code == 200, f"GET {route} failed with {resp.status_code}"

    for asset in [
        "/static/css/portal.css",
        "/static/css/admin.css",
        "/static/css/local.css",
        "/static/js/app.js",
        "/static/images/hero-bg.jpg",
        "/static/images/crest.svg",
    ]:
        res = client.get(asset)
        assert res.status_code == 200 and len(res.content) > 0, f"Asset {asset} failed"


def test_blackbox_bilingual_switch_en_and_kn(client):
    kn_redir = client.get("/set-lang/kn?next=/", follow_redirects=False)
    assert kn_redir.status_code == 303 and kn_redir.headers["location"] == "/"

    home_kn = client.get("/").text
    assert "ಶಿಕ್ಷಕರ ಸಹಕಾರ ಸಂಘ" in home_kn
    assert "ಸಾಲದ ಅರ್ಜಿಗಳು" in home_kn

    client.get("/set-lang/en?next=/", follow_redirects=False)
    home_en = client.get("/").text
    assert "Teacher's Co-operative Society" in home_en
    assert "Chikkanayakanahalli" in home_en


def test_blackbox_404_and_json_snapshot(client):
    assert client.get("/applications/999999").status_code == 404
    assert client.get("/announcements/999999").status_code == 404

    snap = client.get("/api/live-snapshot")
    assert snap.status_code == 200
    data = snap.json()
    assert set(["open_drives", "total_subs", "pending_subs", "open_inquiries"]).issubset(data.keys())
