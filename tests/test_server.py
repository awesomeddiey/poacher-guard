import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from app.config import load_config
from app.server import create_app


def client(tmp_path):
    cfg = load_config()
    cfg["storage"]["db_path"] = str(tmp_path / "e.db")
    cfg["storage"]["snapshot_dir"] = str(tmp_path / "snaps")
    return TestClient(create_app(cfg, start_workers=False))


def test_flame_endpoint_creates_fire_event(tmp_path):
    with client(tmp_path) as c:
        assert c.post("/api/sensors/flame", json={"node": "SIM8008", "fire": False, "raw": 900}).json()["alert"] is False
        assert c.post("/api/sensors/flame", json={"node": "SIM8008", "fire": True, "raw": 80}).json()["alert"] is True
        evs = c.get("/api/events").json()
        assert evs[0]["type"] == "fire"
        st = c.get("/api/status").json()
        assert st["nodes"][0]["fire"] is True


def test_simulate_and_ack_and_ws(tmp_path):
    with client(tmp_path) as c:
        assert c.post("/api/simulate/poacher").json()["alert"]
        assert c.post("/api/simulate/gunshot").json()["alert"]
        evs = c.get("/api/events").json()
        assert {e["type"] for e in evs} == {"poacher", "gunshot"}
        assert c.post(f"/api/events/{evs[0]['id']}/ack").json()["ok"]
        with c.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["kind"] == "hello" and len(hello["events"]) == 2
            c.post("/api/simulate/fire")
            assert ws.receive_json()["kind"] in ("nodes", "event")


def test_ranger_simulation(tmp_path):
    with client(tmp_path) as c:
        c.post("/api/simulate/ranger")
        assert c.get("/api/events").json()[0]["type"] == "ranger"
        assert any(r["present"] for r in c.get("/api/status").json()["rangers"])


def test_dashboard_served(tmp_path):
    with client(tmp_path) as c:
        assert c.get("/api/status").status_code == 200


def test_node_heartbeat_shows_telemetry_and_activity(tmp_path):
    with client(tmp_path) as c:
        r = c.post("/api/nodes/heartbeat", json={"node": "NODE-02", "battery": 81, "rssi": -70,
                                                 "seeing": ["person 0.9"]})
        assert r.json()["ok"]
        st = c.get("/api/status").json()
        n = next(x for x in st["nodes"] if x["id"] == "NODE-02")
        assert n["online"] and n["telemetry"]["battery"] == 81 and n["kind"] == "camera"
        c.post("/api/simulate/poacher")
        assert sum(c.get("/api/status").json()["activity_24h"]) == 1
        assert c.get("/api/status").json()["system"]["uptime_s"] >= 0


def test_sms_feed_for_gsm_node(tmp_path):
    with client(tmp_path) as c:
        start = int(c.get("/api/sms").text.split()[0])            # node boots: only the newest id
        c.post("/api/simulate/poacher"); c.post("/api/simulate/fire")
        lines = c.get(f"/api/sms?after={start}").text.strip().split("\n")
        assert int(lines[0]) > start and len(lines) == 2          # fire is texted by the node itself, not here
        _id, typ, text = lines[1].split("\t")
        assert typ == "poacher" and text.startswith("To Mr Clayton from Mr Ncube: THREAT: POACHER ALERT")
        assert len(text) <= 160 and text.isascii() and "maps.google.com" in text
        assert c.get(f"/api/sms?after={lines[0]}").text.strip() == lines[0]   # nothing new


def test_sms_text_names_the_node(tmp_path):
    with client(tmp_path) as c:
        start = int(c.get("/api/sms").text.split()[0])
        c.post("/api/simulate/poacher")
        text = c.get(f"/api/sms?after={start}&node=SIM8008").text.strip().split("\n")[1].split("\t")[2]
        assert text.startswith("To Mr Clayton from Mr Ncube: THREAT: POACHER ALERT") and "| NODE: SIM8008 |" in text and len(text) <= 160


def test_log_exports_to_excel(tmp_path):
    import io
    import re
    import time
    import zipfile

    def sheet_rows(content):
        xml = zipfile.ZipFile(io.BytesIO(content)).read("xl/worksheets/sheet1.xml").decode()
        return [re.findall(r"<t[^>]*>([^<]*)</t>|<v>([^<]*)</v>", row) for row in re.findall(r"<row .*?</row>", xml)]

    with client(tmp_path) as c:
        c.post("/api/sensors/flame", json={"node": "SIM8008", "fire": True, "raw": 80})
        r = c.get("/api/events/export.xlsx?name=all")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        rows = sheet_rows(r.content)
        assert [a or b for a, b in rows[0]][:6] == ["ID", "Date", "Time", "Type", "Severity", "Alert"]
        assert len(rows) == 2 and "fire" in [a for a, _ in rows[1]]
        # one day only: a day with no events gives just the header row
        r = c.get(f"/api/events/export.xlsx?since={time.time() - 3 * 86400}&until={time.time() - 2 * 86400}&name=2026-01-01")
        assert len(sheet_rows(r.content)) == 1
