"""Run plant and SCADA together:  python -m miniscada

They still talk to each other only through Modbus TCP on the local machine.
"""

import argparse
import asyncio
import logging
import threading

from .plant.__main__ import run as run_plant
from .scada.__main__ import add_web_arguments, serve


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--speed", type=float, default=10.0,
                        help="plant seconds per real second (0.5-60)")
    parser.add_argument("--seed", type=int, default=0, help="seed for sensor noise")
    parser.add_argument("--modbus-port", type=int, default=5020, help="Modbus TCP port")
    add_web_arguments(parser)
    args = parser.parse_args()
    if not 0.5 <= args.speed <= 60:
        parser.error("--speed must be between 0.5 and 60")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    ready, failure, chosen = threading.Event(), [], []

    def on_ready(port):
        chosen.append(port)
        ready.set()

    def plant():
        try:
            asyncio.run(run_plant("127.0.0.1", args.modbus_port, args.speed, args.seed, on_ready))
        except Exception as error:
            failure.append(error)
            ready.set()

    threading.Thread(target=plant, daemon=True).start()
    if not ready.wait(10) or failure:
        parser.exit(1, f"the plant did not start: {failure[0] if failure else 'timed out'}\n")
    try:
        serve(args, "127.0.0.1", chosen[0])
    except OSError as error:
        parser.exit(1, f"cannot open the dashboard port: {error}\n")


if __name__ == "__main__":
    main()
