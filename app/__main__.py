import uvicorn

from .config import Config

if __name__ == "__main__":
    config = Config()
    bind = "0.0.0.0" if config.container else "127.0.0.1"
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=bind,
        port=config.port,
        proxy_headers=False,
        access_log=False,
        log_level=config.log_level,
        limit_concurrency=64,
        timeout_graceful_shutdown=25,
    )
