from flask import Blueprint, jsonify
from app.models import LogEntry

bp = Blueprint('logs', __name__)

@bp.route('/')
def get_logs():
    logs = LogEntry.query.order_by(LogEntry.timestamp.desc()).limit(50).all()
    return jsonify([log.to_dict() for log in logs])

@bp.route('/<int:log_id>')
def get_log(log_id):
    log = LogEntry.query.get_or_404(log_id)
    return jsonify(log.to_dict())