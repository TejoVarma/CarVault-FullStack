import anyio

from app.utils.request_limit import RequestLimitMiddleware


def test_never_runs_more_requests_than_the_limit():
    running = 0
    most_at_once = 0

    async def slow_app(scope, receive, send):
        nonlocal running, most_at_once
        running += 1
        most_at_once = max(most_at_once, running)
        await anyio.sleep(0.05)
        running -= 1

    limited = RequestLimitMiddleware(slow_app, limit=3)

    async def send_ten_requests():
        async with anyio.create_task_group() as group:
            for _ in range(10):
                group.start_soon(limited, {"type": "http"}, None, None)

    anyio.run(send_ten_requests)

    assert most_at_once == 3
    assert running == 0


def test_lifespan_events_are_not_limited():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    limited = RequestLimitMiddleware(app, limit=1)

    async def startup_while_full():
        async with limited.slots:
            await limited({"type": "lifespan"}, None, None)

    anyio.run(startup_while_full)

    assert seen == ["lifespan"]
