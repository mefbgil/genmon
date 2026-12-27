"""Real Paho client, fake loopback MQTT broker. No Genmon/generator started."""
import socket
import threading
import unittest

import paho.mqtt.client as mqtt


def read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise EOFError("MQTT socket closed")
        data.extend(part)
    return bytes(data)


def accept_mqtt(listener):
    listener.settimeout(15)
    conn, _ = listener.accept()
    conn.settimeout(10)
    try:
        assert read_exact(conn, 1) == b"\x10", "CONNECT packet expected"
        remaining = 0
        multiplier = 1
        for _ in range(4):
            digit = read_exact(conn, 1)[0]
            remaining += (digit & 127) * multiplier
            if digit < 128:
                break
            multiplier *= 128
        read_exact(conn, remaining)
        conn.sendall(b"\x20\x02\x00\x00")  # successful CONNACK
        return conn
    except BaseException:
        conn.close()
        raise


class TestPaho(unittest.TestCase):
    def test_initial_broker_outage_and_runtime_recovery(self):
        # Bound but not listening: connection attempts are refused.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            failed = threading.Event()
            connected = threading.Event()
            disconnected = threading.Event()
            client = mqtt.Client(client_id="genmon-isolated-diagnostic")
            client.on_connect_fail = lambda *_: failed.set()
            client.on_connect = lambda _c, _u, _f, rc: connected.set() if rc == 0 else None
            client.on_disconnect = lambda *_: disconnected.set()
            client.reconnect_delay_set(min_delay=1, max_delay=2)
            client.connect_async("127.0.0.1", port, 60)
            client.loop_start()
            try:
                self.assertTrue(failed.wait(10), "initial failure not observed")
                listener.listen(1)
                with accept_mqtt(listener) as first:
                    self.assertTrue(connected.wait(10), "initial retry did not connect")
                    connected.clear()
                self.assertTrue(disconnected.wait(10), "disconnect not observed")
                with accept_mqtt(listener):
                    self.assertTrue(connected.wait(10), "runtime reconnect did not connect")
            finally:
                client.disconnect()
                client.loop_stop()


if __name__ == "__main__":
    unittest.main()
