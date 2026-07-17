import time

import pytest
import serial
from fake_serial import FakeSerial

from serial_connection_wrapper import PySignal, SerialConnectionWrapper


class TestPySignal:
    def test_emit_calls_connected_slots(self):
        signal = PySignal()
        received = []
        signal.connect(received.append)

        signal.emit("hello")

        assert received == ["hello"]

    def test_connect_is_idempotent(self):
        signal = PySignal()
        calls = []
        signal.connect(calls.append)
        signal.connect(calls.append)

        signal.emit("x")

        assert calls == ["x"]

    def test_disconnect_stops_delivery(self):
        signal = PySignal()
        received = []
        signal.connect(received.append)
        signal.disconnect(received.append)

        signal.emit("x")

        assert received == []

    def test_emit_survives_slot_exception(self):
        signal = PySignal()
        received = []

        def bad_slot(_value):
            raise RuntimeError("boom")

        signal.connect(bad_slot)
        signal.connect(received.append)

        signal.emit("x")

        assert received == ["x"]


class TestSignalsArePerInstance:
    def test_two_wrappers_do_not_share_callbacks(self):
        wrapper_a = SerialConnectionWrapper(port="COM_A")
        wrapper_b = SerialConnectionWrapper(port="COM_B")
        received_a = []
        received_b = []
        wrapper_a.recv_data.connect(received_a.append)
        wrapper_b.recv_data.connect(received_b.append)

        wrapper_a.recv_data.emit("only for a")

        assert received_a == ["only for a"]
        assert received_b == []


@pytest.fixture
def fake_serial_class(monkeypatch):
    created = []

    def factory(*args, **kwargs):
        fake = FakeSerial(*args, **kwargs)
        created.append(fake)
        return fake

    monkeypatch.setattr(serial, "Serial", factory)
    return created


class TestConnectDisconnect:
    def test_connect_success(self, fake_serial_class):
        wrapper = SerialConnectionWrapper(port="COM3", timeout=0.01)
        connected_events = []
        wrapper.connected.connect(lambda: connected_events.append(True))

        try:
            assert wrapper.connect() is True
            assert wrapper.is_connected() is True
            assert connected_events == [True]
        finally:
            wrapper.disconnect()

    def test_connect_failure_returns_false(self, monkeypatch):
        def raise_serial_exception(*args, **kwargs):
            raise serial.SerialException("port busy")

        monkeypatch.setattr(serial, "Serial", raise_serial_exception)

        wrapper = SerialConnectionWrapper(port="COM3")
        errors = []
        wrapper.error.connect(errors.append)

        assert wrapper.connect() is False
        assert wrapper.is_connected() is False
        assert len(errors) == 1

    def test_disconnect_closes_connection(self, fake_serial_class):
        wrapper = SerialConnectionWrapper(port="COM3", timeout=0.01)
        wrapper.connect()
        fake = fake_serial_class[0]

        wrapper.disconnect()

        assert fake.is_open is False
        assert wrapper.is_connected() is False

    def test_context_manager_connects_and_disconnects(self, fake_serial_class):
        with SerialConnectionWrapper(port="COM3", timeout=0.01) as wrapper:
            assert wrapper.is_connected() is True
            fake = fake_serial_class[0]

        assert fake.is_open is False


class TestSend:
    def test_send_without_connection_fails(self):
        wrapper = SerialConnectionWrapper(port="COM3")

        assert wrapper.send("hi") is False

    def test_send_encodes_as_utf8(self, fake_serial_class):
        wrapper = SerialConnectionWrapper(port="COM3", timeout=0.01)
        wrapper.connect()
        fake = fake_serial_class[0]

        try:
            wrapper.send("ü", timeout=0)  # 'ue' with umlaut
        finally:
            wrapper.disconnect()

        assert bytes(fake.written) == "ü".encode()


class TestRecvWorker:
    def test_incoming_lines_are_emitted(self, fake_serial_class):
        wrapper = SerialConnectionWrapper(port="COM3", timeout=0.01)
        wrapper.connect()
        fake = fake_serial_class[0]
        fake.read_queue.append(b"hello\r\nworld\r\n")

        received = []
        wrapper.recv_data.connect(received.append)

        try:
            deadline = time.time() + 1
            while time.time() < deadline and received != ["hello", "world"]:
                time.sleep(0.01)
        finally:
            wrapper.disconnect()

        assert received == ["hello", "world"]
