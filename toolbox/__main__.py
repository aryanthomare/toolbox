import uvicorn

from .app import Settings, create_app

settings = Settings.from_env()
# The agent keeps a connection open, and it is only stopped after connections close.
uvicorn.run(create_app(settings), host=settings.host, port=settings.port, timeout_graceful_shutdown=5)
