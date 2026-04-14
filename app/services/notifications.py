"""
app/services/notifications.py

Handles all outbound notifications to patients and doctors.

Three delivery channels (in order of complexity):
  1. Console logger  — always works, zero setup, great for development
  2. Email via SMTP  — works with Gmail, zero cost
  3. SMS via Twilio  — requires Twilio account (free tier available)

The NotificationService tries each enabled channel.
If one fails, it logs the error and tries the next — 
notifications should never crash the main application.

Design principle: fire-and-forget
  The booking service calls notify() and moves on.
  It does NOT wait for delivery confirmation.
  Delivery is tracked in the appointment table (confirmation_sent flag).
"""

import smtplib
import threading
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime
from typing import Optional
from sqlalchemy.orm import Session

from app.db.models import Appointment, Patient, Doctor, TimeSlot
from app.utils.logger import get_logger

logger = get_logger(__name__)


# ── Notification templates ─────────────────────────────────────────────────────

def booking_confirmed_message(
    patient_name: str,
    doctor_name:  str,
    specialty:    str,
    hospital:     str,
    slot_start:   datetime,
    appointment_id: int
) -> dict:
    """Returns both SMS (short) and email (detailed) versions."""

    # Format the date nicely: "Thursday, 19 December at 9:00 AM"
    formatted_date = slot_start.strftime("%A, %d %B at %I:%M %p")

    sms = (
        f"Hi {patient_name.split()[0]}! Your appointment is confirmed.\n"
        f"Doctor: {doctor_name} ({specialty})\n"
        f"When: {formatted_date}\n"
        f"Where: {hospital}\n"
        f"Ref: APT-{appointment_id}\n"
        f"Reply CANCEL to cancel."
    )

    email_html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 500px; margin: 0 auto;">
        <h2 style="color: #2c7a4b;">Appointment Confirmed</h2>
        <p>Hi {patient_name.split()[0]},</p>
        <p>Your appointment has been successfully booked.</p>

        <div style="background: #f5f5f5; padding: 16px; border-radius: 8px; margin: 16px 0;">
            <p><strong>Doctor:</strong> {doctor_name}</p>
            <p><strong>Specialty:</strong> {specialty}</p>
            <p><strong>Date & Time:</strong> {formatted_date}</p>
            <p><strong>Hospital:</strong> {hospital}</p>
            <p><strong>Reference:</strong> APT-{appointment_id}</p>
        </div>

        <p>Please arrive 10 minutes early with a valid ID.</p>
        <p>To cancel or reschedule, reply to this email or contact us.</p>

        <p style="color: #888; font-size: 12px;">
            Healthcare Appointment Agent | This is an automated message.
        </p>
    </div>
    """

    return {"sms": sms, "email_html": email_html,
            "email_subject": f"Appointment Confirmed — {doctor_name} on {formatted_date}"}


def reminder_message(patient_name: str, doctor_name: str,
                     hospital: str, slot_start: datetime,
                     hours_before: int) -> dict:
    formatted_date = slot_start.strftime("%A, %d %B at %I:%M %p")
    when = "tomorrow" if hours_before == 24 else "in 1 hour"

    sms = (
        f"Reminder: Your appointment with {doctor_name} is {when}.\n"
        f"{formatted_date} at {hospital}."
    )
    return {"sms": sms, "email_subject": f"Appointment Reminder — {when}"}


def cancellation_message(patient_name: str, doctor_name: str,
                          slot_start: datetime) -> dict:
    formatted_date = slot_start.strftime("%A, %d %B at %I:%M %p")
    sms = (
        f"Hi {patient_name.split()[0]}, your appointment with {doctor_name} "
        f"on {formatted_date} has been cancelled. "
        f"Contact us to rebook."
    )
    return {"sms": sms, "email_subject": "Appointment Cancelled"}


# ── Delivery channels ──────────────────────────────────────────────────────────

class ConsoleNotifier:
    """
    Logs notifications to console.
    Always enabled — acts as your fallback and development tool.
    Lets you see exactly what would be sent without any external service.
    """
    def send_sms(self, phone: str, message: str) -> bool:
        logger.info("=" * 60)
        logger.info("SMS NOTIFICATION")
        logger.info("To:      %s", phone)
        logger.info("Message: %s", message)
        logger.info("=" * 60)
        return True

    def send_email(self, email: str, subject: str, html_body: str) -> bool:
        logger.info("=" * 60)
        logger.info("EMAIL NOTIFICATION")
        logger.info("To:      %s", email)
        logger.info("Subject: %s", subject)
        logger.info("Body:    [HTML — %d chars]", len(html_body))
        logger.info("=" * 60)
        return True


class EmailNotifier:
    """
    Sends real emails via SMTP (Gmail or any SMTP server).

    Setup for Gmail:
      1. Enable 2FA on your Google account
      2. Go to: Google Account → Security → App Passwords
      3. Create an App Password for "Mail"
      4. Add to .env:
           EMAIL_HOST=smtp.gmail.com
           EMAIL_PORT=587
           EMAIL_USER=your@gmail.com
           EMAIL_PASSWORD=your-app-password  ← the 16-char app password
           EMAIL_FROM=your@gmail.com
    """

    def __init__(self):
        self.host     = os.getenv("EMAIL_HOST",     "smtp.gmail.com")
        self.port     = int(os.getenv("EMAIL_PORT", "587"))
        self.user     = os.getenv("EMAIL_USER",     "")
        self.password = os.getenv("EMAIL_PASSWORD", "")
        self.from_addr = os.getenv("EMAIL_FROM",    self.user)
        self.enabled  = bool(self.user and self.password)

        if self.enabled:
            logger.info("Email notifier enabled: %s", self.user)
        else:
            logger.info("Email notifier disabled — set EMAIL_USER and EMAIL_PASSWORD in .env")

    def send_email(self, to_email: str, subject: str, html_body: str) -> bool:
        if not self.enabled:
            return False
        if not to_email:
            logger.warning("Email skipped — no email address for patient")
            return False

        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"]    = self.from_addr
            msg["To"]      = to_email

            # Attach HTML body
            msg.attach(MIMEText(html_body, "html"))

            # Connect and send
            with smtplib.SMTP(self.host, self.port) as server:
                server.ehlo()
                server.starttls()          # encrypt the connection
                server.login(self.user, self.password)
                server.sendmail(self.from_addr, to_email, msg.as_string())

            logger.info("Email sent to %s | subject: %s", to_email, subject)
            return True

        except smtplib.SMTPAuthenticationError:
            logger.error("Email auth failed — check EMAIL_USER and EMAIL_PASSWORD in .env")
            return False
        except smtplib.SMTPException as e:
            logger.error("SMTP error sending to %s: %s", to_email, e)
            return False
        except Exception as e:
            logger.error("Email send failed: %s", e)
            return False


class SMSNotifier:
    """
    Sends real SMS via Twilio.

    Setup:
      1. Create account at twilio.com (free trial gives you $15 credit)
      2. Get a phone number (free with trial)
      3. Add to .env:
           TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
           TWILIO_AUTH_TOKEN=your-auth-token
           TWILIO_PHONE_NUMBER=+1234567890
    """

    def __init__(self):
        self.sid    = os.getenv("TWILIO_ACCOUNT_SID", "")
        self.token  = os.getenv("TWILIO_AUTH_TOKEN",  "")
        self.from_  = os.getenv("TWILIO_PHONE_NUMBER", "")
        self.enabled = bool(self.sid and self.token and self.from_
                            and not self.sid.startswith("your"))

        if self.enabled:
            logger.info("SMS notifier enabled via Twilio: %s", self.from_)
        else:
            logger.info("SMS notifier disabled — add Twilio credentials to .env")

    def send_sms(self, to_phone: str, message: str) -> bool:
        if not self.enabled:
            return False
        if not to_phone:
            logger.warning("SMS skipped — no phone number")
            return False

        try:
            from twilio.rest import Client
            client = Client(self.sid, self.token)

            # Ensure phone is in E.164 format: +919876543210
            if not to_phone.startswith("+"):
                to_phone = "+91" + to_phone   # default to India — change for your country

            msg = client.messages.create(
                to   = to_phone,
                from_= self.from_,
                body = message
            )
            logger.info("SMS sent to %s | SID: %s", to_phone, msg.sid)
            return True

        except ImportError:
            logger.warning("twilio package not installed — run: pip install twilio")
            return False
        except Exception as e:
            logger.error("SMS send failed to %s: %s", to_phone, e)
            return False


# ── Main notification service ──────────────────────────────────────────────────

class NotificationService:
    """
    Orchestrates all notification channels.

    Usage:
        service = NotificationService(db)
        service.notify_booking_confirmed(appointment_id=42)
        # Returns immediately — sends in background thread
    """

    def __init__(self, db: Session):
        self.db      = db
        self.console = ConsoleNotifier()
        self.email   = EmailNotifier()
        self.sms     = SMSNotifier()

    # ── Public API ─────────────────────────────────────────────────────────────

    def notify_booking_confirmed(self, appointment_id: int):
        """
        Sends booking confirmation to patient and doctor.
        Runs in a background thread — does not block the caller.
        """
        thread = threading.Thread(
            target = self._send_booking_confirmed,
            args   = (appointment_id,),
            daemon = True    # thread dies when main process dies
        )
        thread.start()
        logger.info("Notification thread started for appointment %d", appointment_id)

    def notify_cancelled(self, appointment_id: int):
        """Sends cancellation notification."""
        thread = threading.Thread(
            target = self._send_cancelled,
            args   = (appointment_id,),
            daemon = True
        )
        thread.start()

    def notify_reminder(self, appointment_id: int, hours_before: int):
        """Sends a reminder (24h or 1h before appointment)."""
        thread = threading.Thread(
            target = self._send_reminder,
            args   = (appointment_id, hours_before),
            daemon = True
        )
        thread.start()

    # ── Internal senders ───────────────────────────────────────────────────────

    def _send_booking_confirmed(self, appointment_id: int):
        """Actual sending logic — runs inside background thread."""
        try:
            # Fetch all data needed
            appt    = self.db.query(Appointment).filter(
                          Appointment.id == appointment_id).first()
            if not appt:
                logger.error("Notification: appointment %d not found", appointment_id)
                return

            patient = self.db.query(Patient).filter(
                          Patient.id == appt.patient_id).first()
            doctor  = self.db.query(Doctor).filter(
                          Doctor.id == appt.doctor_id).first()
            slot    = self.db.query(TimeSlot).filter(
                          TimeSlot.id == appt.slot_id).first()

            if not all([patient, doctor, slot]):
                logger.error("Notification: missing data for appointment %d", appointment_id)
                return

            # Build messages
            content = booking_confirmed_message(
                patient_name   = patient.full_name,
                doctor_name    = doctor.full_name,
                specialty      = doctor.specialty,
                hospital       = doctor.hospital_name,
                slot_start     = slot.start_time,
                appointment_id = appointment_id
            )

            # Send via all available channels
            # Console always runs (development visibility)
            self.console.send_sms(patient.phone, content["sms"])
            self.console.send_email(
                patient.email or "no-email",
                content["email_subject"],
                content["email_html"]
            )

            # Real channels (only if configured)
            sms_sent   = self.sms.send_sms(patient.phone, content["sms"])
            email_sent = self.email.send_email(
                patient.email,
                content["email_subject"],
                content["email_html"]
            )

            # Mark confirmation as sent in the database
            appt.confirmation_sent = True
            self.db.commit()

            logger.info(
                "Booking confirmation sent for appt=%d | sms=%s email=%s",
                appointment_id, sms_sent, email_sent
            )

        except Exception as e:
            logger.error("Notification failed for appt=%d: %s",
                         appointment_id, e, exc_info=True)
            # Never raise — notification failure must not crash the app

    def _send_cancelled(self, appointment_id: int):
        try:
            appt    = self.db.query(Appointment).filter(
                          Appointment.id == appointment_id).first()
            patient = self.db.query(Patient).filter(
                          Patient.id == appt.patient_id).first()
            doctor  = self.db.query(Doctor).filter(
                          Doctor.id == appt.doctor_id).first()
            slot    = self.db.query(TimeSlot).filter(
                          TimeSlot.id == appt.slot_id).first()

            if not all([appt, patient, doctor, slot]):
                return

            content = cancellation_message(
                patient_name = patient.full_name,
                doctor_name  = doctor.full_name,
                slot_start   = slot.start_time
            )

            self.console.send_sms(patient.phone, content["sms"])
            self.sms.send_sms(patient.phone, content["sms"])

        except Exception as e:
            logger.error("Cancellation notification failed: %s", e)

    def _send_reminder(self, appointment_id: int, hours_before: int):
        try:
            appt    = self.db.query(Appointment).filter(
                          Appointment.id == appointment_id).first()
            patient = self.db.query(Patient).filter(
                          Patient.id == appt.patient_id).first()
            doctor  = self.db.query(Doctor).filter(
                          Doctor.id == appt.doctor_id).first()
            slot    = self.db.query(TimeSlot).filter(
                          TimeSlot.id == appt.slot_id).first()

            if not all([appt, patient, doctor, slot]):
                return

            content = reminder_message(
                patient_name  = patient.full_name,
                doctor_name   = doctor.full_name,
                hospital      = doctor.hospital_name,
                slot_start    = slot.start_time,
                hours_before  = hours_before
            )

            self.console.send_sms(patient.phone, content["sms"])
            self.sms.send_sms(patient.phone, content["sms"])

            # Mark reminder as sent
            if hours_before == 24:
                appt.reminder_24h_sent = True
            elif hours_before == 1:
                appt.reminder_1h_sent = True
            self.db.commit()

        except Exception as e:
            logger.error("Reminder notification failed: %s", e)
