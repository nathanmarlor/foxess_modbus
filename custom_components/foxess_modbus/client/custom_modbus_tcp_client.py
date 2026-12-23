import logging
import select
import socket
import time
from math import ceil
from typing import Any
from typing import cast

from ..vendor.pymodbus import ConnectionException
from ..vendor.pymodbus import ModbusTcpClient

_LOGGER = logging.getLogger(__name__)


class CustomModbusTcpClient(ModbusTcpClient):
    """Custom ModbusTcpClient subclass with some hacks"""

    def __init__(self, delay_on_connect: int | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._delay_on_connect = delay_on_connect

    def connect(self) -> bool:
        was_connected = self.socket is not None
        if not was_connected:
            _LOGGER.debug("Connecting to %s", self.params)
        is_connected = cast(bool, super().connect())
        # pymodbus doesn't disable Nagle's algorithm. This slows down reads quite substantially as the
        # TCP stack waits to see if we're going to send anything else. Disable it ourselves.
        if not was_connected and is_connected:
            assert self.socket is not None
            self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, True)
            if self._delay_on_connect is not None:
                time.sleep(self._delay_on_connect)
        return is_connected

    # Replacement of ModbusTcpClient to use poll rather than select, see
    # https://github.com/nathanmarlor/foxess_modbus/issues/275
    def recv(self, size: int) -> Any:
        """Read data from the underlying descriptor."""
        super(ModbusTcpClient, self).recv(size)
        if not self.socket:
            raise ConnectionException(str(self))

        # socket.recv(size) waits until it gets some data from the host but
        # not necessarily the entire response that can be fragmented in
        # many packets.
        # To avoid split responses to be recognized as invalid
        # messages and to be discarded, loops socket.recv until full data
        # is received or timeout is expired.
        # If timeout expires returns the read data, also if its length is
        # less than the expected size.
        self.socket.setblocking(0)

        timeout = self.comm_params.timeout_connect

        # If size isn't specified read up to 4096 bytes at a time.
        if size is None:
            recv_size = 4096
        else:
            recv_size = size

        data: list[bytes] = []
        data_length = 0
        started = time.monotonic()
        deadline = started + timeout
        poll = select.poll()
        poll.register(self.socket, select.POLLIN)
        while recv_size > 0:
            # poll takes milliseconds. Use one deadline for all fragments.
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not poll.poll(ceil(remaining * 1000)):
                break
            try:
                recv_data = self.socket.recv(recv_size)
            except BlockingIOError:
                continue
            if not recv_data:
                return self._handle_abrupt_socket_close(size, data, time.monotonic() - started)
            data.append(recv_data)
            data_length += len(recv_data)
            if size is not None:
                recv_size = size - data_length

        return b"".join(data)

    def _check_read_buffer(self) -> bytes | None:
        """Check the socket using the configured timeout in seconds."""
        if self.socket is None:
            return None
        poll = select.poll()
        poll.register(self.socket, select.POLLIN)
        if poll.poll(ceil(max(0, self.comm_params.timeout_connect) * 1000)):
            return cast(bytes, self.socket.recv(1024))
        return None
