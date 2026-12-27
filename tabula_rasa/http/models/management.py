"""Management reporting projections. All monetary values travel as decimal strings."""

from datetime import date
from typing import Annotated

from pydantic import BeforeValidator

from tabula_rasa.application.management import Purpose

from .accounts import DecimalString
from .common import DTO
from .reporting import money

Amount = Annotated[DecimalString, BeforeValidator(money)]


class ManagementRules(DTO):
    include: list[str]
    exclude: list[str]
    roles: dict[str, Purpose]


class ReportTarget(DTO):
    id: str
    name: str


class ManagementLine(DTO):
    line: str
    target: str
    key: str
    category: bool
    date: date
    source: str
    kind: str
    reference: str
    description: str
    role: Purpose
    unmapped: bool
    amount: Amount
    selected: bool
    warning: str = ""


class CategoryDetail(ReportTarget):
    direct: dict[str, Amount]
    subtotal: dict[str, Amount]


class CapitalDetail(ReportTarget):
    values: dict[str, Amount]
    subtotal: dict[str, Amount] | None


class ManagementPeriod(DTO):
    totals: dict[str, Amount]
    categories: list[CategoryDetail]
    equity: list[CapitalDetail]
    aggregate: dict[str, Amount]
    detail: list[ManagementLine]
    issues: list[ManagementLine]


class ManagementReport(DTO):
    stale: bool
    targets: list[ReportTarget]
    periods: list[ManagementPeriod]
