"""Bounded lab-only TCP load. Fixed addresses, port, rate and duration."""
import argparse
import socket
import time

SERVER = "192.168.10.10"
CLIENT = "192.168.10.20"
PORT = 5201
RATE_BYTES = 5_000_000 / 8
DURATION = 120
MAX_BYTES = int(RATE_BYTES * DURATION)
CHUNK = 16_384


def serve():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((SERVER, PORT))
        sock.listen(1)
        sock.settimeout(180)
        print(f"Listening on {SERVER}:{PORT}; Ctrl+C to stop", flush=True)
        conn, peer = sock.accept()
        with conn:
            if peer[0] != CLIENT:
                raise ValueError("Unexpected peer; connection closed")
            conn.settimeout(5)
            deadline = time.monotonic() + DURATION + 10
            total = 0
            while total < MAX_BYTES and time.monotonic() < deadline:
                data = conn.recv(min(CHUNK, MAX_BYTES - total))
                if not data:
                    break
                total += len(data)
            print(f"Received {total} bytes")


def send():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.bind((CLIENT, 0))
        sock.connect((SERVER, PORT))
        start = time.monotonic()
        next_send = start
        total = 0
        payload = bytes(CHUNK)
        while total < MAX_BYTES:
            size = min(CHUNK, MAX_BYTES - total)
            next_send = max(next_send, time.monotonic()) + size / RATE_BYTES
            if next_send > start + DURATION:
                break
            time.sleep(max(0, next_send - time.monotonic()))
            if time.monotonic() > start + DURATION + 0.1:
                break
            sock.sendall(payload[:size])
            total += size
        print(f"Sent {total} bytes in {time.monotonic()-start:.2f}s")


def main():
    p = argparse.ArgumentParser(description="Fixed 5 Mbit/s, 120s lab TCP test")
    p.add_argument("mode", choices=["server", "client"])
    a = p.parse_args()
    try:
        serve() if a.mode == "server" else send()
    except KeyboardInterrupt:
        print("Stopped")
        return 130
    except (OSError, ValueError) as exc:
        print(f"Stopped: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
