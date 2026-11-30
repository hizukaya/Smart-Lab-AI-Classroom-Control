"""Automated unit and integration tests for Smart Lab Control & AI Guard."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.protocol import (
    DEFAULT_LAB_KEY,
    MSG_HELLO,
    MSG_TELEMETRY,
    format_bytes_rate,
    pack_binary_frame,
    unpack_binary_frame,
)
from common.win_capture import capture_screen_jpeg, extract_frame_signature, image_bytes_to_tk_png
from common.win_control import _normalize_domain, compute_internet_block_ranges
from common.win_netmon import BandwidthTracker, get_active_connections
import teacher.ai_detector as ai_mod
from teacher.ai_detector import AIViolationDetector
import teacher.server as teacher_server_mod
from teacher.server import TeacherServer


class CoreModulesTests(unittest.TestCase):
    def test_binary_frame_roundtrip(self) -> None:
        raw = pack_binary_frame(1, "pc-01", b"\xff\xd8hello\xff\xd9")
        ftype, cid, payload = unpack_binary_frame(raw)
        self.assertEqual(ftype, 1)
        self.assertEqual(cid, "pc-01")
        self.assertEqual(payload, b"\xff\xd8hello\xff\xd9")

    def test_format_bytes_rate(self) -> None:
        self.assertEqual(format_bytes_rate(512), "512 B/s")
        self.assertEqual(format_bytes_rate(2048), "2.0 KB/s")
        self.assertEqual(format_bytes_rate(2 * 1024 * 1024), "2.00 MB/s")

    def test_screen_capture_and_visual_signature(self) -> None:
        jpg, w, h = capture_screen_jpeg(max_width=400, quality=60)
        self.assertGreater(w, 0)
        self.assertGreater(h, 0)
        self.assertTrue(jpg.startswith(b"\xff\xd8"))
        png = image_bytes_to_tk_png(jpg, 320, 180)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        sig = extract_frame_signature(jpg)
        self.assertGreater(len(sig["pixels"]), 0)

    def test_netmon_bandwidth_and_connections(self) -> None:
        bt = BandwidthTracker()
        s1 = bt.sample()
        time.sleep(0.1)
        s2 = bt.sample()
        self.assertIn("interfaces", s1)
        self.assertGreaterEqual(s2["down_bps"], 0.0)
        self.assertGreaterEqual(s2["up_bps"], 0.0)
        conns = get_active_connections(resolve_dns=False, limit=50)
        self.assertIn("connections", conns)
        self.assertIn("process_summary", conns)

    def test_firewall_ranges_and_domain_normalization(self) -> None:
        ranges = compute_internet_block_ranges("192.168.1.10")
        self.assertNotIn("192.168.1.10/32", ranges.split(","))
        self.assertEqual(_normalize_domain("https://www.YouTube.com/watch?v=1"), "www.youtube.com")
        self.assertEqual(_normalize_domain("tiktok.com"), "tiktok.com")
        self.assertEqual(_normalize_domain("invalid domain!!"), "")

    def test_kill_process_immune_guard(self) -> None:
        from common.win_control import kill_process
        ok, msg = kill_process(name="explorer.exe")
        self.assertFalse(ok)
        self.assertIn("ไม่อนุญาต", msg)

    def test_ai_violation_detector(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="labctrl_ai_"))
        try:
            ai_mod.EVIDENCE_DIR = tmp / "evidence"
            ai_mod.AI_CONFIG_FILE = tmp / "ai_config.json"
            detector = AIViolationDetector()

            # Normal coding window -> no incident
            inc_ok = detector.evaluate_telemetry(
                "pc-01", "PC-01", "Visual Studio Code - main.py", 1200.0, 200.0, ["Code.exe"], b""
            )
            self.assertIsNone(inc_ok)
            self.assertEqual(detector.get_student_ai_status("pc-01")["level"], "ok")

            # Gaming window -> triggers incident
            inc_game = detector.evaluate_telemetry(
                "pc-01", "PC-01", "Roblox - Brookhaven", 50000.0, 2000.0, ["RobloxPlayerBeta.exe"], b"\xff\xd8JPG\xff\xd9"
            )
            self.assertIsNotNone(inc_game)
            self.assertGreaterEqual(inc_game["risk_score"], 75)
            self.assertEqual(inc_game["category"], "gaming")

            # Exam mode -> ChatGPT triggers incident
            detector.save_config({"mode": "exam"})
            inc_exam = detector.evaluate_telemetry(
                "pc-02", "PC-02", "ChatGPT - Google Chrome", 3000.0, 500.0, ["chrome.exe"], b""
            )
            self.assertIsNotNone(inc_exam)
            self.assertEqual(inc_exam["category"], "ai_cheating")

            # Report export test
            csv_rep = detector.export_report_csv()
            self.assertIn("Student Name", csv_rep)
            self.assertIn("PC-01", csv_rep)
            html_rep = detector.export_report_html()
            self.assertIn("Smart Lab AI", html_rep)
            self.assertIn("PC-01", html_rep)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TeacherServerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="labctrl_test_"))
        teacher_server_mod.DATA_DIR = self._tmp_dir / "data"
        teacher_server_mod.DISTRIBUTED_DIR = self._tmp_dir / "data" / "distributed"
        teacher_server_mod.DEVICES_FILE = self._tmp_dir / "data" / "devices.json"
        teacher_server_mod.COLLECTED_DIR = self._tmp_dir / "collected"
        ai_mod.EVIDENCE_DIR = self._tmp_dir / "data" / "evidence"
        ai_mod.AI_CONFIG_FILE = self._tmp_dir / "data" / "ai_config.json"
        teacher_server_mod.EVIDENCE_DIR = ai_mod.EVIDENCE_DIR
        self.srv = TeacherServer(host="127.0.0.1", port=0, discovery_port=0, lab_key=DEFAULT_LAB_KEY)
        self.client = TestClient(TestServer(self.srv.create_app()))
        await asyncio.wait_for(self.client.start_server(), timeout=5.0)

    async def asyncTearDown(self) -> None:
        await asyncio.wait_for(self.client.close(), timeout=5.0)
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    async def test_dashboard_agent_ai_and_files(self) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        html = await resp.text()
        self.assertIn("Smart Lab AI", html)

        ov = await (await self.client.get("/api/overview")).json()
        self.assertEqual(ov["lab_key"], DEFAULT_LAB_KEY)

        ai_status = await (await self.client.get("/api/ai/status")).json()
        self.assertTrue(ai_status["config"]["enabled"])

        dash_ws = await self.client.ws_connect("/ws/dashboard")
        init_msg = json.loads(await asyncio.wait_for(dash_ws.receive_str(), timeout=5.0))
        self.assertEqual(init_msg["type"], "state_snapshot")

        agent_ws = await self.client.ws_connect("/ws/agent")
        await agent_ws.send_str(json.dumps({
            "type": MSG_HELLO,
            "lab_key": DEFAULT_LAB_KEY,
            "client_id": "lab-pc-01",
            "name": "PC-01",
            "hostname": "PC-01",
            "username": "student01",
            "ip": "192.168.1.101",
            "mac": "AA:BB:CC:DD:EE:01",
            "connection_kind": "LAN",
        }))

        joined = json.loads(await asyncio.wait_for(dash_ws.receive_str(), timeout=5.0))
        self.assertEqual(joined["type"], "student_joined")

        # Send screen frame + violation telemetry -> Dashboard receives both frame & ai_violation
        await agent_ws.send_bytes(pack_binary_frame(1, "lab-pc-01", b"\xff\xd8TESTJPG\xff\xd9"))
        bin_msg = await asyncio.wait_for(dash_ws.receive_bytes(), timeout=5.0)
        ftype, cid, jpg = unpack_binary_frame(bin_msg)
        self.assertEqual(ftype, 1)
        self.assertEqual(cid, "lab-pc-01")
        self.assertEqual(jpg, b"\xff\xd8TESTJPG\xff\xd9")

        await agent_ws.send_str(json.dumps({
            "type": MSG_TELEMETRY,
            "client_id": "lab-pc-01",
            "down_bps": 45000.0,
            "up_bps": 2345.0,
            "active_window": "Roblox Player",
            "active_procs": ["RobloxPlayerBeta.exe"],
        }))
        ai_alert = json.loads(await asyncio.wait_for(dash_ws.receive_str(), timeout=5.0))
        self.assertEqual(ai_alert["type"], "ai_violation")
        self.assertEqual(ai_alert["incident"]["category"], "gaming")

        # File distribution & collection endpoints
        dist_resp = await self.client.post("/api/files/distribute", data={
            "targets": json.dumps(["lab-pc-01"]),
            "dest_dir": "LabFiles",
            "file": io.BytesIO(b"hello assignment"),
        })
        dist_json = await dist_resp.json()
        self.assertTrue(dist_json["ok"])
        self.assertEqual(dist_json["sent_to"], 1)

        dl_resp = await self.client.get(f"/api/files/distributed/{dist_json['file_id']}")
        self.assertEqual(dl_resp.status, 200)
        self.assertEqual(await dl_resp.read(), b"hello assignment")

        col_resp = await self.client.post("/api/files/collect", data={
            "client_id": "lab-pc-01",
            "student_name": "PC-01",
            "file": io.BytesIO(b"student homework"),
        })
        col_json = await col_resp.json()
        self.assertTrue(col_json["ok"])

        listed = await (await self.client.get("/api/files/collected")).json()
        self.assertEqual(len(listed["files"]), 1)

        zip_resp = await self.client.get("/api/files/collected/zip")
        self.assertEqual(zip_resp.status, 200)
        self.assertTrue((await zip_resp.read()).startswith(b"PK"))

        await agent_ws.close()
        await dash_ws.close()

    async def test_seatmap_and_reporting_endpoints(self) -> None:
        # 1. Get initial seat map
        resp_map = await self.client.get("/api/seatmap")
        self.assertEqual(resp_map.status, 200)
        map_data = await resp_map.json()
        self.assertIn("rows", map_data)
        self.assertIn("cols", map_data)
        self.assertIn("seats", map_data)

        # 2. Update seat map configuration
        save_resp = await self.client.post("/api/seatmap", json={
            "rows": 5,
            "cols": 6,
            "seats": {"seat-1-1": "lab-pc-01", "seat-1-2": "lab-pc-02"},
        })
        self.assertEqual(save_resp.status, 200)
        save_json = await save_resp.json()
        self.assertTrue(save_json["ok"])
        self.assertEqual(save_json["seatmap"]["rows"], 5)
        self.assertEqual(save_json["seatmap"]["cols"], 6)
        self.assertEqual(save_json["seatmap"]["seats"].get("seat-1-1"), "lab-pc-01")

        # 3. HTML Incident Report endpoint
        html_resp = await self.client.get("/api/reports/incidents.html")
        self.assertEqual(html_resp.status, 200)
        self.assertIn("text/html", html_resp.headers.get("Content-Type", ""))
        html_text = await html_resp.text()
        self.assertIn("Smart Lab AI", html_text)

        # 4. CSV Incident Report endpoint
        csv_resp = await self.client.get("/api/reports/incidents.csv")
        self.assertEqual(csv_resp.status, 200)
        self.assertIn("text/csv", csv_resp.headers.get("Content-Type", ""))
        csv_text = await csv_resp.text()
        self.assertIn("Student Name", csv_text)

    async def test_process_manager_and_snapshot_endpoints(self) -> None:
        agent_ws = await self.client.ws_connect("/ws/agent")
        await agent_ws.send_str(json.dumps({
            "type": MSG_HELLO,
            "lab_key": DEFAULT_LAB_KEY,
            "client_id": "lab-pc-99",
            "name": "PC-99",
            "hostname": "PC-99",
            "username": "student99",
            "ip": "192.168.1.99",
            "mac": "AA:BB:CC:DD:EE:99",
            "connection_kind": "LAN",
        }))

        # Send process list from agent
        from common.protocol import MSG_PROCESS_LIST
        await agent_ws.send_str(json.dumps({
            "type": MSG_PROCESS_LIST,
            "client_id": "lab-pc-99",
            "processes": [
                {"pid": 1234, "name": "notepad.exe", "session": "Console", "mem_kb": 15000},
                {"pid": 5678, "name": "game.exe", "session": "Console", "mem_kb": 550000},
            ],
        }))
        await asyncio.sleep(0.05)

        # Teacher queries process list endpoint
        proc_resp = await self.client.get("/api/students/lab-pc-99/processes")
        self.assertEqual(proc_resp.status, 200)
        proc_data = await proc_resp.json()
        self.assertTrue(proc_data["ok"])
        self.assertEqual(len(proc_data["processes"]), 2)
        self.assertEqual(proc_data["processes"][0]["name"], "notepad.exe")

        # Agent receives the get_process_list command triggered by the GET request
        cmd_proc = json.loads(await asyncio.wait_for(agent_ws.receive_str(), timeout=5.0))
        self.assertEqual(cmd_proc.get("cmd"), "get_process_list")

        # Teacher kills process
        kill_resp = await self.client.post("/api/students/lab-pc-99/kill", json={
            "pid": 5678,
            "name": "game.exe",
        })
        self.assertEqual(kill_resp.status, 200)
        kill_data = await kill_resp.json()
        self.assertTrue(kill_data["ok"])

        # Agent receives the kill command
        cmd_msg = json.loads(await asyncio.wait_for(agent_ws.receive_str(), timeout=5.0))
        self.assertEqual(cmd_msg.get("cmd"), "kill_process")
        self.assertEqual(cmd_msg.get("pid"), 5678)
        self.assertEqual(cmd_msg.get("name"), "game.exe")

        # Teacher triggers high-res snapshot
        snap_resp = await self.client.post("/api/students/lab-pc-99/snapshot")
        self.assertEqual(snap_resp.status, 200)
        snap_data = await snap_resp.json()
        self.assertTrue(snap_data["ok"])

        # Agent receives take_snapshot command
        cmd_snap = json.loads(await asyncio.wait_for(agent_ws.receive_str(), timeout=5.0))
        self.assertEqual(cmd_snap.get("cmd"), "take_snapshot")

        # Agent sends back binary frame type 2 (snapshot)
        await agent_ws.send_bytes(pack_binary_frame(2, "lab-pc-99", b"\xff\xd8SNAPSHOT_HIGH_RES\xff\xd9"))
        await asyncio.sleep(0.05)

        # Teacher fetches the snapshot via GET endpoint
        get_snap = await self.client.get("/api/students/lab-pc-99/snapshot")
        self.assertEqual(get_snap.status, 200)
        self.assertEqual(get_snap.headers.get("Content-Type"), "image/jpeg")
        self.assertEqual(await get_snap.read(), b"\xff\xd8SNAPSHOT_HIGH_RES\xff\xd9")

        await agent_ws.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
