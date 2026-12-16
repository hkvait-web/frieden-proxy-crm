import csv
import io
import os
import base64
import binascii
import secrets
import time
import html
import json
import mimetypes
from email.utils import parseaddr
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from functools import wraps
from types import SimpleNamespace

import click
from flask import (
    Flask, abort, flash, jsonify, make_response, redirect, render_template, request,
    session, url_for, send_file,
)
from flask_login import (
    LoginManager, UserMixin, current_user, login_required, login_user, logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import and_, or_, func, inspect, text
from sqlalchemy.orm import Session, load_only
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix

from release_gate import require_approved_release
from relationship_engine import (assess_relationship, FOLLOW_UP_QUOTATION_STATUSES, relationship_mix_chart)
from permissions import (OWNER_ONLY_DELEGATION, blocked_for_role, PERMISSION_DEPENDENCIES, ROLE_LABELS, GRANTABLE_BY_MANAGEMENT, PERMISSION_GROUPS, ROLE_PERMISSIONS, extra_permissions_for, denied_permissions_for, has_permission, permissions_for, roles_for_user)
from operations import calculate_discount, invoice_balance, invoice_total_paid, money, add_calendar_months, next_service_date, stock_balance_after, weighted_average_cost, project_profitability


db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()

WON_PROJECT_STATUSES = ("Awarded", "Assigned", "In Progress", "In progress", "Review", "Completed", "On Hold", "On hold")
QUOTATION_STATUSES = ("Draft", "Pending Approval", "Approved", "Sent to Customer", "Under Negotiation", "Revised", "Accepted", "Rejected", "Expired")
PROJECT_STATUSES = ("Awarded", "Assigned", "In Progress", "On Hold", "Completed", "Cancelled")
CURRENCIES = ("LKR", "USD", "EUR", "GBP")

SERVICE_OPTIONS = (
    "Professional Audio & Public Address (PA) Systems",
    "CCTV Surveillance & IP-Based Video Security",
    "Enterprise Networking & IT Infrastructure",
    "Industrial & Professional Electrical Wiring",
    "Service Level Agreements (SLA) & Technical Support Solutions",
    "CBA BX Intercom Systems",
    "Preventive Maintenance",
    "Root-Cause Analysis & Lasting Solutions",
    "Dedicated After-Sales Service",
    "Other",
)


def local_today():
    timezone_name = os.getenv("APP_TIMEZONE", "Asia/Colombo")
    try:
        return datetime.now(ZoneInfo(timezone_name)).date()
    except Exception:
        return datetime.utcnow().date()


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(24), nullable=False, default="management")
    active = db.Column(db.Boolean, nullable=False, default=True)
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    session_generation = db.Column(db.String(48), nullable=False, default="", server_default="")
    avatar_data = db.Column(db.Text)
    avatar_mimetype = db.Column(db.String(80))
    extra_permissions = db.Column(db.Text, nullable=False, default="[]")
    denied_permissions = db.Column(db.Text, nullable=False, default="[]")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    @property
    def is_active(self):
        return self.active

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
        self.session_generation = secrets.token_hex(24)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class LoginAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(180), nullable=False, index=True)
    ip_address = db.Column(db.String(64), nullable=False, index=True)
    attempted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


class UserPermissionHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    permission_key = db.Column(db.String(100), nullable=False)
    granted = db.Column(db.Boolean, nullable=False)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    user = db.relationship("User", foreign_keys=[user_id])
    changed_by = db.relationship("User", foreign_keys=[changed_by_id])


class Client(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_name = db.Column(db.String(180), nullable=False, index=True)
    industry = db.Column(db.String(120))
    service_interests = db.Column(db.Text)
    website = db.Column(db.String(240))
    company_email = db.Column(db.String(180))
    company_phone = db.Column(db.String(60))
    address = db.Column(db.Text)
    city = db.Column(db.String(100))
    country = db.Column(db.String(100), default="Sri Lanka")

    contact_name = db.Column(db.String(140))
    contact_title = db.Column(db.String(120))
    contact_email = db.Column(db.String(180))
    contact_phone = db.Column(db.String(60))

    first_meeting_date = db.Column(db.Date)
    lead_source = db.Column(db.String(120))
    relationship_status = db.Column(db.String(12), nullable=False, default="new", index=True)
    status_reason = db.Column(db.String(160))
    lifecycle_stage = db.Column(db.String(24), nullable=False, default="Prospect")
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    payment_terms = db.Column(db.String(160))
    estimated_value = db.Column(db.Numeric(14, 2))
    next_followup_date = db.Column(db.Date)
    next_followup_note = db.Column(db.String(240))
    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    assigned_to = db.relationship("User", backref="assigned_clients")
    meetings = db.relationship("Meeting", backref="client", cascade="all, delete-orphan", order_by="Meeting.meeting_date.desc()")
    projects = db.relationship("Project", backref="client", cascade="all, delete-orphan", order_by="Project.created_at.desc()")
    quotations = db.relationship("Quotation", backref="client", cascade="all, delete-orphan", order_by="Quotation.sent_date.desc()")
    status_history = db.relationship("ClientStatusHistory", backref="client", cascade="all, delete-orphan", order_by="ClientStatusHistory.created_at.desc()")


class Meeting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    meeting_date = db.Column(db.Date, nullable=False, default=local_today)
    subject = db.Column(db.String(180), nullable=False)
    location = db.Column(db.String(180))
    attendees = db.Column(db.String(240))
    discussion = db.Column(db.Text)
    outcome = db.Column(db.Text)
    next_action = db.Column(db.String(240))
    next_followup_date = db.Column(db.Date)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    created_by = db.relationship("User")


class Project(db.Model):
    """An awarded quotation becomes an operational job/project record."""
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id"), nullable=True, index=True)
    project_name = db.Column(db.String(180), nullable=False)
    reference = db.Column(db.String(100))
    status = db.Column(db.String(24), nullable=False, default="Awarded", index=True)
    value = db.Column(db.Numeric(14, 2))
    job_type = db.Column(db.String(120))
    site_location = db.Column(db.Text)
    priority = db.Column(db.String(20), nullable=False, default="Normal")
    assigned_technical_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    assigned_worker_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    scheduled_date = db.Column(db.Date)
    start_date = db.Column(db.Date)
    target_date = db.Column(db.Date)
    completion_date = db.Column(db.Date)
    work_scope = db.Column(db.Text)
    notes = db.Column(db.Text)
    po_number = db.Column(db.String(100))
    progress_percent = db.Column(db.Integer, nullable=False, default=0)
    job_sheet_no = db.Column(db.String(100))
    customer_signoff = db.Column(db.String(180))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    assigned_technical = db.relationship("User", foreign_keys=[assigned_technical_id])
    assigned_worker = db.relationship("User", foreign_keys=[assigned_worker_id])
    source_quotation = db.relationship("Quotation", foreign_keys=[quotation_id])
    updates = db.relationship("ProjectUpdate", backref="project", cascade="all, delete-orphan", order_by="ProjectUpdate.created_at.desc()")


class Quotation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    quotation_ref = db.Column(db.String(120), index=True)
    subject = db.Column(db.String(180), nullable=False)
    amount = db.Column(db.Numeric(14, 2))
    subtotal = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    discount_total = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    sent_date = db.Column(db.Date, nullable=False, default=local_today)
    sent_at = db.Column(db.DateTime)
    valid_until = db.Column(db.Date)
    followup_date = db.Column(db.Date)
    status = db.Column(db.String(24), nullable=False, default="Draft", index=True)
    notes = db.Column(db.Text)
    payment_terms = db.Column(db.Text)
    customer_name_snapshot = db.Column(db.String(180))
    customer_contact_snapshot = db.Column(db.String(140))
    customer_email_snapshot = db.Column(db.String(180))
    customer_phone_snapshot = db.Column(db.String(60))
    customer_address_snapshot = db.Column(db.Text)
    prepared_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    prepared_by_name = db.Column(db.String(120))
    approved_by_name = db.Column(db.String(120))
    approved_at = db.Column(db.DateTime)
    sent_to_email = db.Column(db.String(180))
    email_subject = db.Column(db.String(240))
    email_body = db.Column(db.Text)
    revision_number = db.Column(db.Integer, nullable=False, default=0)
    revision_of_id = db.Column(db.Integer, db.ForeignKey("quotation.id"), nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    created_by = db.relationship("User", foreign_keys=[created_by_id])
    prepared_by = db.relationship("User", foreign_keys=[prepared_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])
    revision_parent = db.relationship("Quotation", remote_side=[id], foreign_keys=[revision_of_id], uselist=False)
    revisions = db.relationship("Quotation", foreign_keys=[revision_of_id], cascade="all, delete-orphan")
    items = db.relationship("QuotationItem", backref="quotation", cascade="all, delete-orphan", order_by="QuotationItem.position.asc()")
    status_history = db.relationship("QuotationStatusHistory", backref="quotation", cascade="all, delete-orphan", order_by="QuotationStatusHistory.created_at.desc()")
    email_logs = db.relationship("QuotationEmailLog", backref="quotation", cascade="all, delete-orphan", order_by="QuotationEmailLog.created_at.desc()")

    @property
    def display_status(self):
        if self.status in FOLLOW_UP_QUOTATION_STATUSES and self.valid_until and self.valid_until < local_today():
            return "Expired"
        return self.status

    @property
    def display_ref(self):
        base = self.quotation_ref or f"FP/QTN/{self.created_at.year}/{self.id:05d}"
        return f"{base}-R{self.revision_number}" if self.revision_number else base

    @property
    def prepared_by_display(self):
        return self.prepared_by_name or (self.prepared_by.full_name if self.prepared_by else "—")

    @property
    def approved_by_display(self):
        return self.approved_by_name or (self.approved_by.full_name if self.approved_by else "—")


class QuotationItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    description = db.Column(db.Text, nullable=False)
    quantity = db.Column(db.Numeric(12, 2), nullable=False, default=1)
    unit_price = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    discount_type = db.Column(db.String(12), nullable=False, default="percent")
    discount_value = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    gross_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    line_total = db.Column(db.Numeric(14, 2), nullable=False, default=0)


class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_ref = db.Column(db.String(120), unique=True, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id"), nullable=True, index=True)
    invoice_date = db.Column(db.Date, nullable=False, default=local_today)
    due_date = db.Column(db.Date)
    po_number = db.Column(db.String(100))
    project_reference = db.Column(db.String(100))
    project_name = db.Column(db.String(180), nullable=False)
    bill_to_name = db.Column(db.String(180), nullable=False)
    billing_address = db.Column(db.Text)
    contact_person = db.Column(db.String(140))
    contact_number = db.Column(db.String(60))
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    subtotal = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    advance_payment = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    balance_due = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    discount_type = db.Column(db.String(12), nullable=False, default="fixed")
    discount_value = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    payment_bank = db.Column(db.String(140))
    payment_branch = db.Column(db.String(140))
    payment_account_name = db.Column(db.String(180))
    payment_account_number = db.Column(db.String(100))
    status = db.Column(db.String(24), nullable=False, default="Draft", index=True)
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_by_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    client = db.relationship("Client", backref=db.backref("invoices", order_by="Invoice.invoice_date.desc()"))
    quotation = db.relationship("Quotation", backref=db.backref("invoices", order_by="Invoice.invoice_date.desc()"))
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    items = db.relationship("InvoiceItem", backref="invoice", cascade="all, delete-orphan", order_by="InvoiceItem.position.asc()")
    status_history = db.relationship("InvoiceStatusHistory", backref="invoice", cascade="all, delete-orphan", order_by="InvoiceStatusHistory.created_at.desc()")
    payments = db.relationship("Payment", backref="invoice", cascade="all, delete-orphan", order_by="Payment.payment_date.desc()")

    @property
    def total_recorded_payments(self):
        # Advances are represented in the receipt ledger on new invoices; keep
        # this property for additional payments only so the PDF does not double count.
        return sum((Decimal(str(item.amount or 0)) for item in self.payments
                    if getattr(item, "payment_type", "Payment") != "Advance"), Decimal("0.00"))

    @property
    def total_advance_receipts(self):
        return sum((Decimal(str(item.amount or 0)) for item in self.payments
                    if getattr(item, "payment_type", "Payment") == "Advance"), Decimal("0.00"))

    @property
    def total_paid(self):
        return invoice_total_paid(self.advance_payment or 0, self.total_recorded_payments, self.total_advance_receipts)

    @property
    def net_total(self):
        return Decimal(str(self.subtotal or 0)) - Decimal(str(self.discount_amount or 0))

    @property
    def display_ref(self):
        return self.invoice_ref or f"FP/INV/{self.invoice_date.year if self.invoice_date else local_today().year}/{self.id:05d}"

    @property
    def display_status(self):
        if self.status in {"Issued", "Partially Paid"} and self.due_date and self.due_date < local_today() and (self.balance_due or 0) > 0:
            return "Overdue"
        return self.status


class InvoiceItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    description = db.Column(db.Text, nullable=False)
    quantity = db.Column(db.Numeric(12, 2), nullable=False, default=1)
    unit_price = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)


class Payment(db.Model):
    """A receipt/payment allocated to a customer invoice."""
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False, index=True)
    payment_date = db.Column(db.Date, nullable=False, default=local_today)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    method = db.Column(db.String(40), nullable=False, default="Bank transfer")
    payment_type = db.Column(db.String(20), nullable=False, default="Payment", index=True)
    reference = db.Column(db.String(120))
    notes = db.Column(db.Text)
    receipt_ref = db.Column(db.String(100), unique=True, index=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    recorded_by_name = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    recorded_by = db.relationship("User")


class JobTask(db.Model):
    """Checklist/work item belonging to a technical job."""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    details = db.Column(db.Text)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    due_date = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default="Pending", index=True)
    completed_at = db.Column(db.DateTime)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    assigned_to = db.relationship("User", foreign_keys=[assigned_to_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    project = db.relationship("Project", backref=db.backref("tasks", cascade="all, delete-orphan", order_by="JobTask.created_at.asc()"))


class ServiceContract(db.Model):
    """A service-level agreement or annual maintenance contract."""
    id = db.Column(db.Integer, primary_key=True)
    contract_ref = db.Column(db.String(100), unique=True, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    title = db.Column(db.String(180), nullable=False)
    service_type = db.Column(db.String(100), nullable=False, default="AMC")
    status = db.Column(db.String(24), nullable=False, default="Active", index=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    visit_frequency = db.Column(db.String(32), nullable=False, default="Quarterly")
    next_service_date = db.Column(db.Date)
    response_time = db.Column(db.String(120))
    site_location = db.Column(db.Text)
    scope = db.Column(db.Text)
    contract_value = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    client = db.relationship("Client", backref=db.backref("service_contracts", order_by="ServiceContract.end_date.desc()"))
    project = db.relationship("Project")
    created_by = db.relationship("User")
    visits = db.relationship("ServiceVisit", backref="contract", cascade="all, delete-orphan", order_by="ServiceVisit.scheduled_date.asc()")
    assets = db.relationship("AssetDevice", backref="contract", order_by="AssetDevice.asset_tag.asc()")

    @property
    def display_status(self):
        if self.status == "Active" and self.end_date and self.end_date < local_today():
            return "Expired"
        if self.status == "Active" and self.end_date and self.end_date <= local_today() + timedelta(days=30):
            return "Expiring Soon"
        return self.status


class AssetDevice(db.Model):
    """Customer equipment, device and asset register."""
    id = db.Column(db.Integer, primary_key=True)
    asset_tag = db.Column(db.String(100), unique=True, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    contract_id = db.Column(db.Integer, db.ForeignKey("service_contract.id"), nullable=True, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    asset_type = db.Column(db.String(120), nullable=False)
    brand = db.Column(db.String(120))
    model = db.Column(db.String(120))
    serial_number = db.Column(db.String(160))
    installed_date = db.Column(db.Date)
    warranty_end_date = db.Column(db.Date)
    site_location = db.Column(db.Text)
    status = db.Column(db.String(24), nullable=False, default="Active", index=True)
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    client = db.relationship("Client", backref=db.backref("assets", order_by="AssetDevice.asset_tag.asc()"))
    project = db.relationship("Project")
    created_by = db.relationship("User")
    service_visits = db.relationship("ServiceVisit", backref="asset", order_by="ServiceVisit.scheduled_date.desc()")


class ServiceVisit(db.Model):
    """A scheduled or completed visit under an AMC/SLA contract."""
    id = db.Column(db.Integer, primary_key=True)
    contract_id = db.Column(db.Integer, db.ForeignKey("service_contract.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_device.id"), nullable=True, index=True)
    scheduled_date = db.Column(db.Date, nullable=False, index=True)
    completed_date = db.Column(db.Date)
    status = db.Column(db.String(24), nullable=False, default="Scheduled", index=True)
    assigned_technical_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    assigned_worker_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    work_performed = db.Column(db.Text)
    findings = db.Column(db.Text)
    recommendations = db.Column(db.Text)
    next_service_date = db.Column(db.Date)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    client = db.relationship("Client")
    assigned_technical = db.relationship("User", foreign_keys=[assigned_technical_id])
    assigned_worker = db.relationship("User", foreign_keys=[assigned_worker_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])


class Supplier(db.Model):
    """Supplier directory used by purchasing and stock receiving."""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(180), nullable=False, index=True)
    contact_person = db.Column(db.String(140))
    email = db.Column(db.String(180))
    phone = db.Column(db.String(60))
    address = db.Column(db.Text)
    payment_terms = db.Column(db.String(160))
    active = db.Column(db.Boolean, nullable=False, default=True)
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    created_by = db.relationship("User")
    purchase_orders = db.relationship("PurchaseOrder", backref="supplier", order_by="PurchaseOrder.created_at.desc()")


class InventoryItem(db.Model):
    """Stock-controlled product or material with an auditable movement ledger."""
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(80), unique=True, index=True)
    name = db.Column(db.String(180), nullable=False, index=True)
    category = db.Column(db.String(100))
    description = db.Column(db.Text)
    unit = db.Column(db.String(32), nullable=False, default="pcs")
    stock_qty = db.Column(db.Numeric(14, 3), nullable=False, default=0)
    minimum_stock = db.Column(db.Numeric(14, 3), nullable=False, default=0)
    average_unit_cost = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    created_by = db.relationship("User")
    movements = db.relationship("StockMovement", backref="item", order_by="StockMovement.created_at.desc()")

    @property
    def is_low_stock(self):
        threshold = Decimal(str(self.minimum_stock or 0))
        return threshold > 0 and Decimal(str(self.stock_qty or 0)) <= threshold


class PurchaseOrder(db.Model):
    """Supplier purchase order with partial receiving support."""
    id = db.Column(db.Integer, primary_key=True)
    order_ref = db.Column(db.String(100), unique=True, index=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("supplier.id"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    order_date = db.Column(db.Date, nullable=False, default=local_today)
    expected_date = db.Column(db.Date)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    status = db.Column(db.String(24), nullable=False, default="Draft", index=True)
    reference = db.Column(db.String(120))
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    project = db.relationship("Project")
    created_by = db.relationship("User")
    items = db.relationship("PurchaseOrderItem", backref="purchase_order", cascade="all, delete-orphan", order_by="PurchaseOrderItem.id.asc()")

    @property
    def total_value(self):
        return sum((Decimal(str(line.ordered_qty or 0)) * Decimal(str(line.unit_cost or 0)) for line in self.items), Decimal("0.00"))


class PurchaseOrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey("purchase_order.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = db.Column(db.Integer, db.ForeignKey("inventory_item.id"), nullable=False, index=True)
    ordered_qty = db.Column(db.Numeric(14, 3), nullable=False)
    received_qty = db.Column(db.Numeric(14, 3), nullable=False, default=0)
    unit_cost = db.Column(db.Numeric(14, 2), nullable=False)
    item = db.relationship("InventoryItem")

    @property
    def remaining_qty(self):
        return max(Decimal("0"), Decimal(str(self.ordered_qty or 0)) - Decimal(str(self.received_qty or 0)))


class StockMovement(db.Model):
    """Immutable stock receipt, issue, return or adjustment entry."""
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("inventory_item.id"), nullable=False, index=True)
    movement_type = db.Column(db.String(24), nullable=False, index=True)
    quantity = db.Column(db.Numeric(14, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    movement_date = db.Column(db.Date, nullable=False, default=local_today, index=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("supplier.id"), nullable=True, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey("purchase_order.id"), nullable=True, index=True)
    purchase_order_item_id = db.Column(db.Integer, db.ForeignKey("purchase_order_item.id"), nullable=True, index=True)
    reference = db.Column(db.String(140))
    notes = db.Column(db.Text)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    supplier = db.relationship("Supplier")
    project = db.relationship("Project")
    purchase_order = db.relationship("PurchaseOrder")
    purchase_order_item = db.relationship("PurchaseOrderItem")
    recorded_by = db.relationship("User")


class ProjectCost(db.Model):
    """Actual project cost; inventory issues create linked equipment costs."""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    category = db.Column(db.String(32), nullable=False, index=True)
    description = db.Column(db.String(240), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="LKR")
    cost_date = db.Column(db.Date, nullable=False, default=local_today, index=True)
    source_type = db.Column(db.String(40), nullable=False, default="Manual")
    stock_movement_id = db.Column(db.Integer, db.ForeignKey("stock_movement.id"), nullable=True, unique=True)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    project = db.relationship("Project", backref=db.backref("cost_entries", order_by="ProjectCost.cost_date.desc()"))
    stock_movement = db.relationship("StockMovement")
    recorded_by = db.relationship("User")


class DocumentRecord(db.Model):
    """Persistent document vault; bytes are stored in PostgreSQL, not ephemeral disk."""
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    file_extension = db.Column(db.String(16), nullable=False)
    mimetype = db.Column(db.String(120), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    file_data = db.Column(db.LargeBinary, nullable=False)
    category = db.Column(db.String(60), nullable=False, default="General")
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=True, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id"), nullable=True, index=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id"), nullable=True, index=True)
    contract_id = db.Column(db.Integer, db.ForeignKey("service_contract.id"), nullable=True, index=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset_device.id"), nullable=True, index=True)
    notes = db.Column(db.Text)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    client = db.relationship("Client")
    project = db.relationship("Project")
    quotation = db.relationship("Quotation")
    invoice = db.relationship("Invoice")
    contract = db.relationship("ServiceContract")
    asset = db.relationship("AssetDevice")
    uploaded_by = db.relationship("User")


class WorkTask(db.Model):
    """Company-wide task register for follow-ups and cross-team action items."""
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False, index=True)
    description = db.Column(db.Text)
    category = db.Column(db.String(40), nullable=False, default="General")
    priority = db.Column(db.String(16), nullable=False, default="Normal")
    status = db.Column(db.String(20), nullable=False, default="Pending", index=True)
    due_date = db.Column(db.Date, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=True, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=True, index=True)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    completed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    client = db.relationship("Client")
    project = db.relationship("Project")
    assigned_to = db.relationship("User", foreign_keys=[assigned_to_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])


class Notification(db.Model):
    """Personal in-app notification with deduplication for generated reminders."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(180), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    category = db.Column(db.String(32), nullable=False, default="General")
    target_url = db.Column(db.String(500))
    dedupe_key = db.Column(db.String(220), unique=True, index=True)
    read_at = db.Column(db.DateTime, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    user = db.relationship("User", foreign_keys=[user_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])


class InvoiceStatusHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status = db.Column(db.String(24))
    to_status = db.Column(db.String(24), nullable=False)
    note = db.Column(db.Text)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    changed_by = db.relationship("User")


class QuotationStatusHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status = db.Column(db.String(24))
    to_status = db.Column(db.String(24), nullable=False)
    note = db.Column(db.Text)
    changed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    changed_by = db.relationship("User")


class QuotationEmailLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quotation_id = db.Column(db.Integer, db.ForeignKey("quotation.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient = db.Column(db.String(180), nullable=False)
    subject = db.Column(db.String(240), nullable=False)
    outcome = db.Column(db.String(20), nullable=False)
    detail = db.Column(db.Text)
    sent_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    sent_by = db.relationship("User")


class ProjectUpdate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    status = db.Column(db.String(24))
    progress_percent = db.Column(db.Integer)
    notes = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    user = db.relationship("User")


class QuickJob(db.Model):
    """Walk-in / daily repair job: charges, costs and customer payments in LKR."""
    id = db.Column(db.Integer, primary_key=True)
    job_ref = db.Column(db.String(100), unique=True, index=True)
    job_date = db.Column(db.Date, nullable=False, default=local_today, index=True)
    customer_name = db.Column(db.String(180), nullable=False, index=True)
    customer_phone = db.Column(db.String(60))
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=True, index=True)
    item_description = db.Column(db.String(240), nullable=False)
    serial_number = db.Column(db.String(120))
    fault_description = db.Column(db.Text)
    status = db.Column(db.String(24), nullable=False, default="Received", index=True)
    technician_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    notes = db.Column(db.Text)
    work_done = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime)
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    approved_at = db.Column(db.DateTime)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoice.id"), nullable=True, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    client = db.relationship("Client")
    invoice = db.relationship("Invoice", foreign_keys=[invoice_id])
    technician = db.relationship("User", foreign_keys=[technician_id])
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    submitted_by = db.relationship("User", foreign_keys=[submitted_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])
    events = db.relationship("QuickJobEvent", backref="job", cascade="all, delete-orphan",
                             order_by="QuickJobEvent.created_at.desc(), QuickJobEvent.id.desc()")
    entries = db.relationship("QuickJobEntry", backref="job", cascade="all, delete-orphan",
                              order_by="QuickJobEntry.entry_date.asc(), QuickJobEntry.id.asc()")

    def _sum(self, entry_type):
        return sum((Decimal(str(e.amount or 0)) for e in self.entries if e.entry_type == entry_type), Decimal("0.00"))

    @property
    def charged(self):
        return self._sum("Charge")

    @property
    def cost(self):
        return self._sum("Cost")

    @property
    def paid(self):
        return self._sum("Payment")

    @property
    def balance(self):
        return self.charged - self.paid

    @property
    def profit(self):
        return self.charged - self.cost

    @property
    def payment_state(self):
        charged, paid = self.charged, self.paid
        if charged <= 0:
            return "No charges"
        if paid <= 0:
            return "Unpaid"
        return "Paid" if paid >= charged else "Part paid"


class QuickJobEntry(db.Model):
    """One dated line on a quick job: a customer Charge, an internal Cost or a customer Payment."""
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("quick_job.id", ondelete="CASCADE"), nullable=False, index=True)
    entry_type = db.Column(db.String(12), nullable=False, index=True)
    entry_date = db.Column(db.Date, nullable=False, default=local_today, index=True)
    description = db.Column(db.String(240), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    method = db.Column(db.String(40))
    reference = db.Column(db.String(120))
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    recorded_by = db.relationship("User")


class QuickJobEvent(db.Model):
    """Timeline of a repair: received, sent for approval, approved, returned, invoiced."""
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("quick_job.id", ondelete="CASCADE"), nullable=False, index=True)
    event = db.Column(db.String(40), nullable=False)
    note = db.Column(db.Text)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    user = db.relationship("User")


# Received -> (technical team) In Repair / Waiting for Parts -> Pending Approval
# -> (manager approves) Completed -> invoice created -> Delivered.
QUICK_JOB_STATUSES = ("Received", "In Repair", "Waiting for Parts", "Pending Approval", "Completed", "Delivered", "Cancelled")
QUICK_JOB_OPEN_STATUSES = ("Received", "In Repair", "Waiting for Parts", "Pending Approval", "Completed")
QUICK_JOB_WORKING_STATUSES = ("Received", "In Repair", "Waiting for Parts")


class BackupEvent(db.Model):
    """Result written by the separately scheduled PostgreSQL backup worker."""
    id = db.Column(db.Integer, primary_key=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    actor_name = db.Column(db.String(120), nullable=False)
    backup_type = db.Column(db.String(48), nullable=False)
    filename = db.Column(db.String(180), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False)
    outcome = db.Column(db.String(24), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


class AppMigration(db.Model):
    """Records one-time data migrations so legacy status conversions never repeat."""
    key = db.Column(db.String(100), primary_key=True)
    applied_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class ClientStatusHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id"), nullable=False, index=True)
    from_status = db.Column(db.String(12))
    to_status = db.Column(db.String(12), nullable=False)
    reason = db.Column(db.String(240))
    changed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    changed_by = db.relationship("User")


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def parse_date_checked(value, field_label="date"):
    if not value:
        return None
    parsed = parse_date(value)
    if not parsed:
        raise ValueError(f"Enter a valid {field_label}.")
    return parsed


def add_months(source_date, months):
    """Compatibility wrapper for calendar-month calculations."""
    return add_calendar_months(source_date, months)


def next_service_date_for(contract, from_date):
    return next_service_date(from_date, contract.visit_frequency)


def safe_next_url(target):
    if not target:
        return None
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    return target


def safe_website(value):
    value = (value or "").strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return value
    return None


def csv_safe(value):
    value = "" if value is None else str(value)
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def parse_money(value):
    if not value or not value.strip():
        return None
    try:
        amount = Decimal(value.replace(",", "").strip())
        return amount if amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def valid_email_address(value):
    """Reject malformed addresses and header-injection attempts."""
    value = (value or "").strip()
    if not value or len(value) > 180 or any(ord(char) < 33 or ord(char) == 127 for char in value):
        return False
    display_name, parsed_address = parseaddr(value)
    return not display_name and parsed_address == value and value.count("@") == 1 and "." in value.rsplit("@", 1)[-1]


def record_client_status(client, new_status, reason=None, actor_id=None):
    """Persist a category transition so the commercial journey remains auditable."""
    old_status = client.relationship_status or "new"
    if old_status == new_status:
        if reason:
            client.status_reason = reason
        return
    db.session.add(ClientStatusHistory(
        client=client,
        from_status=old_status,
        to_status=new_status,
        reason=(reason or "Category updated")[:240],
        changed_by_id=actor_id,
    ))
    client.relationship_status = new_status
    client.status_reason = (reason[:160] if reason else None)


def sync_client_categories(clients, actor_id=None, ignore_manual_risk_ids=None):
    """Recalculate relationship categories from the complete commercial history.

    Categories are separate from individual quotation statuses. One customer-
    accepted quotation or awarded project keeps the company Green even while
    other quotations remain open. Internal approval does not mean acceptance.
    A manual Red flag always wins unless explicitly cleared by the caller.
    """
    clients = list(clients)
    client_ids = [client.id for client in clients if client.id is not None]
    if not client_ids:
        return False

    ignored_risk_ids = set(ignore_manual_risk_ids or ())
    expired_any = expire_due_quotations(client_ids)

    accepted_counts = dict(
        db.session.query(Quotation.client_id, func.count(Quotation.id))
        .filter(Quotation.client_id.in_(client_ids), Quotation.status == "Accepted")
        .group_by(Quotation.client_id).all()
    )
    awarded_project_counts = dict(
        db.session.query(Project.client_id, func.count(Project.id))
        .filter(Project.client_id.in_(client_ids), Project.status.in_(WON_PROJECT_STATUSES))
        .group_by(Project.client_id).all()
    )
    follow_up_counts = dict(
        db.session.query(Quotation.client_id, func.count(Quotation.id))
        .filter(Quotation.client_id.in_(client_ids), Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES), or_(Quotation.valid_until.is_(None), Quotation.valid_until >= local_today()))
        .group_by(Quotation.client_id).all()
    )

    changed = False
    for client in clients:
        before = (client.relationship_status, client.status_reason)
        manually_at_risk = client.relationship_status == "red" and client.id not in ignored_risk_ids
        assessment = assess_relationship(
            manually_at_risk=manually_at_risk,
            manual_risk_reason=client.status_reason,
            accepted_quotation_count=accepted_counts.get(client.id, 0),
            awarded_project_count=awarded_project_counts.get(client.id, 0),
            follow_up_quotation_count=follow_up_counts.get(client.id, 0),
        )
        record_client_status(client, assessment.category, assessment.reason, actor_id)
        after = (client.relationship_status, client.status_reason)
        if before != after:
            changed = True
    return changed or expired_any



def create_notification(user_id, title, message, category="General", target_url=None, dedupe_key=None, created_by_id=None):
    """Create an idempotent personal in-app notification."""
    if not user_id:
        return None
    if dedupe_key and Notification.query.filter_by(dedupe_key=dedupe_key).first():
        return None
    notice = Notification(
        user_id=user_id, title=(title or "Notification")[:180], message=(message or "")[:500],
        category=(category or "General")[:32], target_url=(target_url or None),
        dedupe_key=(dedupe_key or None), created_by_id=created_by_id,
    )
    db.session.add(notice)
    return notice


def notify_management(title, message, category="Operations", target_url=None, dedupe_key=None, created_by_id=None):
    """Notify active management and platform-owner accounts."""
    recipients = User.query.filter(User.active.is_(True), User.role.in_(["owner", "management"])).all()
    for recipient in recipients:
        per_user_key = f"{dedupe_key}:{recipient.id}" if dedupe_key else None
        create_notification(recipient.id, title, message, category, target_url, per_user_key, created_by_id)


def parse_quantity(value, label="quantity", allow_zero=False):
    try:
        amount = Decimal(str(value or "0").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"Enter a valid {label}.")
    if not amount.is_finite() or (amount < 0 if allow_zero else amount <= 0):
        raise ValueError(f"{label.title()} must be a finite {'non-negative' if allow_zero else 'positive'} number.")
    return amount.quantize(Decimal("0.001"))


def document_visible_to_user(document, user):
    if has_permission(user, "documents.view_all"):
        return True
    if not has_permission(user, "documents.view_assigned") or not document.project_id:
        return False
    project = document.project
    return bool(project and (project.assigned_technical_id == user.id or project.assigned_worker_id == user.id))


def generate_personal_due_notifications(user):
    """Generate daily-deduplicated reminders when a user opens notifications."""
    today = local_today()
    assigned_tasks = WorkTask.query.filter(
        WorkTask.assigned_to_id == user.id, WorkTask.status.notin_(["Completed", "Cancelled"]),
        WorkTask.due_date.isnot(None), WorkTask.due_date <= today + timedelta(days=1),
    ).all()
    for task in assigned_tasks:
        state = "overdue" if task.due_date < today else "due"
        create_notification(
            user.id, "Task " + state, f"{task.title} · Due {task.due_date.strftime('%d %b %Y')}",
            "Task", url_for("tasks"), f"task-{state}:{task.id}:{today.isoformat()}",
        )
    assigned_visits = ServiceVisit.query.filter(
        or_(ServiceVisit.assigned_technical_id == user.id, ServiceVisit.assigned_worker_id == user.id),
        ServiceVisit.status.notin_(["Completed", "Cancelled"]),
        ServiceVisit.scheduled_date <= today + timedelta(days=1),
    ).all()
    for visit in assigned_visits:
        state = "overdue" if visit.scheduled_date < today else "due"
        create_notification(
            user.id, "Service visit " + state,
            f"{visit.client.company_name} · {visit.contract.title} · {visit.scheduled_date.strftime('%d %b %Y')}",
            "Service", url_for("service_contract_detail", contract_id=visit.contract_id),
            f"service-visit-{state}:{visit.id}:{today.isoformat()}",
        )
    if has_permission(user, "analytics.view"):
        overdue_invoices = Invoice.query.filter(
            Invoice.status.in_(["Issued", "Partially Paid"]), Invoice.balance_due > 0,
            Invoice.due_date.isnot(None), Invoice.due_date < today,
        ).all()
        for invoice in overdue_invoices:
            create_notification(
                user.id, "Invoice payment overdue",
                f"{invoice.display_ref} · {invoice.bill_to_name} · {invoice.currency} {Decimal(str(invoice.balance_due or 0)):,.2f} outstanding",
                "Finance", url_for("invoice_detail", invoice_id=invoice.id),
                f"invoice-overdue:{invoice.id}:{today.isoformat()}",
            )
        low_items = InventoryItem.query.filter(
            InventoryItem.active.is_(True), InventoryItem.minimum_stock > 0,
            InventoryItem.stock_qty <= InventoryItem.minimum_stock,
        ).all()
        for item in low_items:
            create_notification(
                user.id, "Low stock alert", f"{item.name} is at {item.stock_qty} {item.unit}; minimum level is {item.minimum_stock} {item.unit}.",
                "Inventory", url_for("inventory"), f"stock-low:{item.id}:{today.isoformat()}",
            )
        contracts = ServiceContract.query.filter(
            ServiceContract.status == "Active", ServiceContract.end_date >= today,
            ServiceContract.end_date <= today + timedelta(days=30),
        ).all()
        for contract in contracts:
            create_notification(
                user.id, "AMC contract expiring", f"{contract.contract_ref} · {contract.client.company_name} expires on {contract.end_date.strftime('%d %b %Y')}.",
                "Service", url_for("service_contract_detail", contract_id=contract.id),
                f"contract-expiry:{contract.id}:{today.isoformat()}",
            )
    db.session.commit()


def owner_required(view):
    """Restrict account provisioning to the platform owner only."""
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if current_user.role != "owner":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def roles_required(*allowed_roles):
    """Require an explicit application role; the Platform Owner is a superuser."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role != "owner" and current_user.role not in allowed_roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def permission_required(permission):
    """Require a role preset or an individually granted operational permission."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not has_permission(current_user, permission):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def project_visible_to_user(project, user):
    if has_permission(user, "jobs.view_all") or user.role in {"owner", "management"}:
        return True
    if project.assigned_technical_id == user.id or project.assigned_worker_id == user.id:
        return True
    return False


def record_quotation_status(quotation, new_status, actor_id=None, note=None):
    old = quotation.status
    if old == new_status:
        return False
    db.session.add(QuotationStatusHistory(
        quotation=quotation, from_status=old, to_status=new_status,
        note=(note or "Status updated")[:1000], changed_by_id=actor_id,
    ))
    quotation.status = new_status
    quotation.updated_at = datetime.utcnow()
    return True


def expire_due_quotations(client_ids=None):
    """Persist expiry for customer-facing quotations past their validity date."""
    query = Quotation.query.filter(
        Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES),
        Quotation.valid_until.isnot(None),
        Quotation.valid_until < local_today(),
    )
    if client_ids is not None:
        client_ids = list(client_ids)
        if not client_ids:
            return False
        query = query.filter(Quotation.client_id.in_(client_ids))
    due_quotes = query.all()
    for quote in due_quotes:
        record_quotation_status(
            quote,
            "Expired",
            note="Automatically expired after the quotation validity date.",
        )
    return bool(due_quotes)


def quotation_item_values(form):
    descriptions = form.getlist("item_description[]")
    quantities = form.getlist("item_quantity[]")
    prices = form.getlist("item_unit_price[]")
    discount_types = form.getlist("item_discount_type[]")
    discounts = form.getlist("item_discount_value[]")
    rows = []
    for idx, description in enumerate(descriptions):
        description = (description or "").strip()
        if not description:
            continue
        try:
            quantity = Decimal((quantities[idx] if idx < len(quantities) else "1").replace(",", ""))
            unit_price = Decimal((prices[idx] if idx < len(prices) else "0").replace(",", ""))
            discount_value = Decimal((discounts[idx] if idx < len(discounts) else "0").replace(",", "") or "0")
        except (InvalidOperation, ValueError):
            raise ValueError("Enter valid quantities, unit prices and discounts for every quotation item.")
        discount_type = (discount_types[idx] if idx < len(discount_types) else "percent").lower()
        if not all(value.is_finite() for value in (quantity, unit_price, discount_value)):
            raise ValueError("Quotation item values must be finite numbers.")
        if quantity <= 0 or quantity > Decimal("9999999999.99") or unit_price < 0 or unit_price > Decimal("999999999999.99") or discount_value < 0 or discount_type not in {"percent", "fixed"}:
            raise ValueError("Enter valid positive quantities, non-negative prices/discounts and a supported discount type.")
        gross = (quantity * unit_price).quantize(Decimal("0.01"))
        if discount_type == "percent":
            if discount_value > 100:
                raise ValueError("Percentage discounts cannot exceed 100%.")
            discount_amount = (gross * discount_value / Decimal("100")).quantize(Decimal("0.01"))
        else:
            if discount_value > gross:
                raise ValueError("A fixed item discount cannot exceed that item's gross amount.")
            discount_amount = discount_value.quantize(Decimal("0.01"))
        rows.append({
            "position": idx, "description": description[:2000], "quantity": quantity,
            "unit_price": unit_price, "discount_type": discount_type,
            "discount_value": discount_value, "gross_amount": gross,
            "discount_amount": discount_amount, "line_total": gross - discount_amount,
        })
    if not rows:
        raise ValueError("Add at least one quotation item with a description.")
    return rows


def invoice_item_values(form):
    descriptions = form.getlist("item_description[]")
    quantities = form.getlist("item_quantity[]")
    prices = form.getlist("item_unit_price[]")
    rows = []
    for idx, description in enumerate(descriptions):
        description = (description or "").strip()
        if not description:
            continue
        try:
            quantity = Decimal((quantities[idx] if idx < len(quantities) else "1").replace(",", ""))
            unit_price = Decimal((prices[idx] if idx < len(prices) else "0").replace(",", ""))
        except (InvalidOperation, ValueError):
            raise ValueError("Enter valid quantities and unit prices for every invoice item.")
        if (not quantity.is_finite() or not unit_price.is_finite() or quantity <= 0
                or quantity > Decimal("9999999999.99") or unit_price < 0
                or unit_price > Decimal("999999999999.99")):
            raise ValueError("Invoice quantities and unit prices are outside the supported range.")
        amount = (quantity * unit_price).quantize(Decimal("0.01"))
        if not amount.is_finite() or amount > Decimal("999999999999.99"):
            raise ValueError("An invoice line amount exceeds the supported maximum.")
        rows.append({"position": idx, "description": description[:2000], "quantity": quantity, "unit_price": unit_price, "amount": amount})
    if not rows:
        raise ValueError("Add at least one invoice item with a description.")
    return rows


def _fp_company_header_table(styles, logo_path, colors, Table, TableStyle, Image, Paragraph):
    from reportlab.lib.units import mm
    def safe(text_value):
        return html.escape(str(text_value or ""))
    logo = Image(logo_path, width=66*mm, height=31*mm, kind="proportional", hAlign="LEFT") if os.path.exists(logo_path) else Paragraph("<b>FRIEDEN PROXY</b>", styles["Normal"])
    details = Paragraph(
        "<font color='white'><b>FRIEDEN PROXY (PVT) LTD</b><br/>No: 54/B, Ihala Bomiriya, Kaduwela<br/>Reg. No: PV 00381054<br/>Web: friedenproxy.com<br/>Email: info@friedenproxy.com</font>",
        styles["Normal"],
    )
    header = Table([[logo, details]], colWidths=[94*mm, 82*mm], rowHeights=[31*mm])
    header.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#24282B")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("ALIGN", (1,0), (1,0), "LEFT"),
        ("LEFTPADDING", (0,0), (0,0), 7), ("RIGHTPADDING", (0,0), (0,0), 4),
        ("LEFTPADDING", (1,0), (1,0), 5), ("RIGHTPADDING", (1,0), (1,0), 6),
        ("TOPPADDING", (0,0), (-1,-1), 3), ("BOTTOMPADDING", (0,0), (-1,-1), 3),
        ("LINEBELOW", (0,0), (-1,-1), 2.4, colors.HexColor("#EF5B32")),
    ]))
    return header


def build_quotation_pdf(quotation):
    """Render a quotation in the Frieden Proxy quotation design (see documents_pdf.py)."""
    from documents_pdf import DEFAULT_TERMS, fmt_date, fmt_money, fmt_qty, render_document

    items = []
    for item in quotation.items or []:
        gross = Decimal(str(item.gross_amount if item.gross_amount is not None else (item.quantity * item.unit_price)))
        items.append((item.description, fmt_qty(item.quantity), fmt_money(item.unit_price), fmt_money(gross)))
    subtotal = Decimal(str(quotation.subtotal or 0))
    discount = Decimal(str(quotation.discount_total or 0))
    net_total = Decimal(str(quotation.amount if quotation.amount is not None else subtotal - discount))
    summary = [("Sub Total", fmt_money(subtotal))]
    if discount > 0:
        summary.append(("Discount", fmt_money(discount)))
    terms = []
    for label, text_value in DEFAULT_TERMS:
        if label == "Payment" and quotation.payment_terms:
            text_value = quotation.payment_terms
        terms.append((label, text_value))
    if quotation.valid_until:
        terms.append(("Validity", f"This quotation is valid until {fmt_date(quotation.valid_until)}."))
    issued = quotation.created_at.date() if quotation.created_at else local_today()
    return render_document(
        title=f"Quotation {quotation.display_ref}", doc_label="QUOTATION", left_title="Bill TO",
        left_rows=[
            ("Customer", quotation.customer_name_snapshot or quotation.client.company_name),
            ("Billing address", quotation.customer_address_snapshot or quotation.client.address or ""),
            ("Requested by", quotation.customer_contact_snapshot or quotation.client.contact_name or ""),
        ],
        right_rows=[
            ("Date", fmt_date(issued)),
            ("Status", "Original" if not quotation.revision_number else f"Revision {quotation.revision_number}"),
            ("Estimate", quotation.display_ref),
            ("Remarks", quotation.notes or ""),
        ],
        columns=("Description", "Qty.", f"Rate ({quotation.currency})", f"Amount ({quotation.currency})"),
        items=items, summary_rows=summary, total=("TOTAL", f"{quotation.currency} {fmt_money(net_total)}"),
        terms=terms,
    )


def build_invoice_pdf(invoice):
    """Render an invoice in the same design as the quotation."""
    from documents_pdf import DEFAULT_BANK_LINE, DEFAULT_TERMS, fmt_date, fmt_money, fmt_qty, render_document

    items = [(item.description, fmt_qty(item.quantity), fmt_money(item.unit_price), fmt_money(item.amount))
             for item in invoice.items]
    summary = [("Sub Total", fmt_money(invoice.subtotal))]
    discount = Decimal(str(invoice.discount_amount or 0))
    if discount > 0:
        label = "Discount"
        if getattr(invoice, "discount_type", "fixed") == "percent":
            label = f"Discount ({Decimal(str(invoice.discount_value or 0)):g}%)"
        summary.append((label, fmt_money(discount)))
    bank_parts = []
    if invoice.payment_bank:
        bank_parts.append(invoice.payment_bank)
    if invoice.payment_branch:
        bank_parts.append(f"Branch: {invoice.payment_branch}")
    if invoice.payment_account_name:
        bank_parts.append(f"A/C Name: {invoice.payment_account_name}")
    if invoice.payment_account_number:
        bank_parts.append(f"A/C No: {invoice.payment_account_number}")
    bank_line = " | ".join(bank_parts) or DEFAULT_BANK_LINE
    payment_line = (f"Due by {fmt_date(invoice.due_date)}; please quote the invoice number when paying."
                    if invoice.due_date else "Balance payable as agreed; please quote the invoice number when paying.")
    terms = []
    for label, text_value in DEFAULT_TERMS:
        if label == "Payment":
            text_value = payment_line
        elif label == "Bank Details":
            text_value = bank_line
        terms.append((label, text_value))
    paid = Decimal(str(invoice.total_paid or 0))
    after = []
    if paid > 0:
        after.append(("Total paid", fmt_money(paid)))
    after.append(("Balance due", f"{invoice.currency} {fmt_money(invoice.balance_due)}"))
    net_total = Decimal(str(invoice.subtotal or 0)) - discount
    remarks = " | ".join(part for part in (f"PO: {invoice.po_number}" if invoice.po_number else "",
                                           f"Project: {invoice.project_reference}" if invoice.project_reference else "") if part)
    contact = " / ".join(part for part in (invoice.contact_person, invoice.contact_number) if part)
    return render_document(
        title=f"Invoice {invoice.display_ref}", doc_label="INVOICE", left_title="Bill TO",
        left_rows=[("Customer", invoice.bill_to_name), ("Billing address", invoice.billing_address or ""),
                   ("Requested by", contact)],
        right_rows=[("Date", fmt_date(invoice.invoice_date)), ("Status", invoice.display_status),
                    ("Invoice", invoice.display_ref), ("Remarks", remarks or invoice.project_name)],
        columns=("Description", "Qty.", f"Rate ({invoice.currency})", f"Amount ({invoice.currency})"),
        items=items, summary_rows=summary, total=("TOTAL", f"{invoice.currency} {fmt_money(net_total)}"),
        after_total_rows=after, terms=terms, min_body_mm=78,
    )


def build_purchase_order_pdf(order):
    """Printable purchase order to send to the supplier."""
    from documents_pdf import fmt_date, fmt_money, fmt_qty, render_document

    items = []
    for line in order.items:
        sku = f" ({line.item.sku})" if line.item.sku else ""
        amount = Decimal(str(line.ordered_qty or 0)) * Decimal(str(line.unit_cost or 0))
        items.append((f"{line.item.name}{sku}", f"{fmt_qty(line.ordered_qty)} {line.item.unit}",
                      fmt_money(line.unit_cost), fmt_money(amount)))
    supplier = order.supplier
    remarks = " | ".join(part for part in (
        f"Project: {order.project.project_name}" if order.project else "",
        f"Ref: {order.reference}" if order.reference else "",
        f"Expected: {fmt_date(order.expected_date)}" if order.expected_date else "",
    ) if part)
    total = order.total_value
    return render_document(
        title=f"Purchase order {order.order_ref}", doc_label="PURCHASE ORDER", left_title="Supplier",
        left_rows=[("Supplier", supplier.name), ("Contact", supplier.contact_person or ""),
                   ("Phone / Email", " / ".join(part for part in (supplier.phone, supplier.email) if part))],
        right_rows=[("Date", fmt_date(order.order_date)), ("Status", order.status),
                    ("PO No", order.order_ref), ("Remarks", remarks or (order.notes or ""))],
        columns=("Description", "Qty.", f"Unit cost ({order.currency})", f"Amount ({order.currency})"),
        items=items, summary_rows=[("Sub Total", fmt_money(total))],
        total=("TOTAL", f"{order.currency} {fmt_money(total)}"),
        terms=(("Delivery", "Please deliver by the expected date shown above."),
               ("Documents", "Quote the PO number on every delivery note and invoice."),
               ("Inspection", "Goods remain subject to inspection and acceptance on receipt."),
               ("Payment", supplier.payment_terms or "As agreed with the supplier.")),
        min_body_mm=95,
    )


def build_quick_job_pdf(job):
    """Repair bill for a Quick Job: customer charges and payments only (never internal costs)."""
    from documents_pdf import DEFAULT_TERMS, fmt_date, fmt_money, render_document

    charges = [e for e in job.entries if e.entry_type == "Charge"]
    items = [(e.description, "1", fmt_money(e.amount), fmt_money(e.amount)) for e in charges]
    charged, paid = job.charged, job.paid
    terms = [("Payment", "Balance payable as agreed.") if label == "Payment" else (label, text_value)
             for label, text_value in DEFAULT_TERMS]
    after = []
    if paid > 0:
        after.append(("Total paid", fmt_money(paid)))
    after.append(("Balance due", f"LKR {fmt_money(charged - paid)}"))
    return render_document(
        title=f"Repair bill {job.job_ref}", doc_label="REPAIR BILL", left_title="Bill TO",
        left_rows=[("Customer", job.customer_name), ("Phone", job.customer_phone or ""),
                   ("Item", " / ".join(part for part in (job.item_description, job.serial_number) if part))],
        right_rows=[("Date", fmt_date(job.job_date)), ("Status", job.status), ("Job No", job.job_ref),
                    ("Remarks", job.fault_description or "")],
        columns=("Description", "Qty.", "Rate (LKR)", "Amount (LKR)"),
        items=items, summary_rows=[("Sub Total", fmt_money(charged))],
        total=("TOTAL", f"LKR {fmt_money(charged)}"), after_total_rows=after, terms=terms, min_body_mm=78,
    )


def build_payment_receipt_pdf(payment):
    """Create a branded one-page receipt for an invoice payment."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    from io import BytesIO

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=16*mm, leftMargin=16*mm,
                            topMargin=14*mm, bottomMargin=16*mm,
                            title=f"Payment receipt {payment.receipt_ref}", author="FRIEDEN PROXY (PVT) LTD")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="FPRTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=20, textColor=colors.HexColor("#2F2721"), alignment=1))
    styles.add(ParagraphStyle(name="FPRBody", parent=styles["BodyText"], fontSize=10, leading=14, textColor=colors.HexColor("#3E342D")))
    styles.add(ParagraphStyle(name="FPRSmall", parent=styles["BodyText"], fontSize=8, leading=11, textColor=colors.HexColor("#796A5C")))
    styles.add(ParagraphStyle(name="FPRLabel", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=colors.HexColor("#9C542F")))
    styles.add(ParagraphStyle(name="FPRHeaderDetails", parent=styles["BodyText"], fontSize=8.5, leading=12, textColor=colors.white))
    def para(value, style="FPRBody"):
        return Paragraph(html.escape(str(value or "—")).replace("\n", "<br/>"), styles[style])
    story=[]
    static_dir=os.path.join(os.path.dirname(__file__),"static")
    logo_path=os.path.join(static_dir,"frieden_proxy_logo.png")
    logo=Image(logo_path,width=66*mm,height=30*mm,kind="proportional") if os.path.exists(logo_path) else para("FRIEDEN PROXY")
    details=Paragraph("<b>FRIEDEN PROXY (PVT) LTD</b><br/>No. 54/B, Ihala Bomiriya, Kaduwela<br/>Reg. No: PV 00381054<br/>friedenproxy.com | info@friedenproxy.com", styles["FPRHeaderDetails"])
    header=Table([[logo,details]],colWidths=[88*mm,88*mm],rowHeights=[31*mm])
    header.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#24282B")),("TEXTCOLOR",(1,0),(1,0),colors.white),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("LEFTPADDING",(0,0),(-1,-1),6),("LINEBELOW",(0,0),(-1,-1),2,colors.HexColor("#EF5B32"))]))
    story += [header,Spacer(1,12*mm),para("PAYMENT RECEIPT","FPRTitle"),Spacer(1,4*mm),para(payment.receipt_ref,"FPRLabel"),Spacer(1,8*mm)]
    invoice=payment.invoice
    rows=[
        [para("Received From","FPRLabel"),para(invoice.bill_to_name)],
        [para("Invoice Number","FPRLabel"),para(invoice.display_ref)],
        [para("Project / Service","FPRLabel"),para(invoice.project_name)],
        [para("Payment Date","FPRLabel"),para(payment.payment_date.strftime("%d %B %Y"))],
        [para("Payment Type","FPRLabel"),para(getattr(payment, "payment_type", "Payment"))],
        [para("Payment Method","FPRLabel"),para(payment.method)],
        [para("Reference","FPRLabel"),para(payment.reference)],
        [para("Recorded By","FPRLabel"),para(payment.recorded_by_name)],
    ]
    tbl=Table(rows,colWidths=[52*mm,124*mm])
    tbl.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"MIDDLE"),("BACKGROUND",(0,0),(0,-1),colors.HexColor("#F7EBDD")),("GRID",(0,0),(-1,-1),.4,colors.HexColor("#D9C8B5")),("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),("TOPPADDING",(0,0),(-1,-1),9),("BOTTOMPADDING",(0,0),(-1,-1),9)]))
    story += [tbl,Spacer(1,12*mm)]
    amount=Table([[para("AMOUNT RECEIVED","FPRLabel"),Paragraph(f"<b>{html.escape(invoice.currency)} {Decimal(str(payment.amount)):,.2f}</b>",styles["FPRTitle"])]],colWidths=[70*mm,106*mm])
    amount.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#F8E7DA")),("BOX",(0,0),(-1,-1),.7,colors.HexColor("#E56B3F")),("VALIGN",(0,0),(-1,-1),"MIDDLE"),("LEFTPADDING",(0,0),(-1,-1),10),("TOPPADDING",(0,0),(-1,-1),12),("BOTTOMPADDING",(0,0),(-1,-1),12)]))
    story += [amount,Spacer(1,8*mm),para(f"Outstanding invoice balance after this payment: {invoice.currency} {Decimal(str(invoice.balance_due or 0)):,.2f}","FPRBody"),Spacer(1,11*mm),para("Thank you for your business.","FPRLabel"),Spacer(1,7*mm),para("FRIEDEN PROXY (PVT) LTD | SECURE. CONNECT. EVOLVE.","FPRSmall")]
    def background(canvas,_doc):
        canvas.saveState()
        bg=os.path.join(static_dir,"document-background.jpg")
        if os.path.exists(bg): canvas.drawImage(bg,0,0,width=A4[0],height=A4[1],preserveAspectRatio=False,mask="auto")
        canvas.setStrokeColor(colors.HexColor("#E56B3F"));canvas.setLineWidth(.7)
        canvas.line(16*mm,9*mm,A4[0]-16*mm,9*mm)
        canvas.setFont("Helvetica",7);canvas.setFillColor(colors.HexColor("#6A5848"))
        canvas.drawCentredString(A4[0]/2,5*mm,"FRIEDEN PROXY (PVT) LTD  |  friedenproxy.com  |  info@friedenproxy.com")
        canvas.restoreState()
    doc.build(story,onFirstPage=background,onLaterPages=background)
    buffer.seek(0)
    return buffer.getvalue()


def build_job_sheet_pdf(project):
    """Generate a practical branded job sheet for field execution and sign-off."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether
    from io import BytesIO

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=14*mm, leftMargin=14*mm,
                            topMargin=10*mm, bottomMargin=14*mm,
                            title=f"Job sheet {project.job_sheet_no or project.reference}",
                            author="FRIEDEN PROXY (PVT) LTD")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="FPJSHead", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=16, leading=19, textColor=colors.HexColor("#29231F")))
    styles.add(ParagraphStyle(name="FPJSSection", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.HexColor("#B94F2B")))
    styles.add(ParagraphStyle(name="FPJSBody", parent=styles["Normal"], fontSize=8, leading=11, textColor=colors.HexColor("#3E352F")))
    styles.add(ParagraphStyle(name="FPJSSmall", parent=styles["Normal"], fontSize=7, leading=9, textColor=colors.HexColor("#62564D")))

    def para(value, style="FPJSBody"):
        return Paragraph(html.escape(str(value or "—")).replace("\n", "<br/>"), styles[style])

    static_dir = os.path.join(os.path.dirname(__file__), "static")
    logo_path = os.path.join(static_dir, "frieden_proxy_logo.png")
    logo = Image(logo_path, width=62*mm, height=29*mm, kind="proportional") if os.path.exists(logo_path) else para("FRIEDEN PROXY", "FPJSHead")
    company = Paragraph("<font color='white'><b>FRIEDEN PROXY (PVT) LTD</b><br/>No. 54/B, Ihala Bomiriya, Kaduwela<br/>Reg. No: PV 00381054<br/>friedenproxy.com | info@friedenproxy.com</font>", styles["FPJSBody"])
    head = Table([[logo, company]], colWidths=[91*mm, 91*mm], rowHeights=[31*mm])
    head.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), colors.HexColor("#24282B")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING", (0,0), (-1,-1), 6), ("RIGHTPADDING", (0,0), (-1,-1), 6),
        ("LINEBELOW", (0,0), (-1,-1), 2.2, colors.HexColor("#EF5B32")),
    ]))
    story = [head, Spacer(1, 4*mm), para("TECHNICAL JOB SHEET", "FPJSHead"), Spacer(1, 2*mm)]
    rows = [
        [para("Job sheet number", "FPJSSection"), para(project.job_sheet_no or f"FP/JS/{local_today().year}/{project.id:05d}"), para("Project ID", "FPJSSection"), para(project.reference)],
        [para("Customer", "FPJSSection"), para(project.client.company_name), para("Customer PO number", "FPJSSection"), para(project.po_number)],
        [para("Project / job", "FPJSSection"), para(project.project_name), para("Job type", "FPJSSection"), para(project.job_type)],
        [para("Site location", "FPJSSection"), para(project.site_location or project.client.address), para("Priority", "FPJSSection"), para(project.priority)],
        [para("Scheduled date", "FPJSSection"), para(project.scheduled_date.strftime("%d %b %Y") if project.scheduled_date else None), para("Target date", "FPJSSection"), para(project.target_date.strftime("%d %b %Y") if project.target_date else None)],
        [para("Technical lead", "FPJSSection"), para(project.assigned_technical.full_name if project.assigned_technical else None), para("Assigned worker", "FPJSSection"), para(project.assigned_worker.full_name if project.assigned_worker else None)],
    ]
    info = Table(rows, colWidths=[29*mm, 62*mm, 29*mm, 62*mm])
    info.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (0,-1), colors.HexColor("#F5E8DA")),
        ("BACKGROUND", (2,0), (2,-1), colors.HexColor("#F5E8DA")),
        ("GRID", (0,0), (-1,-1), .35, colors.HexColor("#D9C8B5")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING", (0,0), (-1,-1), 5), ("RIGHTPADDING", (0,0), (-1,-1), 5),
        ("TOPPADDING", (0,0), (-1,-1), 6), ("BOTTOMPADDING", (0,0), (-1,-1), 6),
    ]))
    story += [info, Spacer(1, 5*mm), para("WORK SCOPE & INSTRUCTIONS", "FPJSSection"), para(project.work_scope or "Refer to the accepted quotation."), Spacer(1, 4*mm)]
    task_rows = [[para("TASK / CHECKLIST ITEM", "FPJSSection"), para("ASSIGNED TO", "FPJSSection"), para("DUE DATE", "FPJSSection"), para("STATUS", "FPJSSection")]]
    for task in (project.tasks or []):
        task_rows.append([para(task.title), para(task.assigned_to.full_name if task.assigned_to else "Unassigned"),
                          para(task.due_date.strftime("%d %b %Y") if task.due_date else None), para(task.status)])
    if len(task_rows) == 1:
        task_rows.append([para("No checklist tasks recorded"), para("—"), para("—"), para("—")])
    tasks_table = Table(task_rows, colWidths=[80*mm, 45*mm, 30*mm, 27*mm], repeatRows=1)
    tasks_table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#F2D6C8")),
        ("GRID", (0,0), (-1,-1), .4, colors.HexColor("#CDBBAA")),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("LEFTPADDING", (0,0), (-1,-1), 5), ("RIGHTPADDING", (0,0), (-1,-1), 5),
        ("TOPPADDING", (0,0), (-1,-1), 6), ("BOTTOMPADDING", (0,0), (-1,-1), 6),
    ]))
    story += [para("JOB TASKS", "FPJSSection"), tasks_table, Spacer(1, 5*mm)]
    sign = Table([
        [para("Technician name / signature"), para("Customer representative / signature")],
        [para("\n\n________________________________"), para("\n\n________________________________")],
        [para("Date: _________________________"), para("Date: _________________________")],
    ], colWidths=[91*mm, 91*mm])
    sign.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"), ("LINEABOVE", (0,0), (-1,0), .5, colors.HexColor("#BDAA98")), ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
    story += [KeepTogether([para("COMPLETION & CUSTOMER SIGN-OFF", "FPJSSection"), sign])]

    def page_background(canvas, _doc):
        canvas.saveState()
        bg = os.path.join(static_dir, "document-background.jpg")
        if os.path.exists(bg):
            canvas.drawImage(bg, 0, 0, width=A4[0], height=A4[1], preserveAspectRatio=False, mask="auto")
        canvas.setStrokeColor(colors.HexColor("#E56B3F")); canvas.setLineWidth(.7)
        canvas.line(14*mm, 9*mm, A4[0]-14*mm, 9*mm)
        canvas.setFont("Helvetica", 7); canvas.setFillColor(colors.HexColor("#6A5848"))
        canvas.drawCentredString(A4[0]/2, 5*mm, "FRIEDEN PROXY (PVT) LTD  |  friedenproxy.com  |  info@friedenproxy.com")
        canvas.restoreState()

    doc.build(story, onFirstPage=page_background, onLaterPages=page_background)
    buffer.seek(0)
    return buffer.getvalue()


def serialize_database_setup(connection):
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(1814866176, 1)"))
    elif connection.dialect.name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def migrate_database():
    with db.engine.begin() as connection:
        serialize_database_setup(connection)
        db.metadata.create_all(connection)
        with Session(bind=connection, join_transaction_mode="rollback_only") as session:
            # Lightweight forward migration for databases created by the earlier build.
            user_columns = {column["name"] for column in inspect(connection).get_columns("user")}
            if "must_change_password" not in user_columns:

                connection.execute(text(
                    'ALTER TABLE "user" ADD COLUMN must_change_password '
                    'BOOLEAN NOT NULL DEFAULT FALSE'
                ))
            if "extra_permissions" not in user_columns:

                connection.execute(text("ALTER TABLE \"user\" ADD COLUMN extra_permissions TEXT NOT NULL DEFAULT '[]'"))
            client_columns = {column["name"] for column in inspect(connection).get_columns("client")}
            if "service_interests" not in client_columns:

                connection.execute(text('ALTER TABLE client ADD COLUMN service_interests TEXT'))

            # Account profile pictures are stored as validated base64 image bytes in
            # the database so they survive Railway container replacement/redeploys.
            add_user_columns = {column["name"] for column in inspect(connection).get_columns("user")}
            if "avatar_data" not in add_user_columns:

                connection.execute(text('ALTER TABLE "user" ADD COLUMN avatar_data TEXT'))
            if "avatar_mimetype" not in add_user_columns:

                connection.execute(text('ALTER TABLE "user" ADD COLUMN avatar_mimetype VARCHAR(80)'))

            # Add quotation workflow and job-assignment columns to existing PostgreSQL/SQLite data.
            def add_missing_columns(table_name, definitions):
                known = {column["name"] for column in inspect(connection).get_columns(table_name)}
                for column_name, definition in definitions.items():
                    if column_name not in known:

                        connection.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {definition}'))

            add_missing_columns("quotation", {
                "subtotal": "NUMERIC(14,2) NOT NULL DEFAULT 0",
                "discount_total": "NUMERIC(14,2) NOT NULL DEFAULT 0",
                "sent_at": "TIMESTAMP",
                "payment_terms": "TEXT",
                "customer_name_snapshot": "VARCHAR(180)",
                "customer_contact_snapshot": "VARCHAR(140)",
                "customer_email_snapshot": "VARCHAR(180)",
                "customer_phone_snapshot": "VARCHAR(60)",
                "customer_address_snapshot": "TEXT",
                "prepared_by_id": "INTEGER",
                "approved_by_id": "INTEGER",
                "prepared_by_name": "VARCHAR(120)",
                "approved_by_name": "VARCHAR(120)",
                "approved_at": "TIMESTAMP",
                "sent_to_email": "VARCHAR(180)",
                "email_subject": "VARCHAR(240)",
                "email_body": "TEXT",
                "revision_number": "INTEGER NOT NULL DEFAULT 0",
                "revision_of_id": "INTEGER",
            })
            add_missing_columns("project", {
                "quotation_id": "INTEGER",
                "po_number": "VARCHAR(100)",
                "progress_percent": "INTEGER NOT NULL DEFAULT 0",
                "job_sheet_no": "VARCHAR(100)",
                "customer_signoff": "VARCHAR(180)",
                "job_type": "VARCHAR(120)",
                "site_location": "TEXT",
                "priority": "VARCHAR(20) NOT NULL DEFAULT 'Normal'",
                "assigned_technical_id": "INTEGER",
                "assigned_worker_id": "INTEGER",
                "scheduled_date": "DATE",
                "completion_date": "DATE",
                "work_scope": "TEXT",
            })
            add_missing_columns("user", {
                "denied_permissions": "TEXT NOT NULL DEFAULT '[]'",
                "session_generation": "VARCHAR(48) NOT NULL DEFAULT ''",
            })
            add_missing_columns("invoice", {
                "discount_type": "VARCHAR(12) NOT NULL DEFAULT 'fixed'",
                "discount_value": "NUMERIC(14,2) NOT NULL DEFAULT 0",
            })
            add_missing_columns("payment", {
                "payment_type": "VARCHAR(20) NOT NULL DEFAULT 'Payment'",
            })
            add_missing_columns("quick_job", {
                "work_done": "TEXT",
                "submitted_at": "TIMESTAMP",
                "submitted_by_id": "INTEGER",
                "approved_at": "TIMESTAMP",
                "approved_by_id": "INTEGER",
                "invoice_id": "INTEGER",
            })
            # The old "Ready" status becomes "Completed" in the new approval workflow (runs once).
            if session.get(AppMigration, "quick-job-approval-workflow-v1") is None:

                connection.execute(text("UPDATE quick_job SET status = 'Completed' WHERE status = 'Ready'"))
                session.add(AppMigration(key="quick-job-approval-workflow-v1"))

            # Backfill advances from invoices created before advance receipts were
            # added to the payment ledger. The migration is idempotent: each invoice
            # receives at most one legacy Advance receipt, and the invoice's existing
            # balance_due is never changed (the advance was already deducted there).
            # Its invoice date is used because older builds did not store a separate
            # advance-received date, method or bank reference.
            if session.get(AppMigration, "invoice-advance-receipts-v1") is None:
                legacy_advance_invoices = session.query(Invoice).filter(
                    Invoice.advance_payment > 0
                ).order_by(Invoice.id.asc()).all()
                for legacy_invoice in legacy_advance_invoices:
                    existing_advance = session.query(Payment).filter_by(
                        invoice_id=legacy_invoice.id, payment_type="Advance"
                    ).first()
                    if existing_advance:
                        continue
                    legacy_date = legacy_invoice.invoice_date or local_today()
                    advance_receipt = Payment(
                        invoice_id=legacy_invoice.id,
                        payment_date=legacy_date,
                        amount=legacy_invoice.advance_payment,
                        method="Other",
                        payment_type="Advance",
                        reference="Legacy advance payment — original method/reference not stored",
                        notes=("Automatically imported from the invoice's recorded advance amount. "
                               "The original payment date and method were not stored in the earlier CRM version; "
                               "the invoice date is used for historical reporting."),
                        recorded_by_id=legacy_invoice.created_by_id,
                        recorded_by_name=legacy_invoice.created_by_name or "System migration",
                    )
                    session.add(advance_receipt)
                    session.flush()
                    advance_receipt.receipt_ref = f"FP/RCPT/{legacy_date.year}/{advance_receipt.id:05d}"
                session.add(AppMigration(key="invoice-advance-receipts-v1"))

            # Convert statuses from the legacy CRM exactly once. In that release,
            # "Approved" meant the customer awarded the work; in this release it means
            # internal management approval only. Re-running this conversion on every
            # Railway restart would incorrectly convert new internal approvals to wins.
            if session.get(AppMigration, "quotation-status-semantics-v2") is None:

                connection.execute(text("UPDATE quotation SET status = 'Sent to Customer' WHERE status = 'Sent'"))
                connection.execute(text("UPDATE quotation SET status = 'Accepted' WHERE status = 'Approved'"))
                connection.execute(text("UPDATE quotation SET status = 'Rejected' WHERE status = 'Cancelled'"))
                connection.execute(text("UPDATE quotation SET prepared_by_id = created_by_id WHERE prepared_by_id IS NULL"))
                connection.execute(text("UPDATE quotation SET subtotal = amount WHERE subtotal = 0 AND amount IS NOT NULL"))
                session.add(AppMigration(key="quotation-status-semantics-v2"))

            # Preserve existing non-owner accounts as Management during the role upgrade.
            # New accounts can then be created explicitly as Management, Technical or Worker.
            session.query(User).filter(User.role.in_(["user", "staff", "admin"])).update(
                {User.role: "management"}, synchronize_session=False
            )
            session.flush()


def create_app():
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    # Keep deployment configuration provider-neutral. Production deployments must
    # explicitly supply a strong signing key and a persistent database URL.
    managed_host = any(os.getenv(key) for key in ("RAILWAY_ENVIRONMENT_ID", "RENDER", "K_SERVICE"))
    app_env = os.getenv("APP_ENV", "production" if managed_host else "development").strip().lower()
    if app_env not in {"development", "production", "prod"}:
        raise RuntimeError("APP_ENV must identify either development or production.")
    is_production = managed_host or app_env in {"production", "prod"}
    app.config["PRODUCTION"] = is_production
    secret_key = os.getenv("SECRET_KEY", "").strip()
    raw_database_url = os.getenv("DATABASE_URL", "").strip()
    secure_cookies = os.getenv("COOKIE_SECURE", str(is_production)).strip().lower() == "true"
    if is_production:
        if len(secret_key) < 32:
            raise RuntimeError("Set an independent SECRET_KEY of at least 32 characters.")
        if not raw_database_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
            raise RuntimeError("Production requires a PostgreSQL DATABASE_URL.")
        if not secure_cookies:
            raise RuntimeError("Production requires secure session cookies.")

    app.config["SECRET_KEY"] = secret_key or secrets.token_hex(32)
    app.config["DEBUG"] = (not is_production and os.getenv("FLASK_DEBUG") == "1")
    # Login is a browser-session cookie (not a persistent remember-me cookie).
    # The browser drops it when the browser session ends; a tab-bound marker below
    # also requires a fresh sign-in when the site is reopened in a new tab.
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
    app.config["SESSION_REFRESH_EACH_REQUEST"] = False
    app.config["SESSION_COOKIE_NAME"] = "frieden_proxy_session"
    app.config["WTF_CSRF_TIME_LIMIT"] = 3600
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

    database_url = raw_database_url or "sqlite:///client_manager.db"
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://") and "+psycopg" not in database_url:
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    app.config["SQLALCHEMY_DATABASE_URI"] = database_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True, "pool_recycle": 300}
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = secure_cookies

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.login_message_category = "info"
    login_manager.session_protection = "strong"
    csrf.init_app(app)

    @app.cli.command("migrate-db")
    def migrate_db_command():
        """Apply the database schema and legacy data upgrades."""
        migrate_database()
        click.echo("Database migrations complete.")

    @app.cli.command("railway-release-db")
    def railway_release_db_command():
        """Run the migration only for a separately approved Railway commit."""
        try:
            require_approved_release(os.getenv("RAILWAY_GIT_COMMIT_SHA", ""))
        except RuntimeError as error:
            raise click.ClickException(str(error)) from error
        if not is_production:
            raise click.ClickException("The Railway release step requires production configuration.")
        migrate_database()
        click.echo("Database migrations complete.")

    @app.cli.command("provision-owner")
    @click.option("--email", envvar="BOOTSTRAP_OWNER_EMAIL", required=True)
    @click.option("--name", envvar="BOOTSTRAP_OWNER_NAME", required=True)
    def provision_owner(email, name):
        """Create the first Platform Owner through an operator-only command."""
        email = email.strip().lower()
        name = name.strip()
        if not valid_email_address(email) or len(email) > 180 or not name or len(name) > 120:
            raise click.ClickException("Supply a valid owner email and name.")
        password = os.getenv("BOOTSTRAP_OWNER_PASSWORD") or click.prompt(
            "Owner password", hide_input=True, confirmation_prompt=True
        )
        if len(password) < 16:
            raise click.ClickException("Choose an owner password of at least 16 characters.")

        with db.engine.begin() as connection:
            serialize_database_setup(connection)
            with Session(bind=connection, join_transaction_mode="rollback_only") as session:
                if session.query(User.id).filter_by(role="owner").first() is not None:
                    raise click.ClickException("A Platform Owner already exists.")
                if session.query(User.id).filter_by(email=email).first() is not None:
                    raise click.ClickException("That email already belongs to an account.")
                owner = User(full_name=name, email=email, role="owner", active=True)
                owner.set_password(password)
                session.add(owner)
                session.flush()
        click.echo("Platform Owner created.")

    @app.cli.command("rotate-owner-password")
    @click.option("--email", required=True)
    def rotate_owner_password(email):
        """Replace an existing Platform Owner's password and revoke all old sessions."""
        password = click.prompt("New owner password", hide_input=True, confirmation_prompt=True)
        if len(password) < 16:
            raise click.ClickException("Choose an owner password of at least 16 characters.")
        with db.engine.begin() as connection:
            serialize_database_setup(connection)
            with Session(bind=connection, join_transaction_mode="rollback_only") as session:
                owner = (session.query(User).filter_by(email=email.strip().lower(), role="owner", active=True)
                         .with_for_update().one_or_none())
                if owner is None:
                    raise click.ClickException("No active Platform Owner matches that email.")
                if owner.check_password(password):
                    raise click.ClickException("Choose a password different from the current password.")
                owner.set_password(password)
                owner.must_change_password = False
                session.flush()
        click.echo("Platform Owner password rotated.")

    @app.context_processor
    def inject_globals():
        return {
            "today": local_today(), "current_year": local_today().year,
            "clients_count": Client.query.count() if current_user.is_authenticated and has_permission(current_user, "clients.view") else 0,
            "role_labels": ROLE_LABELS, "can_access": lambda key: current_user.is_authenticated and has_permission(current_user, key),
            "unread_notifications_count": Notification.query.filter_by(user_id=current_user.id, read_at=None).count() if current_user.is_authenticated else 0,
            "pending_approvals_count": (
                (Quotation.query.filter_by(status="Pending Approval").count() if has_permission(current_user, "quotations.approve") else 0)
                + (QuickJob.query.filter_by(status="Pending Approval").count() if has_permission(current_user, "quickjobs.approve") else 0)
            ) if current_user.is_authenticated else 0,
        }

    @app.template_filter("category_label")
    def category_label(value):
        return {
            "new": "New lead",
            "yellow": "Follow-up",
            "green": "Business won",
            "red": "At risk",
        }.get(value, str(value or "New lead").replace("_", " ").title())

    @app.before_request
    def enforce_account_security():
        if current_user.is_authenticated:
            if (session.get("fp_session_generation") != current_user.session_generation
                    or (current_user.role == "owner" and not current_user.session_generation)):
                logout_user()
                session.clear()
                return login_manager.unauthorized()
            now = int(time.time())
            last_activity = session.get("fp_last_activity")
            # Eight-hour server-side maximum idle period, even though the browser
            # cookie itself is non-persistent and normally disappears at browser exit.
            if last_activity and now - int(last_activity) > 8 * 60 * 60:
                logout_user()
                session.clear()
                if request.endpoint in {"activate_tab_session", "invalidate_tab_session"}:
                    return jsonify({"ok": False, "reason": "session_expired"}), 401
                flash("Your session expired. Please sign in again.", "info")
                return redirect(url_for("login"))
            session["fp_last_activity"] = now
        if current_user.is_authenticated and not current_user.active:
            logout_user()
            session.clear()
            flash("This account has been disabled. Contact the platform owner.", "danger")
            return redirect(url_for("login"))
        if (current_user.is_authenticated and current_user.must_change_password
                and request.endpoint not in {"change_password", "logout", "activate_tab_session", "invalidate_tab_session", "static", "healthz"}):
            return redirect(url_for("change_password"))

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.endpoint == "login" or current_user.is_authenticated:
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.route("/healthz")
    def healthz():
        try:
            db.session.query(User.session_generation).limit(1).all()
        except SQLAlchemyError:
            db.session.rollback()
            return {"status": "unavailable"}, 503
        return {"status": "ok"}, 200

    @app.route("/")
    def index():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()[:180]
            password = request.form.get("password", "")
            ip_address = (request.remote_addr or "unknown")[:64]
            cutoff = datetime.utcnow() - timedelta(minutes=15)
            email_failures = LoginAttempt.query.filter_by(email=email).filter(
                LoginAttempt.attempted_at >= cutoff
            ).count()
            ip_failures = LoginAttempt.query.filter_by(ip_address=ip_address).filter(
                LoginAttempt.attempted_at >= cutoff
            ).count()

            # Persistent throttling works across Gunicorn workers and restarts.
            if email_failures >= 8 or ip_failures >= 30:
                flash("Unable to sign in. Please try again later or contact the platform owner.", "danger")
            else:
                user = User.query.filter_by(email=email, active=True).first()
                # Legacy owners have no generation until their password has been rotated.
                if user and (user.role != "owner" or user.session_generation) and user.check_password(password):
                    session.clear()
                    login_user(user, remember=False, fresh=True)
                    session["fp_session_generation"] = user.session_generation
                    # Flask's default is a browser-session cookie. Keep it that way;
                    # do not persist authentication after the browser is closed.
                    session.permanent = False
                    # `window.name` is scoped to the active browser tab. The first
                    # authenticated page binds this tab to this login. Reopening
                    # the URL in a new tab (which has no marker) forces a sign-out.
                    session["fp_tab_token"] = secrets.token_urlsafe(32)
                    session["fp_tab_bootstrap_pending"] = True
                    session["fp_last_activity"] = int(time.time())
                    LoginAttempt.query.filter_by(email=email).delete(synchronize_session=False)
                    LoginAttempt.query.filter(LoginAttempt.attempted_at < datetime.utcnow() - timedelta(days=7)).delete(synchronize_session=False)
                    db.session.commit()
                    return redirect(safe_next_url(request.args.get("next")) or url_for("dashboard"))

                db.session.add(LoginAttempt(email=email or "(empty)", ip_address=ip_address))
                LoginAttempt.query.filter(LoginAttempt.attempted_at < datetime.utcnow() - timedelta(days=7)).delete(synchronize_session=False)
                db.session.commit()
                flash("Email or password is incorrect.", "danger")
        owner_ready = User.query.filter_by(role="owner", active=True).first() is not None
        return render_template("login.html", owner_ready=owner_ready)

    @app.route("/account/password", methods=["GET", "POST"])
    @login_required
    def change_password():
        if request.method == "POST":
            current_password = request.form.get("current_password", "")
            new_password = request.form.get("new_password", "")
            confirm_password = request.form.get("confirm_password", "")
            if not current_user.check_password(current_password):
                flash("Your current password is incorrect.", "danger")
            elif len(new_password) < 12:
                flash("Choose a new password with at least 12 characters.", "danger")
            elif new_password != confirm_password:
                flash("The new passwords do not match.", "danger")
            elif current_user.check_password(new_password):
                flash("Your new password must be different from the temporary password.", "warning")
            else:
                current_user.set_password(new_password)
                current_user.must_change_password = False
                db.session.commit()
                session["fp_session_generation"] = current_user.session_generation
                flash("Password updated successfully.", "success")
                return redirect(url_for("dashboard"))
        return render_template("change_password.html")

    @app.route("/account/profile", methods=["GET", "POST"])
    @login_required
    def account_profile():
        if request.method == "POST":
            display_name = request.form.get("full_name", "").strip()
            if not display_name or len(display_name) > 120:
                flash("Enter a display name between 1 and 120 characters.", "danger")
                return render_template("profile.html")
            current_user.full_name = display_name
            uploaded = request.files.get("profile_picture")
            if uploaded and uploaded.filename:
                data = uploaded.read(2 * 1024 * 1024 + 1)
                if len(data) > 2 * 1024 * 1024:
                    flash("Profile pictures must be 2 MB or smaller.", "danger")
                    return render_template("profile.html")
                detected = None
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    detected = "image/png"
                elif data.startswith(b"\xff\xd8\xff"):
                    detected = "image/jpeg"
                elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
                    detected = "image/webp"
                if not detected:
                    flash("Use a valid PNG, JPG or WebP image.", "danger")
                    return render_template("profile.html")
                current_user.avatar_data = base64.b64encode(data).decode("ascii")
                current_user.avatar_mimetype = detected
            elif request.form.get("remove_profile_picture") == "1":
                current_user.avatar_data = None
                current_user.avatar_mimetype = None
            db.session.commit()
            flash("Your profile has been updated.", "success")
            return redirect(url_for("account_profile"))
        return render_template("profile.html")

    @app.get("/account/avatar/<int:user_id>")
    @login_required
    def profile_avatar(user_id):
        if user_id != current_user.id or not current_user.avatar_data:
            abort(404)
        try:
            image_bytes = base64.b64decode(current_user.avatar_data, validate=True)
        except (ValueError, binascii.Error):
            abort(404)
        response = send_file(io.BytesIO(image_bytes), mimetype=current_user.avatar_mimetype or "image/png", max_age=300)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.post("/session/tab/activate")
    @login_required
    def activate_tab_session():
        """Confirm that the newly authenticated browser tab stored its tab marker."""
        if not session.get("fp_tab_token"):
            return jsonify({"ok": False, "reason": "missing_tab_token"}), 401
        session["fp_tab_bootstrap_pending"] = False
        session["fp_last_activity"] = int(time.time())
        return jsonify({"ok": True})

    @app.post("/session/tab/invalidate")
    @login_required
    def invalidate_tab_session():
        """End a cookie session opened in a fresh tab without its original tab marker."""
        logout_user()
        session.clear()
        return jsonify({"ok": True})

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        session.clear()
        flash("You have been signed out.", "info")
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        if current_user.role in {"technical", "worker"} and not has_permission(current_user, "dashboard.view"):
            return redirect(url_for("jobs"))
        all_clients = Client.query.all()
        if sync_client_categories(all_clients):
            db.session.commit()
        total = Client.query.count()
        new_leads = Client.query.filter_by(relationship_status="new").count()
        green = Client.query.filter_by(relationship_status="green").count()
        yellow = Client.query.filter_by(relationship_status="yellow").count()
        red = Client.query.filter_by(relationship_status="red").count()
        donut_gradient, relationship_segments = relationship_mix_chart(new_leads, yellow, green, red)
        today = local_today()
        followups = (Client.query.filter(Client.next_followup_date.isnot(None))
                     .order_by(Client.next_followup_date.asc()).limit(7).all())
        quotation_followups = (Quotation.query.filter(
            Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES),
            Quotation.followup_date.isnot(None),
            or_(Quotation.valid_until.is_(None), Quotation.valid_until >= today),
        ).order_by(Quotation.followup_date.asc()).limit(7).all())
        recent_clients = Client.query.order_by(Client.created_at.desc()).limit(6).all()
        # Count both company-level reminders and quotation-specific follow-ups.
        # These are separate actionable records and should both appear in the KPI.
        overdue_client_count = Client.query.filter(Client.next_followup_date < today).count()
        overdue_quotation_count = Quotation.query.filter(
            Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES),
            Quotation.followup_date < today,
            or_(Quotation.valid_until.is_(None), Quotation.valid_until >= today),
        ).count()
        overdue_count = overdue_client_count + overdue_quotation_count
        active_projects = Project.query.filter(Project.status.in_(["Awarded", "In progress", "Review"])).count()
        won_projects = Project.query.filter_by(status="Completed").count()
        # Expired quotations are tracked separately and excluded from the live
        # pending pipeline totals so reported pending value remains actionable.
        pending_quote_filter = and_(
            Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES),
            or_(Quotation.valid_until.is_(None), Quotation.valid_until >= today),
        )
        pending_quote_count = Quotation.query.filter(pending_quote_filter).count()
        accepted_quote_count = Quotation.query.filter_by(status="Accepted").count()
        pending_quote_values = db.session.query(Quotation.currency, func.coalesce(func.sum(Quotation.amount), 0)).filter(pending_quote_filter).group_by(Quotation.currency).all()
        accepted_quote_values = db.session.query(Quotation.currency, func.coalesce(func.sum(Quotation.amount), 0)).filter_by(status="Accepted").group_by(Quotation.currency).all()
        expired_quote_count = Quotation.query.filter(
            Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES), Quotation.valid_until.isnot(None),
            Quotation.valid_until < today
        ).count()
        # Integrated operations snapshot: finance, technical workload and AMC/service calendar.
        outstanding_invoice_filter = and_(Invoice.status.in_(["Issued", "Partially Paid"]), Invoice.balance_due > 0)
        outstanding_invoice_count = Invoice.query.filter(outstanding_invoice_filter).count()
        overdue_invoice_count = Invoice.query.filter(
            outstanding_invoice_filter, Invoice.due_date.isnot(None), Invoice.due_date < today
        ).count()
        outstanding_invoice_values = db.session.query(
            Invoice.currency, func.coalesce(func.sum(Invoice.balance_due), 0)
        ).filter(outstanding_invoice_filter).group_by(Invoice.currency).all()
        active_job_statuses = ["Awarded", "Assigned", "In Progress", "On Hold"]
        active_job_count = Project.query.filter(Project.status.in_(active_job_statuses)).count()
        overdue_job_count = Project.query.filter(
            Project.status.in_(active_job_statuses), Project.target_date.isnot(None), Project.target_date < today
        ).count()
        job_status_rows = [(state, Project.query.filter_by(status=state).count())
                           for state in ["Awarded", "Assigned", "In Progress", "On Hold", "Completed"]]
        job_status_max = max([count for _state, count in job_status_rows] or [0]) or 1
        active_contract_count = ServiceContract.query.filter(
            ServiceContract.status == "Active", ServiceContract.end_date >= today
        ).count()
        expiring_contract_count = ServiceContract.query.filter(
            ServiceContract.status == "Active", ServiceContract.end_date >= today,
            ServiceContract.end_date <= today + timedelta(days=30)
        ).count()
        upcoming_service_visits = ServiceVisit.query.filter(
            ServiceVisit.status.notin_(["Completed", "Cancelled"]),
            ServiceVisit.scheduled_date >= today,
            ServiceVisit.scheduled_date <= today + timedelta(days=30),
        ).order_by(ServiceVisit.scheduled_date.asc()).limit(6).all()
        service_due_count = len(upcoming_service_visits)
        active_asset_count = AssetDevice.query.filter_by(status="Active").count()
        collected_month_values = db.session.query(
            Invoice.currency, func.coalesce(func.sum(Payment.amount), 0)
        ).join(Invoice, Payment.invoice_id == Invoice.id).filter(
            Payment.payment_date >= today.replace(day=1)
        ).group_by(Invoice.currency).all()
        collected_month_payment_count = Payment.query.filter(
            Payment.payment_date >= today.replace(day=1)
        ).count()

        # Six-month collections trend; each currency is kept separate so unlike
        # currencies are never added together in management analytics.
        monthly_collection_chart = []
        for offset in range(5, -1, -1):
            month_index = today.year * 12 + (today.month - 1) - offset
            year = month_index // 12
            month = month_index % 12 + 1
            month_start = date(year, month, 1)
            next_index = year * 12 + month
            next_start = date(next_index // 12, next_index % 12 + 1, 1)
            by_currency = db.session.query(
                Invoice.currency, func.coalesce(func.sum(Payment.amount), 0)
            ).join(Invoice, Payment.invoice_id == Invoice.id).filter(
                Payment.payment_date >= month_start, Payment.payment_date < next_start
            ).group_by(Invoice.currency).all()
            monthly_collection_chart.append({
                "label": month_start.strftime("%b %Y"),
                "values": [{"currency": currency, "amount": float(amount or 0)} for currency, amount in by_currency],
                "lkr": float(next((amount for currency, amount in by_currency if currency == "LKR"), 0) or 0),
            })

        can_view_management_analytics = has_permission(current_user, "analytics.view")
        if can_view_management_analytics:
            open_work_task_count = WorkTask.query.filter(WorkTask.status.notin_(["Completed", "Cancelled"])).count()
            overdue_work_task_count = WorkTask.query.filter(
                WorkTask.status.notin_(["Completed", "Cancelled"]), WorkTask.due_date.isnot(None), WorkTask.due_date < today
            ).count()
            low_stock_items = InventoryItem.query.filter(
                InventoryItem.active.is_(True), InventoryItem.minimum_stock > 0,
                InventoryItem.stock_qty <= InventoryItem.minimum_stock
            ).order_by(InventoryItem.stock_qty.asc()).limit(6).all()
            active_purchase_order_count = PurchaseOrder.query.filter(PurchaseOrder.status.in_(["Ordered", "Partially Received"])).count()
            inventory_value_rows = db.session.query(
                InventoryItem.currency,
                func.coalesce(func.sum(InventoryItem.stock_qty * InventoryItem.average_unit_cost), 0),
            ).filter(InventoryItem.active.is_(True)).group_by(InventoryItem.currency).all()
            project_finance = {}
            for project_row in Project.query.filter(Project.status.notin_(["Cancelled", "Rejected"])).all():
                project_currency = project_row.source_quotation.currency if project_row.source_quotation else "LKR"
                bucket = project_finance.setdefault(project_currency, {"revenue": Decimal("0.00"), "cost": Decimal("0.00")})
                bucket["revenue"] += Decimal(str(project_row.value or 0))
                bucket["cost"] += sum((Decimal(str(entry.amount or 0)) for entry in project_row.cost_entries), Decimal("0.00"))
            profitability_summaries = [
                {"currency": currency, "revenue": values["revenue"], "cost": values["cost"], "profit": values["revenue"] - values["cost"]}
                for currency, values in sorted(project_finance.items())
            ]
            upcoming_work_tasks = WorkTask.query.filter(
                WorkTask.status.notin_(["Completed", "Cancelled"]), WorkTask.due_date.isnot(None),
                WorkTask.due_date <= today + timedelta(days=7),
            ).order_by(WorkTask.due_date.asc()).limit(6).all()
            active_purchase_order_count = active_purchase_order_count
        else:
            open_work_task_count = overdue_work_task_count = 0
            low_stock_items = []
            active_purchase_order_count = 0
            inventory_value_rows = []
            profitability_summaries = []
            upcoming_work_tasks = []
        my_open_task_count = WorkTask.query.filter(
            WorkTask.assigned_to_id == current_user.id,
            WorkTask.status.notin_(["Completed", "Cancelled"]),
        ).count()
        return render_template(
            "dashboard.html", total=total, new_leads=new_leads, green=green, yellow=yellow, red=red,
            donut_gradient=donut_gradient, relationship_segments=relationship_segments,
            followups=followups, quotation_followups=quotation_followups,
            recent_clients=recent_clients,
            overdue_count=overdue_count, active_projects=active_projects,
            won_projects=won_projects, pending_quote_count=pending_quote_count,
            accepted_quote_count=accepted_quote_count, pending_quote_values=pending_quote_values,
            accepted_quote_values=accepted_quote_values, expired_quote_count=expired_quote_count,
            outstanding_invoice_count=outstanding_invoice_count, overdue_invoice_count=overdue_invoice_count,
            outstanding_invoice_values=outstanding_invoice_values, active_job_count=active_job_count,
            overdue_job_count=overdue_job_count, job_status_rows=job_status_rows, job_status_max=job_status_max,
            active_contract_count=active_contract_count, expiring_contract_count=expiring_contract_count,
            upcoming_service_visits=upcoming_service_visits, service_due_count=service_due_count,
            active_asset_count=active_asset_count, collected_month_values=collected_month_values,
            collected_month_payment_count=collected_month_payment_count,
            total_inventory_items=InventoryItem.query.filter_by(active=True).count() if can_view_management_analytics else 0,
            can_view_management_analytics=can_view_management_analytics,
            monthly_collection_chart=monthly_collection_chart,
            open_work_task_count=open_work_task_count, overdue_work_task_count=overdue_work_task_count,
            low_stock_items=low_stock_items, active_purchase_order_count=active_purchase_order_count,
            inventory_value_rows=inventory_value_rows, profitability_summaries=profitability_summaries,
            upcoming_work_tasks=upcoming_work_tasks, my_open_task_count=my_open_task_count,
        )

    @app.route("/clients")
    @permission_required("clients.view")
    def clients():
        all_clients = Client.query.all()
        if sync_client_categories(all_clients):
            db.session.commit()
        query = Client.query
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip().lower()
        stage = request.args.get("stage", "").strip()
        if search:
            like = f"%{search}%"
            query = query.filter(or_(Client.company_name.ilike(like), Client.contact_name.ilike(like), Client.industry.ilike(like), Client.city.ilike(like), Client.service_interests.ilike(like)))
        if status in ("new", "green", "yellow", "red"):
            query = query.filter_by(relationship_status=status)
        if stage:
            query = query.filter_by(lifecycle_stage=stage)
        client_list = query.order_by(Client.company_name.asc()).all()
        return render_template("clients.html", clients=client_list, search=search, selected_status=status, selected_stage=stage)

    def save_client(client, is_new=False):
        client.company_name = request.form.get("company_name", "").strip()
        client.industry = request.form.get("industry", "").strip() or None
        client.website = safe_website(request.form.get("website", ""))
        client.company_email = request.form.get("company_email", "").strip() or None
        client.company_phone = request.form.get("company_phone", "").strip() or None
        client.address = request.form.get("address", "").strip() or None
        client.city = request.form.get("city", "").strip() or None
        client.country = request.form.get("country", "Sri Lanka").strip() or "Sri Lanka"
        selected_services = [value for value in request.form.getlist("service_interests") if value in SERVICE_OPTIONS]
        other_interest = request.form.get("service_interest_other", "").strip()
        if "Other" in selected_services:
            selected_services.remove("Other")
            selected_services.append(f"Other: {other_interest}" if other_interest else "Other")
        client.service_interests = "\n".join(selected_services) or None
        client.contact_name = request.form.get("contact_name", "").strip() or None
        client.contact_title = request.form.get("contact_title", "").strip() or None
        client.contact_email = request.form.get("contact_email", "").strip() or None
        client.contact_phone = request.form.get("contact_phone", "").strip() or None
        client.first_meeting_date = parse_date(request.form.get("first_meeting_date"))
        client.lead_source = request.form.get("lead_source", "").strip() or None
        if is_new:
            # Every company starts as a New Lead. Commercial actions move it onward.
            client.relationship_status = "new"
            client.status_reason = None
            client.lifecycle_stage = "Prospect"
        else:
            lifecycle = request.form.get("lifecycle_stage", client.lifecycle_stage or "Prospect")
            client.lifecycle_stage = lifecycle if lifecycle in ("Prospect", "Active", "Dormant", "Former") else (client.lifecycle_stage or "Prospect")
        assigned = request.form.get("assigned_to_id", "").strip()
        client.assigned_to_id = int(assigned) if assigned.isdigit() and User.query.filter_by(id=int(assigned), active=True).first() else None
        client.payment_terms = request.form.get("payment_terms", "").strip() or None
        client.estimated_value = parse_money(request.form.get("estimated_value", ""))
        client.next_followup_date = parse_date(request.form.get("next_followup_date"))
        client.next_followup_note = request.form.get("next_followup_note", "").strip() or None
        client.notes = request.form.get("notes", "").strip() or None
        return bool(client.company_name)

    @app.route("/clients/new", methods=["GET", "POST"])
    @permission_required("clients.manage")
    def new_client():
        client = Client(relationship_status="new", lifecycle_stage="Prospect")
        if request.method == "POST":
            if not save_client(client, is_new=True):
                flash("Company name is required.", "danger")
            else:
                db.session.add(client)
                db.session.flush()
                db.session.add(ClientStatusHistory(
                    client_id=client.id, from_status=None, to_status="new",
                    reason="New client profile created", changed_by_id=current_user.id
                ))
                db.session.commit()
                flash(f"{client.company_name} has been added as a New Lead.", "success")
                return redirect(url_for("client_detail", client_id=client.id))
        users = User.query.filter_by(active=True).order_by(User.full_name.asc()).all()
        current_services = (client.service_interests or "").splitlines()
        other_interest = next((item[7:] for item in current_services if item.startswith("Other: ")), "")
        selected_services = [item for item in current_services if not item.startswith("Other: ")]
        if other_interest or "Other" in current_services:
            selected_services = [*selected_services, "Other"]
        return render_template("client_form.html", client=client, users=users, page_title="Add a client", is_edit=False, service_options=SERVICE_OPTIONS, selected_services=selected_services, other_interest=other_interest)

    @app.route("/clients/<int:client_id>")
    @permission_required("clients.view")
    def client_detail(client_id):
        client = db.get_or_404(Client, client_id)
        if sync_client_categories([client]):
            db.session.commit()
        return render_template("client_detail.html", client=client)

    @app.route("/clients/<int:client_id>/edit", methods=["GET", "POST"])
    @permission_required("clients.manage")
    def edit_client(client_id):
        client = db.get_or_404(Client, client_id)
        if sync_client_categories([client]):
            db.session.commit()
        if request.method == "POST":
            if not save_client(client):
                flash("Company name is required.", "danger")
            else:
                db.session.commit()
                flash("Client profile updated.", "success")
                return redirect(url_for("client_detail", client_id=client.id))
        users = User.query.filter_by(active=True).order_by(User.full_name.asc()).all()
        current_services = (client.service_interests or "").splitlines()
        other_interest = next((item[7:] for item in current_services if item.startswith("Other: ")), "")
        selected_services = [item for item in current_services if not item.startswith("Other: ")]
        if other_interest or "Other" in current_services:
            selected_services = [*selected_services, "Other"]
        return render_template("client_form.html", client=client, users=users, page_title="Edit client", is_edit=True, service_options=SERVICE_OPTIONS, selected_services=selected_services, other_interest=other_interest)

    @app.post("/clients/<int:client_id>/quotations/new")
    @permission_required("quotations.create")
    def add_quotation(client_id):
        # Backward-compatible entry point for existing client-profile links.
        get_client = db.get_or_404(Client, client_id)
        return redirect(url_for("new_quotation", client_id=get_client.id))

    @app.post("/clients/<int:client_id>/quotations/<int:quotation_id>/status")
    @permission_required("quotations.edit")
    def update_quotation_status(client_id, quotation_id):
        # The dedicated quotation workflow is the only status-control interface.
        quotation = db.get_or_404(Quotation, quotation_id)
        if quotation.client_id != client_id:
            abort(404)
        flash("Please update this quotation from its quotation workspace so the approval history remains complete.", "info")
        return redirect(url_for("quotation_detail", quotation_id=quotation.id))

    @app.post("/clients/<int:client_id>/mark-risk")
    @permission_required("clients.manage")
    def mark_client_risk(client_id):
        client = db.get_or_404(Client, client_id)
        reason = request.form.get("risk_reason", "").strip()[:140]
        if not reason:
            flash("Please provide a reason before marking this company as At Risk.", "danger")
        else:
            record_client_status(client, "red", f"Manual risk flag: {reason}"[:240], current_user.id)
            db.session.commit()
            flash("Company manually marked At Risk. This category is reserved for explicit risk decisions.", "warning")
        return redirect(url_for("client_detail", client_id=client.id))

    @app.post("/clients/<int:client_id>/clear-risk")
    @permission_required("clients.manage")
    def clear_client_risk(client_id):
        client = db.get_or_404(Client, client_id)
        if client.relationship_status != "red":
            abort(400)
        sync_client_categories([client], actor_id=current_user.id, ignore_manual_risk_ids={client.id})
        target_status = client.relationship_status
        db.session.commit()
        flash(f"Risk flag cleared. The intelligence engine reassessed the company as {category_label(target_status)}.", "success")
        return redirect(url_for("client_detail", client_id=client.id))

    @app.post("/clients/<int:client_id>/meetings/new")
    @permission_required("clients.manage")
    def add_meeting(client_id):
        client = db.get_or_404(Client, client_id)
        subject = request.form.get("subject", "").strip()
        if not subject:
            flash("Meeting subject is required.", "danger")
        else:
            meeting = Meeting(
                client_id=client.id,
                meeting_date=parse_date(request.form.get("meeting_date")) or local_today(),
                subject=subject,
                location=request.form.get("location", "").strip() or None,
                attendees=request.form.get("attendees", "").strip() or None,
                discussion=request.form.get("discussion", "").strip() or None,
                outcome=request.form.get("outcome", "").strip() or None,
                next_action=request.form.get("next_action", "").strip() or None,
                next_followup_date=parse_date(request.form.get("next_followup_date")),
                created_by_id=current_user.id,
            )
            db.session.add(meeting)
            if meeting.next_followup_date:
                client.next_followup_date = meeting.next_followup_date
                client.next_followup_note = meeting.next_action or f"Follow up after: {subject}"
            db.session.commit()
            flash("Meeting saved to the client timeline.", "success")
        return redirect(url_for("client_detail", client_id=client.id) + "#meetings")

    @app.post("/clients/<int:client_id>/projects/new")
    @permission_required("jobs.manage")
    def add_project(client_id):
        client = db.get_or_404(Client, client_id)
        project_name = request.form.get("project_name", "").strip()
        if not project_name:
            flash("Project name is required.", "danger")
        else:
            project = Project(
                client_id=client.id,
                project_name=project_name,
                reference=request.form.get("reference", "").strip() or None,
                po_number=request.form.get("po_number", "").strip() or None,
                status=request.form.get("status", "Opportunity"),
                value=parse_money(request.form.get("value", "")),
                start_date=parse_date(request.form.get("start_date")),
                target_date=parse_date(request.form.get("target_date")),
                notes=request.form.get("notes", "").strip() or None,
            )
            if project.status not in ("Opportunity", "Quoted", "Awarded", "In progress", "Review", "Completed", "On hold", "Lost"):
                project.status = "Opportunity"
            db.session.add(project)
            db.session.flush()
            if not project.reference:
                project.reference = f"FP/PRJ/{local_today().year}/{project.id:05d}"
            if not project.job_sheet_no:
                project.job_sheet_no = f"FP/JS/{local_today().year}/{project.id:05d}"
            sync_client_categories([client], actor_id=current_user.id)
            db.session.commit()
            flash("Project added to the client profile. Relationship category has been reassessed.", "success")
        return redirect(url_for("client_detail", client_id=client.id) + "#projects")

    @app.route("/quotations")
    @permission_required("quotations.view")
    def quotations():
        if expire_due_quotations():
            db.session.commit()
        query = Quotation.query.join(Client)
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip()
        if search:
            like = f"%{search}%"
            query = query.filter(or_(Quotation.quotation_ref.ilike(like), Quotation.subject.ilike(like), Client.company_name.ilike(like)))
        if status in QUOTATION_STATUSES:
            query = query.filter(Quotation.status == status)
        quotation_list = query.order_by(Quotation.created_at.desc()).all()
        counts = {value: Quotation.query.filter_by(status=value).count() for value in QUOTATION_STATUSES}
        totals = db.session.query(Quotation.currency, func.coalesce(func.sum(Quotation.amount), 0)).filter(Quotation.status.in_(FOLLOW_UP_QUOTATION_STATUSES)).group_by(Quotation.currency).all()
        return render_template("quotations.html", quotations=quotation_list, search=search, selected_status=status, counts=counts, pipeline_values=totals, statuses=QUOTATION_STATUSES)

    @app.route("/quotations/new", methods=["GET", "POST"])
    @permission_required("quotations.create")
    def new_quotation():
        selected_client_id = request.args.get("client_id", type=int)
        clients_for_form = Client.query.order_by(Client.company_name.asc()).all()
        if request.method == "POST":
            client = db.session.get(Client, request.form.get("client_id", type=int))
            project_name = request.form.get("project_name", "").strip()
            customer_email = request.form.get("customer_email", "").strip().lower()
            valid_until_raw = request.form.get("valid_until", "").strip()
            valid_until = parse_date(valid_until_raw)
            payment_terms = request.form.get("payment_terms", "").strip()
            notes = request.form.get("notes", "").strip()
            currency = request.form.get("currency", "LKR").upper()
            try:
                items_data = quotation_item_values(request.form)
                if not client or not project_name:
                    raise ValueError("Select a customer and enter a project name.")
                if currency not in CURRENCIES:
                    raise ValueError("Select a supported quotation currency.")
                if customer_email and not valid_email_address(customer_email):
                    raise ValueError("Enter a valid customer email address.")
                if valid_until_raw and not valid_until:
                    raise ValueError("Enter a valid quotation validity date.")
                if valid_until and valid_until < local_today():
                    raise ValueError("Quotation validity date cannot be in the past.")
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("quotation_form.html", clients=clients_for_form, selected_client_id=selected_client_id, quote=None, form_data=request.form)
            subtotal = sum((row["gross_amount"] for row in items_data), Decimal("0.00"))
            discount_total = sum((row["discount_amount"] for row in items_data), Decimal("0.00"))
            total_amount = subtotal - discount_total
            quote = Quotation(
                client_id=client.id, subject=project_name, amount=total_amount,
                subtotal=subtotal, discount_total=discount_total, currency=currency,
                valid_until=valid_until, followup_date=parse_date(request.form.get("followup_date")),
                status="Draft", notes=notes or None, payment_terms=payment_terms or None,
                customer_name_snapshot=client.company_name,
                customer_contact_snapshot=request.form.get("customer_contact", "").strip() or client.contact_name,
                customer_email_snapshot=customer_email or client.contact_email or client.company_email,
                customer_phone_snapshot=request.form.get("customer_phone", "").strip() or client.contact_phone or client.company_phone,
                customer_address_snapshot=request.form.get("customer_address", "").strip() or client.address or ", ".join(filter(None, [client.city, client.country])),
                prepared_by_id=current_user.id, created_by_id=current_user.id,
                prepared_by_name=current_user.full_name,
            )
            db.session.add(quote)
            db.session.flush()
            quote.quotation_ref = f"FP/QTN/{local_today().year}/{quote.id:05d}"
            for row in items_data:
                db.session.add(QuotationItem(quotation_id=quote.id, **row))
            db.session.add(QuotationStatusHistory(quotation_id=quote.id, from_status=None, to_status="Draft", note="Quotation created.", changed_by_id=current_user.id))
            db.session.commit()
            flash(f"Quotation {quote.display_ref} saved as Draft. Submit it for management approval when ready.", "success")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        return render_template("quotation_form.html", clients=clients_for_form, selected_client_id=selected_client_id, quote=None, form_data={})

    @app.route("/quotations/<int:quotation_id>")
    @permission_required("quotations.view")
    def quotation_detail(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if expire_due_quotations([quote.client_id]):
            db.session.commit()
        active_invoice = Invoice.query.filter(Invoice.quotation_id == quote.id, Invoice.status != "Cancelled").first()
        return render_template("quotation_detail.html", quote=quote, active_invoice=active_invoice)

    @app.route("/quotations/<int:quotation_id>/edit", methods=["GET", "POST"])
    @permission_required("quotations.edit")
    def edit_quotation(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status != "Draft":
            flash("Only Draft quotations can be edited. For any quotation already submitted or shared with a customer, create a revision to preserve the commercial audit trail.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        clients_for_form = Client.query.order_by(Client.company_name.asc()).all()
        if request.method == "POST":
            client = db.session.get(Client, request.form.get("client_id", type=int))
            project_name = request.form.get("project_name", "").strip()
            try:
                items_data = quotation_item_values(request.form)
                currency = request.form.get("currency", "LKR").upper()
                if not client or not project_name:
                    raise ValueError("Select a customer and enter a project name.")
                if currency not in CURRENCIES:
                    raise ValueError("Select a supported quotation currency.")
                valid_until_raw = request.form.get("valid_until", "").strip()
                valid_until = parse_date(valid_until_raw)
                if valid_until_raw and not valid_until:
                    raise ValueError("Enter a valid quotation validity date.")
                if valid_until and valid_until < local_today():
                    raise ValueError("Quotation validity date cannot be in the past.")
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("quotation_form.html", clients=clients_for_form, selected_client_id=quote.client_id, quote=quote, form_data=request.form)
            quote.client_id = client.id
            quote.subject = project_name
            quote.currency = currency
            quote.valid_until = valid_until
            quote.followup_date = parse_date(request.form.get("followup_date"))
            quote.payment_terms = request.form.get("payment_terms", "").strip() or None
            quote.notes = request.form.get("notes", "").strip() or None
            quote.customer_name_snapshot = client.company_name
            quote.customer_contact_snapshot = request.form.get("customer_contact", "").strip() or client.contact_name
            quote.customer_email_snapshot = request.form.get("customer_email", "").strip() or client.contact_email or client.company_email
            quote.customer_phone_snapshot = request.form.get("customer_phone", "").strip() or client.contact_phone or client.company_phone
            quote.customer_address_snapshot = request.form.get("customer_address", "").strip() or client.address or ", ".join(filter(None, [client.city, client.country]))
            quote.subtotal = sum((row["gross_amount"] for row in items_data), Decimal("0.00"))
            quote.discount_total = sum((row["discount_amount"] for row in items_data), Decimal("0.00"))
            quote.amount = quote.subtotal - quote.discount_total
            quote.items.clear()
            db.session.flush()
            for row in items_data:
                db.session.add(QuotationItem(quotation_id=quote.id, **row))
            quote.updated_at = datetime.utcnow()
            db.session.commit()
            flash("Quotation draft updated.", "success")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        return render_template("quotation_form.html", clients=clients_for_form, selected_client_id=quote.client_id, quote=quote, form_data={})

    @app.post("/quotations/<int:quotation_id>/submit")
    @permission_required("quotations.create")
    def submit_quotation(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status != "Draft":
            abort(400)
        if not quote.items:
            flash("Add at least one product or service item before submitting for approval.", "danger")
        else:
            quote.prepared_by_id = current_user.id
            quote.prepared_by_name = current_user.full_name
            record_quotation_status(quote, "Pending Approval", current_user.id, "Submitted for internal management approval.")
            notify_management("Quotation awaiting approval", f"{quote.display_ref} ({quote.subject}) was submitted by {current_user.full_name}.",
                              "Quotation", url_for("approvals"), f"quote-submitted:{quote.id}:{int(time.time())}", current_user.id)
            db.session.commit()
            flash("Quotation submitted. It now appears in the Pending approvals tab.", "success")
        return redirect(url_for("quotation_detail", quotation_id=quote.id))

    @app.post("/quotations/<int:quotation_id>/approve")
    @permission_required("quotations.approve")
    def approve_quotation(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status != "Pending Approval":
            abort(400)
        if quote.prepared_by_id and quote.prepared_by_id == current_user.id and current_user.role != "owner":
            flash("A quotation must be approved by a different user from the person who prepared it. Ask the Platform Owner or another approver.", "warning")
            return redirect(safe_next_url(request.form.get("next")) or url_for("quotation_detail", quotation_id=quote.id))
        quote.approved_by_id = current_user.id
        quote.approved_by_name = current_user.full_name
        quote.approved_at = datetime.utcnow()
        record_quotation_status(quote, "Approved", current_user.id, "Internally approved. Customer acceptance is still pending.")
        if quote.prepared_by_id and quote.prepared_by_id != current_user.id:
            create_notification(quote.prepared_by_id, "Quotation approved", f"{quote.display_ref} was approved by {current_user.full_name}. Download the PDF and send it to the customer.",
                                "Quotation", url_for("quotation_detail", quotation_id=quote.id),
                                f"quote-approved:{quote.id}:{int(time.time())}", current_user.id)
        db.session.commit()
        flash(f"{quote.display_ref} approved. It is now ready to send to the customer.", "success")
        return redirect(safe_next_url(request.form.get("next")) or url_for("quotation_detail", quotation_id=quote.id))

    def finish_quotation_acceptance(quote):
        """Activate the customer and create the job record for an accepted quotation."""
        quote.client.lifecycle_stage = "Active"
        existing_job = Project.query.filter_by(quotation_id=quote.id).first()
        if not existing_job:
            project = Project(
                client_id=quote.client_id, quotation_id=quote.id,
                project_name=quote.subject, reference=f"FP-JOB-{local_today().year}",
                job_sheet_no=f"FP/JS/{local_today().year}",
                status="Awarded", value=quote.amount, job_type="Installation / Project",
                site_location=quote.client.address or quote.client.city,
                work_scope="\n".join(item.description for item in quote.items),
                notes=f"Created automatically from accepted quotation {quote.display_ref}.",
            )
            db.session.add(project)
            db.session.flush()
            project.reference = f"FP/PRJ/{local_today().year}/{project.id:05d}"
            project.job_sheet_no = f"FP/JS/{local_today().year}/{project.id:05d}"
        if quote.followup_date:
            quote.followup_date = None

    @app.post("/quotations/<int:quotation_id>/accept-and-invoice")
    @permission_required("quotations.approve")
    def accept_and_invoice(quotation_id):
        """Shortcut: approved quotation -> sent -> accepted (+ job) -> issued invoice."""
        quote = db.get_or_404(Quotation, quotation_id)
        if not has_permission(current_user, "invoices.create"):
            abort(403)
        if quote.valid_until and quote.valid_until < local_today() and quote.status in {"Approved", "Sent to Customer", "Under Negotiation"}:
            record_quotation_status(quote, "Expired", current_user.id, "Quotation expired before it was accepted.")
            db.session.commit()
            flash("This quotation has expired. Create a revision first.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        if quote.status not in {"Approved", "Sent to Customer", "Under Negotiation", "Accepted"}:
            flash("Only approved quotations can be turned into an invoice.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        if quote.status == "Approved":
            quote.sent_date = local_today()
            quote.sent_at = datetime.utcnow()
            record_quotation_status(quote, "Sent to Customer", current_user.id, "Marked as sent while creating the invoice.")
        if quote.status != "Accepted":
            record_quotation_status(quote, "Accepted", current_user.id, "Accepted by the customer; invoice created in one step.")
            finish_quotation_acceptance(quote)
            db.session.flush()
            sync_client_categories([quote.client], actor_id=current_user.id)
        db.session.commit()
        return create_invoice_from_quotation(quotation_id)

    @app.post("/quotations/<int:quotation_id>/status")
    @permission_required("quotations.approve")
    def transition_quotation(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if expire_due_quotations([quote.client_id]):
            db.session.commit()
        if quote.status == "Expired":
            flash("This quotation has expired and can no longer be accepted or rejected. Create a revision if a new offer is required.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        new_status = request.form.get("status", "").strip()
        allowed = {
            "Sent to Customer": {"Under Negotiation", "Accepted", "Rejected", "Expired"},
            "Under Negotiation": {"Accepted", "Rejected", "Expired"},
        }
        if new_status not in allowed.get(quote.status, set()):
            abort(400)
        note = request.form.get("note", "").strip() or None
        record_quotation_status(quote, new_status, current_user.id, note)
        if new_status == "Accepted":
            finish_quotation_acceptance(quote)
        db.session.flush()
        sync_client_categories([quote.client], actor_id=current_user.id)
        db.session.commit()
        flash(f"Quotation {quote.display_ref} updated to {new_status}.", "success")
        return redirect(url_for("quotation_detail", quotation_id=quote.id))

    @app.post("/quotations/<int:quotation_id>/revise")
    @permission_required("quotations.edit")
    def revise_quotation(quotation_id):
        original = db.get_or_404(Quotation, quotation_id)
        if expire_due_quotations([original.client_id]):
            db.session.commit()
        if original.status not in {"Sent to Customer", "Under Negotiation", "Approved", "Rejected", "Expired"}:
            abort(400)
        next_revision = max([q.revision_number for q in Quotation.query.filter_by(quotation_ref=original.quotation_ref).all()] or [0]) + 1
        record_quotation_status(original, "Revised", current_user.id, "Superseded by a revised quotation version.")
        revised = Quotation(
            client_id=original.client_id, quotation_ref=original.quotation_ref,
            subject=original.subject, amount=original.amount, subtotal=original.subtotal,
            discount_total=original.discount_total, currency=original.currency,
            valid_until=original.valid_until, status="Draft", notes=original.notes,
            payment_terms=original.payment_terms,
            customer_name_snapshot=original.customer_name_snapshot,
            customer_contact_snapshot=original.customer_contact_snapshot,
            customer_email_snapshot=original.customer_email_snapshot,
            customer_phone_snapshot=original.customer_phone_snapshot,
            customer_address_snapshot=original.customer_address_snapshot,
            prepared_by_id=current_user.id, created_by_id=current_user.id,
            prepared_by_name=current_user.full_name,
            revision_number=next_revision, revision_of_id=original.id,
        )
        db.session.add(revised)
        db.session.flush()
        for item in original.items:
            db.session.add(QuotationItem(
                quotation_id=revised.id, position=item.position, description=item.description,
                quantity=item.quantity, unit_price=item.unit_price, discount_type=item.discount_type,
                discount_value=item.discount_value, gross_amount=item.gross_amount,
                discount_amount=item.discount_amount, line_total=item.line_total,
            ))
        db.session.add(QuotationStatusHistory(quotation_id=revised.id, from_status=None, to_status="Draft", note=f"Revision {next_revision} created from {original.display_ref}.", changed_by_id=current_user.id))
        db.session.commit()
        flash(f"Revision {revised.display_ref} created as Draft. Update it, then submit for approval.", "success")
        return redirect(url_for("edit_quotation", quotation_id=revised.id))

    @app.post("/quotations/<int:quotation_id>/mark-sent")
    @permission_required("quotations.mark_sent")
    def mark_quotation_sent(quotation_id):
        """Record that an authorised employee sent the downloaded PDF outside the CRM."""
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status == "Approved" and quote.valid_until and quote.valid_until < local_today():
            record_quotation_status(quote, "Expired", current_user.id, "Quotation expired before it was marked as sent.")
            db.session.commit()
            flash("This quotation has expired. Create a revision before sending it externally.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        if quote.status != "Approved":
            flash("Only internally approved quotations can be marked as sent.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        quote.followup_date = parse_date(request.form.get("followup_date"))
        quote.sent_date = local_today()
        quote.sent_at = datetime.utcnow()
        record_quotation_status(quote, "Sent to Customer", current_user.id,
                                "Marked as sent after the quotation PDF was downloaded and sent outside the CRM.")
        sync_client_categories([quote.client], actor_id=current_user.id)
        db.session.commit()
        flash(f"{quote.display_ref} marked as sent to the customer. The email was not sent by the CRM.", "success")
        return redirect(url_for("quotation_detail", quotation_id=quote.id))

    @app.get("/quotations/<int:quotation_id>/pdf")
    @permission_required("quotations.download")
    def quotation_pdf(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        pdf_data = build_quotation_pdf(quote)
        filename = f"{quote.display_ref.replace('/', '-')}.pdf"
        return send_file(io.BytesIO(pdf_data), mimetype="application/pdf", as_attachment=True, download_name=filename)

    @app.route("/invoices")
    @permission_required("invoices.view")
    def invoices():
        query = Invoice.query.join(Client)
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip()
        if search:
            like = f"%{search}%"
            query = query.filter(or_(Invoice.invoice_ref.ilike(like), Invoice.project_name.ilike(like), Invoice.bill_to_name.ilike(like), Client.company_name.ilike(like)))
        if status in {"Draft", "Issued", "Partially Paid", "Paid", "Cancelled"}:
            query = query.filter(Invoice.status == status)
        invoice_list = query.order_by(Invoice.invoice_date.desc(), Invoice.id.desc()).all()
        return render_template("invoices.html", invoices=invoice_list, search=search, selected_status=status)

    @app.route("/invoices/new", methods=["GET", "POST"])
    @permission_required("invoices.create")
    def new_invoice():
        accepted_quotes = Quotation.query.filter_by(status="Accepted").order_by(Quotation.created_at.desc()).all()
        clients_for_form = Client.query.order_by(Client.company_name.asc()).all()
        quote_id = request.args.get("quotation_id", type=int) if request.method == "GET" else request.form.get("quotation_id", type=int)
        selected_quote = db.session.get(Quotation, quote_id) if quote_id else None
        if selected_quote and selected_quote.status != "Accepted":
            selected_quote = None
        selected_project = Project.query.filter_by(quotation_id=selected_quote.id).first() if selected_quote else None
        if request.method == "POST":
            try:
                quotation_id = request.form.get("quotation_id", type=int)
                source_quote = db.session.get(Quotation, quotation_id) if quotation_id else None
                if source_quote and source_quote.status != "Accepted":
                    raise ValueError("Invoices can only be created from customer-accepted quotations.")
                linked_project = Project.query.filter_by(quotation_id=source_quote.id).first() if source_quote else None
                client_id = request.form.get("client_id", type=int) or (source_quote.client_id if source_quote else None)
                if source_quote and client_id != source_quote.client_id:
                    raise ValueError("The invoice customer must match the selected accepted quotation.")
                client = db.session.get(Client, client_id) if client_id else None
                if not client:
                    raise ValueError("Select a customer for this invoice.")
                project_name = request.form.get("project_name", "").strip() or (source_quote.subject if source_quote else "")
                if not project_name:
                    raise ValueError("Enter the project or service name.")
                currency = request.form.get("currency", source_quote.currency if source_quote else "LKR").upper()
                if currency not in CURRENCIES:
                    raise ValueError("Select a supported currency.")
                items_data = invoice_item_values(request.form)
                subtotal = sum((item["amount"] for item in items_data), Decimal("0.00"))
                discount_type = request.form.get("discount_type", "fixed").strip().lower()
                discount_raw = request.form.get("discount_value", request.form.get("discount_amount", "0")).strip()
                discount_value = money(discount_raw or "0")
                discount = calculate_discount(subtotal, discount_type, discount_value)
                advance_raw = request.form.get("advance_payment", "0").strip()
                advance = money(advance_raw or "0")
                if advance > subtotal - discount:
                    raise ValueError("Advance payment cannot exceed the net invoice total.")
                invoice_date = parse_date_checked(request.form.get("invoice_date"), "invoice date") or local_today()
                due_date = parse_date_checked(request.form.get("due_date"), "payment due date")
                if due_date and due_date < invoice_date:
                    raise ValueError("Payment due date cannot be earlier than the invoice date.")
                invoice = Invoice(
                    client_id=client.id, quotation_id=source_quote.id if source_quote else None,
                    invoice_date=invoice_date, due_date=due_date,
                    po_number=request.form.get("po_number", "").strip() or (linked_project.po_number if linked_project else None),
                    project_reference=request.form.get("project_reference", "").strip() or (linked_project.reference if linked_project else None),
                    project_name=project_name, bill_to_name=request.form.get("bill_to_name", "").strip() or client.company_name,
                    billing_address=request.form.get("billing_address", "").strip() or client.address,
                    contact_person=request.form.get("contact_person", "").strip() or client.contact_name,
                    contact_number=request.form.get("contact_number", "").strip() or client.contact_phone or client.company_phone,
                    currency=currency, subtotal=subtotal, discount_amount=discount,
                    discount_type=discount_type, discount_value=discount_value,
                    advance_payment=advance, balance_due=subtotal-discount-advance,
                    payment_bank=request.form.get("payment_bank", "").strip() or None,
                    payment_branch=request.form.get("payment_branch", "").strip() or None,
                    payment_account_name=request.form.get("payment_account_name", "").strip() or None,
                    payment_account_number=request.form.get("payment_account_number", "").strip() or None,
                    status="Draft", notes=request.form.get("notes", "").strip() or None,
                    created_by_id=current_user.id, created_by_name=current_user.full_name,
                )
                db.session.add(invoice)
                db.session.flush()
                invoice.invoice_ref = f"FP/INV/{invoice.invoice_date.year}/{invoice.id:05d}"
                for row in items_data:
                    db.session.add(InvoiceItem(invoice_id=invoice.id, **row))
                db.session.add(InvoiceStatusHistory(invoice_id=invoice.id, from_status=None, to_status="Draft", note="Invoice created.", changed_by_id=current_user.id))
                advance_receipt = None
                if advance > 0:
                    advance_date = parse_date_checked(request.form.get("advance_payment_date"), "advance payment date") or invoice_date
                    if advance_date > local_today():
                        raise ValueError("Advance payment date cannot be in the future.")
                    advance_method = request.form.get("advance_payment_method", "Bank transfer").strip()
                    if advance_method not in {"Bank transfer", "Cash", "Cheque", "Card", "Other"}:
                        raise ValueError("Select a valid advance payment method.")
                    advance_receipt = Payment(
                        invoice_id=invoice.id, payment_date=advance_date, amount=advance,
                        method=advance_method, payment_type="Advance",
                        reference=request.form.get("advance_payment_reference", "").strip() or "Advance received when invoice was created",
                        notes="Advance payment recorded during invoice creation.",
                        recorded_by_id=current_user.id, recorded_by_name=current_user.full_name,
                    )
                    db.session.add(advance_receipt)
                    db.session.flush()
                    advance_receipt.receipt_ref = f"FP/RCPT/{advance_date.year}/{advance_receipt.id:05d}"
                db.session.commit()
                message = f"Invoice {invoice.display_ref} created. Download the PDF to issue it outside the CRM."
                if advance_receipt:
                    message += f" Advance payment recorded as receipt {advance_receipt.receipt_ref} and added to the Payments ledger."
                flash(message, "success")
                return redirect(url_for("invoice_detail", invoice_id=invoice.id))
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "danger")
                selected_quote = db.session.get(Quotation, request.form.get("quotation_id", type=int)) if request.form.get("quotation_id", type=int) else None
                selected_project = Project.query.filter_by(quotation_id=selected_quote.id).first() if selected_quote else None
                return render_template("invoice_form.html", clients=clients_for_form, quotes=accepted_quotes, selected_quote=selected_quote, selected_project=selected_project, form_data=request.form)
        return render_template("invoice_form.html", clients=clients_for_form, quotes=accepted_quotes, selected_quote=selected_quote, selected_project=selected_project, form_data=request.form if request.method == "POST" else {})

    @app.route("/invoices/<int:invoice_id>")
    @permission_required("invoices.view")
    def invoice_detail(invoice_id):
        invoice = db.get_or_404(Invoice, invoice_id)
        total_paid = invoice.total_paid
        return render_template("invoice_detail.html", invoice=invoice, total_paid=total_paid)

    @app.route("/invoices/<int:invoice_id>/pdf")
    @permission_required("invoices.download")
    def invoice_pdf(invoice_id):
        invoice = db.get_or_404(Invoice, invoice_id)
        pdf_data = build_invoice_pdf(invoice)
        filename = f"{invoice.display_ref.replace('/', '-')}.pdf"
        return send_file(io.BytesIO(pdf_data), mimetype="application/pdf", as_attachment=True, download_name=filename)

    @app.post("/invoices/<int:invoice_id>/status")
    @permission_required("invoices.update_status")
    def update_invoice_status(invoice_id):
        invoice = db.get_or_404(Invoice, invoice_id, with_for_update=True)
        new_status = request.form.get("status", "").strip()
        allowed = {"Draft": {"Issued", "Cancelled"}, "Issued": {"Cancelled"}, "Partially Paid": {"Cancelled"}}
        if new_status not in allowed.get(invoice.status, set()):
            abort(400)
        old_status = invoice.status
        if new_status == "Issued" and invoice.total_paid > 0:
            new_status = "Paid" if invoice.balance_due == 0 else "Partially Paid"
        invoice.status = new_status
        db.session.add(InvoiceStatusHistory(invoice_id=invoice.id, from_status=old_status, to_status=new_status, note="Invoice status updated manually.", changed_by_id=current_user.id))
        db.session.commit()
        flash(f"Invoice {invoice.display_ref} updated to {new_status}.", "success")
        return redirect(url_for("invoice_detail", invoice_id=invoice.id))

    @app.post("/invoices/<int:invoice_id>/payments")
    @permission_required("payments.record")
    def record_invoice_payment(invoice_id):
        invoice = db.get_or_404(Invoice, invoice_id, with_for_update=True)
        if invoice.status not in {"Issued", "Partially Paid"}:
            flash("Payments can only be recorded against an issued invoice.", "warning")
            return redirect(url_for("invoice_detail", invoice_id=invoice.id))
        try:
            amount = money(request.form.get("amount", ""))
            if amount <= 0:
                raise ValueError("Enter a payment amount greater than zero.")
            balance = Decimal(str(invoice.balance_due or 0))
            if amount > balance:
                raise ValueError("The payment cannot exceed the outstanding balance.")
            payment_date = parse_date_checked(request.form.get("payment_date"), "payment date") or local_today()
            if payment_date > local_today():
                raise ValueError("Payment date cannot be in the future.")
            method = request.form.get("method", "Bank transfer").strip()
            if method not in {"Bank transfer", "Cash", "Cheque", "Card", "Other"}:
                raise ValueError("Select a valid payment method.")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("invoice_detail", invoice_id=invoice.id))
        payment = Payment(
            invoice_id=invoice.id, payment_date=payment_date, amount=amount,
            method=method, payment_type="Payment",
            reference=request.form.get("reference", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            recorded_by_id=current_user.id, recorded_by_name=current_user.full_name,
        )
        db.session.add(payment)
        db.session.flush()
        payment.receipt_ref = f"FP/RCPT/{payment.payment_date.year}/{payment.id:05d}"
        invoice.balance_due = balance - amount
        old_status = invoice.status
        invoice.status = "Paid" if invoice.balance_due == 0 else "Partially Paid"
        if old_status != invoice.status:
            db.session.add(InvoiceStatusHistory(invoice_id=invoice.id, from_status=old_status, to_status=invoice.status, note=f"Payment {payment.receipt_ref} recorded: {invoice.currency} {amount:,.2f}.", changed_by_id=current_user.id))
        db.session.commit()
        flash(f"Payment {payment.receipt_ref} recorded successfully.", "success")
        return redirect(url_for("invoice_detail", invoice_id=invoice.id) + "#payments")

    @app.get("/invoices/payments/<int:payment_id>/receipt")
    @permission_required("payments.view")
    def payment_receipt(payment_id):
        payment = db.get_or_404(Payment, payment_id)
        pdf_data = build_payment_receipt_pdf(payment)
        filename = f"{payment.receipt_ref.replace('/', '-')}.pdf"
        return send_file(io.BytesIO(pdf_data), mimetype="application/pdf", as_attachment=True, download_name=filename)

    @app.route("/payments")
    @permission_required("payments.view")
    def payments():
        query = Payment.query.join(Invoice).join(Client, Invoice.client_id == Client.id)
        search = request.args.get("q", "").strip()
        method = request.args.get("method", "").strip()
        receipt_type = request.args.get("type", "").strip()
        start_raw = request.args.get("from", "").strip()
        end_raw = request.args.get("to", "").strip()
        start_date = parse_date(start_raw)
        end_date = parse_date(end_raw)
        if start_raw and not start_date:
            flash("The start date filter is invalid.", "warning")
        if end_raw and not end_date:
            flash("The end date filter is invalid.", "warning")
        if start_date and end_date and end_date < start_date:
            flash("The end date cannot be earlier than the start date.", "warning")
            end_date = None
        if search:
            like = f"%{search}%"
            query = query.filter(or_(
                Payment.receipt_ref.ilike(like), Payment.reference.ilike(like),
                Invoice.invoice_ref.ilike(like), Invoice.project_name.ilike(like),
                Invoice.bill_to_name.ilike(like), Client.company_name.ilike(like),
            ))
        if method in {"Bank transfer", "Cash", "Cheque", "Card", "Other"}:
            query = query.filter(Payment.method == method)
        if receipt_type in {"Advance", "Payment"}:
            query = query.filter(Payment.payment_type == receipt_type)
        if start_date:
            query = query.filter(Payment.payment_date >= start_date)
        if end_date:
            query = query.filter(Payment.payment_date <= end_date)
        payment_list = query.order_by(Payment.payment_date.desc(), Payment.id.desc()).limit(500).all()

        # The ledger summary follows the active search/date/method filters and
        # splits advances from later receipts so advances are visible at a glance.
        filtered_totals_query = query.with_entities(
            Invoice.currency, func.coalesce(func.sum(Payment.amount), 0)
        ).group_by(Invoice.currency)
        totals = filtered_totals_query.all()
        advance_totals = query.filter(Payment.payment_type == "Advance").with_entities(
            Invoice.currency, func.coalesce(func.sum(Payment.amount), 0)
        ).group_by(Invoice.currency).all()
        regular_totals = query.filter(Payment.payment_type != "Advance").with_entities(
            Invoice.currency, func.coalesce(func.sum(Payment.amount), 0)
        ).group_by(Invoice.currency).all()
        advance_by_currency = {currency: Decimal(str(amount or 0)) for currency, amount in advance_totals}
        regular_by_currency = {currency: Decimal(str(amount or 0)) for currency, amount in regular_totals}
        currency_summaries = [
            {
                "currency": currency,
                "total": Decimal(str(amount or 0)),
                "advance": advance_by_currency.get(currency, Decimal("0.00")),
                "regular": regular_by_currency.get(currency, Decimal("0.00")),
            }
            for currency, amount in totals
        ]
        return render_template("payments.html", payments=payment_list, search=search, selected_method=method,
                               selected_type=receipt_type,
                               start_date=start_date, end_date=end_date, totals=totals,
                               currency_summaries=currency_summaries,
                               can_record=has_permission(current_user, "payments.record"))

    @app.route("/jobs")
    @login_required
    def jobs():
        if not (has_permission(current_user, "jobs.view_all") or has_permission(current_user, "jobs.view_assigned")):
            abort(403)
        query = Project.query.join(Client)
        search = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip()
        if not has_permission(current_user, "jobs.view_all"):
            query = query.filter(or_(Project.assigned_technical_id == current_user.id, Project.assigned_worker_id == current_user.id))
        if search:
            like = f"%{search}%"
            query = query.filter(or_(Project.project_name.ilike(like), Project.reference.ilike(like), Client.company_name.ilike(like)))
        if status in PROJECT_STATUSES:
            query = query.filter(Project.status == status)
        project_list = query.order_by(Project.created_at.desc()).all()
        all_scope = has_permission(current_user, "jobs.view_all")
        return render_template("jobs.html", projects=project_list, search=search, selected_status=status, statuses=PROJECT_STATUSES, all_scope=all_scope)

    # ---- Assignment rules ----------------------------------------------------
    # Managers (anyone holding jobs.assign) may assign ANY active staff member to
    # anything. Technical leads may assign technicians and workers on jobs they
    # can access. Workers can never assign (blocked in permissions.py).
    def can_assign_anyone():
        return has_permission(current_user, "jobs.assign")

    def assignable_users():
        query = User.query.filter(User.active.is_(True))
        if not can_assign_anyone():
            query = query.filter(User.role.in_(["technical", "worker"]))
        return query.order_by(User.full_name.asc()).all()

    def find_assignee(user_id, anyone=None):
        """Return the active user an assignment may point at, or None."""
        if not user_id:
            return None
        anyone = can_assign_anyone() if anyone is None else anyone
        query = User.query.filter(User.id == user_id, User.active.is_(True))
        if not anyone:
            query = query.filter(User.role.in_(["technical", "worker"]))
        return query.first()

    @app.route("/jobs/<int:project_id>")
    @login_required
    def job_detail(project_id):
        if not (has_permission(current_user, "jobs.view_all") or has_permission(current_user, "jobs.view_assigned")):
            abort(403)
        project = db.get_or_404(Project, project_id)
        if not project_visible_to_user(project, current_user):
            abort(403)
        technicians = assignable_users() if has_permission(current_user, "jobs.assign") else []
        workers = assignable_users() if (has_permission(current_user, "jobs.assign") or has_permission(current_user, "jobs.assign_workers")) else []
        if has_permission(current_user, "jobs.manage"):
            available_statuses = PROJECT_STATUSES
        elif has_permission(current_user, "jobs.assign_workers"):
            available_statuses = ("Assigned", "In Progress", "On Hold", "Completed")
        else:
            available_statuses = ("In Progress", "On Hold", "Completed")
        project_cost_total = sum((Decimal(str(entry.amount or 0)) for entry in project.cost_entries), Decimal("0.00"))
        project_currency = project.source_quotation.currency if project.source_quotation else "LKR"
        project_revenue = Decimal(str(project.value or 0))
        return render_template(
            "job_detail.html", project=project, technicians=technicians, workers=workers,
            statuses=available_statuses,
            can_assign=has_permission(current_user, "jobs.assign") or has_permission(current_user, "jobs.assign_workers"),
            can_assign_lead=has_permission(current_user, "jobs.assign"),
            can_manage_tasks=has_permission(current_user, "jobs.tasks_manage") or has_permission(current_user, "jobs.tasks_manage_assigned"),
            can_manage_project_costs=has_permission(current_user, "costs.manage"),
            project_cost_total=project_cost_total, project_currency=project_currency,
            project_revenue=project_revenue, project_gross_profit=project_revenue-project_cost_total,
        )

    @app.get("/jobs/<int:project_id>/sheet.pdf")
    @login_required
    def job_sheet_pdf(project_id):
        if not (has_permission(current_user, "jobs.view_all") or has_permission(current_user, "jobs.view_assigned")):
            abort(403)
        project = db.get_or_404(Project, project_id)
        if not project_visible_to_user(project, current_user):
            abort(403)
        pdf_data = build_job_sheet_pdf(project)
        reference = (project.job_sheet_no or project.reference or f"JOB-{project.id}").replace("/", "-")
        return send_file(io.BytesIO(pdf_data), mimetype="application/pdf", as_attachment=True,
                         download_name=f"{reference}-Job-Sheet.pdf")

    @app.post("/jobs/<int:project_id>/assign")
    @login_required
    def assign_job(project_id):
        if not (has_permission(current_user, "jobs.assign") or has_permission(current_user, "jobs.assign_workers")):
            abort(403)
        project = db.get_or_404(Project, project_id)
        if not project_visible_to_user(project, current_user):
            abort(403)
        technician_id = request.form.get("assigned_technical_id", "").strip()
        worker_id = request.form.get("assigned_worker_id", "").strip()
        if not has_permission(current_user, "jobs.assign"):
            technician_id = str(project.assigned_technical_id or "")
        if technician_id:
            try:
                technician_id = int(technician_id)
            except ValueError:
                flash("Select a valid Technical Team account.", "danger")
                return redirect(url_for("job_detail", project_id=project.id))
            technician = find_assignee(technician_id)
            if not technician:
                flash("Select an active staff account.", "danger")
                return redirect(url_for("job_detail", project_id=project.id))
            project.assigned_technical_id = technician.id
        else:
            project.assigned_technical_id = None
        if worker_id:
            try:
                worker_id = int(worker_id)
            except ValueError:
                flash("Select a valid Worker account.", "danger")
                return redirect(url_for("job_detail", project_id=project.id))
            worker = find_assignee(worker_id)
            if not worker:
                flash("Select an active staff account.", "danger")
                return redirect(url_for("job_detail", project_id=project.id))
            project.assigned_worker_id = worker.id
        else:
            project.assigned_worker_id = None
        try:
            scheduled_date = parse_date_checked(request.form.get("scheduled_date"), "scheduled date")
            target_date = parse_date_checked(request.form.get("target_date"), "target date")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("job_detail", project_id=project.id))
        if scheduled_date and target_date and target_date < scheduled_date:
            flash("The job target date cannot be earlier than its scheduled date.", "danger")
            return redirect(url_for("job_detail", project_id=project.id))
        previous_technical_id = project.assigned_technical_id
        previous_worker_id = project.assigned_worker_id
        project.scheduled_date = scheduled_date
        project.target_date = target_date
        project.site_location = request.form.get("site_location", "").strip() or project.site_location
        project.work_scope = request.form.get("work_scope", "").strip() or project.work_scope
        project.po_number = request.form.get("po_number", "").strip() or project.po_number
        priority = request.form.get("priority", "Normal")
        project.priority = priority if priority in {"Low", "Normal", "High", "Urgent"} else "Normal"
        if project.status == "Awarded" and (project.assigned_technical_id or project.assigned_worker_id):
            project.status = "Assigned"
        for assigned_id, previous_id, assignment_label in (
            (project.assigned_technical_id, previous_technical_id, "Technical job assigned"),
            (project.assigned_worker_id, previous_worker_id, "Job work assigned"),
        ):
            if assigned_id and assigned_id != previous_id:
                create_notification(
                    assigned_id, assignment_label,
                    f"{project.reference or 'JOB-' + str(project.id)} · {project.project_name}",
                    "Job", url_for("job_detail", project_id=project.id),
                    f"project-assigned:{project.id}:{assigned_id}:{datetime.utcnow().strftime('%Y%m%d%H%M%S')}", current_user.id,
                )
        db.session.commit()
        flash("Job allocation updated.", "success")
        return redirect(url_for("job_detail", project_id=project.id))

    @app.post("/jobs/<int:project_id>/update")
    @roles_required("management", "technical", "worker")
    def update_job(project_id):
        project = db.get_or_404(Project, project_id)
        if not project_visible_to_user(project, current_user):
            abort(403)
        note = request.form.get("notes", "").strip()
        new_status = request.form.get("status", project.status).strip()
        progress_raw = request.form.get("progress_percent", "").strip()
        try:
            progress = int(progress_raw) if progress_raw else None
        except ValueError:
            flash("Progress must be a whole number between 0 and 100.", "danger")
            return redirect(url_for("job_detail", project_id=project.id))
        if not note:
            flash("Enter a work update before saving job progress.", "danger")
            return redirect(url_for("job_detail", project_id=project.id))
        if new_status not in PROJECT_STATUSES:
            abort(400)
        if progress is not None and not 0 <= progress <= 100:
            flash("Progress must be between 0 and 100 percent.", "danger")
            return redirect(url_for("job_detail", project_id=project.id))
        # Restrict operational transitions to each role's responsibility.
        if not has_permission(current_user, "jobs.manage") and new_status not in {"Assigned", "In Progress", "On Hold", "Completed"}:
            abort(403)
        if note:
            db.session.add(ProjectUpdate(project_id=project.id, user_id=current_user.id, status=new_status, progress_percent=progress, notes=note))
        project.status = new_status
        if progress is not None:
            project.progress_percent = progress
        if new_status == "Completed":
            project.progress_percent = 100
        if new_status == "In Progress" and not project.start_date:
            project.start_date = local_today()
        if new_status == "Completed":
            project.completion_date = local_today()
        db.session.commit()
        flash("Job progress updated.", "success")
        return redirect(url_for("job_detail", project_id=project.id))

    @app.post("/jobs/<int:project_id>/tasks")
    @login_required
    def create_job_task(project_id):
        project = db.get_or_404(Project, project_id)
        if not project_visible_to_user(project, current_user):
            abort(403)
        allowed = has_permission(current_user, "jobs.tasks_manage") or has_permission(current_user, "jobs.tasks_manage_assigned")
        if not allowed:
            abort(403)
        title = request.form.get("title", "").strip()
        if not title:
            flash("Enter a task title.", "danger")
            return redirect(url_for("job_detail", project_id=project.id) + "#tasks")
        try:
            due_date = parse_date_checked(request.form.get("due_date"), "task due date")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("job_detail", project_id=project.id) + "#tasks")
        assigned_id = request.form.get("assigned_to_id", type=int)
        if assigned_id and not (has_permission(current_user, "jobs.assign") or has_permission(current_user, "jobs.assign_workers")):
            abort(403)
        if assigned_id:
            assignee = find_assignee(assigned_id)
            if not assignee:
                flash("Select an active staff account for this task.", "danger")
                return redirect(url_for("job_detail", project_id=project.id) + "#tasks")
        task = JobTask(project_id=project.id, title=title[:180], details=request.form.get("details", "").strip() or None,
                       due_date=due_date, assigned_to_id=assigned_id, created_by_id=current_user.id)
        db.session.add(task)
        db.session.commit()
        flash("Job task added.", "success")
        return redirect(url_for("job_detail", project_id=project.id) + "#tasks")

    @app.post("/jobs/tasks/<int:task_id>/status")
    @login_required
    def update_job_task_status(task_id):
        task = db.get_or_404(JobTask, task_id)
        if not project_visible_to_user(task.project, current_user):
            abort(403)
        can_manage = has_permission(current_user, "jobs.tasks_manage") or has_permission(current_user, "jobs.tasks_manage_assigned")
        if not can_manage and task.assigned_to_id != current_user.id:
            abort(403)
        new_status = request.form.get("status", "").strip()
        if new_status not in {"Pending", "In Progress", "Completed", "Blocked"}:
            abort(400)
        task.status = new_status
        task.completed_at = datetime.utcnow() if new_status == "Completed" else None
        db.session.commit()
        flash("Task status updated.", "success")
        return redirect(url_for("job_detail", project_id=task.project_id) + "#tasks")

    @app.route("/services")
    @login_required
    def services():
        can_view_all = has_permission(current_user, "services.view_all")
        can_view_assigned = has_permission(current_user, "services.view_assigned")
        if not (can_view_all or can_view_assigned):
            abort(403)
        if can_view_all:
            contract_query = ServiceContract.query
            visit_query = ServiceVisit.query
        else:
            contract_query = ServiceContract.query.join(ServiceVisit).filter(or_(ServiceVisit.assigned_technical_id == current_user.id, ServiceVisit.assigned_worker_id == current_user.id)).distinct()
            visit_query = ServiceVisit.query.filter(or_(ServiceVisit.assigned_technical_id == current_user.id, ServiceVisit.assigned_worker_id == current_user.id))
        contracts = contract_query.order_by(ServiceContract.end_date.asc()).all()
        visits = visit_query.order_by(ServiceVisit.scheduled_date.asc()).limit(100).all()
        today = local_today()
        active_contracts = sum(1 for row in contracts if row.display_status == "Active")
        expiring_contracts = sum(1 for row in contracts if row.display_status == "Expiring Soon")
        due_visits = sum(1 for row in visits if row.status not in {"Completed", "Cancelled"} and row.scheduled_date <= today + timedelta(days=30))
        return render_template("services.html", contracts=contracts, visits=visits,
                               active_contracts=active_contracts, expiring_contracts=expiring_contracts,
                               due_visits=due_visits, can_manage=has_permission(current_user, "services.manage"),
                               can_schedule=has_permission(current_user, "services.schedule"))

    @app.route("/services/contracts/new", methods=["GET", "POST"])
    @permission_required("services.manage")
    def new_service_contract():
        clients = Client.query.order_by(Client.company_name.asc()).all()
        if request.method == "POST":
            client = db.session.get(Client, request.form.get("client_id", type=int))
            title = request.form.get("title", "").strip()
            service_type = request.form.get("service_type", "AMC").strip()
            visit_frequency = request.form.get("visit_frequency", "Quarterly").strip()
            try:
                start_date = parse_date_checked(request.form.get("start_date"), "contract start date")
                end_date = parse_date_checked(request.form.get("end_date"), "contract end date")
                next_date = parse_date_checked(request.form.get("next_service_date"), "next service date")
                value = money(request.form.get("contract_value", "0"))
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("service_contract_form.html", clients=clients, linked_projects=[])
            currency = request.form.get("currency", "LKR").upper()
            if visit_frequency not in {"Monthly", "Bi-Monthly", "Quarterly", "Half-Yearly", "Annually", "On Call"}:
                flash("Select a valid service visit frequency.", "danger")
            elif service_type not in {"AMC", "SLA", "Preventive Maintenance", "Technical Support", "Other"}:
                flash("Select a valid service type.", "danger")
            elif not client or not title or not start_date or not end_date:
                flash("Select a customer and complete the contract title and date range.", "danger")
            elif end_date < start_date:
                flash("Contract end date cannot be earlier than its start date.", "danger")
            elif currency not in CURRENCIES:
                flash("Select a supported contract currency.", "danger")
            else:
                project_id = request.form.get("project_id", type=int)
                linked_project = db.session.get(Project, project_id) if project_id else None
                if linked_project and linked_project.client_id != client.id:
                    flash("The linked project must belong to the selected customer.", "danger")
                    linked_projects = Project.query.filter_by(client_id=client.id).order_by(Project.created_at.desc()).all()
                    return render_template("service_contract_form.html", clients=clients, linked_projects=linked_projects)
                # If the user does not specify the first visit, derive it from
                # the contract's frequency. On Call contracts remain unscheduled.
                if not next_date and visit_frequency != "On Call":
                    next_date = next_service_date_for(SimpleNamespace(visit_frequency=visit_frequency), start_date)
                if next_date and not (start_date <= next_date <= end_date):
                    flash("The next service date must fall within the contract period.", "danger")
                else:
                    contract = ServiceContract(
                        client_id=client.id, project_id=linked_project.id if linked_project else None,
                        title=title[:180], service_type=service_type,
                        start_date=start_date, end_date=end_date,
                        visit_frequency=visit_frequency, next_service_date=next_date,
                        response_time=request.form.get("response_time", "").strip() or None,
                        site_location=request.form.get("site_location", "").strip() or client.address,
                        scope=request.form.get("scope", "").strip() or None,
                        contract_value=value, currency=currency,
                        status="Active", notes=request.form.get("notes", "").strip() or None,
                        created_by_id=current_user.id,
                    )
                    db.session.add(contract)
                    db.session.flush()
                    contract.contract_ref = f"FP/AMC/{start_date.year}/{contract.id:05d}"
                    # Put the first visit on the calendar immediately. Subsequent
                    # visits are generated after a prior visit is completed.
                    if next_date:
                        db.session.add(ServiceVisit(
                            contract_id=contract.id, client_id=client.id,
                            scheduled_date=next_date, status="Scheduled",
                            created_by_id=current_user.id,
                        ))
                    db.session.commit()
                    flash(f"Service contract {contract.contract_ref} created." + (" First service visit added to the calendar." if next_date else ""), "success")
                    return redirect(url_for("service_contract_detail", contract_id=contract.id))
        return render_template("service_contract_form.html", clients=clients, linked_projects=[])

    @app.route("/services/contracts/<int:contract_id>/edit", methods=["GET", "POST"])
    @permission_required("services.manage")
    def edit_service_contract(contract_id):
        contract = db.get_or_404(ServiceContract, contract_id)
        clients = Client.query.order_by(Client.company_name.asc()).all()
        linked_projects = Project.query.filter_by(client_id=contract.client_id).order_by(Project.created_at.desc()).all()
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            try:
                start_date = parse_date_checked(request.form.get("start_date"), "contract start date")
                end_date = parse_date_checked(request.form.get("end_date"), "contract end date")
                next_date = parse_date_checked(request.form.get("next_service_date"), "next service date")
                value = money(request.form.get("contract_value", "0"))
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("service_contract_form.html", clients=clients, contract=contract, linked_projects=linked_projects)
            currency = request.form.get("currency", contract.currency).upper()
            visit_frequency = request.form.get("visit_frequency", contract.visit_frequency)
            service_type = request.form.get("service_type", contract.service_type)
            status = request.form.get("status", "Active")
            if not title or not start_date or not end_date or end_date < start_date or currency not in CURRENCIES:
                flash("Check the contract title, date range and currency.", "danger")
            elif visit_frequency not in {"Monthly", "Bi-Monthly", "Quarterly", "Half-Yearly", "Annually", "On Call"}:
                flash("Select a valid service visit frequency.", "danger")
            elif service_type not in {"AMC", "SLA", "Preventive Maintenance", "Technical Support", "Other"}:
                flash("Select a valid service type.", "danger")
            elif status not in {"Active", "Suspended", "Cancelled"}:
                abort(400)
            elif next_date and not (start_date <= next_date <= end_date):
                flash("The next service date must fall within the contract period.", "danger")
            else:
                project_id = request.form.get("project_id", type=int)
                linked_project = db.session.get(Project, project_id) if project_id else None
                if linked_project and linked_project.client_id != contract.client_id:
                    abort(400)
                contract.title = title[:180]
                contract.service_type = service_type
                contract.start_date = start_date
                contract.end_date = end_date
                contract.visit_frequency = visit_frequency
                contract.next_service_date = next_date
                contract.response_time = request.form.get("response_time", "").strip() or None
                contract.site_location = request.form.get("site_location", "").strip() or contract.client.address
                contract.scope = request.form.get("scope", "").strip() or None
                contract.contract_value = value
                contract.currency = currency
                contract.status = status
                contract.notes = request.form.get("notes", "").strip() or None
                contract.project_id = linked_project.id if linked_project else None
                db.session.commit()
                flash("Service contract updated.", "success")
                return redirect(url_for("service_contract_detail", contract_id=contract.id))
        return render_template("service_contract_form.html", clients=clients, contract=contract, linked_projects=linked_projects)

    @app.route("/services/contracts/<int:contract_id>")
    @login_required
    def service_contract_detail(contract_id):
        contract = db.get_or_404(ServiceContract, contract_id)
        can_view = has_permission(current_user, "services.view_all") or (
            has_permission(current_user, "services.view_assigned") and any(
                visit.assigned_technical_id == current_user.id or visit.assigned_worker_id == current_user.id
                for visit in contract.visits
            )
        )
        if not can_view:
            abort(403)
        technicians = assignable_users() if has_permission(current_user, "services.schedule") else []
        workers = User.query.filter_by(role="worker", active=True).order_by(User.full_name.asc()).all() if has_permission(current_user, "services.schedule") else []
        available_assets = [asset for asset in contract.client.assets if not asset.contract_id or asset.contract_id == contract.id]
        return render_template("service_contract_detail.html", contract=contract, technicians=technicians,
                               workers=workers, available_assets=available_assets, can_manage=has_permission(current_user, "services.manage"),
                               can_schedule=has_permission(current_user, "services.schedule"),
                               can_update=has_permission(current_user, "services.update_assigned"),
                               can_assets_manage=has_permission(current_user, "assets.manage"))

    @app.post("/services/contracts/<int:contract_id>/visits")
    @permission_required("services.schedule")
    def create_service_visit(contract_id):
        contract = db.get_or_404(ServiceContract, contract_id)
        if contract.status != "Active" or contract.end_date < local_today():
            flash("Only active service contracts can receive new scheduled visits.", "warning")
            return redirect(url_for("service_contract_detail", contract_id=contract.id) + "#visits")
        try:
            scheduled_date = parse_date_checked(request.form.get("scheduled_date"), "service date")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("service_contract_detail", contract_id=contract.id) + "#visits")
        asset_id = request.form.get("asset_id", type=int)
        asset = db.session.get(AssetDevice, asset_id) if asset_id else None
        if asset and (asset.client_id != contract.client_id or (asset.contract_id and asset.contract_id != contract.id)):
            abort(400)
        technician_id = request.form.get("assigned_technical_id", type=int)
        worker_id = request.form.get("assigned_worker_id", type=int)
        if not has_permission(current_user, "services.schedule"):
            abort(403)
        if technician_id and not find_assignee(technician_id, anyone=True):
            abort(400)
        if worker_id and not find_assignee(worker_id, anyone=True):
            abort(400)
        if not scheduled_date:
            flash("Choose a service visit date.", "danger")
        elif scheduled_date < contract.start_date or scheduled_date > contract.end_date:
            flash("The service visit date must fall within the contract period.", "danger")
        elif ServiceVisit.query.filter_by(contract_id=contract.id, scheduled_date=scheduled_date).filter(ServiceVisit.status != "Cancelled").first():
            flash("A service visit is already scheduled for this contract on that date.", "warning")
        else:
            visit = ServiceVisit(
                contract_id=contract.id, client_id=contract.client_id, asset_id=asset.id if asset else None,
                scheduled_date=scheduled_date, status="Assigned" if (technician_id or worker_id) else "Scheduled",
                assigned_technical_id=technician_id, assigned_worker_id=worker_id,
                created_by_id=current_user.id,
            )
            db.session.add(visit)
            contract.next_service_date = scheduled_date
            db.session.commit()
            flash("Service visit scheduled.", "success")
        return redirect(url_for("service_contract_detail", contract_id=contract.id) + "#visits")

    @app.post("/services/visits/<int:visit_id>/update")
    @login_required
    def update_service_visit(visit_id):
        visit = db.get_or_404(ServiceVisit, visit_id)
        can_manage = has_permission(current_user, "services.manage")
        assigned = visit.assigned_technical_id == current_user.id or visit.assigned_worker_id == current_user.id
        if not (can_manage or (has_permission(current_user, "services.update_assigned") and assigned)):
            abort(403)
        status = request.form.get("status", visit.status).strip()
        if status not in {"Scheduled", "Assigned", "In Progress", "Completed", "Cancelled"}:
            abort(400)
        try:
            requested_next = parse_date_checked(request.form.get("next_service_date"), "next service date")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("service_contract_detail", contract_id=visit.contract_id) + "#visits")
        contract = visit.contract
        if requested_next and (requested_next <= visit.scheduled_date or not (contract.start_date <= requested_next <= contract.end_date)):
            flash("The next service date must be after this visit and within the contract period.", "danger")
            return redirect(url_for("service_contract_detail", contract_id=visit.contract_id) + "#visits")
        visit.status = status
        visit.work_performed = request.form.get("work_performed", "").strip() or visit.work_performed
        visit.findings = request.form.get("findings", "").strip() or visit.findings
        visit.recommendations = request.form.get("recommendations", "").strip() or visit.recommendations
        if requested_next:
            visit.next_service_date = requested_next
        if status == "Completed":
            visit.completed_date = local_today()
            proposed_next = visit.next_service_date
            if proposed_next is None and contract.status == "Active":
                proposed_next = next_service_date_for(contract, visit.scheduled_date)
            if contract.status == "Active" and proposed_next and proposed_next <= contract.end_date:
                existing_next = ServiceVisit.query.filter(
                    ServiceVisit.contract_id == contract.id,
                    ServiceVisit.scheduled_date == proposed_next,
                    ServiceVisit.status != "Cancelled",
                    ServiceVisit.id != visit.id,
                ).first()
                if not existing_next:
                    db.session.add(ServiceVisit(
                        contract_id=contract.id, client_id=contract.client_id, asset_id=visit.asset_id,
                        scheduled_date=proposed_next,
                        status="Assigned" if (visit.assigned_technical_id or visit.assigned_worker_id) else "Scheduled",
                        assigned_technical_id=visit.assigned_technical_id,
                        assigned_worker_id=visit.assigned_worker_id,
                        created_by_id=current_user.id,
                    ))
                contract.next_service_date = proposed_next
            elif contract.status != "Active":
                contract.next_service_date = None
        else:
            visit.completed_date = None
        db.session.commit()
        flash("Service visit updated. The next recurring visit was scheduled where applicable.", "success")
        return redirect(url_for("service_contract_detail", contract_id=visit.contract_id) + "#visits")

    @app.route("/assets", methods=["GET", "POST"])
    @login_required
    def assets():
        can_view_all = has_permission(current_user, "assets.view") or has_permission(current_user, "assets.manage")
        can_view_assigned = has_permission(current_user, "assets.view_assigned")
        if not (can_view_all or can_view_assigned):
            abort(403)
        if request.method == "POST":
            if not has_permission(current_user, "assets.manage"):
                abort(403)
            client = db.session.get(Client, request.form.get("client_id", type=int))
            asset_type = request.form.get("asset_type", "").strip()
            if not client or not asset_type:
                flash("Select a customer and enter an equipment type.", "danger")
            else:
                contract_id = request.form.get("contract_id", type=int)
                linked_contract = db.session.get(ServiceContract, contract_id) if contract_id else None
                project_id = request.form.get("project_id", type=int)
                linked_project = db.session.get(Project, project_id) if project_id else None
                if linked_contract and linked_contract.client_id != client.id:
                    abort(400)
                if linked_project and linked_project.client_id != client.id:
                    abort(400)
                try:
                    installed_date = parse_date_checked(request.form.get("installed_date"), "installation date")
                    warranty_end_date = parse_date_checked(request.form.get("warranty_end_date"), "warranty end date")
                except ValueError as exc:
                    flash(str(exc), "danger")
                    return redirect(url_for("assets"))
                asset_status = request.form.get("status", "Active")
                if asset_status not in {"Active", "Under Repair", "Retired"}:
                    abort(400)
                if installed_date and warranty_end_date and warranty_end_date < installed_date:
                    flash("Warranty end date cannot be earlier than the installation date.", "danger")
                    return redirect(url_for("assets"))
                asset = AssetDevice(
                    client_id=client.id, contract_id=linked_contract.id if linked_contract else None,
                    project_id=linked_project.id if linked_project else None,
                    asset_type=asset_type[:120],
                    brand=request.form.get("brand", "").strip() or None,
                    model=request.form.get("model", "").strip() or None,
                    serial_number=request.form.get("serial_number", "").strip() or None,
                    installed_date=installed_date,
                    warranty_end_date=warranty_end_date,
                    site_location=request.form.get("site_location", "").strip() or client.address,
                    status=asset_status, notes=request.form.get("notes", "").strip() or None,
                    created_by_id=current_user.id,
                )
                db.session.add(asset)
                db.session.flush()
                asset.asset_tag = f"FP/AST/{local_today().year}/{asset.id:05d}"
                db.session.commit()
                flash(f"Asset {asset.asset_tag} registered.", "success")
                return redirect(url_for("assets"))
        query = AssetDevice.query.join(Client)
        if not can_view_all:
            query = query.outerjoin(Project, AssetDevice.project_id == Project.id).outerjoin(ServiceVisit, ServiceVisit.asset_id == AssetDevice.id).filter(
                or_(Project.assigned_technical_id == current_user.id, Project.assigned_worker_id == current_user.id,
                    ServiceVisit.assigned_technical_id == current_user.id, ServiceVisit.assigned_worker_id == current_user.id)
            ).distinct()
        asset_list = query.order_by(AssetDevice.created_at.desc()).all()
        can_manage = has_permission(current_user, "assets.manage")
        clients = Client.query.order_by(Client.company_name.asc()).all() if can_manage else []
        contracts = ServiceContract.query.filter_by(status="Active").order_by(ServiceContract.end_date.asc()).all() if can_manage else []
        projects = Project.query.filter(Project.status != "Cancelled").order_by(Project.created_at.desc()).all() if can_manage else []
        return render_template("assets.html", assets=asset_list, clients=clients, contracts=contracts,
                               projects=projects, can_manage=can_manage)

    @app.route("/reports")
    @permission_required("reports.view")
    def reports():
        all_clients = Client.query.all()
        if sync_client_categories(all_clients):
            db.session.commit()
        status_rows = []
        for value, label in (("new", "New leads"), ("yellow", "Quotation follow-ups"), ("green", "Business won"), ("red", "At risk")):
            count = Client.query.filter_by(relationship_status=value).count()
            status_rows.append({"label": label, "value": value, "count": count})
        stage_rows = db.session.query(Client.lifecycle_stage, func.count(Client.id)).group_by(Client.lifecycle_stage).all()
        project_rows = db.session.query(Project.status, func.count(Project.id)).group_by(Project.status).all()
        quotation_rows = db.session.query(Quotation.status, Quotation.currency, func.count(Quotation.id), func.coalesce(func.sum(Quotation.amount), 0)).group_by(Quotation.status, Quotation.currency).all()
        accepted_quotation_count = Quotation.query.filter_by(status="Accepted").count()
        decided_quotation_count = Quotation.query.filter(Quotation.status.in_(["Accepted", "Rejected", "Expired"])).count()
        conversion_rate = (accepted_quotation_count / decided_quotation_count * 100) if decided_quotation_count else 0
        service_rows = [
            {"label": service, "count": Client.query.filter(Client.service_interests.ilike(f"%{service}%")).count()}
            for service in SERVICE_OPTIONS
        ]
        return render_template("reports.html", status_rows=status_rows, stage_rows=stage_rows, project_rows=project_rows, service_rows=service_rows, quotation_rows=quotation_rows, accepted_quotation_count=accepted_quotation_count, decided_quotation_count=decided_quotation_count, conversion_rate=conversion_rate)

    @app.route("/clients/export.csv")
    @permission_required("reports.export")
    def export_clients():
        all_clients = Client.query.all()
        if sync_client_categories(all_clients):
            db.session.commit()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Company", "Industry", "Services of interest", "Business category", "Category reason", "Stage", "Contact", "Email", "Phone", "City", "First meeting", "Assigned to", "Next follow-up", "Quotation count", "Approved quotation value"])
        for client in Client.query.order_by(Client.company_name.asc()).all():
            writer.writerow([
                *[csv_safe(value) for value in [
                    client.company_name, client.industry or "", client.service_interests or "", category_label(client.relationship_status),
                    client.status_reason or "", client.lifecycle_stage, client.contact_name or "",
                    client.contact_email or "", client.contact_phone or "", client.city or "",
                    client.first_meeting_date.isoformat() if client.first_meeting_date else "",
                    client.assigned_to.full_name if client.assigned_to else "",
                    client.next_followup_date.isoformat() if client.next_followup_date else "",
                    len(client.quotations), "; ".join(f"{currency} {sum((q.amount or Decimal('0')) for q in client.quotations if q.status == 'Accepted' and q.currency == currency):,.2f}" for currency in sorted({q.currency for q in client.quotations if q.status == "Accepted"})),
                ]]
            ])
        response = make_response("\ufeff" + output.getvalue())
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        response.headers["Content-Disposition"] = "attachment; filename=client-portfolio.csv"
        return response

    @app.route("/owner/accounts", methods=["GET", "POST"])
    @owner_required
    def accounts():
        if request.method == "POST":
            name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "management").strip().lower()
            if not name or not email or "@" not in email or len(password) < 12 or role not in {"management", "technical", "worker"}:
                flash("Enter a name, valid email, approved access level and temporary password with at least 12 characters.", "danger")
            elif User.query.filter_by(email=email).first():
                flash("An account with that email already exists.", "danger")
            else:
                user = User(
                    full_name=name,
                    email=email,
                    role=role,
                    active=True,
                    must_change_password=True,
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                flash(f"{ROLE_LABELS.get(user.role, user.role.title())} account created for {user.full_name}. They must change the temporary password at first sign-in.", "success")
                return redirect(url_for("accounts"))
        user_list = User.query.filter(User.role != "owner").order_by(User.created_at.asc()).all()
        return render_template("users.html", users=user_list)

    @app.post("/owner/accounts/<int:user_id>/role")
    @owner_required
    def change_user_role(user_id):
        user = db.get_or_404(User, user_id)
        if user.role == "owner":
            abort(403)
        new_role = request.form.get("role", "").strip().lower()
        if new_role not in {"management", "technical", "worker"}:
            flash("Select a valid workspace access level.", "danger")
        else:
            old_role = user.role
            user.role = new_role
            if new_role != "management":
                Client.query.filter_by(assigned_to_id=user.id).update(
                    {Client.assigned_to_id: None}, synchronize_session=False
                )
            if new_role != "technical":
                Project.query.filter_by(assigned_technical_id=user.id).update(
                    {Project.assigned_technical_id: None}, synchronize_session=False
                )
            if new_role != "worker":
                Project.query.filter_by(assigned_worker_id=user.id).update(
                    {Project.assigned_worker_id: None}, synchronize_session=False
                )
            db.session.commit()
            flash(f"{user.full_name}'s access level changed from {ROLE_LABELS.get(old_role, old_role)} to {ROLE_LABELS[new_role]}.", "success")
        return redirect(url_for("accounts"))

    @app.post("/owner/accounts/<int:user_id>/toggle")
    @owner_required
    def toggle_user(user_id):
        user = db.get_or_404(User, user_id)
        if user.role == "owner":
            abort(403)
        user.active = not user.active
        user.session_generation = secrets.token_hex(24)
        db.session.commit()
        flash(f"{user.full_name}'s account has been {'activated' if user.active else 'deactivated' }.", "success")
        return redirect(url_for("accounts"))

    @app.post("/owner/accounts/<int:user_id>/reset-password")
    @owner_required
    def reset_user_password(user_id):
        user = db.get_or_404(User, user_id)
        if user.role == "owner":
            abort(403)
        temporary_password = request.form.get("temporary_password", "")
        if len(temporary_password) < 12:
            flash("A temporary password must contain at least 12 characters.", "danger")
        else:
            user.set_password(temporary_password)
            user.must_change_password = True
            db.session.commit()
            flash(f"A new temporary password has been set for {user.full_name}. They must change it at next sign-in.", "success")
        return redirect(url_for("accounts"))

    @app.post("/owner/accounts/<int:user_id>/delete")
    @owner_required
    def delete_user(user_id):
        user = db.get_or_404(User, user_id)
        if user.role == "owner" or user.id == current_user.id:
            abort(403)
        deleted_name = user.full_name
        # Preserve client and meeting history while removing account references.
        Client.query.filter_by(assigned_to_id=user.id).update(
            {Client.assigned_to_id: None}, synchronize_session=False
        )
        Meeting.query.filter_by(created_by_id=user.id).update(
            {Meeting.created_by_id: None}, synchronize_session=False
        )
        for column in (Quotation.created_by_id, Quotation.prepared_by_id, Quotation.approved_by_id):
            Quotation.query.filter(column == user.id).update({column: None}, synchronize_session=False)
        QuotationStatusHistory.query.filter_by(changed_by_id=user.id).update(
            {QuotationStatusHistory.changed_by_id: None}, synchronize_session=False
        )
        QuotationEmailLog.query.filter_by(sent_by_id=user.id).update(
            {QuotationEmailLog.sent_by_id: None}, synchronize_session=False
        )
        Invoice.query.filter_by(created_by_id=user.id).update({Invoice.created_by_id: None}, synchronize_session=False)
        InvoiceStatusHistory.query.filter_by(changed_by_id=user.id).update({InvoiceStatusHistory.changed_by_id: None}, synchronize_session=False)
        UserPermissionHistory.query.filter_by(changed_by_id=user.id).update({UserPermissionHistory.changed_by_id: None}, synchronize_session=False)
        UserPermissionHistory.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        Project.query.filter_by(assigned_technical_id=user.id).update(
            {Project.assigned_technical_id: None}, synchronize_session=False
        )
        Project.query.filter_by(assigned_worker_id=user.id).update(
            {Project.assigned_worker_id: None}, synchronize_session=False
        )
        ProjectUpdate.query.filter_by(user_id=user.id).update(
            {ProjectUpdate.user_id: None}, synchronize_session=False
        )
        Payment.query.filter_by(recorded_by_id=user.id).update({Payment.recorded_by_id: None}, synchronize_session=False)
        JobTask.query.filter_by(assigned_to_id=user.id).update({JobTask.assigned_to_id: None}, synchronize_session=False)
        JobTask.query.filter_by(created_by_id=user.id).update({JobTask.created_by_id: None}, synchronize_session=False)
        ServiceContract.query.filter_by(created_by_id=user.id).update({ServiceContract.created_by_id: None}, synchronize_session=False)
        AssetDevice.query.filter_by(created_by_id=user.id).update({AssetDevice.created_by_id: None}, synchronize_session=False)
        ServiceVisit.query.filter_by(assigned_technical_id=user.id).update({ServiceVisit.assigned_technical_id: None}, synchronize_session=False)
        ServiceVisit.query.filter_by(assigned_worker_id=user.id).update({ServiceVisit.assigned_worker_id: None}, synchronize_session=False)
        ServiceVisit.query.filter_by(created_by_id=user.id).update({ServiceVisit.created_by_id: None}, synchronize_session=False)
        ClientStatusHistory.query.filter_by(changed_by_id=user.id).update(
            {ClientStatusHistory.changed_by_id: None}, synchronize_session=False
        )
        for model, column in (
            (Supplier, Supplier.created_by_id), (InventoryItem, InventoryItem.created_by_id),
            (PurchaseOrder, PurchaseOrder.created_by_id), (StockMovement, StockMovement.recorded_by_id),
            (ProjectCost, ProjectCost.recorded_by_id), (DocumentRecord, DocumentRecord.uploaded_by_id),
            (WorkTask, WorkTask.created_by_id), (Notification, Notification.created_by_id),
        ):
            model.query.filter(column == user.id).update({column: None}, synchronize_session=False)
        WorkTask.query.filter_by(assigned_to_id=user.id).update({WorkTask.assigned_to_id: None}, synchronize_session=False)
        Notification.query.filter_by(user_id=user.id).delete(synchronize_session=False)
        db.session.delete(user)
        db.session.commit()
        flash(f"The access account for {deleted_name} has been permanently deleted.", "success")
        return redirect(url_for("accounts"))


    # ---------------------------------------------------------------------
    # Integrated management intelligence, inventory, costing, documents,
    # company tasks/notifications and employee workload.
    # ---------------------------------------------------------------------
    @app.route("/inventory", methods=["GET", "POST"])
    @login_required
    def inventory():
        if not (has_permission(current_user, "inventory.view") or has_permission(current_user, "inventory.manage")):
            abort(403)
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "product":
                if not has_permission(current_user, "inventory.manage"):
                    abort(403)
                name = request.form.get("name", "").strip()
                sku = request.form.get("sku", "").strip() or None
                if not name:
                    flash("Enter an item name.", "danger")
                    return redirect(url_for("inventory"))
                if sku and InventoryItem.query.filter_by(sku=sku).first():
                    flash("That SKU is already in use.", "danger")
                    return redirect(url_for("inventory"))
                try:
                    opening_qty = parse_quantity(request.form.get("opening_qty", "0"), "opening quantity", allow_zero=True)
                    minimum_stock = parse_quantity(request.form.get("minimum_stock", "0"), "minimum stock", allow_zero=True)
                    average_cost = money(request.form.get("average_unit_cost", "0"))
                except ValueError as exc:
                    flash(str(exc), "danger")
                    return redirect(url_for("inventory"))
                currency = request.form.get("currency", "LKR").upper()
                if currency not in CURRENCIES:
                    abort(400)
                item = InventoryItem(
                    sku=sku, name=name[:180], category=request.form.get("category", "General").strip()[:100] or "General",
                    description=request.form.get("description", "").strip() or None,
                    unit=request.form.get("unit", "pcs").strip()[:32] or "pcs",
                    stock_qty=opening_qty, minimum_stock=minimum_stock, average_unit_cost=average_cost,
                    currency=currency, created_by_id=current_user.id,
                )
                db.session.add(item)
                db.session.flush()
                if opening_qty > 0:
                    db.session.add(StockMovement(
                        item_id=item.id, movement_type="Receipt", quantity=opening_qty,
                        unit_cost=average_cost, currency=currency, movement_date=local_today(),
                        reference="Opening balance", notes="Initial quantity entered when creating the stock item.",
                        recorded_by_id=current_user.id,
                    ))
                if item.is_low_stock:
                    notify_management(
                        "Low stock alert", f"{item.name} is at {item.stock_qty} {item.unit}; minimum level is {item.minimum_stock} {item.unit}.",
                        "Inventory", url_for("inventory"), f"stock-low:{item.id}:{local_today().isoformat()}", current_user.id,
                    )
                db.session.commit()
                flash(f"Inventory item {item.name} registered.", "success")
                return redirect(url_for("inventory"))

            if action == "supplier":
                if not has_permission(current_user, "inventory.manage"):
                    abort(403)
                name = request.form.get("name", "").strip()
                email = request.form.get("email", "").strip().lower()
                if not name or (email and not valid_email_address(email)):
                    flash("Enter a supplier name and a valid email address if provided.", "danger")
                    return redirect(url_for("inventory"))
                supplier = Supplier(
                    name=name[:180], contact_person=request.form.get("contact_person", "").strip()[:140] or None,
                    email=email or None, phone=request.form.get("phone", "").strip()[:60] or None,
                    address=request.form.get("address", "").strip() or None,
                    payment_terms=request.form.get("payment_terms", "").strip()[:160] or None,
                    notes=request.form.get("notes", "").strip() or None, created_by_id=current_user.id,
                )
                db.session.add(supplier)
                db.session.commit()
                flash(f"Supplier {supplier.name} added.", "success")
                return redirect(url_for("inventory"))

            if action == "movement":
                if not has_permission(current_user, "inventory.issue"):
                    abort(403)
                item = db.get_or_404(InventoryItem, request.form.get("item_id", type=int),
                                     with_for_update=True)
                movement_type = request.form.get("movement_type", "").strip()
                allowed_types = {"Receipt", "Issue", "Return", "Adjustment In", "Adjustment Out"}
                if movement_type not in allowed_types:
                    abort(400)
                try:
                    quantity = parse_quantity(request.form.get("quantity"), "movement quantity")
                    unit_cost = money(request.form.get("unit_cost") or item.average_unit_cost or 0)
                    movement_date = parse_date_checked(request.form.get("movement_date"), "movement date") or local_today()
                except ValueError as exc:
                    flash(str(exc), "danger")
                    return redirect(url_for("inventory"))
                increases_stock = movement_type in {"Receipt", "Return", "Adjustment In"}
                current_qty = Decimal(str(item.stock_qty or 0))
                if not increases_stock and quantity > current_qty:
                    flash(f"Insufficient stock. Available: {current_qty} {item.unit}.", "danger")
                    return redirect(url_for("inventory"))
                supplier_id = request.form.get("supplier_id", type=int)
                project_id = request.form.get("project_id", type=int)
                project = db.session.get(Project, project_id) if project_id else None
                supplier = db.session.get(Supplier, supplier_id) if supplier_id else None
                if supplier_id and not supplier:
                    abort(400)
                if project_id and not project:
                    abort(400)
                if movement_type == "Issue" and not project:
                    flash("Link stock issues to a project/job so the equipment cost is recorded correctly.", "warning")
                    return redirect(url_for("inventory"))
                if movement_type == "Issue" and project:
                    project_currency = project.source_quotation.currency if project.source_quotation else "LKR"
                    if item.currency != project_currency:
                        flash(f"The stock item is priced in {item.currency}, but this project is tracked in {project_currency}. Use a matching-currency item or record the cost manually.", "danger")
                        return redirect(url_for("inventory"))
                if increases_stock:
                    item.average_unit_cost = weighted_average_cost(current_qty, item.average_unit_cost, quantity, unit_cost)
                item.stock_qty = stock_balance_after(current_qty, quantity, movement_type)
                movement = StockMovement(
                    item_id=item.id, movement_type=movement_type, quantity=quantity, unit_cost=unit_cost,
                    currency=item.currency, movement_date=movement_date, supplier_id=supplier.id if supplier else None,
                    project_id=project.id if project else None,
                    reference=request.form.get("reference", "").strip()[:140] or None,
                    notes=request.form.get("notes", "").strip() or None, recorded_by_id=current_user.id,
                )
                db.session.add(movement)
                db.session.flush()
                if movement_type == "Issue" and project:
                    db.session.add(ProjectCost(
                        project_id=project.id, category="Equipment",
                        description=f"Stock issue: {item.name} · {quantity} {item.unit}",
                        amount=(quantity * unit_cost).quantize(Decimal("0.01")), currency=item.currency,
                        cost_date=movement_date, source_type="Inventory Issue", stock_movement_id=movement.id,
                        recorded_by_id=current_user.id,
                    ))
                db.session.flush()
                if item.is_low_stock:
                    notify_management(
                        "Low stock alert", f"{item.name} is at {item.stock_qty} {item.unit}; minimum level is {item.minimum_stock} {item.unit}.",
                        "Inventory", url_for("inventory"), f"stock-low:{item.id}:{local_today().isoformat()}", current_user.id,
                    )
                db.session.commit()
                flash(f"{movement_type} of {quantity} {item.unit} recorded for {item.name}.", "success")
                return redirect(url_for("inventory"))
            abort(400)

        search = request.args.get("q", "").strip()
        item_query = InventoryItem.query.filter_by(active=True)
        if search:
            like = f"%{search}%"
            item_query = item_query.filter(or_(InventoryItem.name.ilike(like), InventoryItem.sku.ilike(like), InventoryItem.category.ilike(like)))
        item_list = item_query.order_by(InventoryItem.name.asc()).all()
        supplier_list = Supplier.query.filter_by(active=True).order_by(Supplier.name.asc()).all()
        movement_list = StockMovement.query.order_by(StockMovement.created_at.desc()).limit(100).all()
        low_stock_items = [item for item in item_list if item.is_low_stock]
        can_manage = has_permission(current_user, "inventory.manage")
        can_issue = has_permission(current_user, "inventory.issue")
        projects = Project.query.filter(Project.status.notin_(["Cancelled", "Completed"])).order_by(Project.created_at.desc()).all() if can_issue else []
        return render_template(
            "inventory.html", items=item_list, suppliers=supplier_list, movements=movement_list,
            low_stock_items=low_stock_items, search=search, can_manage=can_manage,
            can_issue=can_issue, projects=projects,
        )

    @app.post("/purchase-orders/<int:order_id>/receive")
    @permission_required("inventory.purchase")
    def receive_purchase_order(order_id):
        order = db.get_or_404(PurchaseOrder, order_id, with_for_update=True)
        if order.status in {"Received", "Cancelled"}:
            flash("This purchase order cannot receive additional stock.", "warning")
            return redirect(url_for("purchase_orders"))
        try:
            received_on = parse_date_checked(request.form.get("received_date"), "received date") or local_today()
            item_ids = {line.item_id for line in order.items}
            locked_items = (InventoryItem.query.filter(InventoryItem.id.in_(item_ids))
                            .order_by(InventoryItem.id).with_for_update().all())
            items = {item.id: item for item in locked_items}
            for line in order.items:
                quantity_raw = request.form.get(f"received_{line.id}", "0")
                quantity = parse_quantity(quantity_raw, f"received quantity for {line.item.name}", allow_zero=True)
                if quantity == 0:
                    continue
                if quantity > line.remaining_qty:
                    raise ValueError(f"Received quantity exceeds the outstanding quantity for {line.item.name}.")
                item = items[line.item_id]
                current_qty = Decimal(str(item.stock_qty or 0))
                item.average_unit_cost = weighted_average_cost(current_qty, item.average_unit_cost, quantity, line.unit_cost)
                item.stock_qty = stock_balance_after(current_qty, quantity, "Receipt")
                line.received_qty = Decimal(str(line.received_qty or 0)) + quantity
                db.session.add(StockMovement(
                    item_id=item.id, movement_type="Receipt", quantity=quantity,
                    unit_cost=line.unit_cost, currency=order.currency, movement_date=received_on,
                    supplier_id=order.supplier_id, project_id=order.project_id,
                    purchase_order_id=order.id, purchase_order_item_id=line.id, reference=order.order_ref,
                    notes="Stock received against supplier purchase order.", recorded_by_id=current_user.id,
                ))
            remaining = any(line.remaining_qty > 0 for line in order.items)
            has_received = any(Decimal(str(line.received_qty or 0)) > 0 for line in order.items)
            order.status = "Partially Received" if remaining and has_received else ("Ordered" if remaining else "Received")
            db.session.commit()
            flash(f"Receipt saved for {order.order_ref}. Current status: {order.status}.", "success")
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("purchase_orders"))

    @app.route("/profitability")
    @permission_required("costs.view")
    def profitability():
        projects = Project.query.order_by(Project.created_at.desc()).all()
        rows = []
        totals = {}
        for project in projects:
            currency = project.source_quotation.currency if project.source_quotation else "LKR"
            result = project_profitability(project.value or 0, [entry.amount for entry in project.cost_entries])
            revenue, cost, profit = result["revenue"], result["cost"], result["profit"]
            totals.setdefault(currency, {"revenue": Decimal("0.00"), "cost": Decimal("0.00"), "profit": Decimal("0.00")})
            totals[currency]["revenue"] += revenue
            totals[currency]["cost"] += cost
            totals[currency]["profit"] += profit
            rows.append({"project": project, "currency": currency, "revenue": revenue, "cost": cost, "profit": profit,
                         "margin": result["margin"]})
        return render_template("profitability.html", rows=rows, totals=totals)

    @app.post("/jobs/<int:project_id>/costs")
    @permission_required("costs.manage")
    def create_project_cost(project_id):
        project = db.get_or_404(Project, project_id)
        category = request.form.get("category", "").strip()
        if category not in {"Equipment", "Labour", "Transport", "Other"}:
            abort(400)
        description = request.form.get("description", "").strip()
        try:
            amount = money(request.form.get("amount"))
            cost_date = parse_date_checked(request.form.get("cost_date"), "cost date") or local_today()
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("job_detail", project_id=project.id) + "#costs")
        if amount <= 0 or not description:
            flash("Enter a cost description and an amount greater than zero.", "danger")
            return redirect(url_for("job_detail", project_id=project.id) + "#costs")
        currency = project.source_quotation.currency if project.source_quotation else "LKR"
        db.session.add(ProjectCost(
            project_id=project.id, category=category, description=description[:240], amount=amount,
            currency=currency, cost_date=cost_date, source_type="Manual", recorded_by_id=current_user.id,
        ))
        db.session.commit()
        flash("Project cost recorded.", "success")
        return redirect(url_for("job_detail", project_id=project.id) + "#costs")

    @app.route("/documents", methods=["GET", "POST"])
    @login_required
    def documents():
        if not (has_permission(current_user, "documents.view_all") or has_permission(current_user, "documents.view_assigned")):
            abort(403)
        if request.method == "POST":
            if not has_permission(current_user, "documents.upload"):
                abort(403)
            upload = request.files.get("file")
            if not upload or not upload.filename:
                flash("Choose a document to upload.", "danger")
                return redirect(url_for("documents"))
            filename = secure_filename(upload.filename)[:255]
            extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            allowed_extensions = {"pdf", "png", "jpg", "jpeg", "webp", "doc", "docx", "xls", "xlsx", "xlsm", "csv", "txt"}
            if extension not in allowed_extensions:
                flash("This file type is not supported. Upload PDF, Office, image, CSV or text files.", "danger")
                return redirect(url_for("documents"))
            file_bytes = upload.read(16 * 1024 * 1024 + 1)
            if not file_bytes or len(file_bytes) > 16 * 1024 * 1024:
                flash("Documents must be between 1 byte and 16 MB.", "danger")
                return redirect(url_for("documents"))
            client_id = request.form.get("client_id", type=int)
            project_id = request.form.get("project_id", type=int)
            quotation_id = request.form.get("quotation_id", type=int)
            invoice_id = request.form.get("invoice_id", type=int)
            contract_id = request.form.get("contract_id", type=int)
            asset_id = request.form.get("asset_id", type=int)
            client = db.session.get(Client, client_id) if client_id else None
            project = db.session.get(Project, project_id) if project_id else None
            quotation = db.session.get(Quotation, quotation_id) if quotation_id else None
            invoice = db.session.get(Invoice, invoice_id) if invoice_id else None
            contract = db.session.get(ServiceContract, contract_id) if contract_id else None
            asset = db.session.get(AssetDevice, asset_id) if asset_id else None
            if any(value is not None for value in (client_id, project_id, quotation_id, invoice_id, contract_id, asset_id)) and all(value is None for value in (client, project, quotation, invoice, contract, asset)):
                abort(400)
            for raw_id, obj, label in (
                (client_id, client, "customer"), (project_id, project, "project"),
                (quotation_id, quotation, "quotation"), (invoice_id, invoice, "invoice"),
                (contract_id, contract, "service contract"), (asset_id, asset, "asset"),
            ):
                if raw_id and obj is None:
                    flash(f"The selected {label} could not be found.", "danger")
                    return redirect(url_for("documents"))
            related_clients = [obj.client_id for obj in (project, quotation, invoice, contract, asset) if obj is not None]
            if client and any(related_id != client.id for related_id in related_clients):
                flash("All linked records must belong to the same customer.", "danger")
                return redirect(url_for("documents"))
            if not client and related_clients:
                client = db.session.get(Client, related_clients[0])
                if len(set(related_clients)) > 1:
                    abort(400)
                client_id = client.id
            if not has_permission(current_user, "documents.view_all"):
                if not project or not project_visible_to_user(project, current_user):
                    flash("Link this document to one of your assigned jobs before uploading it.", "warning")
                    return redirect(url_for("documents"))
            if extension in {"png", "jpg", "jpeg", "webp"}:
                mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            elif extension == "pdf":
                mimetype = "application/pdf"
            else:
                mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            document = DocumentRecord(
                title=request.form.get("title", "").strip()[:180] or filename,
                original_filename=filename, file_extension=extension, mimetype=mimetype,
                file_size=len(file_bytes), file_data=file_bytes,
                category=request.form.get("category", "General").strip()[:60] or "General",
                client_id=client_id, project_id=project.id if project else None,
                quotation_id=quotation.id if quotation else None, invoice_id=invoice.id if invoice else None,
                contract_id=contract.id if contract else None, asset_id=asset.id if asset else None,
                notes=request.form.get("notes", "").strip() or None, uploaded_by_id=current_user.id,
            )
            db.session.add(document)
            db.session.commit()
            flash(f"{filename} uploaded to the document library.", "success")
            return redirect(url_for("documents"))

        search = request.args.get("q", "").strip()
        # Keep large file_data blobs out of the listing query. The download route
        # loads the full record only when the user actually downloads a document.
        query = DocumentRecord.query.options(load_only(
            DocumentRecord.id, DocumentRecord.title, DocumentRecord.original_filename,
            DocumentRecord.file_extension, DocumentRecord.mimetype, DocumentRecord.file_size,
            DocumentRecord.category, DocumentRecord.client_id, DocumentRecord.project_id,
            DocumentRecord.quotation_id, DocumentRecord.invoice_id, DocumentRecord.contract_id,
            DocumentRecord.asset_id, DocumentRecord.uploaded_by_id, DocumentRecord.created_at,
        ))
        if not has_permission(current_user, "documents.view_all"):
            assigned_ids = db.session.query(Project.id).filter(
                or_(Project.assigned_technical_id == current_user.id, Project.assigned_worker_id == current_user.id)
            )
            query = query.filter(DocumentRecord.project_id.in_(assigned_ids))
        if search:
            like = f"%{search}%"
            query = query.filter(or_(DocumentRecord.title.ilike(like), DocumentRecord.original_filename.ilike(like), DocumentRecord.category.ilike(like)))
        document_list = query.order_by(DocumentRecord.created_at.desc()).limit(300).all()
        clients = Client.query.order_by(Client.company_name.asc()).all() if has_permission(current_user, "documents.view_all") else []
        projects = Project.query.filter(or_(Project.assigned_technical_id == current_user.id, Project.assigned_worker_id == current_user.id)).all() if has_permission(current_user, "documents.view_assigned") and not has_permission(current_user, "documents.view_all") else Project.query.order_by(Project.created_at.desc()).all() if has_permission(current_user, "documents.view_all") else []
        quotations = Quotation.query.order_by(Quotation.created_at.desc()).limit(100).all() if has_permission(current_user, "documents.view_all") else []
        invoices = Invoice.query.order_by(Invoice.created_at.desc()).limit(100).all() if has_permission(current_user, "documents.view_all") else []
        contracts = ServiceContract.query.order_by(ServiceContract.created_at.desc()).limit(100).all() if has_permission(current_user, "documents.view_all") else []
        assets = AssetDevice.query.order_by(AssetDevice.created_at.desc()).limit(100).all() if has_permission(current_user, "documents.view_all") else []
        return render_template("documents.html", documents=document_list, search=search, clients=clients, projects=projects,
                               quotations=quotations, invoices=invoices, contracts=contracts, assets=assets,
                               can_upload=has_permission(current_user, "documents.upload"),
                               can_delete=has_permission(current_user, "documents.delete"))

    @app.get("/documents/<int:document_id>/download")
    @login_required
    def document_download(document_id):
        document = db.get_or_404(DocumentRecord, document_id)
        if not document_visible_to_user(document, current_user):
            abort(403)
        return send_file(io.BytesIO(document.file_data), mimetype=document.mimetype, as_attachment=True,
                         download_name=document.original_filename, max_age=0)

    @app.post("/documents/<int:document_id>/delete")
    @permission_required("documents.delete")
    def document_delete(document_id):
        document = db.get_or_404(DocumentRecord, document_id)
        db.session.delete(document)
        db.session.commit()
        flash("Document deleted from the library.", "success")
        return redirect(url_for("documents"))

    @app.route("/tasks", methods=["GET", "POST"])
    @login_required
    def tasks():
        if not (has_permission(current_user, "tasks.view_all") or has_permission(current_user, "tasks.view_assigned")):
            abort(403)
        if request.method == "POST":
            if not has_permission(current_user, "tasks.manage"):
                abort(403)
            title = request.form.get("title", "").strip()
            if not title:
                flash("Enter a task title.", "danger")
                return redirect(url_for("tasks"))
            try:
                due_date = parse_date_checked(request.form.get("due_date"), "task due date")
            except ValueError as exc:
                flash(str(exc), "danger")
                return redirect(url_for("tasks"))
            assigned_id = request.form.get("assigned_to_id", type=int)
            assignee = db.session.get(User, assigned_id) if assigned_id else None
            if assigned_id and (not assignee or not assignee.active):
                flash("Select an active employee account.", "danger")
                return redirect(url_for("tasks"))
            project_id = request.form.get("project_id", type=int)
            client_id = request.form.get("client_id", type=int)
            project = db.session.get(Project, project_id) if project_id else None
            client = db.session.get(Client, client_id) if client_id else None
            if project_id and not project:
                flash("The selected project could not be found.", "danger")
                return redirect(url_for("tasks"))
            if client_id and not client:
                flash("The selected customer could not be found.", "danger")
                return redirect(url_for("tasks"))
            if project and client and project.client_id != client.id:
                flash("The selected project does not belong to the selected customer.", "danger")
                return redirect(url_for("tasks"))
            if project and not client:
                client_id = project.client_id
            priority = request.form.get("priority", "Normal")
            if priority not in {"Low", "Normal", "High", "Urgent"}:
                priority = "Normal"
            category = request.form.get("category", "General")
            if category not in {"General", "Sales", "Finance", "Technical", "Service", "Procurement", "Follow-up"}:
                category = "General"
            task = WorkTask(
                title=title[:180], description=request.form.get("description", "").strip() or None,
                category=category, priority=priority, due_date=due_date, client_id=client_id,
                project_id=project.id if project else None, assigned_to_id=assignee.id if assignee else None,
                created_by_id=current_user.id,
            )
            db.session.add(task)
            db.session.flush()
            if assignee and assignee.id != current_user.id:
                create_notification(
                    assignee.id, "New task assigned", task.title,
                    "Task", url_for("tasks"), f"task-assigned:{task.id}:{assignee.id}", current_user.id,
                )
            db.session.commit()
            flash("Task created and assigned.", "success")
            return redirect(url_for("tasks"))

        query = WorkTask.query
        if not has_permission(current_user, "tasks.view_all"):
            query = query.filter(WorkTask.assigned_to_id == current_user.id)
        status = request.args.get("status", "").strip()
        if status in {"Pending", "In Progress", "Blocked", "Completed", "Cancelled"}:
            query = query.filter(WorkTask.status == status)
        task_list = query.order_by(WorkTask.due_date.asc().nullslast(), WorkTask.created_at.desc()).limit(500).all()
        users = User.query.filter(User.active.is_(True)).order_by(User.full_name.asc()).all() if has_permission(current_user, "tasks.manage") else []
        project_options = Project.query.order_by(Project.created_at.desc()).limit(250).all() if has_permission(current_user, "tasks.manage") else []
        client_options = Client.query.order_by(Client.company_name.asc()).all() if has_permission(current_user, "tasks.manage") else []
        return render_template("tasks.html", tasks=task_list, selected_status=status, users=users,
                               projects=project_options, clients=client_options,
                               can_manage=has_permission(current_user, "tasks.manage"))

    @app.post("/tasks/<int:task_id>/status")
    @login_required
    def update_work_task_status(task_id):
        task = db.get_or_404(WorkTask, task_id)
        if not (has_permission(current_user, "tasks.manage") or
                (has_permission(current_user, "tasks.update_assigned") and task.assigned_to_id == current_user.id)):
            abort(403)
        status = request.form.get("status", "").strip()
        if status not in {"Pending", "In Progress", "Blocked", "Completed", "Cancelled"}:
            abort(400)
        task.status = status
        task.completed_at = datetime.utcnow() if status == "Completed" else None
        db.session.commit()
        flash("Task status updated.", "success")
        return redirect(url_for("tasks"))

    @app.route("/notifications", methods=["GET", "POST"])
    @login_required
    def notifications():
        if not has_permission(current_user, "notifications.view") and current_user.role != "owner":
            abort(403)
        generate_personal_due_notifications(current_user)
        if request.method == "POST":
            Notification.query.filter_by(user_id=current_user.id, read_at=None).update(
                {Notification.read_at: datetime.utcnow()}, synchronize_session=False
            )
            db.session.commit()
            flash("All notifications marked as read.", "success")
            return redirect(url_for("notifications"))
        notification_list = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(300).all()
        return render_template("notifications.html", notifications=notification_list)

    @app.post("/notifications/<int:notification_id>/read")
    @login_required
    def mark_notification_read(notification_id):
        notice = db.get_or_404(Notification, notification_id)
        if notice.user_id != current_user.id:
            abort(403)
        if not notice.read_at:
            notice.read_at = datetime.utcnow()
            db.session.commit()
        target = safe_next_url(request.form.get("next"))
        return redirect(target or url_for("notifications"))

    @app.route("/team/performance")
    @permission_required("employees.performance.view")
    def team_performance():
        users = User.query.filter(User.active.is_(True), User.role.in_(["management", "technical", "worker"])).order_by(User.role.asc(), User.full_name.asc()).all()
        today = local_today()
        results = []
        for employee in users:
            assigned_projects = Project.query.filter(or_(
                Project.assigned_technical_id == employee.id, Project.assigned_worker_id == employee.id,
            )).all()
            active_jobs = sum(1 for project in assigned_projects if project.status not in {"Completed", "Cancelled"})
            completed_jobs = sum(1 for project in assigned_projects if project.status == "Completed")
            overdue_jobs = sum(1 for project in assigned_projects if project.status not in {"Completed", "Cancelled"} and project.target_date and project.target_date < today)
            assigned_tasks = WorkTask.query.filter_by(assigned_to_id=employee.id).all()
            open_tasks = sum(1 for task in assigned_tasks if task.status not in {"Completed", "Cancelled"})
            completed_tasks = sum(1 for task in assigned_tasks if task.status == "Completed")
            overdue_tasks = sum(1 for task in assigned_tasks if task.status not in {"Completed", "Cancelled"} and task.due_date and task.due_date < today)
            service_visits = ServiceVisit.query.filter(or_(
                ServiceVisit.assigned_technical_id == employee.id, ServiceVisit.assigned_worker_id == employee.id,
            )).all()
            upcoming_visits = sum(1 for visit in service_visits if visit.status not in {"Completed", "Cancelled"} and visit.scheduled_date >= today)
            completed_visits = sum(1 for visit in service_visits if visit.status == "Completed")
            results.append({
                "employee": employee, "active_jobs": active_jobs, "completed_jobs": completed_jobs,
                "overdue_jobs": overdue_jobs, "open_tasks": open_tasks, "completed_tasks": completed_tasks,
                "overdue_tasks": overdue_tasks, "upcoming_visits": upcoming_visits,
                "completed_visits": completed_visits, "workload": active_jobs + open_tasks + upcoming_visits,
            })
        results.sort(key=lambda row: (-row["workload"], row["employee"].full_name.lower()))
        return render_template("team_performance.html", results=results)


    # ---------------------------------------------------------------------
    # Pending approvals, one-click invoicing, Quick Jobs (daily repairs),
    # Sales & profit, purchase orders and the access-control matrix.
    # ---------------------------------------------------------------------
    def can_approve_quote(quote):
        """The Platform Owner may approve their own quotation; others need a second person."""
        if not has_permission(current_user, "quotations.approve"):
            return False
        return current_user.role == "owner" or not quote.prepared_by_id or quote.prepared_by_id != current_user.id

    app.jinja_env.globals["can_approve_quote"] = can_approve_quote

    @app.route("/approvals")
    @login_required
    def approvals():
        can_quotes = has_permission(current_user, "quotations.approve")
        can_repairs = has_permission(current_user, "quickjobs.approve")
        if not (can_quotes or can_repairs):
            abort(403)
        tab = request.args.get("tab", "").strip()
        if tab not in ("quotations", "repairs") or (tab == "quotations" and not can_quotes) or (tab == "repairs" and not can_repairs):
            tab = "quotations" if can_quotes else "repairs"
        context = {"tab": tab, "can_quotes": can_quotes, "can_repairs": can_repairs, "pending": [], "submitted": {}, "recent": [],
                   "quote_count": Quotation.query.filter_by(status="Pending Approval").count() if can_quotes else 0,
                   "repair_count": QuickJob.query.filter_by(status="Pending Approval").count() if can_repairs else 0}
        if tab == "quotations":
            if expire_due_quotations():
                db.session.commit()
            pending = Quotation.query.filter_by(status="Pending Approval").order_by(Quotation.updated_at.asc()).all()
            submitted = {}
            if pending:
                rows = (db.session.query(QuotationStatusHistory.quotation_id, func.max(QuotationStatusHistory.created_at))
                        .filter(QuotationStatusHistory.to_status == "Pending Approval",
                                QuotationStatusHistory.quotation_id.in_([q.id for q in pending]))
                        .group_by(QuotationStatusHistory.quotation_id).all())
                submitted = {quote_id: stamp for quote_id, stamp in rows}
            recent = Quotation.query.filter(Quotation.approved_at.isnot(None)).order_by(Quotation.approved_at.desc()).limit(10).all()
            context.update(pending=pending, submitted=submitted, recent=recent)
        else:
            counts = dict(db.session.query(QuickJob.status, func.count(QuickJob.id)).group_by(QuickJob.status).all())
            ready = repairs_ready_to_invoice()
            context.update(
                repair_pending=QuickJob.query.filter_by(status="Pending Approval").order_by(QuickJob.submitted_at.asc().nullslast(), QuickJob.id.asc()).all(),
                repair_working=QuickJob.query.filter(QuickJob.status.in_(QUICK_JOB_WORKING_STATUSES)).order_by(QuickJob.job_date.asc(), QuickJob.id.asc()).limit(100).all(),
                repair_ready=ready,
                repair_recent=QuickJob.query.filter(QuickJob.approved_at.isnot(None)).order_by(QuickJob.approved_at.desc()).limit(10).all(),
                repair_counts={status: counts.get(status, 0) for status in QUICK_JOB_STATUSES},
                can_invoice_repairs=has_permission(current_user, "invoices.create"),
            )
        return render_template("approvals.html", **context)

    @app.post("/quotations/<int:quotation_id>/return-to-draft")
    @permission_required("quotations.approve")
    def return_quotation_to_draft(quotation_id):
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status != "Pending Approval":
            abort(400)
        reason = request.form.get("note", "").strip()[:500]
        record_quotation_status(quote, "Draft", current_user.id,
                                f"Returned for changes: {reason}" if reason else "Returned for changes by the approver.")
        if quote.prepared_by_id and quote.prepared_by_id != current_user.id:
            create_notification(quote.prepared_by_id, "Quotation returned for changes",
                                f"{quote.display_ref} was returned by {current_user.full_name}." + (f" Note: {reason}" if reason else ""),
                                "Quotation", url_for("quotation_detail", quotation_id=quote.id),
                                f"quote-returned:{quote.id}:{int(time.time())}", current_user.id)
        db.session.commit()
        flash(f"{quote.display_ref} was returned to Draft so it can be corrected.", "success")
        return redirect(safe_next_url(request.form.get("next")) or url_for("approvals"))

    @app.post("/quotations/<int:quotation_id>/create-invoice")
    @permission_required("invoices.create")
    def create_invoice_from_quotation(quotation_id):
        """One click: turn a customer-accepted quotation into an issued invoice."""
        quote = db.get_or_404(Quotation, quotation_id)
        if quote.status != "Accepted":
            flash("Invoices can only be created from customer-accepted quotations.", "warning")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        existing = Invoice.query.filter(Invoice.quotation_id == quote.id, Invoice.status != "Cancelled").first()
        if existing:
            flash(f"Invoice {existing.display_ref} already exists for this quotation.", "info")
            return redirect(url_for("invoice_detail", invoice_id=existing.id))
        client = quote.client
        project = Project.query.filter_by(quotation_id=quote.id).first()
        rows = []
        for position, item in enumerate(quote.items):
            gross = Decimal(str(item.gross_amount if item.gross_amount is not None else item.quantity * item.unit_price))
            rows.append({"position": position, "description": item.description, "quantity": item.quantity,
                         "unit_price": item.unit_price, "amount": gross})
        if not rows:
            flash("This quotation has no items to invoice.", "danger")
            return redirect(url_for("quotation_detail", quotation_id=quote.id))
        subtotal = sum((row["amount"] for row in rows), Decimal("0.00"))
        discount = min(Decimal(str(quote.discount_total or 0)), subtotal)
        today = local_today()
        invoice = Invoice(
            client_id=quote.client_id, quotation_id=quote.id, invoice_date=today,
            po_number=project.po_number if project else None,
            project_reference=project.reference if project else None, project_name=quote.subject,
            bill_to_name=quote.customer_name_snapshot or client.company_name,
            billing_address=quote.customer_address_snapshot or client.address,
            contact_person=quote.customer_contact_snapshot or client.contact_name,
            contact_number=quote.customer_phone_snapshot or client.contact_phone or client.company_phone,
            currency=quote.currency, subtotal=subtotal, discount_amount=discount,
            discount_type="fixed", discount_value=discount, advance_payment=Decimal("0.00"),
            balance_due=subtotal - discount, payment_bank="DFCC Bank", payment_account_number="101001520548",
            status="Issued", notes=f"Created in one click from accepted quotation {quote.display_ref}.",
            created_by_id=current_user.id, created_by_name=current_user.full_name,
        )
        db.session.add(invoice)
        db.session.flush()
        invoice.invoice_ref = f"FP/INV/{today.year}/{invoice.id:05d}"
        for row in rows:
            db.session.add(InvoiceItem(invoice_id=invoice.id, **row))
        db.session.add(InvoiceStatusHistory(invoice_id=invoice.id, from_status=None, to_status="Issued",
                                            note=f"Created from accepted quotation {quote.display_ref}.",
                                            changed_by_id=current_user.id))
        db.session.commit()
        flash(f"Invoice {invoice.display_ref} created from {quote.display_ref}. Download the PDF below or record the advance payment.", "success")
        return redirect(url_for("invoice_detail", invoice_id=invoice.id))

    # ---- Quick Jobs (daily repairs) --------------------------------------
    # Flow: Received -> technical team repairs (In Repair / Waiting for Parts)
    # -> "Send to approval" -> manager approves on Approvals > Repair overview
    # -> Completed (auto-listed for the manager) -> Create invoice.
    PAYMENT_METHODS = {"Bank transfer", "Cash", "Cheque", "Card", "Other"}

    def quick_scope():
        """'all' = whole workshop, 'assigned' = only the repairs given to this person."""
        if has_permission(current_user, "quickjobs.view"):
            return "all"
        if has_permission(current_user, "quickjobs.view_assigned"):
            return "assigned"
        return None

    def quick_job_visible(job):
        scope = quick_scope()
        return scope == "all" or (scope == "assigned" and job.technician_id == current_user.id)

    def quickjobs_access(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if quick_scope() is None:
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    def can_work_on_repair(job):
        """Managers, or the person the repair is assigned to (technical team / worker)."""
        if has_permission(current_user, "quickjobs.manage"):
            return True
        return has_permission(current_user, "quickjobs.update_assigned") and job.technician_id == current_user.id

    def can_approve_repair(job):
        """Managers approve; nobody (except the Platform Owner) approves their own submission."""
        if not has_permission(current_user, "quickjobs.approve"):
            return False
        return current_user.role == "owner" or not job.submitted_by_id or job.submitted_by_id != current_user.id

    app.jinja_env.globals["can_approve_repair"] = can_approve_repair

    def log_quick_event(job, event, note=None):
        db.session.add(QuickJobEvent(job_id=job.id, event=event, note=(note or None), user_id=current_user.id))

    def notify_quick_job(permission, title, message, job, key):
        stamp = int(time.time())
        for person in User.query.filter(User.active.is_(True)).all():
            if person.id != current_user.id and has_permission(person, permission):
                create_notification(person.id, title, message, "Quick job",
                                    url_for("quick_job_detail", job_id=job.id), f"{key}:{job.id}:{person.id}:{stamp}",
                                    current_user.id)

    def quick_entry_allowed(entry_type):
        if entry_type == "Payment":
            return has_permission(current_user, "quickjobs.payments")
        if entry_type == "Cost":
            return has_permission(current_user, "quickjobs.manage") and has_permission(current_user, "sales.view")
        return has_permission(current_user, "quickjobs.manage")

    def active_staff():
        return User.query.filter(User.active.is_(True)).order_by(User.full_name.asc()).all()

    def add_quick_entry(job, entry_type, amount, description, entry_date=None, method=None, reference=None):
        entry = QuickJobEntry(job_id=job.id, entry_type=entry_type, amount=amount, description=description[:240],
                              entry_date=entry_date or local_today(), method=method, reference=(reference or None),
                              recorded_by_id=current_user.id)
        db.session.add(entry)
        return entry

    def repairs_ready_to_invoice():
        return (QuickJob.query.filter(QuickJob.status.in_(("Completed", "Delivered")), QuickJob.invoice_id.is_(None))
                .order_by(QuickJob.approved_at.desc().nullslast(), QuickJob.id.desc()).all())

    @app.route("/quick-jobs")
    @quickjobs_access
    def quick_jobs():
        today = local_today()
        scope = quick_scope()
        status = request.args.get("status", "").strip()
        search = request.args.get("q", "").strip()
        view = request.args.get("view", "").strip()
        base_query = QuickJob.query
        if scope == "assigned":
            base_query = base_query.filter(QuickJob.technician_id == current_user.id)
        query = base_query
        if search:
            like = f"%{search}%"
            query = query.filter(or_(QuickJob.job_ref.ilike(like), QuickJob.customer_name.ilike(like),
                                     QuickJob.customer_phone.ilike(like), QuickJob.item_description.ilike(like),
                                     QuickJob.serial_number.ilike(like)))
        if status in QUICK_JOB_STATUSES:
            query = query.filter(QuickJob.status == status)
        if view == "today":
            query = query.filter(QuickJob.job_date == today)
        elif view == "open":
            query = query.filter(QuickJob.status.in_(QUICK_JOB_OPEN_STATUSES))
        elif view == "approval":
            query = query.filter(QuickJob.status == "Pending Approval")
        elif view == "to_invoice":
            query = query.filter(QuickJob.status.in_(("Completed", "Delivered")), QuickJob.invoice_id.is_(None))
        job_list = query.order_by(QuickJob.job_date.desc(), QuickJob.id.desc()).limit(400).all()
        if view == "unpaid":
            job_list = [job for job in job_list if job.status != "Cancelled" and job.balance > 0]
        stats = {
            "open": base_query.filter(QuickJob.status.in_(QUICK_JOB_OPEN_STATUSES)).count(),
            "today_jobs": base_query.filter(QuickJob.job_date == today).count(),
            "pending_approval": base_query.filter(QuickJob.status == "Pending Approval").count(),
        }
        show_money = scope == "all"
        if show_money:
            sums = dict(db.session.query(QuickJobEntry.entry_type, func.coalesce(func.sum(QuickJobEntry.amount), 0))
                        .join(QuickJob, QuickJob.id == QuickJobEntry.job_id)
                        .filter(QuickJob.status != "Cancelled").group_by(QuickJobEntry.entry_type).all())
            today_sums = dict(db.session.query(QuickJobEntry.entry_type, func.coalesce(func.sum(QuickJobEntry.amount), 0))
                              .join(QuickJob, QuickJob.id == QuickJobEntry.job_id)
                              .filter(QuickJob.status != "Cancelled", QuickJobEntry.entry_date == today)
                              .group_by(QuickJobEntry.entry_type).all())
            stats.update({
                "today_charged": Decimal(str(today_sums.get("Charge", 0))),
                "today_collected": Decimal(str(today_sums.get("Payment", 0))),
                "outstanding": Decimal(str(sums.get("Charge", 0))) - Decimal(str(sums.get("Payment", 0))),
            })
        can_invoice = has_permission(current_user, "invoices.create") and show_money
        ready = repairs_ready_to_invoice() if can_invoice else []
        stats["to_invoice"] = len(ready)
        return render_template("quick_jobs.html", jobs=job_list, stats=stats, search=search, selected_status=status,
                               view=view, statuses=QUICK_JOB_STATUSES, ready_jobs=ready, can_invoice=can_invoice,
                               show_money=show_money, scope=scope,
                               show_profit=show_money and has_permission(current_user, "sales.view"))

    @app.route("/quick-jobs/new", methods=["GET", "POST"])
    @permission_required("quickjobs.manage")
    def new_quick_job():
        clients_for_form = Client.query.order_by(Client.company_name.asc()).all()
        if request.method == "POST":
            try:
                customer_name = request.form.get("customer_name", "").strip()
                item_description = request.form.get("item_description", "").strip()
                client_id = request.form.get("client_id", type=int)
                client = db.session.get(Client, client_id) if client_id else None
                if client_id and not client:
                    raise ValueError("The selected company could not be found.")
                if not customer_name and not client:
                    raise ValueError("Enter the customer name or choose the company before saving.")
                if not customer_name and client:
                    customer_name = client.company_name
                if not item_description:
                    raise ValueError("Enter the item being repaired.")
                job_date = parse_date_checked(request.form.get("job_date"), "job date") or local_today()
                technician_id = request.form.get("technician_id", type=int)
                if technician_id and not User.query.filter_by(id=technician_id, active=True).first():
                    raise ValueError("The selected technician could not be found.")
                charge = money(request.form.get("initial_charge_amount") or "0")
                advance = money(request.form.get("advance_amount") or "0")
                if advance > 0 and not has_permission(current_user, "quickjobs.payments"):
                    raise ValueError("You do not have permission to record customer payments.")
                if advance > charge:
                    raise ValueError("Enter the agreed repair charge first; an advance cannot be more than the charge.")
                method = request.form.get("advance_method", "Cash").strip()
                if advance > 0 and method not in PAYMENT_METHODS:
                    raise ValueError("Select a valid payment method.")
            except ValueError as exc:
                flash(str(exc), "danger")
                return render_template("quick_job_form.html", clients=clients_for_form, staff=active_staff(),
                                       form_data=request.form, statuses=QUICK_JOB_STATUSES)
            job = QuickJob(
                job_date=job_date, customer_name=customer_name[:180],
                customer_phone=request.form.get("customer_phone", "").strip()[:60] or (client.contact_phone or client.company_phone if client else None),
                client_id=client.id if client else None,
                item_description=item_description[:240], serial_number=request.form.get("serial_number", "").strip()[:120] or None,
                fault_description=request.form.get("fault_description", "").strip() or None,
                status="Received", technician_id=technician_id,
                notes=request.form.get("notes", "").strip() or None, created_by_id=current_user.id,
            )
            db.session.add(job)
            db.session.flush()
            job.job_ref = f"FP/QJ/{job_date.year}/{job.id:05d}"
            log_quick_event(job, "Received", "Repair received.")
            if technician_id:
                technician = db.session.get(User, technician_id)
                log_quick_event(job, "Assigned", f"Assigned to {technician.full_name}.")
                if technician_id != current_user.id:
                    create_notification(technician_id, "Repair assigned to you",
                                        f"{job.job_ref}: {job.item_description} for {job.customer_name}.", "Quick job",
                                        url_for("quick_job_detail", job_id=job.id), f"qj-assigned:{job.id}:{technician_id}", current_user.id)
            if charge > 0:
                add_quick_entry(job, "Charge", charge, request.form.get("initial_charge_description", "").strip() or "Repair charge", job_date)
            if advance > 0:
                add_quick_entry(job, "Payment", advance, "Advance received", job_date, method)
            db.session.commit()
            flash(f"Quick job {job.job_ref} created.", "success")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        return render_template("quick_job_form.html", clients=clients_for_form, staff=active_staff(),
                               form_data={}, statuses=QUICK_JOB_STATUSES)

    @app.route("/quick-jobs/<int:job_id>")
    @quickjobs_access
    def quick_job_detail(job_id):
        job = db.get_or_404(QuickJob, job_id)
        if not quick_job_visible(job):
            abort(403)
        scope = quick_scope()
        manage_statuses = [s for s in QUICK_JOB_STATUSES if s not in ("Pending Approval", "Completed") or s == job.status]
        can_invoice = (has_permission(current_user, "invoices.create") and scope == "all"
                       and job.status in ("Completed", "Delivered") and not job.invoice_id)
        returned_note = next((e.note for e in job.events if e.event == "Returned"), None) if job.status in QUICK_JOB_WORKING_STATUSES else None
        return render_template("quick_job_detail.html", job=job, statuses=manage_statuses, staff=active_staff(),
                               show_profit=scope == "all" and has_permission(current_user, "sales.view"),
                               show_money=scope == "all",
                               can_manage=has_permission(current_user, "quickjobs.manage"),
                               can_pay=has_permission(current_user, "quickjobs.payments") and not job.invoice_id,
                               can_charge=has_permission(current_user, "quickjobs.manage") and not job.invoice_id,
                               can_work=can_work_on_repair(job) and job.status in QUICK_JOB_WORKING_STATUSES,
                               can_decide=job.status == "Pending Approval" and can_approve_repair(job),
                               awaiting_other_approver=(job.status == "Pending Approval" and has_permission(current_user, "quickjobs.approve")
                                                        and not can_approve_repair(job)),
                               can_invoice=can_invoice, returned_note=returned_note,
                               payment_methods=sorted(PAYMENT_METHODS))

    @app.post("/quick-jobs/<int:job_id>/update")
    @permission_required("quickjobs.manage")
    def update_quick_job(job_id):
        job = db.get_or_404(QuickJob, job_id)
        new_status = request.form.get("status", job.status).strip()
        if new_status not in QUICK_JOB_STATUSES:
            abort(400)
        if new_status != job.status:
            if new_status in ("Pending Approval", "Completed"):
                flash("Use 'Send to approval' (technical team) and 'Approve' (manager) to move a repair to that stage.", "warning")
                return redirect(url_for("quick_job_detail", job_id=job.id))
            if job.status in ("Pending Approval", "Completed") and new_status in QUICK_JOB_WORKING_STATUSES:
                flash("Use 'Return to technician' on the Approvals page to send a repair back for more work.", "warning")
                return redirect(url_for("quick_job_detail", job_id=job.id))
            if new_status == "Delivered" and job.status != "Completed":
                flash("A repair must be approved by the manager (Completed) before it can be delivered.", "warning")
                return redirect(url_for("quick_job_detail", job_id=job.id))
            if new_status == "Cancelled" and job.invoice_id:
                flash("This repair already has an invoice. Cancel the invoice first.", "warning")
                return redirect(url_for("quick_job_detail", job_id=job.id))
        technician_id = request.form.get("technician_id", type=int)
        technician = User.query.filter_by(id=technician_id, active=True).first() if technician_id else None
        if technician_id and not technician:
            abort(400)
        if (technician_id or None) != job.technician_id:
            log_quick_event(job, "Assigned", f"Assigned to {technician.full_name}." if technician else "Unassigned.")
            if technician and technician.id != current_user.id:
                create_notification(technician.id, "Repair assigned to you",
                                    f"{job.job_ref}: {job.item_description} for {job.customer_name}.", "Quick job",
                                    url_for("quick_job_detail", job_id=job.id), f"qj-assigned:{job.id}:{technician.id}:{int(time.time())}", current_user.id)
        if new_status != job.status:
            log_quick_event(job, f"Status: {new_status}")
        job.technician_id = technician_id or None
        job.fault_description = request.form.get("fault_description", "").strip() or None
        job.notes = request.form.get("notes", "").strip() or None
        job.status = new_status
        db.session.commit()
        if new_status == "Delivered" and job.balance > 0 and not job.invoice_id:
            flash(f"{job.job_ref} marked Delivered, but LKR {job.balance:,.2f} is still unpaid.", "warning")
        else:
            flash(f"{job.job_ref} updated.", "success")
        return redirect(url_for("quick_job_detail", job_id=job.id))

    @app.post("/quick-jobs/<int:job_id>/progress")
    @quickjobs_access
    def quick_job_progress(job_id):
        """Technical team: log work done and move between In Repair / Waiting for Parts."""
        job = db.get_or_404(QuickJob, job_id)
        if not quick_job_visible(job) or not can_work_on_repair(job):
            abort(403)
        if job.status not in QUICK_JOB_WORKING_STATUSES:
            flash("This repair is already with the manager or finished.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        new_status = request.form.get("status", job.status).strip()
        if new_status not in ("In Repair", "Waiting for Parts"):
            abort(400)
        work_done = request.form.get("work_done", "").strip()
        if new_status != job.status:
            log_quick_event(job, f"Status: {new_status}", work_done[:300] or None)
        job.status = new_status
        job.work_done = work_done or job.work_done
        db.session.commit()
        flash(f"{job.job_ref} updated.", "success")
        return redirect(url_for("quick_job_detail", job_id=job.id))

    @app.post("/quick-jobs/<int:job_id>/send-for-approval")
    @quickjobs_access
    def quick_job_send_for_approval(job_id):
        """Technical team: the repair is finished, send it to the manager."""
        job = db.get_or_404(QuickJob, job_id)
        if not quick_job_visible(job) or not can_work_on_repair(job):
            abort(403)
        if job.status not in QUICK_JOB_WORKING_STATUSES:
            flash("Only a repair that is still being worked on can be sent for approval.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        work_done = request.form.get("work_done", "").strip() or (job.work_done or "")
        if len(work_done) < 3:
            flash("Describe the work done before sending the repair for approval.", "danger")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        job.work_done = work_done
        job.status = "Pending Approval"
        job.submitted_at = datetime.utcnow()
        job.submitted_by_id = current_user.id
        job.approved_at = job.approved_by_id = None
        log_quick_event(job, "Sent for approval", work_done[:500])
        notify_quick_job("quickjobs.approve", "Repair waiting for approval",
                         f"{job.job_ref} ({job.item_description}) was sent for approval by {current_user.full_name}.", job, "qj-submitted")
        db.session.commit()
        flash(f"{job.job_ref} was sent to the manager for approval.", "success")
        return redirect(url_for("quick_job_detail", job_id=job.id))

    @app.post("/quick-jobs/<int:job_id>/approve")
    @permission_required("quickjobs.approve")
    def approve_quick_job(job_id):
        job = db.get_or_404(QuickJob, job_id)
        if job.status != "Pending Approval":
            flash("This repair is not waiting for approval.", "warning")
            return redirect(safe_next_url(request.form.get("next")) or url_for("quick_job_detail", job_id=job.id))
        if not can_approve_repair(job):
            flash("Another manager must approve a repair you sent for approval yourself.", "warning")
            return redirect(safe_next_url(request.form.get("next")) or url_for("quick_job_detail", job_id=job.id))
        job.status = "Completed"
        job.approved_at = datetime.utcnow()
        job.approved_by_id = current_user.id
        log_quick_event(job, "Approved", request.form.get("note", "").strip()[:300] or None)
        notify_quick_job("invoices.create", "Repair completed - ready to invoice",
                         f"{job.job_ref} ({job.item_description}) was approved. Create the invoice.", job, "qj-approved")
        if job.technician_id and job.technician_id != current_user.id:
            create_notification(job.technician_id, "Repair approved", f"{job.job_ref} was approved by {current_user.full_name}.",
                                "Quick job", url_for("quick_job_detail", job_id=job.id), f"qj-approved-tech:{job.id}:{int(time.time())}", current_user.id)
        db.session.commit()
        flash(f"{job.job_ref} approved. It is now listed as completed and ready to invoice.", "success")
        return redirect(safe_next_url(request.form.get("next")) or url_for("quick_job_detail", job_id=job.id))

    @app.post("/quick-jobs/<int:job_id>/return")
    @permission_required("quickjobs.approve")
    def return_quick_job(job_id):
        job = db.get_or_404(QuickJob, job_id)
        if job.status != "Pending Approval":
            flash("This repair is not waiting for approval.", "warning")
            return redirect(safe_next_url(request.form.get("next")) or url_for("quick_job_detail", job_id=job.id))
        reason = request.form.get("note", "").strip()[:500]
        if not reason:
            flash("Enter a short reason so the technician knows what to fix.", "danger")
            return redirect(safe_next_url(request.form.get("next")) or url_for("quick_job_detail", job_id=job.id))
        job.status = "In Repair"
        log_quick_event(job, "Returned", reason)
        for target_id in {job.technician_id, job.submitted_by_id} - {None, current_user.id}:
            create_notification(target_id, "Repair returned for more work", f"{job.job_ref}: {reason}", "Quick job",
                                url_for("quick_job_detail", job_id=job.id), f"qj-returned:{job.id}:{target_id}:{int(time.time())}", current_user.id)
        job.submitted_at = job.submitted_by_id = None
        db.session.commit()
        flash(f"{job.job_ref} was returned to the technician.", "success")
        return redirect(safe_next_url(request.form.get("next")) or url_for("approvals", tab="repairs"))

    @app.post("/quick-jobs/<int:job_id>/create-invoice")
    @permission_required("invoices.create")
    def create_invoice_from_quick_job(job_id):
        """Turn a manager-approved (Completed) repair into an issued invoice."""
        job = db.get_or_404(QuickJob, job_id, with_for_update=True)
        if quick_scope() != "all":
            abort(403)
        if job.invoice_id and job.invoice and job.invoice.status != "Cancelled":
            flash(f"Invoice {job.invoice.display_ref} already exists for this repair.", "info")
            return redirect(url_for("invoice_detail", invoice_id=job.invoice_id))
        if job.status not in ("Completed", "Delivered"):
            flash("The manager must approve the repair before it can be invoiced.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        rows = [e for e in job.entries if e.entry_type == "Charge"]
        if not rows:
            flash("Add the repair charges first, then create the invoice.", "danger")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        client = job.client
        if client is None:
            client = Client.query.filter(func.lower(Client.company_name) == job.customer_name.lower()).first()
        if client is None:
            client = Client(company_name=job.customer_name[:180], contact_name=job.customer_name[:140],
                            contact_phone=job.customer_phone, company_phone=job.customer_phone,
                            lead_source="Quick job (walk-in)", relationship_status="new", lifecycle_stage="Active",
                            notes=f"Created automatically when invoicing repair {job.job_ref}.")
            db.session.add(client)
            db.session.flush()
            db.session.add(ClientStatusHistory(client_id=client.id, from_status=None, to_status="new",
                                               reason="Created from a quick job invoice", changed_by_id=current_user.id))
        job.client_id = client.id
        subtotal = sum((Decimal(str(e.amount)) for e in rows), Decimal("0.00"))
        paid = min(job.paid, subtotal)
        today = local_today()
        invoice = Invoice(
            client_id=client.id, quotation_id=None, invoice_date=today, due_date=today,
            project_reference=job.job_ref, project_name=job.item_description[:180],
            bill_to_name=(client.company_name or job.customer_name)[:180], billing_address=client.address,
            contact_person=client.contact_name, contact_number=job.customer_phone or client.contact_phone or client.company_phone,
            currency="LKR", subtotal=subtotal, discount_amount=Decimal("0.00"), discount_type="fixed", discount_value=Decimal("0.00"),
            advance_payment=paid, balance_due=subtotal - paid, payment_bank="DFCC Bank", payment_account_number="101001520548",
            status="Paid" if paid >= subtotal else ("Partially Paid" if paid > 0 else "Issued"),
            notes=f"Created from completed repair {job.job_ref}" + (f" (S/N {job.serial_number})." if job.serial_number else "."),
            created_by_id=current_user.id, created_by_name=current_user.full_name,
        )
        db.session.add(invoice)
        db.session.flush()
        invoice.invoice_ref = f"FP/INV/{today.year}/{invoice.id:05d}"
        for position, entry in enumerate(rows):
            db.session.add(InvoiceItem(invoice_id=invoice.id, position=position, description=entry.description,
                                       quantity=Decimal("1.00"), unit_price=Decimal(str(entry.amount)), amount=Decimal(str(entry.amount))))
        db.session.add(InvoiceStatusHistory(invoice_id=invoice.id, from_status=None, to_status=invoice.status,
                                            note=f"Created from completed repair {job.job_ref}.", changed_by_id=current_user.id))
        job.invoice_id = invoice.id
        log_quick_event(job, "Invoiced", f"Invoice {invoice.invoice_ref} created.")
        db.session.flush()
        sync_client_categories([client], actor_id=current_user.id)
        db.session.commit()
        flash(f"Invoice {invoice.display_ref} created from repair {job.job_ref}. Record any further payments on the invoice.", "success")
        return redirect(url_for("invoice_detail", invoice_id=invoice.id))

    @app.post("/quick-jobs/<int:job_id>/entries")
    @permission_required("quickjobs.view")
    def add_quick_job_entry(job_id):
        job = db.get_or_404(QuickJob, job_id, with_for_update=True)
        entry_type = request.form.get("entry_type", "").strip()
        if entry_type not in {"Charge", "Cost", "Payment"}:
            abort(400)
        if not quick_entry_allowed(entry_type):
            abort(403)
        if job.status == "Cancelled":
            flash("This quick job is cancelled. Change its status before adding entries.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        if job.invoice_id and entry_type in {"Charge", "Payment"}:
            flash("This repair has been invoiced. Record further payments on the invoice.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        defaults = {"Charge": "Repair charge", "Cost": "Parts / cost", "Payment": "Payment received"}
        try:
            amount = money(request.form.get("amount"))
            if amount <= 0:
                raise ValueError("Enter an amount greater than zero.")
            entry_date = parse_date_checked(request.form.get("entry_date"), "date") or local_today()
            description = request.form.get("description", "").strip() or defaults[entry_type]
            method = reference = None
            if entry_type == "Payment":
                if entry_date > local_today():
                    raise ValueError("A payment date cannot be in the future.")
                method = request.form.get("method", "Cash").strip()
                if method not in PAYMENT_METHODS:
                    raise ValueError("Select a valid payment method.")
                reference = request.form.get("reference", "").strip()[:120]
                if amount > job.balance:
                    raise ValueError(f"The payment cannot exceed the outstanding balance of LKR {job.balance:,.2f}.")
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        add_quick_entry(job, entry_type, amount, description, entry_date, method, reference)
        db.session.commit()
        flash({"Charge": "Charge added.", "Cost": "Cost recorded.", "Payment": "Payment recorded."}[entry_type], "success")
        return redirect(url_for("quick_job_detail", job_id=job.id))

    @app.post("/quick-jobs/entries/<int:entry_id>/delete")
    @permission_required("quickjobs.view")
    def delete_quick_job_entry(entry_id):
        job_id = db.session.query(QuickJobEntry.job_id).filter_by(id=entry_id).scalar()
        if job_id is None:
            abort(404)
        # Lock the parent before loading entries or checking its invoice and balances.
        job = db.get_or_404(QuickJob, job_id, with_for_update=True)
        entry = db.get_or_404(QuickJobEntry, entry_id)
        if not quick_entry_allowed(entry.entry_type):
            abort(403)
        if job.invoice_id and entry.entry_type in {"Charge", "Payment"}:
            flash("This repair has been invoiced, so its charges and payments are locked.", "warning")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        if entry.entry_type == "Charge" and job.charged - Decimal(str(entry.amount)) < job.paid:
            flash("This charge cannot be removed because payments already exceed the remaining charges.", "danger")
            return redirect(url_for("quick_job_detail", job_id=job.id))
        db.session.delete(entry)
        db.session.commit()
        flash("Entry removed.", "success")
        return redirect(url_for("quick_job_detail", job_id=job.id))

    @app.get("/quick-jobs/<int:job_id>/bill.pdf")
    @permission_required("quickjobs.view")
    def quick_job_pdf(job_id):
        job = db.get_or_404(QuickJob, job_id)
        return send_file(io.BytesIO(build_quick_job_pdf(job)), mimetype="application/pdf", as_attachment=True,
                         download_name=f"{job.job_ref.replace('/', '-')}.pdf")

    # ---- Sales & profit --------------------------------------------------
    @app.route("/sales")
    @permission_required("sales.view")
    def sales():
        today = local_today()
        period = request.args.get("period", "month")
        start_raw, end_raw = request.args.get("from", "").strip(), request.args.get("to", "").strip()
        if period == "today":
            start = end = today
        elif period == "week":
            start, end = today - timedelta(days=today.weekday()), today
        elif period == "year":
            start, end = date(today.year, 1, 1), today
        elif period == "custom" and (start_raw or end_raw):
            start = parse_date(start_raw) or date(today.year, today.month, 1)
            end = parse_date(end_raw) or today
            if end < start:
                flash("The end date was earlier than the start date, so the two were swapped.", "warning")
                start, end = end, start
        else:
            period, start, end = "month", date(today.year, today.month, 1), today
        zero = Decimal("0.00")

        qj_rows = (db.session.query(QuickJobEntry.entry_date, QuickJobEntry.entry_type, func.coalesce(func.sum(QuickJobEntry.amount), 0))
                   .join(QuickJob, QuickJob.id == QuickJobEntry.job_id)
                   .filter(QuickJob.status != "Cancelled", QuickJobEntry.entry_date >= start, QuickJobEntry.entry_date <= end)
                   .group_by(QuickJobEntry.entry_date, QuickJobEntry.entry_type).all())
        daily = {}
        qj = {"Charge": zero, "Cost": zero, "Payment": zero}
        for entry_date, entry_type, amount in qj_rows:
            bucket = daily.setdefault(entry_date, {"Charge": zero, "Cost": zero, "Payment": zero})
            bucket[entry_type] = Decimal(str(amount))
            qj[entry_type] += Decimal(str(amount))
        daily_rows = [{"date": d, "charged": v["Charge"], "cost": v["Cost"], "paid": v["Payment"],
                       "profit": v["Charge"] - v["Cost"]} for d, v in sorted(daily.items(), reverse=True)]

        job_sums = {}
        for job_id, entry_type, amount in (db.session.query(QuickJobEntry.job_id, QuickJobEntry.entry_type, func.coalesce(func.sum(QuickJobEntry.amount), 0))
                                           .join(QuickJob, QuickJob.id == QuickJobEntry.job_id)
                                           .filter(QuickJob.status != "Cancelled", QuickJobEntry.entry_date >= start, QuickJobEntry.entry_date <= end)
                                           .group_by(QuickJobEntry.job_id, QuickJobEntry.entry_type).all()):
            job_sums.setdefault(job_id, {"Charge": zero, "Cost": zero, "Payment": zero})[entry_type] = Decimal(str(amount))
        job_objects = {job.id: job for job in QuickJob.query.filter(QuickJob.id.in_(list(job_sums))).all()} if job_sums else {}
        job_rows = sorted(
            ({"job": job_objects[jid], "charged": v["Charge"], "cost": v["Cost"], "paid": v["Payment"], "profit": v["Charge"] - v["Cost"]}
             for jid, v in job_sums.items() if jid in job_objects and (v["Charge"] or v["Cost"])),
            key=lambda row: (row["job"].job_date, row["job"].id), reverse=True)[:100]

        can_costs = has_permission(current_user, "costs.view")
        invoiced = {c: Decimal(str(a)) for c, a in db.session.query(Invoice.currency, func.coalesce(func.sum(Invoice.subtotal - Invoice.discount_amount), 0))
                    .filter(Invoice.status.in_(("Issued", "Partially Paid", "Paid")), Invoice.invoice_date >= start, Invoice.invoice_date <= end,
                            Invoice.id.notin_(db.session.query(QuickJob.invoice_id).filter(QuickJob.invoice_id.isnot(None))))
                    .group_by(Invoice.currency).all()}
        collected = {c: Decimal(str(a)) for c, a in db.session.query(Invoice.currency, func.coalesce(func.sum(Payment.amount), 0))
                     .join(Invoice, Payment.invoice_id == Invoice.id)
                     .filter(Payment.payment_date >= start, Payment.payment_date <= end).group_by(Invoice.currency).all()}
        project_costs = {c: Decimal(str(a)) for c, a in db.session.query(ProjectCost.currency, func.coalesce(func.sum(ProjectCost.amount), 0))
                         .filter(ProjectCost.cost_date >= start, ProjectCost.cost_date <= end).group_by(ProjectCost.currency).all()} if can_costs else {}
        currencies = sorted(set(invoiced) | set(collected) | set(project_costs) | {"LKR"})
        project_rows = [{"currency": c, "invoiced": invoiced.get(c, zero), "collected": collected.get(c, zero),
                         "costs": project_costs.get(c, zero) if can_costs else None,
                         "profit": (invoiced.get(c, zero) - project_costs.get(c, zero)) if can_costs else None}
                        for c in currencies if c == "LKR" or invoiced.get(c) or collected.get(c) or project_costs.get(c)]
        lkr = next(row for row in project_rows if row["currency"] == "LKR")
        combined = {
            "sales": lkr["invoiced"] + qj["Charge"], "collected": lkr["collected"] + qj["Payment"],
            "profit": (lkr["profit"] + qj["Charge"] - qj["Cost"]) if can_costs else None,
        }
        return render_template("sales.html", start=start, end=end, period=period, qj=qj, qj_profit=qj["Charge"] - qj["Cost"],
                               daily_rows=daily_rows, job_rows=job_rows, project_rows=project_rows, combined=combined,
                               can_costs=can_costs)

    # ---- Purchase orders ---------------------------------------------------
    @app.route("/purchase-orders", methods=["GET", "POST"])
    @permission_required("inventory.purchase")
    def purchase_orders():
        def render_page(form_data):
            orders = PurchaseOrder.query.order_by(PurchaseOrder.created_at.desc()).limit(250).all()
            suppliers = Supplier.query.filter_by(active=True).order_by(Supplier.name.asc()).all()
            items = InventoryItem.query.filter_by(active=True).order_by(InventoryItem.name.asc()).all()
            projects = Project.query.filter(Project.status.notin_(["Cancelled", "Completed"])).order_by(Project.created_at.desc()).all()
            return render_template("purchase_orders.html", orders=orders, suppliers=suppliers, items=items,
                                   projects=projects, form_data=form_data,
                                   form_lines=list(zip(form_data.getlist("item_id"), form_data.getlist("new_item_name"),
                                                       form_data.getlist("new_item_unit"), form_data.getlist("quantity"),
                                                       form_data.getlist("unit_cost"))) if hasattr(form_data, "getlist") else [])

        if request.method != "POST":
            return render_page({})
        try:
            currency = request.form.get("currency", "LKR").upper()
            if currency not in CURRENCIES:
                raise ValueError("Select a supported currency.")
            supplier_id = request.form.get("supplier_id", type=int)
            new_supplier_name = request.form.get("new_supplier_name", "").strip()
            if supplier_id:
                supplier = db.session.get(Supplier, supplier_id)
                if not supplier or not supplier.active:
                    raise ValueError("Select an active supplier.")
            elif new_supplier_name:
                supplier = Supplier.query.filter(func.lower(Supplier.name) == new_supplier_name.lower()).first()
                if supplier is None:
                    supplier = Supplier(name=new_supplier_name[:180], created_by_id=current_user.id)
                    db.session.add(supplier)
                    db.session.flush()
                elif not supplier.active:
                    raise ValueError(f"Supplier {supplier.name} is inactive. Reactivate it or choose another supplier.")
            else:
                raise ValueError("Choose a supplier from the list, or type a new supplier name.")
            project_id = request.form.get("project_id", type=int)
            project = db.session.get(Project, project_id) if project_id else None
            if project_id and not project:
                raise ValueError("The selected project could not be found.")
            if project and project.source_quotation and project.source_quotation.currency != currency:
                raise ValueError(f"This project is tracked in {project.source_quotation.currency}. Create the purchase order in the same currency.")
            expected_date = parse_date_checked(request.form.get("expected_date"), "expected delivery date")
            item_ids = request.form.getlist("item_id")
            new_names = request.form.getlist("new_item_name")
            new_units = request.form.getlist("new_item_unit")
            quantities = request.form.getlist("quantity")
            unit_costs = request.form.getlist("unit_cost")
            lines = []
            for idx in range(max(len(item_ids), len(new_names), len(quantities), len(unit_costs))):
                item_raw = (item_ids[idx] if idx < len(item_ids) else "").strip()
                new_name = (new_names[idx] if idx < len(new_names) else "").strip()
                quantity_raw = (quantities[idx] if idx < len(quantities) else "").strip()
                if not item_raw and not new_name:
                    continue  # empty row
                quantity = parse_quantity(quantity_raw, f"quantity on line {idx + 1}")
                unit_cost = money((unit_costs[idx] if idx < len(unit_costs) else "") or "0")
                if item_raw:
                    try:
                        item = db.session.get(InventoryItem, int(item_raw))
                    except ValueError:
                        item = None
                    if not item or not item.active:
                        raise ValueError(f"Line {idx + 1}: the selected stock item is unavailable.")
                    if item.currency != currency:
                        raise ValueError(f"Line {idx + 1}: {item.name} is tracked in {item.currency}. Choose {item.currency} as the order currency, or pick another item.")
                else:
                    item = InventoryItem.query.filter(func.lower(InventoryItem.name) == new_name.lower(), InventoryItem.currency == currency).first()
                    if item is None:
                        unit = ((new_units[idx] if idx < len(new_units) else "") or "pcs").strip()[:32] or "pcs"
                        item = InventoryItem(name=new_name[:180], unit=unit, currency=currency, created_by_id=current_user.id)
                        db.session.add(item)
                        db.session.flush()
                lines.append((item, quantity, unit_cost))
            if not lines:
                raise ValueError("Add at least one line: choose a stock item (or type a new item name) and enter a quantity.")
            order = PurchaseOrder(
                supplier_id=supplier.id, project_id=project.id if project else None, order_date=local_today(),
                expected_date=expected_date, currency=currency, status="Ordered",
                reference=request.form.get("reference", "").strip()[:120] or None,
                notes=request.form.get("notes", "").strip() or None, created_by_id=current_user.id,
            )
            db.session.add(order)
            db.session.flush()
            order.order_ref = f"FP/PO/{local_today().year}/{order.id:05d}"
            for item, quantity, unit_cost in lines:
                db.session.add(PurchaseOrderItem(purchase_order_id=order.id, item_id=item.id, ordered_qty=quantity,
                                                 received_qty=0, unit_cost=unit_cost))
            notify_management("Purchase order created", f"{order.order_ref} raised for {supplier.name}.",
                              "Inventory", url_for("purchase_orders"), f"purchase-order-created:{order.id}", current_user.id)
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return render_page(request.form)
        flash(f"Purchase order {order.order_ref} created. Download the PDF to send it to the supplier.", "success")
        return redirect(url_for("purchase_orders") + f"#po-{order.id}")

    @app.get("/purchase-orders/<int:order_id>/pdf")
    @permission_required("inventory.purchase")
    def purchase_order_pdf(order_id):
        order = db.get_or_404(PurchaseOrder, order_id)
        return send_file(io.BytesIO(build_purchase_order_pdf(order)), mimetype="application/pdf", as_attachment=True,
                         download_name=f"{order.order_ref.replace('/', '-')}.pdf")

    @app.post("/purchase-orders/<int:order_id>/cancel")
    @permission_required("inventory.purchase")
    def cancel_purchase_order(order_id):
        order = db.get_or_404(PurchaseOrder, order_id)
        if order.status in {"Received", "Cancelled"} or any(Decimal(str(line.received_qty or 0)) > 0 for line in order.items):
            flash("Only purchase orders with nothing received yet can be cancelled.", "warning")
        else:
            order.status = "Cancelled"
            db.session.commit()
            flash(f"Purchase order {order.order_ref} cancelled.", "success")
        return redirect(url_for("purchase_orders"))

    # ---- Access control matrix ---------------------------------------------
    @app.route("/team/permissions", methods=["GET", "POST"])
    @permission_required("users.permissions_manage")
    def manage_team_permissions():
        is_owner = current_user.role == "owner"
        allowed_roles = {"management", "technical", "worker"} if is_owner else {"technical", "worker"}
        manageable_users = [u for u in User.query.filter(User.role != "owner").order_by(User.role.asc(), User.full_name.asc()).all()
                            if u.role in allowed_roles]
        selected_id = request.values.get("user_id", type=int)
        selected_user = next((u for u in manageable_users if u.id == selected_id), None)
        catalog_keys = set(GRANTABLE_BY_MANAGEMENT)
        if request.method == "POST":
            target = next((u for u in manageable_users if u.id == request.form.get("user_id", type=int)), None)
            if not target:
                abort(404)
            role_defaults = set(ROLE_PERMISSIONS.get(target.role, set())) & catalog_keys
            if request.form.get("reset") == "1":
                new_extras, new_denied = set(), set()
            else:
                submitted = set(request.form.getlist("permissions"))
                if submitted - catalog_keys:
                    abort(400)
                # Hard rules (e.g. workers can never assign) cannot be switched on.
                submitted -= blocked_for_role(target.role)
                # Delegation is limited to capabilities the acting user already has.
                # Only abilities that are being newly switched ON need to be checked:
                # the form always re-submits the person's existing role abilities, which
                # a manager may not hold personally (e.g. a technician's assigned-work access).
                newly_granted = submitted - (set(permissions_for(target)) & catalog_keys)
                if not is_owner and any(not has_permission(current_user, key) for key in newly_granted):
                    abort(403)
                if not is_owner and newly_granted & OWNER_ONLY_DELEGATION:
                    abort(403)
                new_extras = submitted - role_defaults
                new_denied = role_defaults - submitted
            before = permissions_for(target)
            target.extra_permissions = json.dumps(sorted(new_extras))
            target.denied_permissions = json.dumps(sorted(new_denied))
            after = permissions_for(target)
            for key in sorted(catalog_keys):
                if (key in before) != (key in after):
                    db.session.add(UserPermissionHistory(user_id=target.id, permission_key=key, granted=key in after, changed_by_id=current_user.id))
            db.session.commit()
            flash(f"Access updated for {target.full_name}.", "success")
            return redirect(url_for("manage_team_permissions", user_id=target.id))
        if selected_user is None and manageable_users:
            selected_user = manageable_users[0]
        history = (UserPermissionHistory.query.filter_by(user_id=selected_user.id).order_by(UserPermissionHistory.created_at.desc()).limit(30).all()
                   if selected_user else [])
        role_order = ["owner", "management", "technical", "worker"]
        def role_has(role, key):
            granted = ROLE_PERMISSIONS.get(role, set())
            return "*" in granted or key in granted
        role_matrix = [(label, [(key, GRANTABLE_BY_MANAGEMENT[key], {r: role_has(r, key) and key not in blocked_for_role(r) for r in role_order})
                                for key in keys if key in GRANTABLE_BY_MANAGEMENT])
                       for label, keys in PERMISSION_GROUPS]
        user_stats = {}
        for person in manageable_users:
            user_stats[person.id] = {
                "added": len(extra_permissions_for(person) - set(ROLE_PERMISSIONS.get(person.role, set()))),
                "removed": len(denied_permissions_for(person)),
                "total": len(permissions_for(person) & catalog_keys),
            }
        overview = {
            "people": len(manageable_users),
            "active": sum(1 for u in manageable_users if u.active),
            "customised": sum(1 for u in manageable_users if user_stats[u.id]["added"] or user_stats[u.id]["removed"]),
            "by_role": {r: sum(1 for u in manageable_users if u.role == r) for r in ("management", "technical", "worker")},
            "abilities": len(catalog_keys),
        }
        return render_template(
            "team_permissions.html", users=manageable_users, selected_user=selected_user,
            role_order=role_order, role_matrix=role_matrix, user_stats=user_stats, overview=overview,
            blocked_permissions=blocked_for_role(selected_user.role) if selected_user else set(),
            can_edit_selected=bool(selected_user),
            effective_permissions=permissions_for(selected_user) if selected_user else set(),
            role_defaults=(set(ROLE_PERMISSIONS.get(selected_user.role, set())) & catalog_keys) if selected_user else set(),
            permission_catalog=GRANTABLE_BY_MANAGEMENT, permission_groups=PERMISSION_GROUPS,
            dependency_map={k: sorted(v) for k, v in PERMISSION_DEPENDENCIES.items()},
            permission_history=history, is_owner=is_owner,
            acting_permissions=(catalog_keys if is_owner else {k for k in catalog_keys if has_permission(current_user, k) and k not in OWNER_ONLY_DELEGATION}),
        )


    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", code=403, message="You do not have permission to access this page."), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", code=404, message="The page or record you are looking for could not be found."), 404

    return app


app = create_app()

if __name__ == "__main__":
    if not app.config["PRODUCTION"]:
        with app.app_context():
            migrate_database()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=app.config["DEBUG"])
