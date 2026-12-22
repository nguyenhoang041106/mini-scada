ILLEGAL_FUNCTION = 0x01
ILLEGAL_DATA_ADDRESS = 0x02
ILLEGAL_DATA_VALUE = 0x03
SERVER_DEVICE_FAILURE = 0x04

EXCEPTION_NAMES = {
    ILLEGAL_FUNCTION: "illegal function",
    ILLEGAL_DATA_ADDRESS: "illegal data address",
    ILLEGAL_DATA_VALUE: "illegal data value",
    SERVER_DEVICE_FAILURE: "server device failure",
}


class ModbusError(Exception):
    """Base class for everything that can go wrong talking Modbus."""


class ModbusException(ModbusError):
    """The server answered with an exception response."""

    def __init__(self, code, function=None):
        self.code = code
        self.function = function
        name = EXCEPTION_NAMES.get(code, "unknown exception")
        super().__init__(f"Modbus exception {code:02X} ({name})")


class FrameError(ModbusError):
    """Bytes on the wire that are not a valid Modbus TCP message."""


class ConnectionFailed(ModbusError):
    """The TCP connection could not be made, or was lost."""
