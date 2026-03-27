from app import socketio
from flask_socketio import emit
from app.models import db, LogEntry


@socketio.on('connect')
def handle_connect():
    print('Client connected')

@socketio.on('disconnect')
def handle_disconnect():
    print('Client disconnected')

@socketio.on('request_logs')
def handle_request_logs(data=None):
    logs = LogEntry.query.order_by(LogEntry.timestamp.desc()).all()
    emit('logs', [log.to_dict() for log in logs])

@socketio.on('clear_logs')
def handle_clear_logs(data=None):
    """Clear DB and re-fetch from Docker with optional count, then send to requester"""
    from app.log_tailer import load_existing_logs
    from flask import current_app
    count = None
    if data and isinstance(data, dict):
        count = data.get('count')
        if count is not None:
            count = max(50, min(int(count), 5000))
    load_existing_logs(current_app._get_current_object(), count=count)
    logs = LogEntry.query.order_by(LogEntry.timestamp.desc()).all()
    emit('logs', [log.to_dict() for log in logs])