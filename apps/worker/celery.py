"""
Celery Application Instance for AI-Native ERP Worker.

Worker: celery -A apps.worker.celery worker
Beat:   celery -A apps.worker.celery beat   (exactly one instance, or scheduled tasks run twice)
"""

import os

from celery import Celery
from celery.schedules import crontab

from packages.observability.logging import configure_structlog
from packages.observability.otel import configure_otel

configure_structlog()
configure_otel(service_name="agentic-erp-worker")

broker_url = (
    os.getenv("CELERY_BROKER_URL")
    or os.getenv("REDIS_URL")
    or "redis://localhost:6379/0"
)
backend_url = (
    os.getenv("CELERY_RESULT_BACKEND")
    or os.getenv("REDIS_URL")
    or "redis://localhost:6379/0"
)

celery_app = Celery(
    "worker",
    broker=broker_url,
    backend=backend_url,
    include=[
        "apps.worker.tasks.agent_runs",
        "apps.worker.tasks.agents",
        "apps.worker.tasks.billing",
        "apps.worker.tasks.cleanup",
        "apps.worker.tasks.connectors",
        "apps.worker.tasks.data",
        "apps.worker.tasks.health",
        "apps.worker.tasks.imports",
        "apps.worker.tasks.knowledge",
        "apps.worker.tasks.notifications",
        "apps.worker.tasks.reports",
        "apps.worker.tasks.tools",
        "apps.worker.tasks.workflows",
    ],
)
# The API publishes through this app as well, so shared tasks use this broker
celery_app.set_default()

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=24 * 3600,
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=30 * 60,  # 30 minutes
    task_soft_time_limit=25 * 60,  # 25 minutes
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # A task that is not acknowledged is delivered again after this time; it must be
    # longer than the longest task or the task would run twice
    broker_transport_options={"visibility_timeout": 2 * 3600},
    broker_connection_retry_on_startup=True,
    worker_hijack_root_logger=False,
    worker_log_color=False,
    worker_log_format="[%(asctime)s: %(levelname)s/%(processName)s] %(message)s",
    worker_task_log_format="[%(asctime)s: %(levelname)s/%(processName)s][%(task_id)s] %(message)s",
    # Keys are task names
    task_annotations={
        "agent.execute_agent": {"rate_limit": "10/m"},
        "tasks.run_agent_async": {"rate_limit": "10/m"},
        "tool.execute_tool": {"rate_limit": "30/m"},
        "connector.test_connection": {"rate_limit": "20/m"},
        "connector.sync_data": {"rate_limit": "20/m"},
    },
    beat_schedule={
        "cleanup-old-executions": {
            "task": "cleanup.cleanup_old_executions",
            "schedule": crontab(minute=0, hour=0),
        },
        "erase-closed-organizations": {
            "task": "cleanup.erase_closed_organizations",
            "schedule": crontab(minute=30, hour=1),
        },
        "mark-overdue-invoices": {
            "task": "sales.mark_overdue_invoices",
            "schedule": crontab(minute=10, hour=0),
        },
        "cleanup-temp-files": {
            "task": "cleanup.cleanup_temp_files",
            "schedule": crontab(minute=0, hour=3),
        },
        "check-health": {
            "task": "health.check_system_health",
            "schedule": crontab(minute="*/15"),
            "options": {"expires": 10 * 60},
        },
        "run-due-workflows": {
            "task": "workflow.run_due_workflows",
            "schedule": crontab(),
            "options": {"expires": 50},
        },
        "import-active-connectors": {
            "task": "connector.import_active_connectors",
            "schedule": crontab(minute=15),
            "options": {"expires": 30 * 60},
        },
        "recover-stuck-documents": {
            "task": "knowledge.recover_all_stuck_documents",
            "schedule": crontab(minute="*/5"),
            "options": {"expires": 4 * 60},
        },
    },
    beat_schedule_filename="/tmp/celerybeat-schedule",  # nosec B108
)

if __name__ == "__main__":
    celery_app.start()
