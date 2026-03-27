# ClawWatch

**Real-time Log Monitor for NemoClaw / OpenShell Clusters**

ClawWatch is a web-based log viewer that aggregates and displays logs from an [NVIDIA OpenShell](https://github.com/NVIDIA/openshell) Docker container in real time. It pulls both the container's stdout/stderr and the Kubernetes pod logs stored inside the container at `/var/log/pods/`, giving you a unified view of every component in your OpenShell cluster.

---

## Conductor

**Roger** — built with the assistance of:

- **Claude Opus 4.6** (Anthropic)
- **NVIDIA Nemotron-3-Super-120B-A12B-NVFP4**

---

## Features

- **Live log streaming** via Socket.IO — new log entries appear instantly
- **Pod log ingestion** — reads CRI-format logs from CoreDNS, metrics-server, agent-sandbox, OpenShell, and more
- **Configurable log count** — fetch the last 100, 250, 500, 1,000, or 2,000 entries
- **Message text filter** with match highlighting
- **Level filter** — ALL / CRITICAL / ERROR / WARNING / INFO / DEBUG
- **Source filter** — filter by component (OpenShell, CoreDNS, k3s, etcd, etc.)
- **Sort by time** — click the Time column header to toggle newest-first / oldest-first
- **Error & Warning Summary** — groups issues by error code (`E0327`, `W0325`, …) or first N characters, sorted by frequency
- **Export** — download filtered logs as CSV, JSON, or plain text
- **Refresh Logs** — re-fetches fresh entries from Docker on demand

---

## Prerequisites

- **Docker** and **Docker Compose** (v2) installed
- Must be deployed on the **same host** where your OpenShell / NemoClaw container is running (ClawWatch connects via the local Docker socket)

---

## Quick Start

```bash
git clone https://github.com/<your-org>/clawwatch.git
cd clawwatch

# (Optional) configure — see Configuration section below
cp .env.example .env
# Edit .env with your container name, secret key, etc.

docker compose build
docker compose up -d
```

Open **http://localhost:5000** (or `http://<host-ip>:5000` from another machine).

---

## Stopping

```bash
docker compose down
```

## Rebuilding After Changes

```bash
docker compose down
docker compose build --no-cache
docker compose up -d
```

---

## Configuration

Copy `.env.example` to `.env` and edit as needed:

| Variable | Default | Description |
|---|---|---|
| `NEMOCLAW_CONTAINER` | `openshell-cluster-nemoclaw` | Name of the Docker container to monitor |
| `LOG_TAIL_COUNT` | `500` | Number of log entries to load on startup / refresh |
| `SECRET_KEY` | *(must be set)* | Flask secret key — generate one with `python3 -c "import secrets; print(secrets.token_hex(32))"` |

---

## Viewing ClawWatch's Own Logs

```bash
docker compose logs -f          # follow live
docker compose logs --tail=50   # last 50 lines
```

---

## Architecture

```
Browser ──Socket.IO──▶ Flask (port 5000)
                           │
                           ├── Docker SDK ──▶ Container stdout/stderr
                           │
                           └── docker cp ──▶ /var/log/pods/ (CRI pod logs)
                                              ├── coredns
                                              ├── metrics-server
                                              ├── agent-sandbox-controller
                                              ├── openshell server
                                              └── ...
```

**Stack:** Python 3.11 · Flask · Flask-SocketIO · Docker SDK · SQLite

---

## License

[MIT](LICENSE)
