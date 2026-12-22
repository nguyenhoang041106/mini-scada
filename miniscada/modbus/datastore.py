"""The four Modbus data tables."""

from .errors import ILLEGAL_DATA_ADDRESS, ModbusException

BIT_TABLES = ("coils", "discrete_inputs")
WORD_TABLES = ("holding", "inputs")


class DataStore:
    """Coils, discrete inputs, holding registers and input registers.

    Addresses are the zero-based protocol addresses that travel on the wire.
    The store is not locked: the plant process changes it and serves it from
    one asyncio event loop.
    """

    def __init__(self, coils=0, discrete_inputs=0, holding=0, inputs=0):
        self._tables = {
            "coils": [False] * coils,
            "discrete_inputs": [False] * discrete_inputs,
            "holding": [0] * holding,
            "inputs": [0] * inputs,
        }

    def size(self, table):
        return len(self._tables[table])

    def check(self, table, address, count):
        if address < 0 or count < 0 or address + count > len(self._tables[table]):
            raise ModbusException(ILLEGAL_DATA_ADDRESS)

    def read(self, table, address, count):
        self.check(table, address, count)
        return self._tables[table][address:address + count]

    def write(self, table, address, values):
        values = list(values)
        self.check(table, address, len(values))
        if table in BIT_TABLES:
            values = [bool(v) for v in values]
        else:
            values = [int(v) for v in values]
            if any(not 0 <= v <= 0xFFFF for v in values):
                raise ValueError("register values must fit in 16 bits")
        self._tables[table][address:address + len(values)] = values
