"""
app.py — Flask application factory.
Registers all Blueprints, bootstraps fonts, and eagerly loads sessions.
"""
from __future__ import annotations

from flask import Flask

from auth import auth_bp
from grading import grading_bp
from pdf_report import download_fonts, pdf_report_bp
from routes import routes_bp
from session_store import load_all_sessions


def create_app() -> Flask:
    """Instantiate and configure the Flask application."""
    flask_app = Flask(__name__)

    # Register blueprints
    flask_app.register_blueprint(auth_bp)
    flask_app.register_blueprint(grading_bp)
    flask_app.register_blueprint(pdf_report_bp)
    flask_app.register_blueprint(routes_bp)

    # One-time startup tasks
    download_fonts()
    load_all_sessions()

    return flask_app


app: Flask = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
