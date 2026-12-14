"""Always-on supervisor for the analysis-only skill runner.

Runs one complete scheduler cycle immediately, then repeats at a fixed interval.
The scheduler's existing per-skill gates and persisted markers remain authoritative.
"""
import json
import os
import signal
import time

from railway_app.runner import main

_STOP = False


def _handle_stop(signum, frame):
    global _STOP
    _STOP = True


def next_delay(interval_seconds, elapsed_seconds):
    """Keep a steady cycle interval without overlapping scheduler executions."""
    return max(0.0, float(interval_seconds) - float(elapsed_seconds))


def run_forever(interval_seconds=None):
    interval = max(300, int(interval_seconds or os.environ.get(
        "SKILL_RUN_INTERVAL_SECONDS", "900"
    )))
    global _STOP
    _STOP = False
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    print(json.dumps({
        "skill": "backend-supervisor", "status": "started",
        "interval_seconds": interval, "execution": "analysis_only_no_broker_orders"
    }), flush=True)

    while not _STOP:
        started = time.monotonic()
        cycle_status = "success"
        try:
            exit_code = main()
            if exit_code:
                cycle_status = "completed_with_skill_errors"
        except Exception as exc:
            cycle_status = "runner_exception"
            print(json.dumps({
                "skill": "backend-supervisor", "status": cycle_status,
                "error": str(exc)[:1000]
            }), flush=True)
        elapsed = time.monotonic() - started
        delay = next_delay(interval, elapsed)
        print(json.dumps({
            "skill": "backend-supervisor", "status": "cycle_finished",
            "cycle_status": cycle_status, "elapsed_seconds": round(elapsed, 2),
            "next_cycle_in_seconds": round(delay, 2),
            "execution": "analysis_only_no_broker_orders"
        }), flush=True)
        deadline = time.monotonic() + delay
        while not _STOP and time.monotonic() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))

    print(json.dumps({
        "skill": "backend-supervisor", "status": "stopped",
        "execution": "analysis_only_no_broker_orders"
    }), flush=True)


if __name__ == "__main__":
    run_forever()
