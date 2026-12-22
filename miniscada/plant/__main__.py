"""Run the plant as a Modbus TCP server:  python -m miniscada.plant"""

import argparse
import asyncio
import logging

from ..modbus.server import ModbusServer
from .simulator import PlantSimulator

TICK_S = 0.1


async def run(host, port, speed, seed, ready=None):
    simulator = PlantSimulator(seed=seed)
    server = ModbusServer(simulator.store, host=host, port=port)
    await server.start()
    logging.info("Modbus TCP server on %s:%d, plant time runs %gx", host, server.port, speed)
    if ready:
        ready(server.port)
    loop = asyncio.get_running_loop()
    next_tick = loop.time()
    owed = 0.0
    try:
        while True:
            # A scan never covers more than 0.1 s of plant time.
            owed += speed * TICK_S
            while owed >= 0.1 - 1e-9:
                simulator.step(0.1)
                owed -= 0.1
            next_tick = max(next_tick + TICK_S, loop.time())
            await asyncio.sleep(next_tick - loop.time())
    finally:
        await server.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1",
                        help="address to listen on (Modbus has no password: keep it local)")
    parser.add_argument("--port", type=int, default=5020, help="TCP port (the standard 502 needs root)")
    parser.add_argument("--speed", type=float, default=10.0, help="plant seconds per real second (0.5-60)")
    parser.add_argument("--seed", type=int, default=0, help="seed for sensor noise")
    args = parser.parse_args()
    if not 0.5 <= args.speed <= 60:
        parser.error("--speed must be between 0.5 and 60")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s plant %(message)s")
    try:
        asyncio.run(run(args.host, args.port, args.speed, args.seed))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
