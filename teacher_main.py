"""Entry point for the Teacher Server & Web Dashboard."""

from __future__ import annotations

import argparse
import json
import threading
import time
import webbrowser

from aiohttp import web

from common.protocol import BASE_DIR, DEFAULT_DISCOVERY_PORT, DEFAULT_HTTP_PORT, DEFAULT_LAB_KEY, get_local_ip
from teacher.server import TeacherServer


def _load_config_defaults() -> dict:
    cfg_path = BASE_DIR / "teacher_config.json"
    if cfg_path.exists():
        try:
            return json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def parse_args() -> argparse.Namespace:
    cfg = _load_config_defaults()
    parser = argparse.ArgumentParser(description="Smart Lab Control - Teacher Server")
    parser.add_argument("--host", default=cfg.get("host", "0.0.0.0"), help="Bind IP (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(cfg.get("port", DEFAULT_HTTP_PORT)), help="HTTP & WebSocket port")
    parser.add_argument("--discovery-port", type=int, default=int(cfg.get("discovery_port", DEFAULT_DISCOVERY_PORT)), help="UDP discovery port")
    parser.add_argument("--key", default=cfg.get("lab_key", DEFAULT_LAB_KEY), help="Lab security key")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web dashboard")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    server = TeacherServer(
        host=args.host,
        port=args.port,
        discovery_port=args.discovery_port,
        lab_key=args.key,
    )
    local_ip = get_local_ip()
    url = f"http://localhost:{args.port}"
    print("=" * 60)
    print("  Smart Lab AI - Teacher Server")
    print(f"  Dashboard URL : {url}")
    print(f"  LAN/Wi-Fi IP  : http://{local_ip}:{args.port}")
    print(f"  Lab Key       : {args.key}")
    print("=" * 60)

    if not args.no_browser:
        def _open() -> None:
            time.sleep(1.0)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    web.run_app(server.create_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
