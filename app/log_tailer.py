import os
import re
import time
import tempfile
import shutil
from datetime import datetime, timezone
from threading import Thread
import docker
from app import socketio
from app.models import db, LogEntry

CONTAINER_NAME = os.environ.get('NEMOCLAW_CONTAINER', 'openshell-cluster-nemoclaw')
POD_LOG_PATH = '/var/log/pods'

# Patterns for parsing log levels from k3s/openshell output
LEVEL_PATTERNS = [
    (re.compile(r'\blevel=error\b', re.IGNORECASE), 'ERROR'),
    (re.compile(r'\blevel=warning\b', re.IGNORECASE), 'WARNING'),
    (re.compile(r'\blevel=info\b', re.IGNORECASE), 'INFO'),
    (re.compile(r'\blevel=debug\b', re.IGNORECASE), 'DEBUG'),
    (re.compile(r'\blevel=fatal\b', re.IGNORECASE), 'CRITICAL'),
    (re.compile(r'^E\d{4}\s', re.MULTILINE), 'ERROR'),       # E0327 ...
    (re.compile(r'^W\d{4}\s', re.MULTILINE), 'WARNING'),     # W0327 ...
    (re.compile(r'^I\d{4}\s', re.MULTILINE), 'INFO'),        # I0327 ...
    # Rust-style log levels (openshell)
    (re.compile(r'\bERROR\b'), 'ERROR'),
    (re.compile(r'\bWARN\b'), 'WARNING'),
    (re.compile(r'\bINFO\b'), 'INFO'),
    (re.compile(r'\bDEBUG\b'), 'DEBUG'),
]

# CRI log line format: <timestamp> <stream> <flag> <message>
CRI_LOG_RE = re.compile(
    r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z\s+'
    r'(stdout|stderr)\s+[FP]\s+(.*)', re.DOTALL
)


def parse_timestamp(line):
    """Extract Docker/CRI timestamp from the beginning of a log line.
    Format: 2026-03-25T13:35:01.128100857Z
    Returns (datetime, rest_of_line) or (None, line) if no timestamp found.
    """
    m = re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z\s?(.*)', line)
    if m:
        ts = datetime.strptime(m.group(1), '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
        return ts, m.group(3)
    return None, line


def parse_cri_line(line):
    """Parse a CRI container log line.
    Returns (timestamp, message) or (None, line) if not CRI format.
    """
    m = CRI_LOG_RE.match(line)
    if m:
        ts = datetime.strptime(m.group(1), '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
        return ts, m.group(4)
    # Fall back to plain timestamp extraction
    return parse_timestamp(line)


def parse_level(line):
    """Extract log level from a log line"""
    for pattern, level in LEVEL_PATTERNS:
        if pattern.search(line):
            return level
    return 'INFO'


def parse_source(line):
    """Try to identify the component from the log line"""
    lower = line.lower()
    if 'openshell' in lower:
        return 'openshell'
    elif 'openclaw' in lower:
        return 'openclaw'
    elif 'etcd' in lower:
        return 'etcd'
    elif 'kubelet' in lower or 'kube-' in lower:
        return 'k8s'
    elif 'k3s' in lower or 'kine' in lower:
        return 'k3s'
    return 'nemoclaw'


def source_from_pod_path(pod_dir, container_name):
    """Derive a readable source name from pod directory structure.
    Pod dirs look like: openshell_my-assistant_<uid> or kube-system_coredns-xxx_<uid>
    """
    parts = pod_dir.split('_', 2)
    ns = parts[0] if len(parts) > 0 else ''
    pod = parts[1] if len(parts) > 1 else pod_dir
    # Use container name if meaningful, otherwise pod name
    label = container_name or pod
    # Clean up common suffixes (hash-like)
    label = re.sub(r'-[0-9a-f]{8,}$', '', label)
    label = re.sub(r'-\d+$', '', label)
    if ns and ns not in ('default',):
        return f"{ns}/{label}"
    return label


def get_docker_client():
    """Create a Docker client, using socket or env config"""
    return docker.from_env()


LOG_TAIL_COUNT = int(os.environ.get('LOG_TAIL_COUNT', '500'))


def copy_pod_logs(container):
    """Copy /var/log/pods from the container to a temp directory.
    Returns path to temp dir, or None on failure.
    """
    tmpdir = tempfile.mkdtemp(prefix='clawwatch_pods_')
    try:
        bits, _ = container.get_archive(POD_LOG_PATH)
        tar_path = os.path.join(tmpdir, 'pods.tar')
        with open(tar_path, 'wb') as f:
            for chunk in bits:
                f.write(chunk)
        import tarfile
        with tarfile.open(tar_path) as tar:
            tar.extractall(tmpdir)
        os.remove(tar_path)
        # The extracted path is tmpdir/pods/
        extracted = os.path.join(tmpdir, 'pods')
        if os.path.isdir(extracted):
            return extracted
        return tmpdir
    except Exception as e:
        print(f"Failed to copy pod logs: {e}")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None


def parse_pod_log_entries(pods_dir, tail_per_file):
    """Parse CRI log files from extracted pod logs directory.
    Returns list of (timestamp, level, source, message) tuples.
    """
    entries = []
    if not pods_dir or not os.path.isdir(pods_dir):
        return entries

    for pod_dir in os.listdir(pods_dir):
        pod_path = os.path.join(pods_dir, pod_dir)
        if not os.path.isdir(pod_path):
            continue
        for container_name in os.listdir(pod_path):
            container_path = os.path.join(pod_path, container_name)
            if not os.path.isdir(container_path):
                continue
            source = source_from_pod_path(pod_dir, container_name)
            # Collect all log files (0.log, 1.log, etc.), read newest first
            log_files = sorted(
                [f for f in os.listdir(container_path) if f.endswith('.log')],
                key=lambda f: int(f.replace('.log', '')) if f.replace('.log', '').isdigit() else 0,
                reverse=True
            )
            collected = 0
            for lf in log_files:
                if collected >= tail_per_file:
                    break
                fpath = os.path.join(container_path, lf)
                try:
                    with open(fpath, 'r', errors='replace') as fh:
                        lines = fh.readlines()
                except Exception:
                    continue
                # Take last N lines from this file
                remaining = tail_per_file - collected
                for line in lines[-remaining:]:
                    line = line.strip()
                    if not line:
                        continue
                    ts, msg = parse_cri_line(line)
                    level = parse_level(msg)
                    # Override source from message content if more specific
                    msg_source = parse_source(msg)
                    if msg_source != 'nemoclaw':
                        source_final = msg_source
                    else:
                        source_final = source
                    entries.append((ts, level, source_final, msg))
                    collected += 1
    return entries


def load_existing_logs(app, count=None):
    """Load container stdout + pod logs into the database"""
    tail = count if count else LOG_TAIL_COUNT
    # Split: half for Docker stdout, half for pod logs (per file)
    docker_tail = tail
    pod_tail_per_file = max(tail // 4, 50)

    with app.app_context():
        LogEntry.query.delete()
        db.session.commit()

        all_entries = []

        # 1. Docker stdout/stderr logs
        try:
            client = get_docker_client()
            container = client.containers.get(CONTAINER_NAME)
            raw_logs = container.logs(timestamps=True, tail=docker_tail).decode('utf-8', errors='replace')
            for line in raw_logs.splitlines():
                line = line.strip()
                if not line:
                    continue
                ts, msg = parse_timestamp(line)
                clean = msg if msg else line
                all_entries.append((ts, parse_level(clean), parse_source(clean), clean))
        except docker.errors.NotFound:
            print(f"Container '{CONTAINER_NAME}' not found — skipping stdout logs")
            container = None
        except Exception as e:
            print(f"Error fetching Docker logs: {e}")
            container = None

        # 2. Pod logs from /var/log/pods inside the container
        try:
            if container is None:
                client = get_docker_client()
                container = client.containers.get(CONTAINER_NAME)
            pods_dir = copy_pod_logs(container)
            if pods_dir:
                pod_entries = parse_pod_log_entries(pods_dir, pod_tail_per_file)
                all_entries.extend(pod_entries)
                print(f"Parsed {len(pod_entries)} pod log entries from {pods_dir}")
                # Clean up temp dir (pods_dir is <tmpdir>/pods)
                tmpdir_root = os.path.dirname(pods_dir)
                shutil.rmtree(tmpdir_root, ignore_errors=True)
        except Exception as e:
            print(f"Error reading pod logs: {e}")

        # Sort all entries by timestamp and take the last N
        all_entries.sort(key=lambda e: e[0] or datetime.min.replace(tzinfo=timezone.utc))
        final = all_entries[-tail:] if len(all_entries) > tail else all_entries

        for ts, level, source, message in final:
            entry = LogEntry(level=level, source=source, message=message)
            if ts:
                entry.timestamp = ts
            db.session.add(entry)

        db.session.commit()
        print(f"Loaded {len(final)} total log entries (docker + pods) from '{CONTAINER_NAME}'")


def tail_container(app):
    """Stream new log lines from the Docker container in real-time"""
    with app.app_context():
        while True:
            try:
                client = get_docker_client()
                container = client.containers.get(CONTAINER_NAME)
                if container.status != 'running':
                    print(f"Container '{CONTAINER_NAME}' is {container.status}, waiting...")
                    time.sleep(15)
                    continue
                print(f"Streaming logs from container '{CONTAINER_NAME}'...")
                for chunk in container.logs(stream=True, follow=True, timestamps=True, since=int(time.time())):
                    line = chunk.decode('utf-8', errors='replace').strip()
                    if not line:
                        continue
                    ts, msg = parse_timestamp(line)
                    clean = msg if msg else line
                    entry = LogEntry(
                        level=parse_level(clean),
                        source=parse_source(clean),
                        message=clean,
                    )
                    if ts:
                        entry.timestamp = ts
                    try:
                        db.session.add(entry)
                        db.session.commit()
                        socketio.emit('new_log', entry.to_dict())
                    except Exception as e:
                        db.session.rollback()
                        print(f"Error saving log: {e}")
            except docker.errors.NotFound:
                print(f"Container '{CONTAINER_NAME}' not found, retrying in 30s...")
                time.sleep(30)
            except Exception as e:
                print(f"Docker log stream error: {e}, retrying in 10s...")
                time.sleep(10)


def start_tailer(app):
    """Load existing logs, then start streaming new ones"""
    load_existing_logs(app)
    thread = Thread(target=tail_container, args=(app,), daemon=True)
    thread.start()
            