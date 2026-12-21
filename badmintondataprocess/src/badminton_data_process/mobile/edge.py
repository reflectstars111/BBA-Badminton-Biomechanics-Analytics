"""Outbound upload lanes. No public listening ports, no storage or authentication bypass."""

import asyncio
import hmac
import json
import logging
import os
import random
import re
import time

LOG = logging.getLogger("bba.ingress")
PART_BYTES = 1024**2
ORIGIN = "http://127.0.0.1:8788/api/v1/"
GATEWAY = "wss://bba-api.reflectstars.dev/api/v1/fast-parts/connect"


def permit(scope: str, lifetime: int) -> str | None:
    secret = os.environ.get("BBA_INGRESS_SECRET", "")
    if len(secret) < 32:
        return None
    expires = int(time.time()) + lifetime
    signature = hmac.digest(secret.encode(), f"{scope}:{expires}".encode(), "sha256")
    return f"{expires}.{signature.hex()}"


async def forward(client, meta, data):
    """The gateway may submit only bounded binary PUTs to the existing authenticated route."""
    if not (
        isinstance(data, bytes)
        and 0 < len(data) <= PART_BYTES
        and re.fullmatch("u_[0-9a-f]{32}", meta["key"])
        and re.fullmatch("[0-9]{1,5}", meta["index"])
        and re.fullmatch("[a-f0-9]{64}", meta["sha"])
        and re.fullmatch(
            "Bearer [a-zA-Z0-9_-]{20,128}", meta["authorization"], re.IGNORECASE
        )
    ):
        raise ValueError("Invalid frame")
    r = await client.put(
        f"transfers/{meta['key']}/parts/{meta['index']}",
        content=data,
        headers={
            "Content-Type": "application/octet-stream",
            "Authorization": meta["authorization"],
            "X-Part-SHA256": meta["sha"],
        },
    )
    return json.dumps({"id": meta["id"], "status": r.status_code, "body": r.text})


async def lane(n, client):
    import httpx
    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException

    await asyncio.sleep(n * 0.2)
    proxy = os.environ.get("BBA_INGRESS_PROXY") or None
    if n < int(os.environ.get("BBA_DIRECT_LANES", "0")):
        proxy = None
    attempt = 0
    while True:
        try:
            async with connect(
                GATEWAY,
                additional_headers={"X-BBA-Permit": permit("connect", 60)},
                proxy=proxy,
                open_timeout=15,
                close_timeout=3,
                ping_interval=25,
                ping_timeout=45,
                compression=None,
                max_size=PART_BYTES,
                max_queue=4,
            ) as ws:
                LOG.info("Connected lane %d", n)
                attempt = 0
                while True:
                    header = await ws.recv()
                    if not isinstance(header, str) or len(header) > 1024:
                        raise ValueError("Invalid header")
                    meta = json.loads(header)
                    data = await asyncio.wait_for(ws.recv(), 50)
                    await ws.send(await forward(client, meta, data))
                    del data, header, meta
        except (
            OSError,
            TimeoutError,
            WebSocketException,
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            # Never log frames, permits or request headers.
            status = getattr(getattr(exc, "response", None), "status_code", None)
            LOG.warning(
                "Reconnecting lane %d (%s %s)", n, type(exc).__name__, status or ""
            )
            attempt = min(attempt + 1, 5)
            await asyncio.sleep(random.uniform(1, 2**attempt))


async def run():
    import httpx

    if not permit("connect", 60):
        raise RuntimeError("BBA_INGRESS_SECRET is required")
    connections = int(os.environ.get("BBA_INGRESS_LANES", "16"))
    if not 1 <= connections <= 24:
        raise ValueError("Expected 1..24 upload lanes")
    async with httpx.AsyncClient(
        base_url=ORIGIN, trust_env=False, timeout=15
    ) as client:
        await asyncio.gather(*(lane(n, client) for n in range(connections)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    LOG.setLevel(logging.INFO)
    asyncio.run(run())
