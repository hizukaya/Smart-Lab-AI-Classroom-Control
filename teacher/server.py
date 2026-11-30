"""Teacher Server: aiohttp HTTP/WebSocket dashboard, student registry, file transfer, and LAN monitor.

Supports real-time screen grids, interactive seat maps, process inspection/termination,
incident reporting (HTML/CSV), web filtering presets, and high-res snapshots.
"""

from __future__ import annotations

import asyncio
import csv
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import time
from typing import Any
import uuid
import zipfile

from aiohttp import WSMsgType, web

from common.protocol import (
    APP_VERSION,
    CMD_BLOCK_INTERNET,
    CMD_BLOCK_SITES,
    CMD_BROADCAST_START,
    CMD_BROADCAST_STOP,
    CMD_COLLECT_FILES,
    CMD_GET_PROCESS_LIST,
    CMD_KILL_PROCESS,
    CMD_LAUNCH_APP,
    CMD_LOCK_SCREEN,
    CMD_OPEN_URL,
    CMD_POWER,
    CMD_REMOTE_INPUT,
    CMD_REQUEST_NET_DETAIL,
    CMD_SEND_FILE,
    CMD_SET_STREAM,
    CMD_SET_WEB_FILTER,
    CMD_SHOW_MESSAGE,
    CMD_TAKE_SNAPSHOT,
    COLLECTED_DIR,
    DATA_DIR,
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HTTP_PORT,
    DEFAULT_LAB_KEY,
    MSG_CMD_RESULT,
    MSG_HELLO,
    MSG_NET_DETAIL,
    MSG_PROCESS_LIST,
    MSG_TELEMETRY,
    get_local_ip,
    json_dumps,
    pack_binary_frame,
    send_wake_on_lan,
    unpack_binary_frame,
)
from common.win_capture import capture_screen_jpeg
from common.win_netmon import BandwidthTracker, get_active_connections, get_wifi_info, scan_lan_devices
from teacher.ai_detector import EVIDENCE_DIR, PRESET_TEMPLATES, AIViolationDetector
from teacher.discovery import start_discovery_server

STATIC_DIR = Path(__file__).resolve().parent / "static"
DISTRIBUTED_DIR = DATA_DIR / "distributed"
DEVICES_FILE = DATA_DIR / "devices.json"
SEATMAP_FILE = DATA_DIR / "seat_layout.json"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"


@dataclass
class StudentRecord:
    client_id: str
    name: str
    hostname: str
    username: str = ""
    ip: str = ""
    mac: str = ""
    connection_kind: str = "Unknown"
    wifi: dict[str, Any] = field(default_factory=dict)
    is_admin: bool = False
    screen_width: int = 1920
    screen_height: int = 1080
    online: bool = False
    last_seen: float = 0.0
    down_bps: float = 0.0
    up_bps: float = 0.0
    session_in_bytes: int = 0
    session_out_bytes: int = 0
    total_in_bytes: int = 0
    total_out_bytes: int = 0
    cpu_percent: float = 0.0
    ram: dict[str, Any] = field(default_factory=dict)
    active_window: str = ""
    locked: bool = False
    internet_blocked: bool = False
    blocked_sites: list[str] = field(default_factory=list)
    broadcasting: bool = False
    seat: str = ""
    ai_status: dict[str, Any] = field(
        default_factory=lambda: {"risk_score": 0, "level": "ok", "label": "ปกติ", "reasons": []}
    )
    ws: web.WebSocketResponse | None = None
    last_frame: bytes = b""
    last_snapshot: bytes = b""
    processes: list[dict[str, Any]] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "name": self.name,
            "hostname": self.hostname,
            "username": self.username,
            "ip": self.ip,
            "mac": self.mac,
            "connection_kind": self.connection_kind,
            "wifi": self.wifi,
            "is_admin": self.is_admin,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "online": self.online,
            "last_seen": self.last_seen,
            "down_bps": self.down_bps,
            "up_bps": self.up_bps,
            "session_in_bytes": self.session_in_bytes,
            "session_out_bytes": self.session_out_bytes,
            "total_in_bytes": self.total_in_bytes,
            "total_out_bytes": self.total_out_bytes,
            "cpu_percent": self.cpu_percent,
            "ram": self.ram,
            "active_window": self.active_window,
            "locked": self.locked,
            "internet_blocked": self.internet_blocked,
            "blocked_sites": self.blocked_sites,
            "broadcasting": self.broadcasting,
            "seat": self.seat,
            "ai_status": self.ai_status,
            "has_snapshot": bool(self.last_snapshot),
            "proc_count": len(self.processes),
        }


class TeacherServer:
    """Main Teacher Server coordinating Web Dashboard, Student Agents, and LAN tools."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = DEFAULT_HTTP_PORT,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        lab_key: str = DEFAULT_LAB_KEY,
    ) -> None:
        self.host = host
        self.port = port
        self.discovery_port = discovery_port
        self.lab_key = lab_key

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        DISTRIBUTED_DIR.mkdir(parents=True, exist_ok=True)
        COLLECTED_DIR.mkdir(parents=True, exist_ok=True)
        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)

        self.students: dict[str, StudentRecord] = {}
        self.dashboards: set[web.WebSocketResponse] = set()
        self.distributed_files: dict[str, dict[str, str]] = {}
        self.teacher_bw = BandwidthTracker()
        self.teacher_bw.sample()
        self.ai_detector = AIViolationDetector()

        self.seatmap_config: dict[str, Any] = {
            "rows": 4,
            "cols": 8,
            "seats": {},  # seat_id: client_id
        }
        self._load_seatmap()

        self._broadcast_task: asyncio.Task[None] | None = None
        self._state_push_task: asyncio.Task[None] | None = None
        self._broadcast_targets: set[str] = set()
        self._focused_client_id: str | None = None
        self._discovery_transport: asyncio.DatagramTransport | None = None
        self._load_known_devices()

    def _load_seatmap(self) -> None:
        if SEATMAP_FILE.exists():
            try:
                loaded = json.loads(SEATMAP_FILE.read_text(encoding="utf-8"))
                self.seatmap_config.update(loaded)
            except Exception:
                pass

    def _save_seatmap(self) -> None:
        try:
            SEATMAP_FILE.write_text(json.dumps(self.seatmap_config, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _load_known_devices(self) -> None:
        if not DEVICES_FILE.exists():
            return
        try:
            raw = json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
            for item in raw:
                cid = item.get("client_id")
                if cid:
                    self.students[cid] = StudentRecord(
                        client_id=cid,
                        name=item.get("name", cid),
                        hostname=item.get("hostname", cid),
                        ip=item.get("ip", ""),
                        mac=item.get("mac", ""),
                        connection_kind=item.get("connection_kind", "Unknown"),
                        online=False,
                        last_seen=item.get("last_seen", 0.0),
                        seat=item.get("seat", ""),
                    )
        except Exception:
            pass

    def _save_known_devices(self) -> None:
        data = [
            {
                "client_id": s.client_id,
                "name": s.name,
                "hostname": s.hostname,
                "ip": s.ip,
                "mac": s.mac,
                "connection_kind": s.connection_kind,
                "last_seen": s.last_seen,
                "seat": s.seat,
            }
            for s in self.students.values()
        ]
        try:
            DEVICES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def create_app(self) -> web.Application:
        app = web.Application(client_max_size=256 * 1024 * 1024)
        app.on_startup.append(self._on_startup)
        app.on_cleanup.append(self._on_cleanup)

        app.router.add_get("/", self.handle_index)
        app.router.add_get("/ws/agent", self.handle_ws_agent)
        app.router.add_get("/ws/dashboard", self.handle_ws_dashboard)

        app.router.add_get("/api/overview", self.handle_api_overview)
        app.router.add_get("/api/network/self", self.handle_api_network_self)
        app.router.add_get("/api/network/scan", self.handle_api_network_scan)

        app.router.add_post("/api/files/distribute", self.handle_api_distribute)
        app.router.add_get("/api/files/distributed/{file_id}", self.handle_api_get_distributed)
        app.router.add_post("/api/files/collect", self.handle_api_collect_upload)
        app.router.add_get("/api/files/collected", self.handle_api_list_collected)
        app.router.add_get("/api/files/collected/download", self.handle_api_download_collected)
        app.router.add_get("/api/files/collected/zip", self.handle_api_zip_collected)

        app.router.add_get("/api/ai/status", self.handle_api_ai_status)
        app.router.add_post("/api/ai/config", self.handle_api_ai_config)
        app.router.add_post("/api/ai/incidents/{incident_id}/status", self.handle_api_ai_incident_status)
        app.router.add_post("/api/ai/incidents/clear", self.handle_api_ai_clear)
        app.router.add_get("/api/ai/evidence/{filename}", self.handle_api_ai_evidence)
        app.router.add_post("/api/ai/inspect/{client_id}", self.handle_api_ai_inspect)

        # New reporting & control endpoints
        app.router.add_get("/api/reports/incidents.html", self.handle_api_report_html)
        app.router.add_get("/api/reports/incidents.csv", self.handle_api_report_csv)
        app.router.add_get("/api/seatmap", self.handle_api_get_seatmap)
        app.router.add_post("/api/seatmap", self.handle_api_save_seatmap)
        app.router.add_get("/api/students/{client_id}/processes", self.handle_api_get_processes)
        app.router.add_post("/api/students/{client_id}/kill", self.handle_api_kill_process)
        app.router.add_post("/api/students/{client_id}/snapshot", self.handle_api_take_snapshot)
        app.router.add_get("/api/students/{client_id}/snapshot", self.handle_api_get_snapshot)

        app.router.add_static("/static/", path=STATIC_DIR, name="static")
        return app

    async def _on_startup(self, _app: web.Application) -> None:
        try:
            self._discovery_transport = await start_discovery_server(
                lab_key=self.lab_key,
                http_port=self.port,
                discovery_port=self.discovery_port,
            )
        except OSError as exc:
            print(f"[Teacher] คำเตือน: เปิด UDP Discovery พอร์ต {self.discovery_port} ไม่สำเร็จ ({exc})")
        self._state_push_task = asyncio.create_task(self._periodic_dashboard_push())

    async def _on_cleanup(self, _app: web.Application) -> None:
        if self._state_push_task:
            self._state_push_task.cancel()
        if self._broadcast_task:
            self._broadcast_task.cancel()
        if self._discovery_transport:
            self._discovery_transport.close()
        self._save_known_devices()

    async def _periodic_dashboard_push(self) -> None:
        while True:
            await asyncio.sleep(1.5)
            now = time.time()
            changed = False
            for s in self.students.values():
                if s.online and (now - s.last_seen) > 8.0:
                    s.online = False
                    s.broadcasting = False
                    changed = True
            if self.dashboards:
                await self._broadcast_dashboards({
                    "type": "state_snapshot",
                    "students": [s.to_public_dict() for s in self.students.values()],
                    "broadcasting": bool(self._broadcast_task and not self._broadcast_task.done()),
                })

    async def _broadcast_dashboards(self, payload: dict[str, Any]) -> None:
        if not self.dashboards:
            return
        text = json_dumps(payload)
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.dashboards):
            try:
                await ws.send_str(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.dashboards.discard(ws)

    async def _broadcast_dashboards_binary(self, payload: bytes) -> None:
        if not self.dashboards:
            return
        dead: list[web.WebSocketResponse] = []
        for ws in list(self.dashboards):
            try:
                await ws.send_bytes(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.dashboards.discard(ws)

    async def handle_index(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def handle_api_overview(self, _request: web.Request) -> web.Response:
        return web.json_response({
            "version": APP_VERSION,
            "teacher_ip": get_local_ip(),
            "http_port": self.port,
            "discovery_port": self.discovery_port,
            "lab_key": self.lab_key,
            "students": [s.to_public_dict() for s in self.students.values()],
            "broadcasting": bool(self._broadcast_task and not self._broadcast_task.done()),
            "seatmap": self.seatmap_config,
            "presets": PRESET_TEMPLATES,
        })

    async def handle_api_get_seatmap(self, _request: web.Request) -> web.Response:
        return web.json_response(self.seatmap_config)

    async def handle_api_save_seatmap(self, request: web.Request) -> web.Response:
        body = await request.json()
        if "rows" in body:
            self.seatmap_config["rows"] = max(1, min(12, int(body["rows"])))
        if "cols" in body:
            self.seatmap_config["cols"] = max(1, min(16, int(body["cols"])))
        if "seats" in body and isinstance(body["seats"], dict):
            self.seatmap_config["seats"] = body["seats"]
            # Sync seat id to students
            for seat_id, cid in body["seats"].items():
                if cid in self.students:
                    self.students[cid].seat = seat_id
        self._save_seatmap()
        self._save_known_devices()
        await self._broadcast_dashboards({"type": "seatmap_updated", "seatmap": self.seatmap_config})
        return web.json_response({"ok": True, "seatmap": self.seatmap_config})

    async def handle_api_report_html(self, _request: web.Request) -> web.Response:
        html = self.ai_detector.export_report_html()
        return web.Response(text=html, content_type="text/html", charset="utf-8")

    async def handle_api_report_csv(self, _request: web.Request) -> web.Response:
        csv_data = self.ai_detector.export_report_csv()
        filename = f"lab_incident_report_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        return web.Response(
            text=csv_data,
            content_type="text/csv",
            charset="utf-8-sig",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    async def handle_api_get_processes(self, request: web.Request) -> web.Response:
        cid = request.match_info["client_id"]
        rec = self.students.get(cid)
        if not rec or not rec.online or not rec.ws:
            return web.json_response({"ok": False, "error": "เครื่องไม่ได้ออนไลน์"}, status=404)
        await self._send_command_to_targets([cid], {"cmd": CMD_GET_PROCESS_LIST})
        return web.json_response({"ok": True, "processes": rec.processes})

    async def handle_api_kill_process(self, request: web.Request) -> web.Response:
        cid = request.match_info["client_id"]
        body = await request.json()
        pid = int(body.get("pid", 0))
        name = str(body.get("name", ""))
        rec = self.students.get(cid)
        if not rec or not rec.online or not rec.ws:
            return web.json_response({"ok": False, "error": "เครื่องไม่ได้ออนไลน์"}, status=404)
        await self._send_command_to_targets([cid], {
            "cmd": CMD_KILL_PROCESS,
            "cmd_id": uuid.uuid4().hex[:8],
            "pid": pid,
            "name": name,
        })
        return web.json_response({"ok": True, "message": f"ส่งคำสั่งปิดโปรแกรมไปยัง {rec.name} แล้ว"})

    async def handle_api_take_snapshot(self, request: web.Request) -> web.Response:
        cid = request.match_info["client_id"]
        rec = self.students.get(cid)
        if not rec or not rec.online or not rec.ws:
            return web.json_response({"ok": False, "error": "เครื่องไม่ได้ออนไลน์"}, status=404)
        await self._send_command_to_targets([cid], {
            "cmd": CMD_TAKE_SNAPSHOT,
            "cmd_id": uuid.uuid4().hex[:8],
            "quality": 85,
        })
        return web.json_response({"ok": True, "message": f"สั่งถ่ายภาพหน้าจอ {rec.name} แล้ว"})

    async def handle_api_get_snapshot(self, request: web.Request) -> web.Response:
        cid = request.match_info["client_id"]
        rec = self.students.get(cid)
        if not rec or not rec.last_snapshot:
            # Fallback to last streaming frame
            if rec and rec.last_frame:
                return web.Response(body=rec.last_frame, content_type="image/jpeg")
            raise web.HTTPNotFound(text="Snapshot not available")
        return web.Response(body=rec.last_snapshot, content_type="image/jpeg")

    async def handle_api_network_self(self, request: web.Request) -> web.Response:
        resolve = request.query.get("resolve", "1") == "1"
        loop = asyncio.get_running_loop()
        bw = await loop.run_in_executor(None, self.teacher_bw.sample)
        conns = await loop.run_in_executor(None, get_active_connections, resolve, 250)
        wifi = await loop.run_in_executor(None, get_wifi_info)
        return web.json_response({
            "ip": get_local_ip(),
            "bandwidth": bw,
            "wifi": wifi,
            "connections": conns,
        })

    async def handle_api_network_scan(self, request: web.Request) -> web.Response:
        ping = request.query.get("ping", "1") == "1"
        local_ip = get_local_ip()
        devices = await scan_lan_devices(local_ip, ping_sweep=ping)
        agent_by_ip = {s.ip: s for s in self.students.values() if s.ip}
        agent_by_mac = {s.mac.upper(): s for s in self.students.values() if s.mac}

        for d in devices:
            agent = agent_by_ip.get(d["ip"]) or agent_by_mac.get(d["mac"].upper())
            if agent:
                d["has_agent"] = True
                d["client_id"] = agent.client_id
                d["student_name"] = agent.name
                d["online"] = agent.online
                d["down_bps"] = agent.down_bps
                d["up_bps"] = agent.up_bps
                d["connection_kind"] = agent.connection_kind
            else:
                d["has_agent"] = False
                d["online"] = False

        return web.json_response({
            "teacher_ip": local_ip,
            "scanned_at": time.time(),
            "devices": devices,
        })

    async def handle_api_distribute(self, request: web.Request) -> web.Response:
        reader = await request.multipart()
        targets: list[str] = ["all"]
        dest_dir = ""
        saved_file_id = ""
        saved_filename = ""

        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "targets":
                raw = (await part.text()).strip()
                if raw:
                    targets = json.loads(raw) if raw.startswith("[") else [raw]
            elif part.name == "dest_dir":
                dest_dir = (await part.text()).strip()
            elif part.name == "file":
                saved_filename = os.path.basename(part.filename or "LabFile.bin")
                saved_file_id = uuid.uuid4().hex
                dest_path = DISTRIBUTED_DIR / f"{saved_file_id}_{saved_filename}"
                with open(dest_path, "wb") as f:
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                self.distributed_files[saved_file_id] = {
                    "filename": saved_filename,
                    "path": str(dest_path),
                }

        if not saved_file_id:
            return web.json_response({"ok": False, "error": "ไม่พบไฟล์ที่อัปโหลด"}, status=400)

        sent_count = await self._send_command_to_targets(targets, {
            "cmd": CMD_SEND_FILE,
            "cmd_id": uuid.uuid4().hex[:8],
            "file_id": saved_file_id,
            "filename": saved_filename,
            "dest_dir": dest_dir,
        })
        return web.json_response({
            "ok": True,
            "file_id": saved_file_id,
            "filename": saved_filename,
            "sent_to": sent_count,
        })

    async def handle_api_get_distributed(self, request: web.Request) -> web.StreamResponse:
        file_id = request.match_info["file_id"]
        info = self.distributed_files.get(file_id)
        if not info or not Path(info["path"]).exists():
            raise web.HTTPNotFound(text="File not found")
        return web.FileResponse(
            info["path"],
            headers={"Content-Disposition": f'attachment; filename="{info["filename"]}"'},
        )

    async def handle_api_collect_upload(self, request: web.Request) -> web.Response:
        reader = await request.multipart()
        client_id = "unknown"
        student_name = "student"
        saved_rel = ""

        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "client_id":
                client_id = (await part.text()).strip()
            elif part.name == "student_name":
                student_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in (await part.text()).strip()) or "student"
            elif part.name == "file":
                orig_name = os.path.basename(part.filename or "work.bin")
                stamp = time.strftime("%Y%m%d_%H%M%S")
                folder = COLLECTED_DIR / student_name
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / f"{stamp}_{orig_name}"
                with open(dest, "wb") as f:
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                saved_rel = str(dest.relative_to(COLLECTED_DIR)).replace("\\", "/")

        await self._broadcast_dashboards({
            "type": "file_collected",
            "client_id": client_id,
            "student_name": student_name,
            "path": saved_rel,
        })
        return web.json_response({"ok": True, "path": saved_rel})

    def _list_collected_files(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if not COLLECTED_DIR.exists():
            return items
        for p in sorted(COLLECTED_DIR.rglob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file():
                rel = str(p.relative_to(COLLECTED_DIR)).replace("\\", "/")
                st = p.stat()
                items.append({
                    "path": rel,
                    "student": p.parent.name if p.parent != COLLECTED_DIR else "",
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                })
        return items

    async def handle_api_list_collected(self, _request: web.Request) -> web.Response:
        return web.json_response({"files": self._list_collected_files()})

    async def handle_api_download_collected(self, request: web.Request) -> web.StreamResponse:
        rel = request.query.get("path", "")
        target = (COLLECTED_DIR / rel).resolve()
        base = COLLECTED_DIR.resolve()
        if not str(target).startswith(str(base)) or not target.is_file():
            raise web.HTTPNotFound(text="Collected file not found")
        return web.FileResponse(
            target,
            headers={"Content-Disposition": f'attachment; filename="{target.name}"'},
        )

    async def handle_api_zip_collected(self, _request: web.Request) -> web.Response:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in COLLECTED_DIR.rglob("*"):
                if p.is_file():
                    zf.write(p, arcname=str(p.relative_to(COLLECTED_DIR)))
        return web.Response(
            body=buf.getvalue(),
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": 'attachment; filename="collected_work.zip"',
            },
        )

    async def handle_api_ai_status(self, _request: web.Request) -> web.Response:
        return web.json_response({
            "config": self.ai_detector.get_public_config(),
            "incidents": list(self.ai_detector.incidents),
        })

    async def handle_api_ai_config(self, request: web.Request) -> web.Response:
        body = await request.json()
        cfg = self.ai_detector.save_config(body)
        await self._broadcast_dashboards({"type": "ai_config_updated", "config": cfg})
        return web.json_response({"ok": True, "config": cfg})

    async def handle_api_ai_incident_status(self, request: web.Request) -> web.Response:
        inc_id = request.match_info["incident_id"]
        body = await request.json()
        ok = self.ai_detector.update_incident_status(inc_id, str(body.get("status", "resolved")))
        return web.json_response({"ok": ok})

    async def handle_api_ai_clear(self, _request: web.Request) -> web.Response:
        self.ai_detector.clear_incidents()
        return web.json_response({"ok": True})

    async def handle_api_ai_evidence(self, request: web.Request) -> web.StreamResponse:
        fname = os.path.basename(request.match_info["filename"])
        target = (EVIDENCE_DIR / fname).resolve()
        if not str(target).startswith(str(EVIDENCE_DIR.resolve())) or not target.is_file():
            raise web.HTTPNotFound(text="Evidence not found")
        return web.FileResponse(target)

    async def handle_api_ai_inspect(self, request: web.Request) -> web.Response:
        cid = request.match_info["client_id"]
        rec = self.students.get(cid)
        if not rec or not rec.last_frame:
            return web.json_response({"ok": False, "error": "ยังไม่มีภาพหน้าจอของเครื่องนี้"}, status=404)
        hint = f"เครื่อง: {rec.name}, หน้าต่างที่เปิด: {rec.active_window or '-'}, ดาวน์โหลด: {rec.down_bps:.0f} B/s"
        res = await self.ai_detector.inspect_image_with_vision_ai(rec.last_frame, context_hint=hint)
        return web.json_response(res)

    async def handle_ws_agent(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=32 * 1024 * 1024)
        await ws.prepare(request)

        student: StudentRecord | None = None
        remote_ip = request.remote or ""

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    mtype = data.get("type")

                    if mtype == MSG_HELLO:
                        if self.lab_key and data.get("lab_key") != self.lab_key:
                            await ws.close(code=4001, message=b"Invalid lab key")
                            break
                        cid = str(data.get("client_id") or remote_ip)
                        rec = self.students.get(cid)
                        if rec is None:
                            rec = StudentRecord(
                                client_id=cid,
                                name=str(data.get("name", cid)),
                                hostname=str(data.get("hostname", cid)),
                            )
                            self.students[cid] = rec
                        rec.name = str(data.get("name", rec.name))
                        rec.hostname = str(data.get("hostname", rec.hostname))
                        rec.username = str(data.get("username", ""))
                        rec.ip = str(data.get("ip") or remote_ip)
                        rec.mac = str(data.get("mac", rec.mac))
                        rec.connection_kind = str(data.get("connection_kind", "Unknown"))
                        rec.wifi = dict(data.get("wifi") or {})
                        rec.is_admin = bool(data.get("is_admin", False))
                        rec.screen_width = int(data.get("screen_width", 1920))
                        rec.screen_height = int(data.get("screen_height", 1080))
                        rec.online = True
                        rec.last_seen = time.time()
                        rec.ws = ws
                        student = rec
                        self._save_known_devices()
                        await self._broadcast_dashboards({
                            "type": "student_joined",
                            "student": rec.to_public_dict(),
                        })

                    elif mtype == MSG_TELEMETRY and student is not None:
                        student.last_seen = time.time()
                        student.down_bps = float(data.get("down_bps", 0.0))
                        student.up_bps = float(data.get("up_bps", 0.0))
                        student.session_in_bytes = int(data.get("session_in_bytes", 0))
                        student.session_out_bytes = int(data.get("session_out_bytes", 0))
                        student.total_in_bytes = int(data.get("total_in_bytes", 0))
                        student.total_out_bytes = int(data.get("total_out_bytes", 0))
                        student.connection_kind = str(data.get("connection_kind", student.connection_kind))
                        student.mac = str(data.get("mac", student.mac))
                        student.wifi = dict(data.get("wifi") or {})
                        student.cpu_percent = float(data.get("cpu_percent", 0.0))
                        student.ram = dict(data.get("ram") or {})
                        student.active_window = str(data.get("active_window", ""))
                        student.locked = bool(data.get("locked", False))
                        student.internet_blocked = bool(data.get("internet_blocked", False))
                        student.blocked_sites = list(data.get("blocked_sites") or [])
                        student.broadcasting = bool(data.get("broadcasting", False))
                        student.is_admin = bool(data.get("is_admin", student.is_admin))

                        loop = asyncio.get_running_loop()
                        incident = await loop.run_in_executor(
                            None,
                            self.ai_detector.evaluate_telemetry,
                            student.client_id,
                            student.name,
                            student.active_window,
                            student.down_bps,
                            student.up_bps,
                            data.get("active_procs") or [],
                            student.last_frame,
                        )
                        student.ai_status = self.ai_detector.get_student_ai_status(student.client_id)
                        if incident is not None:
                            await self._handle_ai_incident(student, incident)

                    elif mtype == MSG_PROCESS_LIST and student is not None:
                        student.processes = list(data.get("processes", []))
                        await self._broadcast_dashboards({
                            "type": "process_list",
                            "client_id": student.client_id,
                            "student_name": student.name,
                            "processes": student.processes,
                        })

                    elif mtype == MSG_NET_DETAIL and student is not None:
                        await self._broadcast_dashboards({
                            "type": "net_detail",
                            "client_id": student.client_id,
                            "student_name": student.name,
                            "detail": data.get("detail", {}),
                            "interfaces": data.get("interfaces", []),
                            "wifi": data.get("wifi", {}),
                        })

                    elif mtype == MSG_CMD_RESULT and student is not None:
                        await self._broadcast_dashboards({
                            "type": "cmd_result",
                            "client_id": student.client_id,
                            "student_name": student.name,
                            "ok": bool(data.get("ok", True)),
                            "message": str(data.get("message", "")),
                        })

                elif msg.type == WSMsgType.BINARY and student is not None:
                    frame_type, cid, jpg = unpack_binary_frame(msg.data)
                    if frame_type == 1:
                        student.last_frame = jpg
                        student.last_seen = time.time()
                        await self._broadcast_dashboards_binary(pack_binary_frame(1, cid, jpg))
                    elif frame_type == 2:
                        # High-res snapshot
                        student.last_snapshot = jpg
                        snap_path = SNAPSHOTS_DIR / f"{student.client_id}.jpg"
                        try:
                            snap_path.write_bytes(jpg)
                        except Exception:
                            pass
                        await self._broadcast_dashboards({
                            "type": "snapshot_taken",
                            "client_id": student.client_id,
                            "student_name": student.name,
                            "url": f"/api/students/{student.client_id}/snapshot?t={int(time.time())}",
                        })

                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            if student is not None and student.ws is ws:
                student.online = False
                student.ws = None
                student.broadcasting = False
                self._save_known_devices()
                await self._broadcast_dashboards({
                    "type": "student_left",
                    "client_id": student.client_id,
                })

        return ws

    async def handle_ws_dashboard(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=16 * 1024 * 1024)
        await ws.prepare(request)
        self.dashboards.add(ws)

        # Send initial state + cached frames
        await ws.send_str(json_dumps({
            "type": "state_snapshot",
            "students": [s.to_public_dict() for s in self.students.values()],
            "broadcasting": bool(self._broadcast_task and not self._broadcast_task.done()),
            "seatmap": self.seatmap_config,
        }))
        for s in self.students.values():
            if s.online and s.last_frame:
                await ws.send_bytes(pack_binary_frame(1, s.client_id, s.last_frame))

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    await self._handle_dashboard_action(data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
        finally:
            self.dashboards.discard(ws)
        return ws

    async def _handle_ai_incident(self, student: StudentRecord, incident: dict[str, Any]) -> None:
        cfg = self.ai_detector.config
        actions_taken: list[str] = []

        if cfg.get("auto_warn"):
            await self._send_command_to_targets([student.client_id], {
                "cmd": CMD_SHOW_MESSAGE,
                "cmd_id": uuid.uuid4().hex[:8],
                "title": "🤖 แจ้งเตือนจากระบบ AI คุมห้อง",
                "message": f"ตรวจพบพฤติกรรมไม่เหมาะสม: {incident['reason']}\nกรุณากลับมาตั้งใจเรียนหรือทำตามกฎห้องปฏิบัติการ",
                "duration": 15,
            })
            actions_taken.append("ส่งคำเตือน")

        if cfg.get("auto_lock") and incident.get("risk_score", 0) >= 80:
            await self._send_command_to_targets([student.client_id], {
                "cmd": CMD_LOCK_SCREEN,
                "cmd_id": uuid.uuid4().hex[:8],
                "locked": True,
                "message": f"หน้าจอถูกล็อกอัตโนมัติโดย AI Guard: {incident['reason']}",
            })
            actions_taken.append("ล็อกหน้าจอ")

        if cfg.get("auto_block_internet") and incident.get("risk_score", 0) >= 80:
            await self._send_command_to_targets([student.client_id], {
                "cmd": CMD_BLOCK_INTERNET,
                "cmd_id": uuid.uuid4().hex[:8],
                "blocked": True,
            })
            actions_taken.append("ตัดเน็ต")

        if actions_taken:
            incident["ai_note"] = "ดำเนินการอัตโนมัติ: " + ", ".join(actions_taken)

        await self._broadcast_dashboards({
            "type": "ai_violation",
            "incident": incident,
        })

    def _resolve_targets(self, targets: Any) -> list[StudentRecord]:
        if targets == "all" or targets == ["all"] or not targets:
            return [s for s in self.students.values() if s.online and s.ws]
        target_set = set(targets) if isinstance(targets, list) else {str(targets)}
        return [s for cid, s in self.students.items() if cid in target_set and s.online and s.ws]

    async def _send_command_to_targets(self, targets: Any, payload: dict[str, Any]) -> int:
        recs = self._resolve_targets(targets)
        text = json_dumps(payload)
        sent = 0
        for rec in recs:
            if rec.ws and not rec.ws.closed:
                try:
                    await rec.ws.send_str(text)
                    sent += 1
                except Exception:
                    pass
        return sent

    async def _handle_dashboard_action(self, data: dict[str, Any]) -> None:
        action = data.get("action", "")
        targets = data.get("targets", "all")

        if action == "focus_student":
            new_focus = data.get("client_id") or None
            if self._focused_client_id and self._focused_client_id != new_focus:
                await self._send_command_to_targets([self._focused_client_id], {
                    "cmd": CMD_SET_STREAM, "enabled": True, "fps": 1.0, "width": 440, "quality": 60,
                })
            self._focused_client_id = new_focus
            if new_focus:
                await self._send_command_to_targets([new_focus], {
                    "cmd": CMD_SET_STREAM, "enabled": True, "fps": 6.0, "width": 1100, "quality": 72,
                })

        elif action == "request_net_detail":
            await self._send_command_to_targets(targets, {"cmd": CMD_REQUEST_NET_DETAIL})

        elif action == "get_process_list":
            cid = data.get("client_id") or (targets[0] if isinstance(targets, list) and targets else "")
            if cid:
                await self._send_command_to_targets([cid], {"cmd": CMD_GET_PROCESS_LIST})

        elif action == "kill_process":
            cid = data.get("client_id") or (targets[0] if isinstance(targets, list) and targets else "")
            pid = int(data.get("pid", 0))
            name = str(data.get("name", ""))
            if cid:
                await self._send_command_to_targets([cid], {
                    "cmd": CMD_KILL_PROCESS,
                    "cmd_id": uuid.uuid4().hex[:8],
                    "pid": pid,
                    "name": name,
                })

        elif action == "take_snapshot":
            cid = data.get("client_id") or (targets[0] if isinstance(targets, list) and targets else "")
            if cid:
                await self._send_command_to_targets([cid], {
                    "cmd": CMD_TAKE_SNAPSHOT,
                    "cmd_id": uuid.uuid4().hex[:8],
                    "quality": 85,
                })

        elif action == "lock_screen":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_LOCK_SCREEN,
                "cmd_id": uuid.uuid4().hex[:8],
                "locked": bool(data.get("locked", True)),
                "message": str(data.get("message", "หน้าจอถูกล็อกโดยครูผู้สอน")),
            })

        elif action == "broadcast_start":
            recs = self._resolve_targets(targets)
            self._broadcast_targets = {r.client_id for r in recs}
            await self._send_command_to_targets(list(self._broadcast_targets), {
                "cmd": CMD_BROADCAST_START,
                "cmd_id": uuid.uuid4().hex[:8],
            })
            if not self._broadcast_task or self._broadcast_task.done():
                self._broadcast_task = asyncio.create_task(self._teacher_broadcast_loop())

        elif action == "broadcast_stop":
            if self._broadcast_task and not self._broadcast_task.done():
                self._broadcast_task.cancel()
            await self._send_command_to_targets("all", {
                "cmd": CMD_BROADCAST_STOP,
                "cmd_id": uuid.uuid4().hex[:8],
            })
            self._broadcast_targets.clear()

        elif action == "show_message":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_SHOW_MESSAGE,
                "cmd_id": uuid.uuid4().hex[:8],
                "title": str(data.get("title", "ประกาศจากครูผู้สอน")),
                "message": str(data.get("message", "")),
                "duration": int(data.get("duration", 20)),
            })

        elif action == "open_url":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_OPEN_URL,
                "cmd_id": uuid.uuid4().hex[:8],
                "url": str(data.get("url", "")),
            })

        elif action == "launch_app":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_LAUNCH_APP,
                "cmd_id": uuid.uuid4().hex[:8],
                "command": str(data.get("command", "")),
            })

        elif action == "block_internet":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_BLOCK_INTERNET,
                "cmd_id": uuid.uuid4().hex[:8],
                "blocked": bool(data.get("blocked", False)),
            })

        elif action in ("block_sites", "set_web_filter"):
            await self._send_command_to_targets(targets, {
                "cmd": CMD_SET_WEB_FILTER,
                "cmd_id": uuid.uuid4().hex[:8],
                "mode": str(data.get("mode", "blacklist")),
                "domains": list(data.get("domains", [])),
            })

        elif action == "power":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_POWER,
                "cmd_id": uuid.uuid4().hex[:8],
                "action": str(data.get("power_action", "")),
            })

        elif action == "collect_files":
            await self._send_command_to_targets(targets, {
                "cmd": CMD_COLLECT_FILES,
                "cmd_id": uuid.uuid4().hex[:8],
                "source_dir": str(data.get("source_dir", "Submit")),
                "pattern": str(data.get("pattern", "*")),
            })

        elif action == "remote_input":
            cid = data.get("client_id")
            if cid:
                await self._send_command_to_targets([cid], {
                    "cmd": CMD_REMOTE_INPUT,
                    "event": data.get("event"),
                    "x": data.get("x", 0.0),
                    "y": data.get("y", 0.0),
                    "button": data.get("button", "left"),
                    "delta": data.get("delta", 0),
                    "key": data.get("key", ""),
                    "ctrl": bool(data.get("ctrl", False)),
                })

        elif action == "wake_on_lan":
            mac = str(data.get("mac", "")).strip()
            target_cids = data.get("targets")
            woke = []
            if mac:
                send_wake_on_lan(mac)
                woke.append(mac)
            elif target_cids:
                ids = list(self.students.keys()) if target_cids == "all" else list(target_cids)
                for cid in ids:
                    rec = self.students.get(cid)
                    if rec and rec.mac:
                        send_wake_on_lan(rec.mac)
                        woke.append(rec.name)
            await self._broadcast_dashboards({
                "type": "cmd_result",
                "client_id": "teacher",
                "student_name": "Teacher",
                "ok": bool(woke),
                "message": f"ส่งสัญญาณ Wake-on-LAN ไปยัง {', '.join(woke)}" if woke else "ไม่พบ MAC Address สำหรับ Wake-on-LAN",
            })

    async def _teacher_broadcast_loop(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            while True:
                t0 = time.monotonic()
                try:
                    jpg, _, _ = await loop.run_in_executor(None, capture_screen_jpeg, 1280, 68, True)
                    targets = list(self._broadcast_targets) if self._broadcast_targets else [
                        s.client_id for s in self.students.values() if s.online
                    ]
                    for cid in targets:
                        rec = self.students.get(cid)
                        if rec and rec.online and rec.ws and not rec.ws.closed:
                            try:
                                await rec.ws.send_bytes(jpg)
                            except Exception:
                                pass
                except Exception:
                    pass
                elapsed = time.monotonic() - t0
                await asyncio.sleep(max(0.05, (1.0 / 6.0) - elapsed))
        except asyncio.CancelledError:
            return
