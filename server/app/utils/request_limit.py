import asyncio


class RequestLimitMiddleware:
    """Let at most `limit` requests run at once; the rest wait their turn.

    Each request can hold a database connection from its first query until
    get_db closes the session, which happens only after FastAPI has also
    validated the response on a thread pool worker. With more requests in
    flight than connections, finished requests wait for a worker while every
    worker waits for a connection, and nothing moves until the pool times out.
    Keeping the limit at or below the pool size means every running request
    can always get a connection. Waiting here costs no thread and no
    connection.
    """

    def __init__(self, app, limit: int):
        self.app = app
        self.slots = asyncio.Semaphore(limit)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        async with self.slots:
            await self.app(scope, receive, send)
