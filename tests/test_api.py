from fastapi.testclient import TestClient

from app.main import app, clock

from datetime import timezone

from app.models import Job, Node, SimulationState
from app.core.clock import SimulatedClock

from datetime import timedelta

from app.services.lifecycle import LifecycleManager
from app.models import SimulationState

def test_health_check(client):
    response = client.get("/health")

    assert response.status_code == 200


def test_submit_job(client):
    payload = {
        "idempotency_key": "pytest-job-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 10,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    assert response.status_code == 200
    assert response.json()["team"] == "Vision"
    assert response.json()["gpus"] == 2


def test_idempotency(client):
    payload = {
        "idempotency_key": "pytest-idempotency-001",
        "team": "NLP",
        "gpus": 1,
        "estimated_minutes": 15,
        "priority": "high",
    }

    first = client.post("/api/v1/jobs", json=payload)
    second = client.post("/api/v1/jobs", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]


def test_invalid_gpu_request(client):
    payload = {
        "idempotency_key": "pytest-invalid-001",
        "team": "Vision",
        "gpus": 3,
        "estimated_minutes": 10,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    assert response.status_code == 422


def test_team_isolation(client):
    vision_job = {
        "idempotency_key": "pytest-vision-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 10,
        "priority": "normal",
    }

    nlp_job = {
        "idempotency_key": "pytest-nlp-001",
        "team": "NLP",
        "gpus": 2,
        "estimated_minutes": 10,
        "priority": "normal",
    }

    vision_response = client.post("/api/v1/jobs", json=vision_job)
    nlp_response = client.post("/api/v1/jobs", json=nlp_job)

    assert vision_response.json()["status"] == "running"
    assert nlp_response.json()["status"] == "running"

    nodes_response = client.get("/api/v1/nodes")

    assert nodes_response.status_code == 200

    nodes = nodes_response.json()
    assert len(nodes) == 2


def test_cancel_running_job(client):
    payload = {
        "idempotency_key": "pytest-cancel-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 20,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    job_id = response.json()["id"]

    cancel_response = client.post(f"/api/v1/jobs/{job_id}/cancel")

    assert cancel_response.status_code == 200

    job_response = client.get(f"/api/v1/jobs/{job_id}")

    assert job_response.json()["status"] == "cancelled"

    nodes_response = client.get("/api/v1/nodes")
    nodes = nodes_response.json()

    assert nodes[0]["allocated_gpus"] == 0


def test_job_lifecycle_completion(client):
    payload = {
        "idempotency_key": "pytest-lifecycle-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 5,
        "priority": "normal",
    }

    submit_response = client.post("/api/v1/jobs", json=payload)

    assert submit_response.status_code == 200

    job_id = submit_response.json()["id"]

    assert submit_response.json()["status"] == "running"

    # Advance simulated time by 6 minutes
    advance_response = client.post("/api/v1/simulation/advance/6")

    assert advance_response.status_code == 200

    job_response = client.get(f"/api/v1/jobs/{job_id}")

    assert job_response.status_code == 200
    assert job_response.json()["status"] == "succeeded"


def test_idle_node_reaping(client):
    payload = {
        "idempotency_key": "pytest-reaper-001",
        "team": "Vision",
        "gpus": 1,
        "estimated_minutes": 1,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == "running"

    # Complete the job. The reaper detects the idle node.
    client.post("/api/v1/simulation/advance/2")

    # Advance beyond the configured 5-minute idle timeout.
    advance_response = client.post("/api/v1/simulation/advance/6")

    assert advance_response.status_code == 200

    nodes_response = client.get("/api/v1/nodes")
    nodes = nodes_response.json()

    assert nodes[0]["status"] == "terminated"


def test_cost_report(client):
    payload = {
        "idempotency_key": "pytest-cost-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 5,
        "priority": "normal",
    }

    submit_response = client.post("/api/v1/jobs", json=payload)

    assert submit_response.status_code == 200
    assert submit_response.json()["status"] == "running"

    # Run the job for 5 simulated minutes.
    client.post("/api/v1/simulation/advance/5")

    # Request the cost report.
    report_response = client.get("/api/v1/reports/costs")

    assert report_response.status_code == 200

    report = report_response.json()

    assert "team_costs" in report
    assert "gpu_hours" in report
    assert "platform_overhead" in report
    assert "total_provider_cost" in report

    assert report["gpu_hours"]["Vision"] > 0
    assert report["total_provider_cost"] > 0

    # Team costs + platform overhead must equal provider cost.
    total_allocated = sum(report["team_costs"].values())
    total_accounted = total_allocated + report["platform_overhead"]

    assert abs(total_accounted - report["total_provider_cost"]) < 0.0001


def test_restart_safety(client):
    payload = {
        "idempotency_key": "pytest-restart-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 30,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == "running"

    job_id = response.json()["id"]

    # Advance simulated time.
    client.post("/api/v1/simulation/advance/15")

    # Read persisted state from the database.
    TestingSessionLocal = client.app.state.testing_session_local
    db = TestingSessionLocal()

    try:
        saved_job = db.query(Job).filter(Job.id == job_id).first()
        saved_node = db.query(Node).filter(Node.id == saved_job.node_id).first()
        saved_time = db.query(SimulationState).filter(SimulationState.id == 1).first()

        assert saved_job is not None
        assert saved_job.status == "running"

        assert saved_node is not None
        assert saved_node.status == "ready"

        assert saved_time is not None

        # Simulate a new application clock after restart.
        restored_clock = SimulatedClock(start_time=saved_time.current_time)

        assert restored_clock.now() == saved_time.current_time

    finally:
        db.close()


def test_recover_overdue_job_after_restart(client):
    payload = {
        "idempotency_key": "pytest-recovery-001",
        "team": "Vision",
        "gpus": 2,
        "estimated_minutes": 10,
        "priority": "normal",
    }

    response = client.post("/api/v1/jobs", json=payload)

    assert response.status_code == 200
    assert response.json()["status"] == "running"

    job_id = response.json()["id"]

    TestingSessionLocal = client.app.state.testing_session_local
    db = TestingSessionLocal()

    try:
        # Simulate the clock advancing while the application is stopped.
        saved_time = db.query(SimulationState).filter(
            SimulationState.id == 1
        ).first()

        if saved_time is None:
            saved_time = SimulationState(
                id=1,
                current_time=clock.now(),
            )
            db.add(saved_time)
            db.commit()
            db.refresh(saved_time)

        saved_time.current_time = (
            saved_time.current_time + timedelta(minutes=15)
        )
        db.commit()

        # Simulate restoring the clock after restart.
        restored_clock = SimulatedClock(start_time=saved_time.current_time)

        recovery = LifecycleManager(restored_clock)
        completed = recovery.process_due_jobs(db)

        assert job_id in completed

        recovered_job = db.query(Job).filter(Job.id == job_id).first()

        assert recovered_job.status == "succeeded"

    finally:
        db.close()
