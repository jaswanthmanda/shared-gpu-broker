
import argparse

from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models import Job, Node
from app.services.provider import FakeGPUProvider, CapacityUnavailable


MAX_NODES = 10


class Scheduler:

    def __init__(self, clock):
        self.provider = FakeGPUProvider()
        self.clock = clock

    def schedule_job(self, db: Session, job: Job):
        # Find existing ready nodes and their allocated GPU count.
        nodes = db.query(Node).filter(Node.status == "ready").all()

        candidates = []

        for node in nodes:
            # Enforce team isolation.
            running_teams = (
                db.query(Job.team)
                .filter(
                    Job.node_id == node.id,
                    Job.status == "running",
                )
                .distinct()
                .all()
            )

            if running_teams and running_teams[0][0] != job.team:
                continue

            allocated = (
                db.query(func.coalesce(func.sum(Job.gpus), 0))
                .filter(
                    Job.node_id == node.id,
                    Job.status == "running",
                )
                .scalar()
            )

            free_gpus = node.total_gpus - allocated

            if free_gpus >= job.gpus:
                candidates.append((free_gpus, node))

        # Best fit: use the node with the least remaining capacity.
        if candidates:
            _, selected_node = min(
                candidates,
                key=lambda item: item[0] - job.gpus,
            )

            job.node_id = selected_node.id
            job.status = "running"

            job.started_at = self.clock.now()
            job.actual_minutes = job.estimated_minutes

            db.commit()
            return

        # No existing node can accommodate the job.
        active_nodes = db.query(Node).filter(
            Node.status != "terminated"
        ).count()

        if active_nodes >= MAX_NODES:
            return

        # Choose the smallest node type that fits.
        node_type = {
            1: "gpu-s",
            2: "gpu-m",
            4: "gpu-m",
            8: "gpu-l",
        }[job.gpus]

        try:
            result = self.provider.launch_node(node_type)
        except CapacityUnavailable:
            return

        node = Node(
            provider_id=result["node_id"],
            instance_type=result["instance_type"],
            total_gpus=result["gpus"],
            hourly_cost=result["hourly_cost"],
            created_at=self.clock.now(),
            status="ready",
        )

        db.add(node)
        db.flush()

        job.node_id = node.id
        job.status = "running"

        job.started_at = self.clock.now()
        job.actual_minutes = job.estimated_minutes

        db.commit()
