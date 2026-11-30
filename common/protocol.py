"""Shared protocol constants, defaults, and helpers."""

from __future__ import annotations

import json
import socket
import struct
from pathlib import Path
import sys
from typing import Any

APP_NAME = "Smart Lab Control"
APP_VERSION = "2.1.0"

DEFAULT_HTTP_PORT = 8765
DEFAULT_DISCOVERY_PORT = 8766
DEFAULT_LAB_KEY = "lab-control-2026"

DISCOVERY_MAGIC_REQUEST = "LABCTRL_DISCOVER_V1"
DISCOVERY_MAGIC_RESPONSE = "LABCTRL_TEACHER_V1"

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)
DATA_DIR = BASE_DIR / "data"
COLLECTED_DIR = BASE_DIR / "collected"
RECEIVED_DIR_NAME = "LabFiles"

# Message types exchanged over WebSocket
MSG_HELLO = "hello"
MSG_HEARTBEAT = "heartbeat"
MSG_TELEMETRY = "telemetry"
MSG_SCREEN_FRAME = "screen_frame"
MSG_NET_DETAIL = "net_detail"
MSG_CMD_RESULT = "cmd_result"
MSG_FILE_UPLOAD = "file_upload"      # Student -> Teacher (collected work)
MSG_FILE_RECEIVED = "file_received"  # Student ack for distributed file
MSG_PROCESS_LIST = "process_list"    # Student -> Teacher (active processes)
MSG_SNAPSHOT = "snapshot"            # Student -> Teacher (high-res screenshot)

# Commands from Teacher -> Student
CMD_SET_STREAM = "set_stream"            # {enabled, fps, quality, width}
CMD_REQUEST_NET_DETAIL = "request_net_detail"
CMD_LOCK_SCREEN = "lock_screen"          # {locked, message}
CMD_BROADCAST_START = "broadcast_start"  # {fps, width}
CMD_BROADCAST_FRAME = "broadcast_frame"  # binary or base64 frame from teacher
CMD_BROADCAST_STOP = "broadcast_stop"
CMD_SHOW_MESSAGE = "show_message"        # {title, message, duration}
CMD_OPEN_URL = "open_url"                # {url}
CMD_LAUNCH_APP = "launch_app"            # {command}
CMD_BLOCK_INTERNET = "block_internet"    # {blocked, teacher_ip}
CMD_BLOCK_SITES = "block_sites"          # {domains: [...]}
CMD_SET_WEB_FILTER = "set_web_filter"    # {mode: blacklist|whitelist, domains: [...]}
CMD_SEND_FILE = "send_file"              # {filename, data_b64, dest_dir}
CMD_COLLECT_FILES = "collect_files"      # {source_dir, pattern}
CMD_REMOTE_INPUT = "remote_input"        # {event, ...}
CMD_POWER = "power"                      # {action: shutdown|restart|sleep|logoff}
CMD_KILL_PROCESS = "kill_process"        # {pid: int, name: str}
CMD_GET_PROCESS_LIST = "get_process_list"
CMD_TAKE_SNAPSHOT = "take_snapshot"


def get_local_ip() -> str:
    """Best-effort detection of the primary outbound LAN/Wi-Fi IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def get_all_local_ipv4() -> list[dict[str, str]]:
    """Return local non-loopback IPv4 addresses and broadcast targets via socket/hostname."""
    ips: list[str] = []
    primary = get_local_ip()
    if primary and not primary.startswith("127."):
        ips.append(primary)
    try:
        _, _, addrlist = socket.gethostbyname_ex(socket.gethostname())
        for ip in addrlist:
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return [{"ip": ip} for ip in ips]


def send_wake_on_lan(mac_address: str, broadcast_ip: str = "255.255.255.255", port: int = 9) -> None:
    """Send a Wake-on-LAN Magic Packet to the given MAC address."""
    cleaned = mac_address.replace(":", "").replace("-", "").replace(".", "").strip()
    if len(cleaned) != 12:
        raise ValueError(f"Invalid MAC address: {mac_address}")
    mac_bytes = bytes.fromhex(cleaned)
    packet = b"\xff" * 6 + mac_bytes * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast_ip, port))


def format_bytes_rate(bps: float) -> str:
    """Human-readable rate string."""
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps / (1024 * 1024):.2f} MB/s"


def json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def pack_binary_frame(frame_type: int, client_id: str, jpeg_bytes: bytes) -> bytes:
    """Pack a binary WebSocket frame: [1B type][2B id_len][id_utf8][jpeg_bytes]."""
    id_bytes = client_id.encode("utf-8")
    return struct.pack("!BH", frame_type, len(id_bytes)) + id_bytes + jpeg_bytes


def unpack_binary_frame(payload: bytes) -> tuple[int, str, bytes]:
    """Unpack a binary WebSocket frame."""
    if len(payload) < 3:
        raise ValueError("Frame too short")
    frame_type, id_len = struct.unpack("!BH", payload[:3])
    end_id = 3 + id_len
    client_id = payload[3:end_id].decode("utf-8", errors="replace")
    return frame_type, client_id, payload[end_id:]
