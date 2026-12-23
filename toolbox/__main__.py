import uvicorn

from .app import Settings, create_app

settings = Settings.from_env()
uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
