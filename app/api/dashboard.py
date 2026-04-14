"""
app/api/dashboard.py

A simple debug dashboard served at /dashboard
Shows recent agent activity, audit logs, and system health
in a clean HTML page. No React, no build step — pure HTML.

Access at: http://localhost:8000/dashboard
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.db.database import get_db
from app.db.models   import AuditLog, Appointment, Patient, Doctor

dashboard_router = APIRouter()


@dashboard_router.get("/dashboard", response_class=HTMLResponse)
def dashboard(db: Session = Depends(get_db)):
    """Renders the live debug dashboard."""

    # Fetch recent audit logs
    logs = db.query(AuditLog).order_by(
        desc(AuditLog.timestamp)
    ).limit(50).all()

    # Fetch recent appointments
    appointments = db.query(Appointment).order_by(
        desc(Appointment.created_at)
    ).limit(10).all()

    # System stats
    total_patients     = db.query(Patient).count()
    total_doctors      = db.query(Doctor).count()
    total_appointments = db.query(Appointment).count()
    total_logs         = db.query(AuditLog).count()

    # Build log rows HTML
    log_rows = ""
    for log in logs:
        status_color = "#2c7a4b" if log.success else "#c0392b"
        status_text  = "OK"      if log.success else "FAIL"
        if log.success is None:
            status_color, status_text = "#888", "—"

        log_rows += f"""
        <tr>
          <td style="color:#888;font-size:12px;">
              {log.timestamp.strftime('%H:%M:%S') if log.timestamp else '—'}
          </td>
          <td><code style="font-size:11px;">{log.session_id[:14]}...</code></td>
          <td><span style="background:#f0f0f0;padding:2px 8px;
              border-radius:4px;font-size:12px;">{log.action.value}</span></td>
          <td style="font-size:13px;max-width:300px;
              overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
              {log.description}</td>
          <td style="color:{status_color};font-weight:500;">{status_text}</td>
        </tr>
        """

    # Build appointment rows HTML
    appt_rows = ""
    for appt in appointments:
        doctor = db.query(Doctor).filter(Doctor.id == appt.doctor_id).first()
        status_colors = {
            "confirmed":   "#2c7a4b",
            "cancelled":   "#c0392b",
            "pending":     "#e67e22",
            "rescheduled": "#2980b9",
            "escalated":   "#8e44ad",
        }
        color = status_colors.get(appt.status.value, "#888")
        appt_rows += f"""
        <tr>
          <td style="font-weight:500;">APT-{appt.id}</td>
          <td>Patient #{appt.patient_id}</td>
          <td>{doctor.full_name if doctor else '—'}</td>
          <td>{doctor.specialty if doctor else '—'}</td>
          <td><span style="color:{color};font-weight:500;">
              {appt.status.value}</span></td>
          <td style="color:#888;font-size:12px;">
              {appt.created_at.strftime('%d %b %H:%M')
               if appt.created_at else '—'}</td>
        </tr>
        """

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="refresh" content="10">
  <title>Healthcare Agent — Debug Dashboard</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, sans-serif; background: #f8f9fa;
            color: #333; padding: 24px; }}
    h1 {{ font-size: 20px; font-weight: 600; margin-bottom: 4px; }}
    .subtitle {{ color: #888; font-size: 13px; margin-bottom: 24px; }}
    .stats {{ display: grid; grid-template-columns: repeat(4, 1fr);
              gap: 12px; margin-bottom: 24px; }}
    .stat {{ background: white; border: 1px solid #e5e5e5;
             border-radius: 10px; padding: 16px; }}
    .stat-value {{ font-size: 28px; font-weight: 600; }}
    .stat-label {{ font-size: 12px; color: #888; margin-top: 4px; }}
    .card {{ background: white; border: 1px solid #e5e5e5;
             border-radius: 10px; padding: 20px; margin-bottom: 20px; }}
    .card-title {{ font-size: 15px; font-weight: 600;
                   margin-bottom: 16px; color: #333; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th {{ text-align: left; font-size: 12px; color: #888;
          font-weight: 500; padding: 6px 12px;
          border-bottom: 1px solid #f0f0f0; }}
    td {{ padding: 8px 12px; border-bottom: 1px solid #f8f8f8;
          vertical-align: middle; }}
    tr:hover td {{ background: #fafafa; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px;
              font-size: 11px; font-weight: 500; }}
    .refresh {{ font-size: 12px; color: #888; text-align: right;
                margin-bottom: 16px; }}
    code {{ background: #f5f5f5; padding: 2px 6px; border-radius: 4px;
            font-family: monospace; }}
  </style>
</head>
<body>
  <h1>Healthcare Appointment Agent</h1>
  <p class="subtitle">Debug dashboard — auto-refreshes every 10 seconds</p>
  <p class="refresh">Last updated: {__import__('datetime').datetime.now().strftime('%H:%M:%S')}</p>

  <div class="stats">
    <div class="stat">
      <div class="stat-value">{total_patients}</div>
      <div class="stat-label">Patients</div>
    </div>
    <div class="stat">
      <div class="stat-value">{total_doctors}</div>
      <div class="stat-label">Doctors</div>
    </div>
    <div class="stat">
      <div class="stat-value">{total_appointments}</div>
      <div class="stat-label">Appointments</div>
    </div>
    <div class="stat">
      <div class="stat-value">{total_logs}</div>
      <div class="stat-label">Agent decisions</div>
    </div>
  </div>

  <div class="card">
    <div class="card-title">Recent appointments</div>
    <table>
      <thead>
        <tr>
          <th>ID</th><th>Patient</th><th>Doctor</th>
          <th>Specialty</th><th>Status</th><th>Created</th>
        </tr>
      </thead>
      <tbody>{appt_rows or '<tr><td colspan="6" style="color:#888;padding:20px;">No appointments yet</td></tr>'}</tbody>
    </table>
  </div>

  <div class="card">
    <div class="card-title">Agent reasoning trail (last 50 decisions)</div>
    <table>
      <thead>
        <tr>
          <th>Time</th><th>Session</th><th>Phase</th>
          <th>Description</th><th>Result</th>
        </tr>
      </thead>
      <tbody>{log_rows or '<tr><td colspan="5" style="color:#888;padding:20px;">No activity yet</td></tr>'}</tbody>
    </table>
  </div>

  <p style="text-align:center;color:#ccc;font-size:12px;margin-top:24px;">
    Healthcare Agent v1.0 | 
    <a href="/docs" style="color:#ccc;">API Docs</a> | 
    <a href="/api/v1/health" style="color:#ccc;">Health Check</a>
  </p>
</body>
</html>"""

    return HTMLResponse(content=html)
