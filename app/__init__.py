import os
from flask import Flask, render_template
from flask_socketio import SocketIO
from app.models import db, LogEntry

socketio = SocketIO()

def create_app():
    app = Flask(__name__)
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-change-me')
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///clawwatch.db'
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    db.init_app(app)  # ← BIND db TO app HERE
    socketio.init_app(app, cors_allowed_origins="*", async_mode="threading")

    # Register blueprints
    from app.api.logs import bp as logs_bp
    app.register_blueprint(logs_bp, url_prefix='/api/logs')

    # Create tables
    with app.app_context():
        db.create_all()

    # ✅ ROOT ROUTE
    @app.route('/')
    def index():
        return render_template('index.html')

    # Register Socket.IO event handlers
    from app import sockets  # noqa: F401

    # Start log file tailers
    from app.log_tailer import start_tailer
    start_tailer(app)

    return app