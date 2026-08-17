"""Queue processor - background task that processes merged packets."""

import asyncio
import logging
from typing import Callable, Awaitable

from app.telemetry.models import MergedPacket
from app.telemetry.ordering import get_queue

logger = logging.getLogger(__name__)


class QueueProcessor:
    """
    Background processor that drains the packet queue and updates state.

    Uses the new VehicleQueues which returns MergedPacket objects (multiple
    packets merged for the same vehicle).

    Runs as an async background task.

    Usage:
        processor = QueueProcessor(
            on_process=lambda packet: update_state(packet)
        )
        await processor.start()
    """

    def __init__(
        self,
        on_process: Callable[[MergedPacket], Awaitable[None]] | None = None,
        poll_interval: float = 0.1,  # 100ms
        max_retries: int = 3,
    ):
        """
        Initialize the processor.

        Args:
            on_process: Async callback for each MergedPacket
            poll_interval: Seconds to wait between queue polls
        """
        self._on_process = on_process
        self._poll_interval = poll_interval
        self._running = False
        self._task: asyncio.Task | None = None
        self._processed_count = 0
        self._failed_count = 0
        self._max_retries = max(0, max_retries)
        self._retry_attempts: dict[tuple[str, ...], int] = {}

    @property
    def processed_count(self) -> int:
        """Number of packets processed."""
        return self._processed_count

    @property
    def failed_count(self) -> int:
        """Number of callback failures observed by this processor."""
        return self._failed_count

    @property
    def is_running(self) -> bool:
        """Whether the background processing loop is active."""
        return self._running and self._task is not None and not self._task.done()

    async def _process_ready(self) -> int:
        """Process all ready packets from the queue."""
        queue = get_queue()
        processed = 0

        # Get all packets that have passed the offset
        ready_packets = queue.get_ready()

        for packet in ready_packets:
            retry_key = tuple(packet.event_ids) or (packet.batch_id,)
            try:
                if self._on_process:
                    await self._on_process(packet)
                processed += 1
                self._processed_count += 1
                queue.ack(packet)
                self._retry_attempts.pop(retry_key, None)
            except Exception as e:
                self._failed_count += 1
                attempt = self._retry_attempts.get(retry_key, 0) + 1
                self._retry_attempts[retry_key] = attempt
                if attempt <= self._max_retries:
                    queue.requeue(packet)
                    logger.warning(
                        "Retrying merged packet vehicle=%s attempt=%d/%d: %s",
                        packet.vehicle_id,
                        attempt,
                        self._max_retries,
                        e,
                    )
                else:
                    queue.dead_letter(packet, str(e))
                    self._retry_attempts.pop(retry_key, None)
                    logger.error(
                        "Dead-lettered merged packet vehicle=%s after %d attempts: %s",
                        packet.vehicle_id,
                        attempt,
                        e,
                    )

        return processed

    async def _run(self) -> None:
        """Main processing loop."""
        logger.info("Queue processor started")

        while self._running:
            processed = await self._process_ready()

            if processed == 0:
                # No ready packets, wait before polling again
                await asyncio.sleep(self._poll_interval)

        logger.info(f"Queue processor stopped. Processed {self._processed_count} packets.")

    async def start(self) -> None:
        """Start the background processing task."""
        if self._running:
            return

        self._running = True
        self._task = asyncio.create_task(self._run())
        logger.info("Queue processor task started")

    async def stop(self) -> None:
        """Stop the background processing task."""
        if not self._running:
            return

        self._running = False

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        logger.info("Queue processor stopped")

    async def drain(self) -> int:
        """
        Drain all ready packets from the queue.

        Returns:
            Number of packets processed
        """
        total = 0
        while True:
            processed = await self._process_ready()
            if processed == 0:
                break
            total += processed

        return total


# Global processor instance
_processor: QueueProcessor | None = None


def get_processor() -> QueueProcessor | None:
    """Get the global processor instance."""
    return _processor


def init_processor(
    on_process: Callable[[MergedPacket], Awaitable[None]] | None = None,
    max_retries: int | None = None,
) -> QueueProcessor:
    """Initialize the global processor."""
    global _processor
    if max_retries is None:
        from app.config import get_settings

        max_retries = get_settings().max_processor_retries
    _processor = QueueProcessor(on_process=on_process, max_retries=max_retries)
    return _processor
