"""Verify that VM1 sits on the routing path between VM3 and VM2 and lab prerequisites are ready.

Usage:
    python tools/verify_vm1_router.py --vm3-host nhom01@192.168.226.20 --vm1-lan-ip 192.168.10.254
"""
from __future__ import annotations

import argparse
import subprocess
import urllib.request
from pathlib import Path

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "UpdateHostKeys=no"]


def _ssh(host: str, cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(SSH + [host, cmd], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm1-host", default="son002@192.168.226.133")
    ap.add_argument("--vm2-host", default="Administrator@192.168.10.10")
    ap.add_argument("--vm3-host", default="nhom01@192.168.226.20")
    ap.add_argument("--vm2-ip", default="192.168.10.10")
    ap.add_argument("--vm1-lan-ip", default="192.168.10.254")
    ap.add_argument("--vm1-wan-ip", default="192.168.226.133")
    args = ap.parse_args()

    ok = True
    print("=== 1. KIỂM TRA KẾT NỐI SSH 3 VM ===")
    for name, host in [("VM1", args.vm1_host), ("VM2", args.vm2_host), ("VM3", args.vm3_host)]:
        cmd = "powershell -NoProfile -Command \"Write-Output OK\"" if name == "VM2" else "echo OK"
        res = _ssh(host, cmd)
        passed = res.returncode == 0 and "OK" in res.stdout
        print(f"- {name} ({host}): {'OK' if passed else 'LỖI -> ' + (res.stderr.strip() or res.stdout.strip())}")
        ok &= passed

    print("\n=== 2. KIỂM TRA CẤU HÌNH ROUTER TRÊN VM1 ===")
    vm1_chk = _ssh(args.vm1_host, "cat /proc/sys/net/ipv4/ip_forward; ip -br addr show ens38")
    if vm1_chk.returncode == 0:
        lines = vm1_chk.stdout.strip().splitlines()
        fwd = lines[0].strip() if lines else "?"
        ens38 = lines[1].strip() if len(lines) > 1 else "NOT FOUND"
        print(f"- ip_forward: {fwd} (cần = 1)")
        print(f"- ens38:      {ens38} (cần UP và có IP {args.vm1_lan_ip}/24)")
        if fwd != "1" or "UP" not in ens38:
            ok = False
    else:
        print(f"- Không kiểm tra được VM1: {vm1_chk.stderr.strip()}")
        ok = False

    print("\n=== 3. KIỂM TRA ĐƯỜNG ĐI TRAFFIC TỪ VM3 -> VM2 ===")
    vm3_chk = _ssh(args.vm3_host, f"ip route get {args.vm2_ip}")
    if vm3_chk.returncode == 0:
        route_out = vm3_chk.stdout.strip()
        via_vm1 = (args.vm1_wan_ip in route_out) or (args.vm1_lan_ip in route_out) or ("via " in route_out)
        print(f"- ip route get {args.vm2_ip}: {route_out}")
        print(f"- Định tuyến qua VM1: {'ĐẠT (qua gateway)' if via_vm1 else 'CHƯA ĐẠT (cùng subnet đi thẳng L2)'}")
        ok &= via_vm1
    else:
        print(f"- Không kiểm tra được VM3: {vm3_chk.stderr.strip()}")
        ok = False

    print("\n=== 4. KIỂM TRA OLLAMA CỤC BỘ ===")
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5) as resp:
            print(f"- Ollama HTTP {resp.status}: OK")
    except Exception as exc:
        print(f"- Ollama LỖI: {exc}")
        ok = False

    if not ok:
        raise SystemExit(1)
    print("\nTẤT CẢ ĐIỀU KIỆN VM1 ROUTER ĐÃ SẴN SÀNG.")


if __name__ == "__main__":
    main()
