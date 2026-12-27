"""Check process existence only; does not probe or command the generator."""
import sys

import psutil

def core_running(processes):
    expected = {"/app/genmon/genmon.py", "/app/genmon/genserv.py"}
    for p in processes:
        try:
            if p.status() != psutil.STATUS_ZOMBIE:
                expected.difference_update(p.cmdline())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return not expected

if __name__ == "__main__":
    sys.exit(0 if core_running(psutil.process_iter()) else 1)
