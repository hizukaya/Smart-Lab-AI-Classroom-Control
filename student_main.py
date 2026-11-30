"""Entry point for the Student Agent."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import sys

from common.protocol import BASE_DIR, DATA_DIR, DEFAULT_DISCOVERY_PORT, DEFAULT_HTTP_PORT, DEFAULT_LAB_KEY
from student.agent import StudentAgent


def _setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / "student_agent.log"
    handlers: list[logging.Handler] = [
        RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    ]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers,
    )


def _load_config_defaults() -> dict:
    cfg_path = BASE_DIR / "student_config.json"
    if cfg_path.exists():
        try:
            return json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def parse_args() -> argparse.Namespace:
    cfg = _load_config_defaults()
    parser = argparse.ArgumentParser(description="Smart Lab Control - Student Agent")
    parser.add_argument("--server", default=cfg.get("server", ""), help="Teacher server IP/hostname (auto-discovers if omitted)")
    parser.add_argument("--port", type=int, default=int(cfg.get("port", DEFAULT_HTTP_PORT)), help="Teacher server HTTP/WS port")
    parser.add_argument("--discovery-port", type=int, default=int(cfg.get("discovery_port", DEFAULT_DISCOVERY_PORT)), help="UDP discovery port")
    parser.add_argument("--key", default=cfg.get("lab_key", DEFAULT_LAB_KEY), help="Lab security key")
    parser.add_argument("--name", default=cfg.get("name", ""), help="Custom display name for this PC")
    return parser.parse_args()


def main() -> None:
    _setup_logging()
    args = parse_args()
    agent = StudentAgent(
        teacher_host=args.server,
        teacher_port=args.port,
        discovery_port=args.discovery_port,
        lab_key=args.key,
        display_name=args.name,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        agent.stop()
        sys.exit(0)


if __name__ == "__main__":
    main()
