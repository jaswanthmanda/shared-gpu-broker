
from datetime import timedelta, timezone

from app.models import Job


class LifecycleManager:

    def __init__(self, clock):
        self.clock = clock

    def process_due_jobs(self, db):
        now = self.clock.now()

        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        running_jobs = db.query(Job).filter(
            Job.status == "running"
        ).all()

        completed = []

        for job in running_jobs:
            if job.started_at is None:
                job.started_at = now
                continue

            started_at = job.started_at

            # SQLite may return a naive datetime.
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=timezone.utc)

            runtime = job.actual_minutes or job.estimated_minutes
            completion_time = started_at + timedelta(minutes=runtime)

            if completion_time <= now:
                job.status = "succeeded"
                job.finished_at = completion_time
                completed.append(job.id)

        db.commit()

        return completed
