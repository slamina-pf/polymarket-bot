"""
Helper script to safely stop all bot instances and start a fresh one.
Usage: python restart.py
"""
import os
import sys
import time
import subprocess
import psutil


def stop_all():
    current_pid = os.getpid()
    killed = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if proc.pid == current_pid:
                continue
            cmdline = " ".join(proc.info.get("cmdline") or [])
            if "main.py" in cmdline and "python" in proc.info.get("name", "").lower():
                proc.kill()
                killed.append(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if killed:
        print(f"Stopped {len(killed)} bot instance(s): {killed}")
    else:
        print("No running bot instances found.")
    time.sleep(1)


if __name__ == "__main__":
    stop_all()
    # Remove stale pid file
    pid_file = os.path.join(os.path.dirname(__file__), "bot.pid")
    if os.path.exists(pid_file):
        os.remove(pid_file)
    print("Starting bot...")
    subprocess.Popen([sys.executable, "main.py"], cwd=os.path.dirname(__file__))
