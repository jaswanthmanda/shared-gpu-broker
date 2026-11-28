
from datetime import timedelta, timezone

from app.models import Job, Node


IDLE_TIMEOUT_MINUTES = 5


class IdleNodeReaper:

    def __init__(self, provider, clock):
        self.provider = provider
        self.clock = clock

    def reap(self, db):
        now = self.clock.now()
        terminated = []

        nodes = db.query(Node).filter(
            Node.status == "ready"
        ).all()

        for node in nodes:
            running_jobs = db.query(Job).filter(
                Job.node_id == node.id,
                Job.status == "running",
            ).count()

            if running_jobs > 0:
                node.last_idle_at = None
                continue

            if node.last_idle_at is None:
                completed_jobs = db.query(Job).filter(
                    Job.node_id == node.id,
                    Job.status.in_(["succeeded", "failed", "cancelled"]),
                ).all()

                if completed_jobs:
                    idle_start = max(
                        job.finished_at or job.started_at or node.created_at
                        for job in completed_jobs
                    )
                else:
                    idle_start = node.created_at

                node.last_idle_at = idle_start

            idle_since = node.last_idle_at

            if idle_since.tzinfo is None:
                idle_since = idle_since.replace(tzinfo=timezone.utc)

            current_time = now
            if current_time.tzinfo is None:
                current_time = current_time.replace(tzinfo=timezone.utc)

            if current_time - idle_since >= timedelta(
                minutes=IDLE_TIMEOUT_MINUTES
            ):
                self.provider.terminate_node(node.provider_id)
                node.status = "terminated"
                node.terminated_at = current_time
                terminated.append(node.id)

        db.commit()
        return terminated
