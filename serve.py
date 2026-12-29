"""Production-ready multi-threaded WSGI server launcher (Waitress) for Windows.

Handles concurrent institutional traffic safely without Flask's single-threaded
development server warning or interactive debugger exposure.
"""

import os
import sys

from app import app


def main() -> None:
    host = app.config.get("HOST", "127.0.0.1")
    port = int(app.config.get("PORT", 5000))
    threads = int(app.config.get("WAITRESS_THREADS", 16))
    conn_limit = int(app.config.get("WAITRESS_CONNECTION_LIMIT", 200))
    backlog = int(app.config.get("WAITRESS_BACKLOG", 256))

    print("============================================================")
    print("  Student Assignment & Deadline Tracker V2.0")
    print(f"  Server : Waitress WSGI ({threads} threads, max {conn_limit} conns)")
    print(f"  URL    : http://{host}:{port}")
    print(f"  TZ     : {app.config.get('TIMEZONE', 'Asia/Kolkata')}")
    print("  Debug  : OFF (safe production mode)")
    print("  Stop   : Press Ctrl+C or run STOP.bat")
    print("============================================================")

    try:
        from waitress import serve
    except ImportError:
        print("[WARN] Waitress not installed; falling back to threaded Flask server.", file=sys.stderr)
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
        return

    serve(
        app,
        host=host,
        port=port,
        threads=threads,
        connection_limit=conn_limit,
        backlog=backlog,
        channel_timeout=60,
        cleanup_interval=30,
        ident="SAT-Academic",
    )


if __name__ == "__main__":
    main()
