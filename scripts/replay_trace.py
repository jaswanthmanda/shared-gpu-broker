
import csv
import json
import math
import sys
import argparse
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Make the project root importable when running this script directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.database import Base
from app.models import Job
from app.core.clock import SimulatedClock
from app.services.scheduler import Scheduler
from app.services.reaper import IdleNodeReaper
from app.services.cost_tracker import CostTracker


CSV_FILE = ROOT / "01a_trace.csv"
DB_DIR = ROOT / "data"

PRIORITY_ORDER = {
    "high": 0,
    "normal": 1,
    "low": 2,
}


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def percentile(values, percent):
    if not values:
        return 0

    values = sorted(values)
    index = max(0, math.ceil(percent / 100 * len(values)) - 1)
    return round(values[index], 2)


def load_trace():
    valid_rows = []
    invalid_rows = []

    with CSV_FILE.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)

        for row_number, row in enumerate(reader, start=2):
            try:
                gpus = int(row["gpus"])
                estimated = int(row["estimated_minutes"])
                actual = int(row["actual_minutes"])
                priority = row["priority"].lower()
                outcome = row["outcome"].lower()

                if gpus not in (1, 2, 4, 8):
                    raise ValueError("Invalid GPU request")

                if estimated <= 0 or actual <= 0:
                    raise ValueError("Invalid duration")

                if priority not in PRIORITY_ORDER:
                    raise ValueError("Invalid priority")

                if outcome not in ("succeeded", "failed", "cancelled"):
                    raise ValueError("Invalid outcome")

                valid_rows.append({
                    "row_number": row_number,
                    "submitted_at": parse_time(row["submitted_at"]),
                    "team": row["team"],
                    "gpus": gpus,
                    "estimated_minutes": estimated,
                    "actual_minutes": actual,
                    "priority": priority,
                    "outcome": outcome,
                })

            except (ValueError, TypeError, KeyError) as exc:
                invalid_rows.append({
                    "row": row_number,
                    "reason": str(exc),
                })

    valid_rows.sort(key=lambda row: row["submitted_at"])
    return valid_rows, invalid_rows


def main(policy):
    rows, invalid_rows = load_trace()

    if not rows:
        raise RuntimeError("No valid trace records found")

    db_file = DB_DIR / f"gpu_broker_replay_{policy}.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)

    # Start every replay with a clean database.
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_file}{suffix}").unlink(missing_ok=True)

    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    Base.metadata.create_all(bind=engine)

    Session = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
    )

    db = Session()

    try:
        clock = SimulatedClock(rows[0]["submitted_at"])
        scheduler = Scheduler(clock)
        reaper = IdleNodeReaper(scheduler.provider, clock)
        cost_tracker = CostTracker()

        expected_outcomes = {}
        wait_times = defaultdict(list)
        recorded_wait_jobs = set()

        def finish_due_jobs():
            now = clock.now()
            completed = False

            running_jobs = db.query(Job).filter(
                Job.status == "running"
            ).all()

            for job in running_jobs:
                started = job.started_at

                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)

                completion_time = started + timedelta(
                    minutes=job.actual_minutes
                )

                if completion_time <= now:
                    job.status = expected_outcomes[job.id]
                    job.finished_at = completion_time
                    completed = True

            db.commit()
            return completed

        def schedule_queued_jobs():
            queued = db.query(Job).filter(
                Job.status == "queued"
            ).all()

            if policy == "sjf":
                queued.sort(
                    key=lambda job: (
                        PRIORITY_ORDER[job.priority],
                        job.estimated_minutes,
                        job.created_at,
                        job.id,
                    )
                )
            else:
                queued.sort(
                    key=lambda job: (
                        PRIORITY_ORDER[job.priority],
                        job.created_at,
                        job.id,
                    )
                )

            for job in queued:
                scheduler.schedule_job(db, job)

                if job.status == "running" and job.id not in recorded_wait_jobs:
                    job.actual_minutes = expected_outcomes_runtime[job.id]

                    created_at = job.created_at
                    if created_at.tzinfo is None:
                        created_at = created_at.replace(tzinfo=timezone.utc)

                    wait_seconds = (
                        clock.now() - created_at
                    ).total_seconds()

                    wait_times[job.team].append(
                        max(0, wait_seconds / 60)
                    )

                    recorded_wait_jobs.add(job.id)

            db.commit()

        expected_outcomes_runtime = {}

        def process_time(timestamp):
            clock.current_time = timestamp

            completed = finish_due_jobs()

            if completed:
                reaper.reap(db)
                schedule_queued_jobs()

        for row in rows:
            process_time(row["submitted_at"])

            job = Job(
                idempotency_key=f"trace-row-{row['row_number']}",
                team=row["team"],
                gpus=row["gpus"],
                estimated_minutes=row["estimated_minutes"],
                actual_minutes=row["actual_minutes"],
                priority=row["priority"],
                status="queued",
                created_at=row["submitted_at"],
            )

            db.add(job)
            db.commit()
            db.refresh(job)

            expected_outcomes[job.id] = row["outcome"]
            expected_outcomes_runtime[job.id] = row["actual_minutes"]

            schedule_queued_jobs()

        # Drain jobs after the last submission.
        while True:
            running_jobs = db.query(Job).filter(
                Job.status == "running"
            ).all()

            if not running_jobs:
                break

            next_completion = min(
                (
                    job.started_at.replace(tzinfo=timezone.utc)
                    if job.started_at.tzinfo is None
                    else job.started_at
                ) + timedelta(minutes=job.actual_minutes)
                for job in running_jobs
            )

            process_time(next_completion)

        final_time = clock.now()

        all_jobs = db.query(Job).all()

        outcome_counts = defaultdict(int)
        for job in all_jobs:
            outcome_counts[job.status] += 1

        report = cost_tracker.generate_report(db, final_time)

        wait_report = {}
        for team, values in wait_times.items():
            wait_report[team] = {
                "jobs_started": len(values),
                "p50_minutes": percentile(values, 50),
                "p90_minutes": percentile(values, 90),
                "p95_minutes": percentile(values, 95),
            }

        result = {
            "trace": {
                "valid_rows": len(rows),
                "invalid_rows": len(invalid_rows),
                "invalid_details": invalid_rows,
            },
            "simulation": {
                "start_time": rows[0]["submitted_at"].isoformat(),
                "end_time": final_time.isoformat(),
                "total_jobs": len(all_jobs),
                "outcomes": dict(outcome_counts),
                "still_queued": outcome_counts["queued"],
                "policy": policy,
            },
            "wait_time_minutes": wait_report,
            "cost_report": report,
        }

        print(json.dumps(result, indent=2))

    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--policy",
        choices=["baseline", "sjf"],
        default="baseline",
    )

    args = parser.parse_args()
    main(args.policy)
