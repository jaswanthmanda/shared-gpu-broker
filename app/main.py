from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.orm import Session
from datetime import datetime
from fastapi import Query

from app.database import Base, engine, get_db, SessionLocal
from app.models import Job, Node, SimulationState
from app.schemas import JobCreate, JobResponse

from app.services.scheduler import Scheduler

from app.core.clock import SimulatedClock
from app.services.reaper import IdleNodeReaper
from app.services.lifecycle import LifecycleManager
from app.services.cost_tracker import CostTracker

from contextlib import asynccontextmanager

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    session_factory = getattr(
        app.state,
        "testing_session_local",
        SessionLocal,
    )

    db = session_factory()

    try:
        state = db.query(SimulationState).filter(
            SimulationState.id == 1
        ).first()

        if state is None:
            state = SimulationState(
                id=1,
                current_time=clock.now(),
            )
            db.add(state)
            db.commit()
        else:
            clock.current_time = state.current_time

        lifecycle.process_due_jobs(db)
        reaper.reap(db)
        schedule_waiting_jobs(db)

    finally:
        db.close()

    yield


app = FastAPI(
    title="Shared GPU Job Broker",
    lifespan=lifespan,
)

clock = SimulatedClock()

scheduler = Scheduler(clock)

lifecycle = LifecycleManager(clock)

reaper = IdleNodeReaper(scheduler.provider, clock)

cost_tracker = CostTracker()


def schedule_waiting_jobs(db: Session):
    queued_jobs = db.query(Job).filter(Job.status == "queued").all()

    priority_order = {
        "high": 0,
        "normal": 1,
        "low": 2,
    }

    queued_jobs.sort(
        key=lambda job: (
            priority_order[job.priority],
            job.created_at,
            job.id,
        )
    )

    for job in queued_jobs:
        scheduler.schedule_job(db, job)


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/api/v1/jobs", response_model=JobResponse)
def submit_job(payload: JobCreate, db: Session = Depends(get_db)):
    existing_job = (
        db.query(Job).filter(Job.idempotency_key == payload.idempotency_key).first()
    )

    if existing_job:
        return existing_job

    job = Job(**payload.model_dump())

    db.add(job)
    db.commit()
    db.refresh(job)

    scheduler.schedule_job(db, job)
    db.refresh(job)

    return job


@app.get("/api/v1/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.id == job_id).first()

    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    return job


@app.get("/api/v1/jobs", response_model=list[JobResponse])
def list_jobs(
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    query = db.query(Job)

    if status:
        allowed_statuses = {
            "queued",
            "running",
            "succeeded",
            "failed",
            "cancelled",
        }

        if status not in allowed_statuses:
            raise HTTPException(
                status_code=400,
                detail="Invalid job status",
            )

        query = query.filter(Job.status == status)

    return query.order_by(Job.created_at).all()


@app.post("/api/v1/simulation/advance/{minutes}")
def advance_time(minutes: int, db: Session = Depends(get_db)):
    if minutes <= 0:
        raise HTTPException(
            status_code=400,
            detail="Minutes must be positive",
        )

    clock.advance(minutes)

    state = db.query(SimulationState).filter(
        SimulationState.id == 1
    ).first()

    if state is None:
        state = SimulationState(id=1)
        db.add(state)

    state.current_time = clock.now()
    db.commit()

    completed_jobs = lifecycle.process_due_jobs(db)
    terminated_nodes = reaper.reap(db)

    if completed_jobs:
        schedule_waiting_jobs(db)

    return {
        "current_time": clock.now().isoformat(),
        "advanced_minutes": minutes,
        "completed_jobs": completed_jobs,
        "terminated_nodes": terminated_nodes,
    }


# @app.get("/api/v1/reports/costs")
# def get_cost_report(db: Session = Depends(get_db)):
#     return cost_tracker.generate_report(db, clock.now())


@app.get("/api/v1/reports/costs")
def get_cost_report(
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
):
    if start_time and end_time and start_time >= end_time:
        raise HTTPException(
            status_code=400,
            detail="start_time must be before end_time",
        )

    try:
        return cost_tracker.generate_report(
            db,
            clock.now(),
            start_time=start_time,
            end_time=end_time,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/v1/queue", response_model=list[JobResponse])
def list_queue(db: Session = Depends(get_db)):
    return db.query(Job).filter(Job.status == "queued").order_by(Job.created_at).all()


@app.get("/api/v1/nodes")
def list_nodes(db: Session = Depends(get_db)):
    nodes = db.query(Node).all()

    result = []

    for node in nodes:
        running_jobs = (
            db.query(Job)
            .filter(
                Job.node_id == node.id,
                Job.status == "running",
            )
            .all()
        )

        allocated_gpus = sum(job.gpus for job in running_jobs)

        result.append(
            {
                "id": node.id,
                "provider_id": node.provider_id,
                "instance_type": node.instance_type,
                "total_gpus": node.total_gpus,
                "allocated_gpus": allocated_gpus,
                "free_gpus": node.total_gpus - allocated_gpus,
                "status": node.status,
                "hourly_cost": node.hourly_cost,
                "running_jobs": len(running_jobs),
            }
        )

    return result

@app.post(
    "/api/v1/jobs/{job_id}/cancel",
    response_model=JobResponse,
)
def cancel_job(job_id: str, db: Session = Depends(get_db)):
    job = db.query(Job).filter(Job.id == job_id).first()

    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status not in ("queued", "running"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel job with status '{job.status}'",
        )

    job.status = "cancelled"
    job.finished_at = clock.now()

    db.commit()
    db.refresh(job)

    schedule_waiting_jobs(db)
    db.refresh(job)

    return job
