"""
app/services/reminder_scheduler.py

Runs as a background thread inside your FastAPI app.
Every 5 minutes it scans for upcoming appointments and
sends reminders at the right time.

Two reminder windows:
  - 24 hours before appointment  → reminder_24h_sent flag
  - 1 hour before appointment    → reminder_1h_sent flag

The sent flags in the appointments table prevent duplicate reminders.

In production you would replace this with:
  - Celery beat (scheduled tasks)
  - APScheduler
  - A separate cron job / Lambda function
But for your project, a background thread is perfect.
"""

import threading
import time
from datetime import datetime, timedelta
from app.db.database import SessionLocal
from app.db.models import Appointment, AppointmentStatus
from app.utils.logger import get_logger

logger = get_logger(__name__)

# How often the scheduler checks for due reminders (seconds)
CHECK_INTERVAL_SECONDS = 300   # every 5 minutes


def run_reminder_scheduler():
    """
    Infinite loop that checks for reminders due.
    Runs in a daemon thread — starts with the app, stops with the app.
    """
    logger.info("Reminder scheduler started (checks every %ds)", CHECK_INTERVAL_SECONDS)

    while True:
        try:
            _check_and_send_reminders()
        except Exception as e:
            logger.error("Reminder scheduler error: %s", e, exc_info=True)

        time.sleep(CHECK_INTERVAL_SECONDS)


def _check_and_send_reminders():
    """
    Checks which appointments need reminders right now and fires them.
    Uses a fresh DB session for each check cycle.
    """
    db = SessionLocal()
    try:
        now         = datetime.now()
        window_24h  = now + timedelta(hours=24)
        window_1h   = now + timedelta(hours=1)
        buffer      = timedelta(minutes=10)  # fire within 10-min window

        from app.services.notifications import NotificationService
        notifier = NotificationService(db)

        # Find appointments needing 24h reminder
        due_24h = db.query(Appointment).join(
            Appointment.time_slot
        ).filter(
            Appointment.status            == AppointmentStatus.CONFIRMED,
            Appointment.reminder_24h_sent == False,
            # Slot starts within the 24h window (±10 min buffer)
        ).all()

        for appt in due_24h:
            if not appt.time_slot:
                continue
            slot_time = appt.time_slot.start_time
            # Check if appointment is ~24 hours away
            if window_24h - buffer <= slot_time <= window_24h + buffer:
                logger.info("Sending 24h reminder for appointment %d", appt.id)
                notifier.notify_reminder(appt.id, hours_before=24)

        # Find appointments needing 1h reminder
        due_1h = db.query(Appointment).join(
            Appointment.time_slot
        ).filter(
            Appointment.status           == AppointmentStatus.CONFIRMED,
            Appointment.reminder_1h_sent == False,
        ).all()

        for appt in due_1h:
            if not appt.time_slot:
                continue
            slot_time = appt.time_slot.start_time
            if window_1h - buffer <= slot_time <= window_1h + buffer:
                logger.info("Sending 1h reminder for appointment %d", appt.id)
                notifier.notify_reminder(appt.id, hours_before=1)

    finally:
        db.close()


def start_reminder_scheduler():
    """
    Starts the reminder scheduler in a background daemon thread.
    Called once at application startup.
    """
    thread = threading.Thread(
        target = run_reminder_scheduler,
        daemon = True,
        name   = "ReminderScheduler"
    )
    thread.start()
    logger.info("Reminder scheduler thread started")
    return thread
