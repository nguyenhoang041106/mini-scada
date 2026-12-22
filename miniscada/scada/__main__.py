"""Run the SCADA against a controller:  python -m miniscada.scada --plc host:port"""

import argparse
import logging
import threading
from pathlib import Path

from ..modbus.client import ModbusClient
from .core import Scada
from .web import WebServer

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


def add_web_arguments(parser):
    parser.add_argument("--http-port", type=int, default=8000, help="dashboard port")
    parser.add_argument("--http-host", default="127.0.0.1",
                        help="dashboard address (there is no login: keep it local)")
    parser.add_argument("--allow-host", action="append", default=[],
                        help="extra host name browsers may use to reach the dashboard")
    parser.add_argument("--event-log", default="logs/events.jsonl", help="event log file")


def serve(args, plc_host, plc_port, unit_id=1):
    client = ModbusClient(plc_host, plc_port, unit_id=unit_id)
    scada = Scada(client, log_path=args.event_log or None)
    server = WebServer(scada, WEB_DIR, host=args.http_host, port=args.http_port,
                       allow_hosts=args.allow_host)
    server.start()
    logging.info("dashboard at http://%s:%d/  (Ctrl+C to stop)", args.http_host, server.port)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plc", default="127.0.0.1:5020", help="controller as host:port")
    parser.add_argument("--unit", type=int, default=1, help="Modbus unit id")
    add_web_arguments(parser)
    args = parser.parse_args()
    host, _, port = args.plc.rpartition(":")
    if not host or not port.isdigit():
        parser.error("--plc must be host:port")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s scada %(message)s")
    serve(args, host, int(port), args.unit)


if __name__ == "__main__":
    main()
