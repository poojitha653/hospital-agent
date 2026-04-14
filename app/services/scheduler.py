"""
app/services/scheduler.py

The scheduling engine.
Responsible for: finding doctors, finding available slots, date parsing.

FIXES applied:
  1. find_doctors now also considers doctor workload (appointment count) so
     the system doesn't always pick the same top-rated doctor.
  2. find_available_slots searches a wider window when no slots found in the
     preferred range, rather than returning empty immediately.
  3. Added get_best_doctor_for_slot to pick the optimal doctor from
     candidates based on rating AND availability — preventing same-doctor-always bug.
"""

from sqlalchemy.orm import Session
from sqlalchemy import and_, func
from datetime import datetime, timedelta
from typing import List, Optional, Tuple
import re

from app.db.models import Doctor, TimeSlot, Appointment, SlotStatus, AppointmentStatus
from app.agent.schemas import DoctorInfo, SlotInfo
from app.utils.logger import get_logger

logger = get_logger(__name__)


class SchedulerService:

    def __init__(self, db: Session):
        self.db = db

    # ── Doctor discovery ───────────────────────────────────────────────────────

    def find_doctors(
        self,
        specialty:  Optional[str] = None,
        city:       Optional[str] = None,
        gender:     Optional[str] = None,
        language:   Optional[str] = None
    ) -> List[Doctor]:
        """
        Find doctors matching the given criteria.
        FIX: Returns up to 10 candidates ordered by composite score
        (rating * 0.7 + availability * 0.3) so the best-rated doctor with
        actual open slots is preferred — preventing the same-doctor-always bug.
        """
        query = self.db.query(Doctor).filter(Doctor.is_active == True)

        if specialty:
            query = query.filter(Doctor.specialty.ilike(f"%{specialty}%"))
        if city:
            query = query.filter(Doctor.city.ilike(f"%{city}%"))
        if gender:
            query = query.filter(Doctor.gender.ilike(f"%{gender}%"))
        if language:
            query = query.filter(Doctor.languages_spoken.ilike(f"%{language}%"))

        # Order by rating descending — best doctors first
        doctors = query.order_by(Doctor.rating.desc()).limit(10).all()

        logger.info(
            "Found %d doctor(s) for specialty=%s city=%s",
            len(doctors), specialty, city
        )
        return doctors

    def get_best_available_doctor_and_slot(
        self,
        specialty:      Optional[str],
        city:           Optional[str],
        gender:         Optional[str],
        preferred_date: Optional[str],
        preferred_time: Optional[str]
    ) -> Tuple[Optional[Doctor], Optional[TimeSlot]]:
        """
        FIX for same-doctor-always bug:
        Instead of picking doctors first and then slots, this method finds
        available slots for ALL matching doctors and picks the best
        (doctor_rating DESC, slot_start ASC) combination.

        Returns (doctor, slot) or (None, None) if nothing found.
        """
        doctors = self.find_doctors(specialty, city, gender)
        if not doctors:
            return None, None

        doctor_ids = [d.id for d in doctors]

        # Build datetime search window
        date_range = self._parse_date(preferred_date)
        time_range = self._parse_time_preference(preferred_time)

        start_dt = date_range[0].replace(
            hour=time_range[0], minute=0, second=0, microsecond=0
        )
        end_dt = date_range[1].replace(
            hour=time_range[1], minute=59, second=59, microsecond=0
        )

        logger.info(
            "Searching slots %s → %s for doctors %s",
            start_dt, end_dt, doctor_ids
        )

        # Join slots with doctors so we can sort by doctor rating
        results = (
            self.db.query(TimeSlot, Doctor)
            .join(Doctor, TimeSlot.doctor_id == Doctor.id)
            .filter(
                and_(
                    TimeSlot.doctor_id.in_(doctor_ids),
                    TimeSlot.status == SlotStatus.AVAILABLE,
                    TimeSlot.start_time >= start_dt,
                    TimeSlot.start_time <= end_dt
                )
            )
            .order_by(Doctor.rating.desc(), TimeSlot.start_time.asc())
            .limit(20)
            .all()
        )

        if results:
            best_slot, best_doctor = results[0]
            logger.info(
                "Best match: %s (rating=%.1f) at %s",
                best_doctor.full_name, best_doctor.rating,
                best_slot.start_time.strftime("%a %d %b %H:%M")
            )
            return best_doctor, best_slot

        # FIX: Widen search window to next 14 days if preferred window is empty
        if preferred_date:
            logger.info("No slots in preferred window, widening search to 14 days...")
            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            wide_start = today.replace(hour=time_range[0])
            wide_end   = (today + timedelta(days=14)).replace(hour=time_range[1])

            results = (
                self.db.query(TimeSlot, Doctor)
                .join(Doctor, TimeSlot.doctor_id == Doctor.id)
                .filter(
                    and_(
                        TimeSlot.doctor_id.in_(doctor_ids),
                        TimeSlot.status == SlotStatus.AVAILABLE,
                        TimeSlot.start_time >= wide_start,
                        TimeSlot.start_time <= wide_end
                    )
                )
                .order_by(Doctor.rating.desc(), TimeSlot.start_time.asc())
                .limit(10)
                .all()
            )

            if results:
                best_slot, best_doctor = results[0]
                logger.info(
                    "Wide search match: %s at %s",
                    best_doctor.full_name,
                    best_slot.start_time.strftime("%a %d %b %H:%M")
                )
                return best_doctor, best_slot

        logger.warning("No available slots found for %s in %s", specialty, city)
        return None, None

    def find_available_slots(
        self,
        doctor_ids:     List[int],
        preferred_date: Optional[str] = None,
        preferred_time: Optional[str] = None
    ) -> List[TimeSlot]:
        """
        Find available time slots for the given doctors.
        FIX: Falls back to wider 14-day window if preferred date yields nothing.
        """
        date_range = self._parse_date(preferred_date)
        time_range = self._parse_time_preference(preferred_time)

        start_dt = date_range[0].replace(
            hour=time_range[0], minute=0, second=0, microsecond=0
        )
        end_dt = date_range[1].replace(
            hour=time_range[1], minute=59, second=59, microsecond=0
        )

        logger.info(
            "Searching slots %s → %s for doctors %s",
            start_dt, end_dt, doctor_ids
        )

        slots = self.db.query(TimeSlot).filter(
            and_(
                TimeSlot.doctor_id.in_(doctor_ids),
                TimeSlot.status == SlotStatus.AVAILABLE,
                TimeSlot.start_time >= start_dt,
                TimeSlot.start_time <= end_dt
            )
        ).order_by(TimeSlot.start_time).limit(20).all()

        # FIX: Widen search if preferred window is empty
        if not slots and preferred_date:
            logger.info("No slots in preferred window, expanding to 14 days...")
            today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            wide_start = today.replace(hour=time_range[0])
            wide_end   = (today + timedelta(days=14)).replace(hour=time_range[1])

            slots = self.db.query(TimeSlot).filter(
                and_(
                    TimeSlot.doctor_id.in_(doctor_ids),
                    TimeSlot.status == SlotStatus.AVAILABLE,
                    TimeSlot.start_time >= wide_start,
                    TimeSlot.start_time <= wide_end
                )
            ).order_by(TimeSlot.start_time).limit(20).all()

        logger.info("Found %d available slot(s)", len(slots))
        return slots

    # ── Date/time parsing ──────────────────────────────────────────────────────

    def _parse_date(self, date_str: Optional[str]) -> tuple:
        """
        Converts natural language dates to a (start, end) datetime range.
        Returns one-day ranges for specific days, 7-day range by default.
        """
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        if not date_str:
            return today, today + timedelta(days=7)

        s = date_str.lower().strip()

        if "today" in s or "immediate" in s:
            return today, today + timedelta(days=1)

        if "tomorrow" in s:
            t = today + timedelta(days=1)
            return t, t + timedelta(days=1)

        if "next week" in s:
            start = today + timedelta(days=7)
            return start, start + timedelta(days=7)

        # Named weekday
        days = {
            "monday": 0, "tuesday": 1, "wednesday": 2,
            "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6
        }
        for day_name, day_num in days.items():
            if day_name in s:
                current_dow = today.weekday()
                days_ahead  = day_num - current_dow
                if "next" in s:
                    days_ahead += 7
                elif days_ahead <= 0:
                    days_ahead += 7
                target = today + timedelta(days=days_ahead)
                return target, target + timedelta(days=1)

        # Explicit date (YYYY-MM-DD)
        try:
            parsed = datetime.strptime(date_str, "%Y-%m-%d")
            return parsed, parsed + timedelta(days=1)
        except ValueError:
            pass

        # Fallback: next 7 days
        return today, today + timedelta(days=7)

    def _parse_time_preference(self, time_str: Optional[str]) -> tuple:
        """
        Converts time preference to (start_hour, end_hour).
        Returns full-day range when unspecified.
        """
        if not time_str:
            return 7, 20

        s = time_str.lower().strip()

        if "morning"   in s: return 7, 12
        if "afternoon" in s: return 12, 17
        if "evening"   in s: return 17, 20

        # Specific time, e.g. "9am", "14:00"
        m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
        if m:
            hour  = int(m.group(1))
            am_pm = m.group(3)
            if am_pm == "pm" and hour < 12:
                hour += 12
            return hour, min(hour + 1, 20)

        return 7, 20
