# Shared GPU Job Broker

A lightweight GPU job broker that accepts GPU workloads, schedules them onto simulated GPU nodes, manages job lifecycles, and tracks infrastructure costs.

The project uses FastAPI, SQLAlchemy, SQLite, and a simulated GPU provider. It supports job submission, scheduling, cancellation, node management, simulated time advancement, cost reporting, and persistence across application restarts.

## 1. Features

- Submit GPU jobs requesting 1, 2, 4, or 8 GPUs.
- Schedule jobs onto GPU nodes based on available capacity.
- Share nodes between jobs belonging to the same team.
- Prevent jobs from different teams from running simultaneously on the same node.
- Prioritize jobs using high, normal, and low priority levels.
- Support job cancellation.
- Simulate job completion without real-time waiting.
- Reap idle nodes after a configurable timeout.
- Enforce a maximum of 10 active nodes.
- Calculate GPU-hours and infrastructure costs.
- Support idempotent job submission.
- Persist jobs, nodes, and simulation time across restarts.
- Replay a workload trace for scheduling analysis.
- Run the application using Docker Compose.

## 2. Technology Stack

| Component             | Technology             |
| --------------------- | ---------------------- |
| Language              | Python 3.10+           |
| API framework         | FastAPI                |
| ORM                   | SQLAlchemy             |
| Database              | SQLite                 |
| Validation            | Pydantic               |
| ASGI server           | Uvicorn                |
| Dependency management | uv                     |
| Testing               | pytest, httpx          |
| Containerization      | Docker, Docker Compose |

## 3. Architecture

The application is organized into API, service, persistence, and provider layers.

```text
                 Client
                   |
                   v
              FastAPI API
                   |
          +--------+--------+
          |        |        |
          v        v        v
      Scheduler Lifecycle  Cost Tracker
          |        |        |
          v        v        v
       Provider  Reaper   Reports
          |
          v
     Fake GPU Provider
          |
          v
      Simulated Nodes

          SQLAlchemy
               |
               v
            SQLite
```

### Main components

| Component                      | Responsibility                          |
| ------------------------------ | --------------------------------------- |
| `app/main.py`                  | API endpoints and application lifecycle |
| `app/models.py`                | Database models                         |
| `app/schemas.py`               | Request and response validation         |
| `app/database.py`              | Database connection and sessions        |
| `app/core/clock.py`            | Simulated clock                         |
| `app/services/scheduler.py`    | Job placement and node allocation       |
| `app/services/provider.py`     | Fake GPU provider                       |
| `app/services/lifecycle.py`    | Job completion processing               |
| `app/services/reaper.py`       | Idle node termination                   |
| `app/services/cost_tracker.py` | GPU usage and cost calculation          |
| `scripts/replay_trace.py`      | Workload trace replay                   |

## 4. GPU Node Types and Pricing

The simulated provider supports three node types.

| Node type | GPU capacity | Hourly cost |
| --------- | -----------: | ----------: |
| gpu-s     |        1 GPU |       $1.00 |
| gpu-m     |       4 GPUs |       $4.50 |
| gpu-l     |       8 GPUs |       $8.50 |

The scheduler selects a node type based on the requested GPU capacity.

When a suitable existing node has enough free capacity, the scheduler attempts to reuse it. Otherwise, it launches a new node, subject to the maximum node limit.

### Scheduling strategy

The scheduler uses a best-fit placement strategy:

1. Find ready nodes with sufficient free GPU capacity.
2. Check team isolation constraints.
3. Prefer the node with the least remaining capacity after allocation.
4. If no suitable node exists, launch a new node.
5. If the maximum number of active nodes is reached, leave the job queued.

Jobs are processed in priority order:

1. High
2. Normal
3. Low

Jobs with the same priority are ordered by creation time.

## 5. Job Lifecycle

Jobs move through the following states:

```text
                +----------+
                |  Queued  |
                +----------+
                      |
                      v
                +----------+
                | Running  |
                +----------+
                 /   |    \
                v    v     v
          Succeeded Failed Cancelled
```

Supported states:

- `queued`: Waiting for available GPU capacity.
- `running`: Assigned to a GPU node.
- `succeeded`: Completed successfully.
- `failed`: Failed.
- `cancelled`: Cancelled by the client.

The simulation clock allows job completion and node cleanup to be processed without waiting for actual elapsed time.

## 6. API Endpoints

Base URL:

```text
http://localhost:8000
```

### Health check

```http
GET /health
```

### Submit a job

```http
POST /api/v1/jobs
Content-Type: application/json
```

Example request:

```json
{
  "idempotency_key": "job-001",
  "team": "Vision",
  "gpus": 2,
  "estimated_minutes": 60,
  "priority": "normal"
}
```

Supported GPU requests: `1`, `2`, `4`, and `8`.

Supported priorities: `low`, `normal`, and `high`.

Repeated submissions with the same idempotency key return the existing job.

### Get a job

```http
GET /api/v1/jobs/{job_id}
```

### List jobs

```http
GET /api/v1/jobs
```

Optional status filter:

```http
GET /api/v1/jobs?status=running
```

### Cancel a job

```http
POST /api/v1/jobs/{job_id}/cancel
```

Queued and running jobs can be cancelled.

### List queued jobs

```http
GET /api/v1/queue
```

### List GPU nodes

```http
GET /api/v1/nodes
```

Returns node capacity, allocated GPUs, free GPUs, status, and running job count.

### Advance simulation time

```http
POST /api/v1/simulation/advance/{minutes}
```

Example:

```http
POST /api/v1/simulation/advance/60
```

Advances simulated time by 60 minutes and processes due jobs and idle nodes.

### Cost report

```http
GET /api/v1/reports/costs
```

Optional time range:

```http
GET /api/v1/reports/costs?start_time=2025-03-03T00:00:00&end_time=2025-03-04T00:00:00
```

The report includes team-level GPU usage and costs, platform overhead, and total provider cost.

## 7. Local Setup

### Prerequisites

- Python 3.10 or later
- uv

### Install dependencies

```bash
uv sync
```

### Run the application

```bash
uv run uvicorn app.main:app --reload --port 8000
```

Open the interactive API documentation:

```text
http://localhost:8000/docs
```

### Database configuration

By default, the application uses:

```text
sqlite:///./data/gpu_broker.db
```

To use another database location, set the `DATABASE_URL` environment variable.

## 8. Docker Setup

### Build and start

```bash
docker compose up -d --build
```

### Check container status

```bash
docker compose ps
```

### View logs

```bash
docker compose logs -f gpu-broker
```

### Stop the application

```bash
docker compose down
```

The Docker Compose configuration uses a named volume:

```text
gpu_broker_data
```

This volume stores the SQLite database under `/app/data`, allowing application data to survive container recreation.

To remove the database volume as well:

```bash
docker compose down -v
```

**Warning:** Removing the volume deletes persisted application data.

## 9. Testing

Run the automated test suite:

```bash
uv run python -m pytest -v
```

The current test suite covers:

- Health check
- Job submission
- Idempotency
- Invalid GPU requests
- Team isolation
- Job cancellation
- Job lifecycle completion
- Idle node reaping
- Cost reporting
- Restart persistence
- Recovery of overdue jobs after restart

## 10. Workload Trace Analysis

The project includes `01a_trace.csv`, a workload trace containing 494 job records across five teams.

The trace replay is used to evaluate scheduling behavior, job outcomes, GPU utilization, and infrastructure cost.

The baseline results from the current implementation:

| Metric                |    Result |
| --------------------- | --------: |
| Total trace records   |       494 |
| Valid GPU requests    |       492 |
| Invalid GPU requests  |         2 |
| Succeeded jobs        |       443 |
| Failed jobs           |        31 |
| Cancelled jobs        |        18 |
| Remaining queued jobs |         0 |
| Total provider cost   | $4,810.48 |

A comparison using shortest-job-first ordering within each priority level produced:

| Metric              |  Baseline |       SJF |
| ------------------- | --------: | --------: |
| Total provider cost | $4,810.48 | $4,777.28 |
| Platform overhead   | $2,536.77 | $2,505.20 |

The SJF comparison reduced total provider cost by approximately $33.20 (0.69%).

However, waiting-time improvements were not uniform across teams. Shortest-job-first scheduling can improve some teams' waiting times while increasing waiting times for others.

## 11. Assumptions and Limitations

- The GPU provider is simulated; no real cloud GPU resources are provisioned.
- Provider node launches are immediate in the current implementation. Real-world startup delays and provider launch failures are not modeled.
- The current implementation does not model interruptible-node reclamation or spot-instance pricing.
- Team isolation prevents jobs belonging to different teams from running simultaneously on the same node. It does not implement persistent node ownership or disk/data wiping between teams.
- The simulation clock is persisted in the database and restored on application startup.
- Provider identifiers and node state are persisted, but the fake provider does not independently reconcile external resources.
- SQLite is used for simplicity and local delivery. A production deployment with concurrent workers would require a more suitable database and coordination strategy.
- The workload replay is a simulation and its results depend on the scheduling and billing assumptions used.

## 12. Future Improvements

- Integrate a real GPU cloud provider.
- Model node startup delays and provider launch failures.
- Implement interruptible nodes and reclamation notices.
- Add persistent team isolation and data cleanup.
- Improve scheduling with fairness-aware policies.
- Add more detailed utilization and cost dashboards.
- Add provider reconciliation and recovery mechanisms.
- Introduce distributed scheduling and database locking.
- Add CI/CD and production deployment automation.

## 13. Project Structure

```text
.
├── app/
│   ├── core/
│   │   └── clock.py
│   ├── services/
│   │   ├── cost_tracker.py
│   │   ├── lifecycle.py
│   │   ├── provider.py
│   │   ├── reaper.py
│   │   └── scheduler.py
│   ├── database.py
│   ├── main.py
│   ├── models.py
│   └── schemas.py
├── data/
├── scripts/
│   └── replay_trace.py
├── tests/
│   ├── conftest.py
│   └── test_api.py
├── 01a_trace.csv
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── uv.lock
└── README.md
```

## AI Tool Usage

ChatGPT was used for code generation and troubleshooting minor issues.

## Total Time Spent

- **Date:** November 28, 2026
- **Development Time:** 5.5 hours
- **AI Tool Usage:** 2.5 hours
