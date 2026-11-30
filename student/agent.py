"""Student Agent: auto-discovers Teacher Server on LAN/Wi-Fi, streams telemetry/screen, and executes controls."""

from __future__ import annotations

import asyncio
import glob
import io
import json
import os
from pathlib import Path
import socket
import time
from typing import Any
import zipfile

import aiohttp

from common.protocol import (
    CMD_BLOCK_INTERNET,
    CMD_BLOCK_SITES,
    CMD_BROADCAST_FRAME,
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
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HTTP_PORT,
    DEFAULT_LAB_KEY,
    DISCOVERY_MAGIC_REQUEST,
    DISCOVERY_MAGIC_RESPONSE,
    MSG_CMD_RESULT,
    MSG_HELLO,
    MSG_NET_DETAIL,
    MSG_PROCESS_LIST,
    MSG_SNAPSHOT,
    MSG_TELEMETRY,
    RECEIVED_DIR_NAME,
    get_all_local_ipv4,
    get_local_ip,
    json_dumps,
    pack_binary_frame,
)
from common.win_capture import capture_screen_jpeg, get_screen_size
from common.win_control import (
    CpuTracker,
    get_detailed_process_list,
    get_foreground_window_title,
    get_memory_info,
    get_system_identity,
    handle_remote_input,
    kill_process,
    launch_app,
    open_url,
    power_action,
    set_blocked_sites,
    set_internet_blocked,
    set_web_filter,
)
from common.win_netmon import BandwidthTracker, get_active_connections, get_process_map, get_wifi_info
from student.overlay import StudentOverlayManager


def _get_desktop_dir() -> Path:
    desktop = Path.home() / "Desktop"
    return desktop if desktop.exists() else Path.home()


async def discover_teacher(lab_key: str, discovery_port: int = DEFAULT_DISCOVERY_PORT, timeout: float = 4.0) -> tuple[str, int] | None:
    """Broadcast UDP discovery packet on LAN/Wi-Fi and wait for Teacher Server response."""
    loop = asyncio.get_running_loop()

    def _probe() -> tuple[str, int] | None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.6)
            msg = f"{DISCOVERY_MAGIC_REQUEST}|{lab_key}".encode("utf-8")

            targets = {"255.255.255.255"}
            for item in get_all_local_ipv4():
                parts = item["ip"].split(".")
                if len(parts) == 4:
                    targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                for tgt in targets:
                    try:
                        sock.sendto(msg, (tgt, discovery_port))
                    except OSError:
                        pass
                try:
                    data, addr = sock.recvfrom(1024)
                    text = data.decode("utf-8", errors="replace").strip()
                    parts = text.split("|")
                    if len(parts) >= 3 and parts[0] == DISCOVERY_MAGIC_RESPONSE:
                        resp_key = parts[1]
                        port = int(parts[2])
                        if not lab_key or resp_key == lab_key:
                            return addr[0], port
                except socket.timeout:
                    continue
                except OSError:
                    break
            return None
        finally:
            sock.close()

    return await loop.run_in_executor(None, _probe)


class StudentAgent:
    """Connects a student Windows machine to the Teacher Server."""

    def __init__(
        self,
        teacher_host: str = "",
        teacher_port: int = DEFAULT_HTTP_PORT,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        lab_key: str = DEFAULT_LAB_KEY,
        display_name: str = "",
    ) -> None:
        self.teacher_host = teacher_host.strip()
        self.teacher_port = teacher_port
        self.discovery_port = discovery_port
        self.lab_key = lab_key

        ident = get_system_identity()
        self.hostname = ident["hostname"]
        self.username = ident["username"]
        self.is_admin = ident["is_admin"]
        self.display_name = display_name.strip() or self.hostname

        self.bw_tracker = BandwidthTracker()
        self.cpu_tracker = CpuTracker()
        initial_bw = self.bw_tracker.sample()
        mac_clean = (initial_bw.get("mac") or self.hostname).replace(":", "").lower()
        self.client_id = f"{self.hostname.lower()}-{mac_clean[-6:]}"

        self.locked = False
        self.lock_message = ""
        self.internet_blocked = False
        self.blocked_sites: list[str] = []
        self.broadcasting = False

        self.stream_enabled = True
        self.stream_fps = 1.0
        self.stream_width = 440
        self.stream_quality = 60

        self._stop_event = asyncio.Event()
        self.overlay = StudentOverlayManager(lab_key=self.lab_key, on_local_unlock=self._on_local_unlock)

    def _on_local_unlock(self) -> None:
        self.locked = False
        self.broadcasting = False

    def stop(self) -> None:
        self._stop_event.set()
        self.overlay.shutdown()

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            host = self.teacher_host
            port = self.teacher_port

            if not host:
                print(f"[Student] กำลังค้นหาเครื่องครูบนเครือข่าย LAN/Wi-Fi (พอร์ต {self.discovery_port})...")
                found = await discover_teacher(self.lab_key, self.discovery_port, timeout=3.5)
                if found:
                    host, port = found
                    print(f"[Student] พบเครื่องครูที่ {host}:{port}")
                else:
                    await asyncio.sleep(2.0)
                    continue

            ws_url = f"http://{host}:{port}/ws/agent"
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(ws_url, heartbeat=15, max_msg_size=32 * 1024 * 1024) as ws:
                        backoff = 1.0
                        await self._handle_session(session, ws, host, port)
            except Exception as exc:
                print(f"[Student] การเชื่อมต่อขาดหาย ({exc}) — เชื่อมต่อใหม่ใน {backoff:.0f} วินาที...")
                await asyncio.sleep(backoff)
                backoff = min(10.0, backoff * 1.5)

    async def _handle_session(
        self,
        session: aiohttp.ClientSession,
        ws: aiohttp.ClientWebSocketResponse,
        teacher_host: str,
        teacher_port: int,
    ) -> None:
        screen_w, screen_h = get_screen_size()
        bw = self.bw_tracker.sample()
        wifi = get_wifi_info()
        hello = {
            "type": MSG_HELLO,
            "lab_key": self.lab_key,
            "client_id": self.client_id,
            "name": self.display_name,
            "hostname": self.hostname,
            "username": self.username,
            "ip": get_local_ip(),
            "mac": bw.get("mac", ""),
            "connection_kind": bw.get("connection_kind", "Unknown"),
            "wifi": wifi,
            "is_admin": self.is_admin,
            "screen_width": screen_w,
            "screen_height": screen_h,
        }
        await ws.send_str(json_dumps(hello))
        print(f"[Student] เชื่อมต่อเครื่องครู {teacher_host}:{teacher_port} สำเร็จ (ID: {self.client_id})")

        tasks = [
            asyncio.create_task(self._telemetry_loop(ws)),
            asyncio.create_task(self._screen_loop(ws)),
            asyncio.create_task(self._recv_loop(session, ws, teacher_host, teacher_port)),
        ]
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                exc = t.exception()
                if exc:
                    raise exc
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()

    async def _telemetry_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        loop = asyncio.get_running_loop()
        tick = 0
        cached_wifi = get_wifi_info()
        cached_procs: list[str] = []
        while not ws.closed:
            bw = await loop.run_in_executor(None, self.bw_tracker.sample)
            cpu = await loop.run_in_executor(None, self.cpu_tracker.sample_percent)
            mem = await loop.run_in_executor(None, get_memory_info)
            fg_win = await loop.run_in_executor(None, get_foreground_window_title)
            if tick % 10 == 0:
                cached_wifi = await loop.run_in_executor(None, get_wifi_info)
            if tick % 3 == 0:
                pmap = await loop.run_in_executor(None, get_process_map)
                cached_procs = sorted({p for p in pmap.values() if p})[:80]
            tick += 1

            payload = {
                "type": MSG_TELEMETRY,
                "client_id": self.client_id,
                "ts": time.time(),
                "down_bps": bw["down_bps"],
                "up_bps": bw["up_bps"],
                "session_in_bytes": bw["session_in_bytes"],
                "session_out_bytes": bw["session_out_bytes"],
                "total_in_bytes": bw["total_in_bytes"],
                "total_out_bytes": bw["total_out_bytes"],
                "connection_kind": bw["connection_kind"],
                "mac": bw["mac"],
                "wifi": cached_wifi,
                "cpu_percent": cpu,
                "ram": mem,
                "active_window": fg_win,
                "active_procs": cached_procs,
                "locked": self.locked,
                "internet_blocked": self.internet_blocked,
                "blocked_sites": self.blocked_sites,
                "broadcasting": self.broadcasting,
                "is_admin": self.is_admin,
            }
            await ws.send_str(json_dumps(payload))
            await asyncio.sleep(1.5)

    async def _screen_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        loop = asyncio.get_running_loop()
        while not ws.closed:
            if not self.stream_enabled:
                await asyncio.sleep(0.3)
                continue
            t0 = time.monotonic()
            try:
                jpg, _, _ = await loop.run_in_executor(
                    None, capture_screen_jpeg, self.stream_width, self.stream_quality
                )
                await ws.send_bytes(pack_binary_frame(1, self.client_id, jpg))
            except Exception:
                pass
            interval = 1.0 / max(0.2, min(12.0, self.stream_fps))
            elapsed = time.monotonic() - t0
            await asyncio.sleep(max(0.05, interval - elapsed))

    async def _recv_loop(
        self,
        session: aiohttp.ClientSession,
        ws: aiohttp.ClientWebSocketResponse,
        teacher_host: str,
        teacher_port: int,
    ) -> None:
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(msg.data)
                await self._handle_command(session, ws, data, teacher_host, teacher_port)
            elif msg.type == aiohttp.WSMsgType.BINARY:
                # Teacher broadcast frame
                if self.broadcasting:
                    self.overlay.update_broadcast_frame(msg.data)
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                break

    async def _send_result(self, ws: aiohttp.ClientWebSocketResponse, cmd_id: str, ok: bool, message: str, extra: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "type": MSG_CMD_RESULT,
            "client_id": self.client_id,
            "cmd_id": cmd_id,
            "ok": ok,
            "message": message,
        }
        if extra:
            payload.update(extra)
        await ws.send_str(json_dumps(payload))

    async def _handle_command(
        self,
        session: aiohttp.ClientSession,
        ws: aiohttp.ClientWebSocketResponse,
        data: dict[str, Any],
        teacher_host: str,
        teacher_port: int,
    ) -> None:
        cmd = data.get("cmd") or data.get("type")
        cmd_id = str(data.get("cmd_id", ""))
        loop = asyncio.get_running_loop()

        if cmd == CMD_SET_STREAM:
            self.stream_enabled = bool(data.get("enabled", True))
            self.stream_fps = float(data.get("fps", 1.0))
            self.stream_width = int(data.get("width", 440))
            self.stream_quality = int(data.get("quality", 60))

        elif cmd == CMD_REQUEST_NET_DETAIL:
            net_detail = await loop.run_in_executor(None, get_active_connections, True, 200)
            bw = await loop.run_in_executor(None, self.bw_tracker.sample)
            wifi = await loop.run_in_executor(None, get_wifi_info)
            await ws.send_str(json_dumps({
                "type": MSG_NET_DETAIL,
                "client_id": self.client_id,
                "detail": net_detail,
                "interfaces": bw.get("interfaces", []),
                "wifi": wifi,
            }))

        elif cmd == CMD_LOCK_SCREEN:
            self.locked = bool(data.get("locked", False))
            self.lock_message = str(data.get("message", "หน้าจอถูกล็อกโดยครูผู้สอน"))
            self.overlay.set_locked(self.locked, self.lock_message)
            await self._send_result(ws, cmd_id, True, "ล็อกหน้าจอแล้ว" if self.locked else "ปลดล็อกหน้าจอแล้ว")

        elif cmd == CMD_BROADCAST_START:
            self.broadcasting = True
            self.overlay.start_broadcast()
            await self._send_result(ws, cmd_id, True, "เริ่มรับชมหน้าจอครู")

        elif cmd == CMD_BROADCAST_STOP:
            self.broadcasting = False
            self.overlay.stop_broadcast()
            await self._send_result(ws, cmd_id, True, "หยุดรับชมหน้าจอครูแล้ว")

        elif cmd == CMD_SHOW_MESSAGE:
            title = str(data.get("title", "ประกาศจากครูผู้สอน"))
            message = str(data.get("message", ""))
            duration = int(data.get("duration", 20))
            self.overlay.show_message(title, message, duration)
            await self._send_result(ws, cmd_id, True, "แสดงข้อความประกาศแล้ว")

        elif cmd == CMD_OPEN_URL:
            ok, msg_txt = await loop.run_in_executor(None, open_url, str(data.get("url", "")))
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_LAUNCH_APP:
            ok, msg_txt = await loop.run_in_executor(None, launch_app, str(data.get("command", "")))
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_BLOCK_INTERNET:
            blocked = bool(data.get("blocked", False))
            ok, msg_txt = await loop.run_in_executor(None, set_internet_blocked, blocked, teacher_host)
            if ok:
                self.internet_blocked = blocked
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd in (CMD_BLOCK_SITES, CMD_SET_WEB_FILTER):
            domains = list(data.get("domains", []))
            mode = str(data.get("mode", "blacklist"))
            ok, msg_txt = await loop.run_in_executor(None, set_web_filter, mode, domains)
            if ok:
                self.blocked_sites = domains
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_KILL_PROCESS:
            pid = int(data.get("pid", 0))
            name = str(data.get("name", ""))
            ok, msg_txt = await loop.run_in_executor(None, kill_process, pid, name)
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_GET_PROCESS_LIST:
            procs = await loop.run_in_executor(None, get_detailed_process_list, 150)
            await ws.send_str(json_dumps({
                "type": MSG_PROCESS_LIST,
                "client_id": self.client_id,
                "processes": procs,
            }))

        elif cmd == CMD_TAKE_SNAPSHOT:
            quality = int(data.get("quality", 85))
            jpg, w, h = await loop.run_in_executor(None, capture_screen_jpeg, 1920, quality, True)
            await ws.send_bytes(pack_binary_frame(2, self.client_id, jpg))
            await self._send_result(ws, cmd_id, True, f"ถ่ายภาพหน้าจอสำเร็จ ({w}x{h})")

        elif cmd == CMD_REMOTE_INPUT:
            await loop.run_in_executor(None, handle_remote_input, data)

        elif cmd == CMD_POWER:
            ok, msg_txt = await loop.run_in_executor(None, power_action, str(data.get("action", "")))
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_SEND_FILE:
            ok, msg_txt = await self._download_distributed_file(session, teacher_host, teacher_port, data)
            await self._send_result(ws, cmd_id, ok, msg_txt)

        elif cmd == CMD_COLLECT_FILES:
            ok, msg_txt = await self._upload_collected_files(session, teacher_host, teacher_port, data)
            await self._send_result(ws, cmd_id, ok, msg_txt)

    async def _download_distributed_file(
        self,
        session: aiohttp.ClientSession,
        teacher_host: str,
        teacher_port: int,
        data: dict[str, Any],
    ) -> tuple[bool, str]:
        file_id = str(data.get("file_id", ""))
        filename = os.path.basename(str(data.get("filename", "file.bin")))
        dest_folder = str(data.get("dest_dir", "")).strip()
        if not dest_folder:
            target_dir = _get_desktop_dir() / RECEIVED_DIR_NAME
        elif os.path.isabs(dest_folder):
            target_dir = Path(dest_folder)
        else:
            target_dir = _get_desktop_dir() / dest_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        dest_path = target_dir / filename

        url = f"http://{teacher_host}:{teacher_port}/api/files/distributed/{file_id}"
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                if resp.status != 200:
                    return False, f"ดาวน์โหลดไฟล์ไม่สำเร็จ (HTTP {resp.status})"
                with open(dest_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(65536):
                        f.write(chunk)
            return True, f"บันทึกไฟล์ที่ {dest_path}"
        except Exception as exc:
            return False, f"รับไฟล์ล้มเหลว: {exc}"

    async def _upload_collected_files(
        self,
        session: aiohttp.ClientSession,
        teacher_host: str,
        teacher_port: int,
        data: dict[str, Any],
    ) -> tuple[bool, str]:
        src_folder = str(data.get("source_dir", "Submit")).strip()
        pattern = str(data.get("pattern", "*")).strip() or "*"

        base = Path(src_folder) if os.path.isabs(src_folder) else (_get_desktop_dir() / src_folder)
        if not base.exists():
            return False, f"ไม่พบโฟลเดอร์ {base}"

        matched: list[Path] = []
        for pat in [p.strip() for p in pattern.split(",") if p.strip()]:
            for hit in glob.glob(str(base / pat), recursive=True):
                p = Path(hit)
                if p.is_file():
                    matched.append(p)
        # Deduplicate
        matched = sorted(set(matched))
        if not matched:
            return False, f"ไม่พบไฟล์ใน {base} (เงื่อนไข: {pattern})"

        try:
            if len(matched) == 1:
                upload_name = matched[0].name
                payload_bytes = matched[0].read_bytes()
            else:
                upload_name = f"{self.display_name}_collected.zip"
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for fp in matched:
                        zf.write(fp, arcname=fp.relative_to(base))
                payload_bytes = buf.getvalue()

            form = aiohttp.FormData()
            form.add_field("client_id", self.client_id)
            form.add_field("student_name", self.display_name)
            form.add_field("file", io.BytesIO(payload_bytes), filename=upload_name, content_type="application/octet-stream")

            url = f"http://{teacher_host}:{teacher_port}/api/files/collect"
            async with session.post(url, data=form, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                if resp.status != 200:
                    return False, f"ส่งไฟล์กลับไม่สำเร็จ (HTTP {resp.status})"
            return True, f"ส่งไฟล์งานกลับเครื่องครู {len(matched)} ไฟล์แล้ว ({upload_name})"
        except Exception as exc:
            return False, f"เก็บไฟล์ล้มเหลว: {exc}"
