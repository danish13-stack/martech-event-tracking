"""The collector as a WSGI app, for hosts that only speak WSGI (PythonAnywhere).

FastAPI is an ASGI app; a2wsgi adapts it. To share an existing Flask web app,
mount it under a path prefix in that app's WSGI file:

    from werkzeug.middleware.dispatcher import DispatcherMiddleware
    from collector.wsgi import application as collector
    from utm_builder.app import app as utm
    application = DispatcherMiddleware(utm, {"/api": collector})

Events then go to https://<host>/api/v1/batch. Settings come from environment
variables (see collector/app.py), set them before this module is imported.
"""
from a2wsgi import ASGIMiddleware

from .app import create_app

application = ASGIMiddleware(create_app())
