"""
scripts/seed_data.py

Populates the database with sample doctors, patients, and time slots.
Run this ONCE after setting up the database.

Usage:
    python scripts/seed_data.py
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta
from app.db.database import SessionLocal, engine, Base
from app.db.models import Patient, Doctor, TimeSlot, SlotStatus

def seed():
    # Create all tables first
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()

    try:
        # ── Clear existing data ────────────────────────────────────────────
        db.query(TimeSlot).delete()
        db.query(Doctor).delete()
        db.query(Patient).delete()
        db.commit()
        print("Cleared existing data")

        # ── Seed Doctors ───────────────────────────────────────────────────
        doctors = [
            Doctor(
                full_name        = "Dr. Priya Sharma",
                specialty        = "Cardiology",
                phone            = "9876500001",
                email            = "priya.sharma@apollo.com",
                gender           = "female",
                hospital_name    = "Apollo Hospitals",
                city             = "Hyderabad",
                address          = "Jubilee Hills, Hyderabad",
                qualification    = "MD, DM Cardiology - AIIMS Delhi",
                experience_years = 14,
                languages_spoken = "english,hindi,telugu",
                rating           = 4.8,
                consultation_fee = 800.0,
                slot_duration_minutes = 30
            ),
            Doctor(
                full_name        = "Dr. Ramesh Kumar",
                specialty        = "Neurology",
                phone            = "9876500002",
                email            = "ramesh.k@yashoda.com",
                gender           = "male",
                hospital_name    = "Yashoda Hospital",
                city             = "Hyderabad",
                address          = "Somajiguda, Hyderabad",
                qualification    = "MD, DM Neurology - NIMHANS",
                experience_years = 18,
                languages_spoken = "english,telugu",
                rating           = 4.9,
                consultation_fee = 1000.0,
                slot_duration_minutes = 30
            ),
            Doctor(
                full_name        = "Dr. Anita Reddy",
                specialty        = "Cardiology",
                phone            = "9876500003",
                email            = "anita.r@care.com",
                gender           = "female",
                hospital_name    = "Care Hospitals",
                city             = "Hyderabad",
                address          = "Banjara Hills, Hyderabad",
                qualification    = "MD, DNB Cardiology",
                experience_years = 10,
                languages_spoken = "english,telugu,kannada",
                rating           = 4.6,
                consultation_fee = 700.0,
                slot_duration_minutes = 30
            ),
            Doctor(
                full_name        = "Dr. Suresh Mehta",
                specialty        = "Orthopedics",
                phone            = "9876500004",
                email            = "suresh.m@kims.com",
                gender           = "male",
                hospital_name    = "KIMS Hospital",
                city             = "Hyderabad",
                address          = "Secunderabad, Hyderabad",
                qualification    = "MS Orthopedics - Osmania University",
                experience_years = 12,
                languages_spoken = "english,hindi,telugu",
                rating           = 4.7,
                consultation_fee = 600.0,
                slot_duration_minutes = 20
            ),
            Doctor(
                full_name        = "Dr. Kavitha Nair",
                specialty        = "General Medicine",
                phone            = "9876500005",
                email            = "kavitha.n@medicover.com",
                gender           = "female",
                hospital_name    = "Medicover Hospital",
                city             = "Hyderabad",
                address          = "Hitec City, Hyderabad",
                qualification    = "MBBS, MD General Medicine",
                experience_years = 8,
                languages_spoken = "english,malayalam,telugu",
                rating           = 4.5,
                consultation_fee = 500.0,
                slot_duration_minutes = 15
            ),
        ]

        db.add_all(doctors)
        db.commit()
        print(f"Created {len(doctors)} doctors")

        # Refresh to get IDs
        for d in doctors:
            db.refresh(d)

        # ── Seed Time Slots ────────────────────────────────────────────────
        # Create slots for next 7 days for each doctor
        slots = []
        base_date = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

        for day_offset in range(7):
            current_date = base_date + timedelta(days=day_offset)

            # Skip Sundays
            if current_date.weekday() == 6:
                continue

            for doctor in doctors:
                # Morning slots: 9am to 12pm
                # Afternoon slots: 2pm to 5pm
                slot_times = []

                # Morning
                for hour in range(9, 12):
                    for minute in [0, 30]:
                        slot_times.append((hour, minute))

                # Afternoon
                for hour in range(14, 17):
                    for minute in [0, 30]:
                        slot_times.append((hour, minute))

                for hour, minute in slot_times:
                    start = current_date.replace(hour=hour, minute=minute)
                    end   = start + timedelta(minutes=doctor.slot_duration_minutes)

                    slots.append(TimeSlot(
                        doctor_id  = doctor.id,
                        start_time = start,
                        end_time   = end,
                        status     = SlotStatus.AVAILABLE
                    ))

        db.add_all(slots)
        db.commit()
        print(f"Created {len(slots)} time slots")

        # ── Seed Patients ──────────────────────────────────────────────────
        patients = [
            Patient(
                full_name        = "Arjun Sharma",
                phone            = "9000000001",
                email            = "arjun@email.com",
                age              = 35,
                gender           = "male",
                medical_history  = "Hypertension, on medication",
                preferred_language = "english"
            ),
            Patient(
                full_name        = "Sunita Rao",
                phone            = "9000000002",
                email            = "sunita@email.com",
                age              = 52,
                gender           = "female",
                medical_history  = "Diabetes Type 2",
                preferred_language = "telugu",
                preferred_gender_doctor = "female"
            ),
            Patient(
                full_name        = "Ravi Kumar",
                phone            = "9000000003",
                email            = "ravi@email.com",
                age              = 28,
                gender           = "male",
                priority_flag    = True,   # VIP patient
                preferred_language = "hindi"
            ),
        ]

        db.add_all(patients)
        db.commit()
        print(f"Created {len(patients)} patients")

        print("\n✓ Database seeded successfully!")
        print("\nSample patient IDs for testing:")
        for p in patients:
            db.refresh(p)
            print(f"  Patient ID {p.id}: {p.full_name} | phone: {p.phone}")

        print("\nSample doctor IDs:")
        for d in doctors:
            print(f"  Doctor ID {d.id}: {d.full_name} | {d.specialty}")

    except Exception as e:
        db.rollback()
        print(f"Seeding failed: {e}")
        raise
    finally:
        db.close()

if __name__ == "__main__":
    seed()
