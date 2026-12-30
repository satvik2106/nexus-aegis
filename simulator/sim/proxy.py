"""TCP proxy in front of the simulated database and broker: outages and latency are real network behaviour."""

import asyncio
import time

from sim.faults import Faults
from sim.telemetry import Telemetry


class FaultProxy:
    def __init__(self, listen_port: int, upstream: str, faults: Faults, telemetry: Telemetry):
        self.listen_port = listen_port
        host, port = upstream.split(":")
        self.upstream = (host, int(port))
        self.faults, self.telemetry = faults, telemetry
        self._writers: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        await asyncio.start_server(self._handle, "0.0.0.0", self.listen_port)

    def drop_all(self) -> None:
        for writer in list(self._writers):
            writer.close()
        self._writers.clear()

    async def probe(self) -> bool:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(*self.upstream), 1)
        except (OSError, TimeoutError):
            return False
        writer.close()
        return True

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.faults.get("unavailable"):
            self.telemetry.record(0, ok=False)
            self.telemetry.log("error", "connection refused", peer=str(writer.get_extra_info("peername")))
            writer.close()
            return
        try:
            up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(*self.upstream), 2)
        except (OSError, TimeoutError) as exc:
            self.telemetry.record(0, ok=False)
            self.telemetry.log("error", f"upstream unreachable: {exc}")
            writer.close()
            return
        self._writers |= {writer, up_writer}
        sent_at: list[float] = []

        async def pipe(source, sink, outbound: bool):
            try:
                while data := await source.read(65536):
                    if outbound:
                        sent_at[:] = [time.perf_counter()]
                        if delay := self.faults.get("latency"):
                            await asyncio.sleep(delay / 1000)
                        if rate := self.faults.get("error_rate"):
                            if time.time_ns() // 1000 % 100 < rate:
                                self.telemetry.record(0, ok=False)
                                self.telemetry.log("error", "connection reset by fault injection")
                                break
                    elif sent_at:
                        # One round trip: request forwarded until the first response byte.
                        self.telemetry.record((time.perf_counter() - sent_at.pop()) * 1000, ok=True)
                    sink.write(data)
                    await sink.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                sink.close()

        await asyncio.gather(pipe(reader, up_writer, True), pipe(up_reader, writer, False))
        self._writers -= {writer, up_writer}
