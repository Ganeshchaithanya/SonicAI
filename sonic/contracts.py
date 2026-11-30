from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator

Language = Literal["en-IN", "hi-IN", "kn-IN", "ta-IN", "te-IN"]
Role = Literal["worker", "contractor", "engineer"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Money = Annotated[int, Field(ge=0, le=2_000_000_000, strict=True)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Profile(Contract):
    name: Short = Field(max_length=100)
    language: Language


class ProfileUpdate(Contract):
    name: Short | None = Field(default=None, max_length=100)
    language: Language | None = None
    trade: Short | None = None
    region: Short | None = None


class ProfileRegistration(Profile):
    trade: Short | None = None
    region: Short | None = None


class DirectoryPreference(Contract):
    listed: StrictBool


class StaffingRequest(Contract):
    title: Short
    trade: Short
    starts_on: date
    openings: Annotated[int, Field(gt=0, le=1000, strict=True)]
    description: Note


class DesignRequest(Contract):
    title: Short
    description: Note


class RoadmapMilestone(Contract):
    title: Short
    starts_on: date
    ends_on: date


class EngineeringRoadmap(Contract):
    target: UUID
    title: Short
    required_items: list[Short] = Field(min_length=1, max_length=35)
    milestones: list[RoadmapMilestone] = Field(min_length=1, max_length=24)


class ProjectDraft(Contract):
    name: Short
    site: Note = Field(max_length=250)
    budget_paise: Money


class Command(Contract):
    kind: str = Field(max_length=40)
    data: dict
    request_id: UUID
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def require_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value


class Transcript(Contract):
    text: str = Field(min_length=1, max_length=4000)


class WisprMeetingSearch(Contract):
    query: Short


class WisprReportSource(Contract):
    meeting_id: Short


class Intent(Contract):
    kind: str
    data: dict


class VoiceResult(Contract):
    intents: list[Intent] = Field(max_length=8)
    reply: str = Field(max_length=500)


class Speech(Contract):
    text: Note
    allow_cloud: StrictBool = True


class Empty(Contract):
    pass


class Plan(Contract):
    title: Short
    scope: Note
    estimated_cost_paise: Money
    requires_engineer_signoff: bool = True


class Reference(Contract):
    target: UUID


class Decision(Reference):
    accept: bool
    reason: Note


class Assignment(Contract):
    plan: UUID
    worker: UUID
    day: date
    task: Note


class Meal(Contract):
    day: date
    choice: Short
    quantity: int = Field(ge=1, le=10, strict=True)


class ServiceDay(Contract):
    day: date


class MealBatch(Contract):
    hotel: Short
    selections: list[UUID] = Field(min_length=1, max_length=100)


class MealFulfillment(Reference):
    status: Literal["hotel_accepted", "preparing", "delivered", "cancelled"]
    provider_reference: Short


class Overtime(Contract):
    worker: UUID
    day: date
    minutes: int = Field(ge=1, le=240, strict=True)


class OvertimeConsent(Reference):
    accept: StrictBool
    reason: Note | None = None


class Equipment(Contract):
    equipment: Short
    status: Literal["available", "unavailable", "maintenance"]
    detail: Note


class RentalTerms(Contract):
    unit: Literal["hour", "day"]
    rate_paise: Money
    return_by: date


class EquipmentRegistration(Contract):
    tag: Short
    name: Short
    category: Short
    capacity: Short
    ownership: Literal["owned", "rented", "third_party"]
    location: Short
    required_qualification: Short | None = None
    operator_not_required: StrictBool = False
    rental: RentalTerms | None = None
    availability: Literal["available", "reserved", "in_use", "broken", "maintenance", "unavailable"] = "unavailable"


class EquipmentReference(Contract):
    asset: UUID


class EquipmentOperatorRequirement(EquipmentReference):
    required_qualification: Short | None = None
    operator_not_required: StrictBool = False
    evidence: Note


class EquipmentStatus(EquipmentReference):
    availability: Literal["available", "reserved", "in_use", "broken", "maintenance", "unavailable", "returned"]
    location: Short
    expected_restoration: date | None = None
    evidence: Note


class EquipmentFault(EquipmentReference):
    observation: Note
    safety_defect: StrictBool = True


class EquipmentInspection(EquipmentReference):
    result: Literal["passed", "failed"]
    certificate: Short
    valid_through: date
    next_service: date | None = None
    resolves: list[UUID] = Field(default_factory=list, max_length=40)


class EquipmentUsage(EquipmentReference):
    day: date
    operating_minutes: int = Field(ge=0, le=1440, strict=True)
    downtime_minutes: int = Field(ge=0, le=1440, strict=True)
    operating_cost_paise: Money = 0
    evidence: Note


class WorkerQualification(Contract):
    worker: UUID
    qualification: Short
    certificate: Short
    valid_through: date


class WorkerAvailability(Contract):
    worker: UUID
    day: date
    available: StrictBool


Minutes = Annotated[int, Field(ge=480, le=1020, strict=True)]
Units = Annotated[int, Field(gt=0, le=1_000_000, strict=True)]


class EquipmentReservation(EquipmentReference):
    day: date
    start_minute: Minutes
    end_minute: Minutes
    purpose: Note


class MaterialMovement(Contract):
    sku: Short = Field(description="Approved specification and unit identifier, e.g. CEMENT-OPC53-BAG")
    direction: Literal["received", "consumed"]
    quantity: Units
    evidence: Note


class Activity(Contract):
    plan: UUID
    title: Short
    planned_day: date
    duration_minutes: int = Field(gt=0, le=540, strict=True)
    priority: int = Field(default=1, ge=1, le=10, strict=True)
    predecessors: list[UUID] = Field(default_factory=list, max_length=20)
    equipment: list[UUID] = Field(default_factory=list, max_length=12)
    workers: list[UUID] = Field(min_length=1, max_length=30)
    materials: dict[Short, Units] = Field(default_factory=dict, max_length=30)


class ActivityAllocation(Reference):
    day: date
    start_minute: Minutes


class ActivityVerification(Reference):
    quantity: float = Field(gt=0)
    unit: Short
    evidence: Note


class ProjectTransition(Contract):
    reason: Note


class ProjectClosure(ProjectTransition):
    outcome: Literal["completed", "incomplete"]
    handover_reference: Short


class Purchase(Contract):
    rate: UUID | None = None
    item: Short | None = None
    quantity: int = Field(gt=0, le=100000, strict=True)
    unit: Short | None = None
    supplier: Short | None = None
    quote_reference: Short | None = None
    cost_paise: Money | None = None


class ProviderRate(Contract):
    category: Literal["food", "items"]
    provider: Short
    item: Short
    unit: Short
    unit_paise: Money
    quote_reference: Short
    valid_through: date


class Arrival(Reference):
    evidence: Note


class Payment(Contract):
    worker: UUID
    amount_paise: Money
    external_reference: Short
    pay_type: Literal["regular", "overtime"] | None = None


class SiteExpense(Contract):
    category: Literal["lunch", "medical"]
    amount_paise: Annotated[int, Field(gt=0, le=2_000_000_000, strict=True)]
    external_reference: Short = Field(description="Accounting reference only. Exclude names and medical details.")


class Work(Contract):
    assignment: UUID
    quantity: float = Field(gt=0)
    unit: Short
    evidence: Note


class LanguageChange(Contract):
    language: Language


class ReportRequest(Contract):
    day: date
    work_performed: list[Note] = Field(default_factory=list, max_length=15)
    resources_used: list[Note] = Field(default_factory=list, max_length=15)
    dictated_notes: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)] | None = None
    executive_summary: Note | None = None
    weather_am: Short | None = None
    weather_pm: Short | None = None
    observations: list[Note] = Field(default_factory=list, max_length=15)
    delays: list[Note] = Field(default_factory=list, max_length=15)
    safety_observations: list[Note] = Field(default_factory=list, max_length=15)
    change_notes: list[Note] = Field(default_factory=list, max_length=15)


class LocationShare(Contract):
    consent: Literal[True]
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
