
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, String, Integer, Float, DateTime, ForeignKey
from app.database import Base


class Node(Base):
    __tablename__ = "nodes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    provider_id = Column(String, unique=True, nullable=False)
    instance_type = Column(String, nullable=False)
    total_gpus = Column(Integer, nullable=False)
    status = Column(String, default="ready", nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    ready_at = Column(DateTime(timezone=True), nullable=True)

    last_idle_at = Column(DateTime(timezone=True), nullable=True)

    hourly_cost = Column(Float, nullable=False, default=0.0)

    terminated_at = Column(DateTime(timezone=True), nullable=True)


class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    idempotency_key = Column(String, unique=True, nullable=False, index=True)

    team = Column(String, nullable=False)
    gpus = Column(Integer, nullable=False)
    estimated_minutes = Column(Integer, nullable=False)
    priority = Column(String, default="normal", nullable=False)
    status = Column(String, default="queued", nullable=False)

    node_id = Column(String, ForeignKey("nodes.id"), nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    actual_minutes = Column(Integer, nullable=True)


class SimulationState(Base):
    __tablename__ = "simulation_state"

    id = Column(Integer, primary_key=True, default=1)
    current_time = Column(DateTime(timezone=True), nullable=False)
