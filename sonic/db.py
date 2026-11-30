import hashlib
import os
import secrets
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def identifier():
    return str(uuid4())


def now():
    return datetime.now(timezone.utc)


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(12))
    language: Mapped[str] = mapped_column(String(5))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)


class UserDetails(Base):
    __tablename__ = "user_details"
    user: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    trade: Mapped[str | None] = mapped_column(String(120), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)


class WorkerListing(Base):
    __tablename__ = "worker_listings"
    user: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class StaffingCall(Base):
    __tablename__ = "staffing_calls"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    trade: Mapped[str] = mapped_column(String(120))
    starts_on: Mapped[str] = mapped_column(String(10))
    openings: Mapped[int]
    description: Mapped[str] = mapped_column(String(500))
    open: Mapped[bool] = mapped_column(default=True)


class StaffingInterest(Base):
    __tablename__ = "staffing_interest"
    call: Mapped[str] = mapped_column(ForeignKey("staffing_calls.id"), primary_key=True)
    worker: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    owner: Mapped[str] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(120))
    site: Mapped[str] = mapped_column(String(250))
    budget_paise: Mapped[int]


class Member(Base):
    __tablename__ = "members"
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    user: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class ProjectDocument(Base):
    __tablename__ = "project_documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=identifier)
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(200))
    contents: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    size: Mapped[int]
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("project", "actor", "request_id"),)
    number: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=identifier)
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    actor: Mapped[str] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[str] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict] = mapped_column(JSON)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Report(Base):
    __tablename__ = "reports"
    event: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class ReportInput(Base):
    __tablename__ = "report_inputs"
    event: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    context: Mapped[dict] = mapped_column(JSON)


class EquipmentAsset(Base):
    __tablename__ = "equipment_assets"
    __table_args__ = (UniqueConstraint("owner", "tag"),)
    id: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    home: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    owner: Mapped[str] = mapped_column(ForeignKey("users.id"))
    tag: Mapped[str] = mapped_column(String(120))


class ProjectEquipment(Base):
    __tablename__ = "project_equipment"
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    equipment: Mapped[str] = mapped_column(ForeignKey("equipment_assets.id"), primary_key=True)


class EquipmentBooking(Base):
    __tablename__ = "equipment_bookings"
    event: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    equipment: Mapped[str] = mapped_column(ForeignKey("equipment_assets.id"), primary_key=True, index=True)
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    day: Mapped[str] = mapped_column(String(10), index=True)
    start: Mapped[int]
    end: Mapped[int]


class ShiftLocation(Base):
    __tablename__ = "shift_locations"
    project: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    worker: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    latitude: Mapped[float]
    longitude: Mapped[float]
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


engine = create_engine(os.environ.get("DATABASE_URL", "sqlite:///sonic.db"), pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


def create_user(db, name, role, language):
    token = secrets.token_urlsafe(32)
    user = User(name=name, role=role, language=language, token_hash=token_digest(token))
    db.add(user)
    db.flush()
    return user, token
