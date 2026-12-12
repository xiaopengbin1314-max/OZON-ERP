from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventSource(StrictModel):
    app_version: str = Field(max_length=32)
    task_id: str = Field(min_length=1, max_length=128)
    row_id: str = Field(min_length=1, max_length=128)
    revision: int = Field(gt=0, le=2147483647, strict=True)


class IntakeEvent(StrictModel):
    event_id: UUID
    adapter: str = Field(max_length=64)
    operation: Literal["upsert"]
    observed_at: datetime
    source: EventSource
    data: dict[str, Any]

    @field_validator("observed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("observed_at 必须包含时区")
        return value


class IntakeBatch(StrictModel):
    schema_version: Literal["1.0"]
    connector_id: UUID
    batch_id: UUID
    events: list[IntakeEvent] = Field(min_length=1, max_length=100)


class VerificationUpdate(StrictModel):
    status: Literal["unconfirmed", "confirmed", "mismatch"]
    version: int = Field(gt=0)


class VerificationItem(StrictModel):
    asset_id: str = Field(min_length=1, max_length=32)
    status: Literal["unconfirmed", "confirmed", "mismatch"] | None = None
    source_id: str | None = Field(default=None, max_length=32)
    selected_source_key: str | None = Field(default=None, max_length=64)
    version: int | None = Field(default=None, gt=0)


class VerificationBatch(StrictModel):
    items: list[VerificationItem] = Field(min_length=1, max_length=500)


class WorkbenchFields(StrictModel):
    version: int = Field(gt=0)
    sale_price_rub: Decimal | None = Field(default=None, ge=0)
    purchase_price_cny: Decimal | None = Field(default=None, ge=0)
    domestic_freight_cny: Decimal | None = Field(default=None, ge=0)
    label_fee_cny: Decimal | None = Field(default=None, ge=0)
    freight_cny: Decimal | None = Field(default=None, ge=0)
    last_mile_fee_cny: Decimal | None = Field(default=None, ge=0)
    ad_fee_rate: Decimal | None = Field(default=None, ge=0, le=1)
    other_fee_rate: Decimal | None = Field(default=None, ge=0, le=1)
    target_profit_rate: Decimal | None = Field(default=None, ge=0, le=1)
    target_profit_cny: Decimal | None = Field(default=None, ge=0)
    cny_to_rub: Decimal | None = Field(default=None, gt=0, le=100000)


class SourceSwitch(StrictModel):
    source_key: str = Field(min_length=1, max_length=64)


class IdsRequest(StrictModel):
    ids: list[str] = Field(min_length=1, max_length=500)


class ToCatalogRequest(StrictModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    enrich: bool = True


class InquiryConfigBody(StrictModel):
    enabled: bool = False
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    startTime: str = Field(default="08:00", max_length=8)
    endTime: str = Field(default="17:00", max_length=8)
    question: str = Field(default="", max_length=1000)
    batchSize: int = Field(default=5, ge=1, le=50)
    dailyLimit: int = Field(default=200, ge=1, le=100000)


class SafetyTier(StrictModel):
    minPriceRatio: Decimal = Field(ge=0, le=100)
    level: Literal["safe", "warn", "risk", "danger"]


class SafetyConfigBody(StrictModel):
    tiers: list[SafetyTier] = Field(default_factory=list, max_length=20)


class InquiryDimensionsBody(StrictModel):
    length_mm: Decimal | None = Field(default=None, ge=0, le=100000)
    width_mm: Decimal | None = Field(default=None, ge=0, le=100000)
    height_mm: Decimal | None = Field(default=None, ge=0, le=100000)
    weight: Decimal | None = Field(default=None, ge=0, le=1000000)


class InquiryRecordsDelete(StrictModel):
    offer_ids: list[str] = Field(default_factory=list, max_length=500)


class ConnectorCreate(StrictModel):
    name: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=255)


class ConnectorUpdate(StrictModel):
    name: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=255)
    enabled: bool | None = None


class StorePublishTarget(StrictModel):
    storeId: int | str
    warehouseId: int | None = None
    stock: int | None = Field(default=None, ge=0)
    count: int | None = Field(default=None, ge=0)
    assetIds: list[str] = Field(default_factory=list)


class PublishAssetsRequest(StrictModel):
    ids: list[str] = Field(default_factory=list, max_length=2000)
    storeId: int | str | None = None
    warehouseId: int | None = None
    stock: int | None = Field(default=None, ge=0)
    publisher: str = Field(default="", max_length=64)
    mode: Literal["single", "quota_fill", "average", "full_copy", "manual"] = "single"
    targets: list[StorePublishTarget] = Field(default_factory=list)
