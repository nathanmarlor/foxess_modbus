"""TCP timeout and fragmentation tests."""

from unittest.mock import MagicMock
from unittest.mock import call
from unittest.mock import patch

from custom_components.foxess_modbus.client import custom_modbus_tcp_client as tcp
from custom_components.foxess_modbus.vendor.pymodbus import ModbusSocketFramer


def _tcp() -> tcp.CustomModbusTcpClient:
    client = tcp.CustomModbusTcpClient(delay_on_connect=None, host="192.0.2.1", framer=ModbusSocketFramer, timeout=3)
    client.socket = MagicMock()
    return client


def test_fragmented_response_has_one_deadline() -> None:
    client = _tcp()
    client.socket.recv.side_effect = [b"ab", BlockingIOError(), b"cd"]
    with patch.object(tcp, "time") as clock, patch.object(tcp, "select") as selector:
        clock.monotonic.side_effect = [10, 10, 10.5, 12.875]
        poll = selector.poll.return_value.poll
        poll.return_value = [(1, 1)]
        assert client.recv(4) == b"abcd"
        assert poll.call_args_list == [call(3000), call(2500), call(125)]


def test_partial_and_empty_timeout() -> None:
    client = _tcp()
    client.socket.recv.return_value = b"a"
    with patch.object(tcp, "time") as clock, patch.object(tcp, "select") as selector:
        clock.monotonic.side_effect = [0, 0, 2.9995, 5, 5]
        poll = selector.poll.return_value.poll
        poll.side_effect = [[(1, 1)], [], [], []]
        assert client.recv(4) == b"a"
        assert client.recv(1) == b""
        assert client._check_read_buffer() is None  # noqa: SLF001
        assert poll.call_args_list == [call(3000), call(1), call(3000), call(3000)]
