
from datetime import timezone

from app.models import Job, Node


class CostTracker:

    @staticmethod
    def normalize(dt):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt

    def generate_report(self, db, now, start_time=None, end_time=None):
        now = self.normalize(now)
        report_end = self.normalize(end_time) if end_time else now

        if report_end > now:
            raise ValueError("Report end time cannot be in the future")

        team_costs = {}
        gpu_hours = {}
        platform_overhead = 0.0
        total_provider_cost = 0.0

        nodes = db.query(Node).all()

        for node in nodes:
            node_start = self.normalize(node.created_at)
            node_end = self.normalize(node.terminated_at) if node.terminated_at else now

            window_start = (
                self.normalize(start_time) if start_time else node_start
            )
            window_end = report_end

            overlap_start = max(node_start, window_start)
            overlap_end = min(node_end, window_end)

            if overlap_end <= overlap_start:
                continue

            overlap_seconds = (overlap_end - overlap_start).total_seconds()
            lifetime_seconds = max(0, (node_end - node_start).total_seconds())

            # Apply the 10-minute minimum only in the window containing launch.
            minimum_topup = 0
            if window_start <= node_start < window_end:
                minimum_topup = max(0, 600 - lifetime_seconds)

            billed_seconds = overlap_seconds + minimum_topup
            node_cost = billed_seconds / 3600 * node.hourly_cost

            total_provider_cost += node_cost

            jobs = (
                db.query(Job)
                .filter(
                    Job.node_id == node.id,
                    Job.started_at.isnot(None),
                )
                .all()
            )

            team_gpu_seconds = {}

            for job in jobs:
                job_start = self.normalize(job.started_at)
                job_end = self.normalize(job.finished_at) if job.finished_at else now

                usage_start = max(job_start, overlap_start)
                usage_end = min(job_end, overlap_end)

                if usage_end <= usage_start:
                    continue

                runtime_seconds = (usage_end - usage_start).total_seconds()
                usage = job.gpus * runtime_seconds

                team_gpu_seconds[job.team] = (
                    team_gpu_seconds.get(job.team, 0) + usage
                )

                gpu_hours[job.team] = (
                    gpu_hours.get(job.team, 0) + usage / 3600
                )

            capacity_seconds = node.total_gpus * billed_seconds
            allocated_seconds = sum(team_gpu_seconds.values())

            # Prevent team allocations from exceeding the node's total cost.
            used_ratio = (
                min(1.0, allocated_seconds / capacity_seconds)
                if capacity_seconds > 0 else 0
            )

            if allocated_seconds > 0:
                for team, usage in team_gpu_seconds.items():
                    cost_share = node_cost * used_ratio * (
                        usage / allocated_seconds
                    )
                    team_costs[team] = team_costs.get(team, 0) + cost_share

            platform_overhead += node_cost * (1 - used_ratio)

        return {
            "team_costs": {
                team: round(cost, 4) for team, cost in team_costs.items()
            },
            "gpu_hours": {
                team: round(hours, 4) for team, hours in gpu_hours.items()
            },
            "platform_overhead": round(platform_overhead, 4),
            "total_provider_cost": round(total_provider_cost, 4),
        }
