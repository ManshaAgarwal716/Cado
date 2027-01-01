"""Backend-owned durable queue dispatcher; frontend lifetime does not control tasks."""
import asyncio
import os
import logging
import signal
from . import agent_engine, browser_agent, productivity, schedules, tasks

logger = logging.getLogger(__name__)


class TaskWorker:
    def __init__(self) -> None:
        self.limit = max(1, min(4, int(os.getenv('CADO_MAX_CONCURRENT_TASKS', '2'))))
        self.running: dict[str, asyncio.Task] = {}
        self.stopping = asyncio.Event()
        self.wake = asyncio.Event()
        self.dispatcher: asyncio.Task | None = None

    def start(self) -> None:
        self.dispatcher = asyncio.create_task(self._dispatch())

    async def cancel(self, task_id: str) -> None:
        running = self.running.get(task_id)
        if running and not running.done():
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)

    async def stop(self) -> None:
        self.stopping.set()
        self.wake.set()
        if self.dispatcher:
            await self.dispatcher
        for task in self.running.values():
            task.cancel()
        if self.running:
            await asyncio.gather(*self.running.values(), return_exceptions=True)
        await browser_agent.manager.close_all()

    async def _dispatch(self) -> None:
        while not self.stopping.is_set():
            parent = os.getenv('CADO_PARENT_PID')
            if parent:
                try:
                    parent_pid = int(parent)
                    if parent_pid <= 1:
                        raise ValueError('invalid parent PID')
                except ValueError:
                    logger.error('Invalid CADO_PARENT_PID configuration; stopping local backend')
                    os.kill(os.getpid(), signal.SIGTERM)
                    return
                if os.getppid() != parent_pid:
                    logger.error('Cado desktop parent exited; stopping local backend')
                    os.kill(os.getpid(), signal.SIGTERM)
                    return
            try:
                tasks.expire_approvals()
                productivity.fire_due_reminders()
                productivity.fire_daily_summary()
                settings = productivity.get_settings()
                if settings['agent_queue_enabled'] and settings['proactivity_mode'] == 'proactive':
                    schedules.enqueue_due()
                self.limit = settings['task_concurrency']
                self.running = {key: value for key, value in self.running.items() if not value.done()}
                while settings['agent_queue_enabled'] and len(self.running) < self.limit:
                    claim = tasks.claim_next(self.running)
                    if not claim:
                        break
                    task_id, token, action = claim
                    self.running[task_id] = asyncio.create_task(agent_engine.run_task(task_id, action, token))
            except Exception:
                logger.exception('Cado task dispatcher encountered an error; retrying')
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()
