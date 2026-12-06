"""Start CampusFlow with Gunicorn using Railway's PORT environment variable.

This launcher reads PORT in Python rather than relying on shell expansion,
so it works both as a Docker CMD and as a Railway custom start command.
"""

import os
import sys
import time


def prepare_database() -> None:
    """Create the database tables (safe to run every time) before the server starts.

    Doing this once here, before Gunicorn starts its workers, means you do not
    need a shell on the hosting service. Set SEED_DEMO=true to also insert the
    sample courses and demo accounts (also safe to repeat).
    """
    from app import create_app
    from app.extensions import db

    app = create_app()
    last_error = None
    for attempt in range(1, 6):
        try:
            with app.app_context():
                db.create_all()
                from app.schema import upgrade_schema
                try:
                    upgrade_schema()
                except Exception as upgrade_error:  # keep the rest of the site running
                    print(f"WARNING: database upgrade step failed: {upgrade_error}", flush=True)
                if os.environ.get("SEED_DEMO", "").lower() == "true":
                    from app.seed import seed_demo
                    seed_demo()
            print("Database is ready.", flush=True)
            return
        except Exception as error:  # database may still be starting up
            last_error = error
            print(f"Database not ready (attempt {attempt}/5): {error}", flush=True)
            time.sleep(3)
    raise SystemExit(f"Could not connect to the database: {last_error}")


def main() -> None:
    prepare_database()

    raw_port = os.environ.get("PORT", "5000")
    try:
        port = int(raw_port)
    except (TypeError, ValueError):
        raise SystemExit(f"Invalid PORT value: {raw_port!r}. PORT must be an integer.")

    if not 1 <= port <= 65535:
        raise SystemExit(f"Invalid PORT value: {port}. Expected a port from 1 to 65535.")

    command = [
        "gunicorn",
        "--bind", f"0.0.0.0:{port}",
        "--workers", "2",
        "--threads", "4",
        "--timeout", "120",
        "run:app",
    ]

    # Replace this process with Gunicorn so the server receives signals directly.
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
