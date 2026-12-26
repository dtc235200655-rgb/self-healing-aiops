"""Collect lab-interface counters without changing training data."""
import argparse
import csv
import ipaddress
import time
from datetime import datetime, timezone
from pathlib import Path

LAB_IPS = ("192.168.10.10", "192.168.10.20")


def counter_row(timestamp, session, interface, sent, received, previous, elapsed):
    ds = dr = tx = rx = ""
    if previous is not None and elapsed > 0:
        # A reset or wrap invalidates the interval.
        if sent >= previous[0] and received >= previous[1]:
            ds, dr = sent - previous[0], received - previous[1]
            tx, rx = round(ds * 8 / elapsed, 2), round(dr * 8 / elapsed, 2)
    return [timestamp, session, "Bandwidth_Hog", interface, sent, received, ds, dr, tx, rx]


def main():
    import psutil
    p = argparse.ArgumentParser(description="Record one lab interface to a new CSV.")
    p.add_argument("--ip", choices=LAB_IPS, required=True)
    p.add_argument("--session", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--duration", type=int, default=150)
    a = p.parse_args()
    if not 1 <= a.duration <= 300:
        p.error("duration must be 1..300 seconds")
    matches = [name for name, addresses in psutil.net_if_addrs().items()
               if any(x.family == __import__("socket").AF_INET and x.address == a.ip for x in addresses)]
    if len(matches) != 1:
        p.error("Expected exactly one interface with the selected lab IP")
    interface = matches[0]
    a.output.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + a.duration
    previous = None
    last = None
    with a.output.open("x", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp_utc", "session_id", "label", "interface",
                         "bytes_sent_total", "bytes_recv_total", "bytes_sent_delta",
                         "bytes_recv_delta", "tx_bps", "rx_bps"])
        try:
            while True:
                counters = psutil.net_io_counters(pernic=True).get(interface)
                if counters is None:
                    raise RuntimeError("Lab interface disappeared")
                now = time.monotonic()
                row = counter_row(datetime.now(timezone.utc).isoformat(), a.session, interface,
                                  counters.bytes_sent, counters.bytes_recv, previous,
                                  now - last if last is not None else 0)
                writer.writerow(row)
                f.flush()
                previous = (counters.bytes_sent, counters.bytes_recv)
                last = now
                if now >= end:
                    break
                time.sleep(min(2, end - now))
        except KeyboardInterrupt:
            pass
    print(a.output)


if __name__ == "__main__":
    main()
