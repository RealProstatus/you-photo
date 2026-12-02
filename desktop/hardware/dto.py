"""Device and document values shared by the desktop workflows."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class DocumentStandard(StrEnum):
    """Document formats accepted by the order API."""

    RF_PASSPORT_35x45 = "RF_PASSPORT_35x45"
    FOREIGN_PASSPORT_35x45 = "FOREIGN_PASSPORT_35x45"
    SCHENGEN_VISA_35x45 = "SCHENGEN_VISA_35x45"
    US_VISA_50x50 = "US_VISA_50x50"

    @property
    def label(self) -> str:
        """Return the localized format name shown by the workstation."""
        return {
            self.RF_PASSPORT_35x45: "Паспорт РФ · 35 × 45 мм",
            self.FOREIGN_PASSPORT_35x45: "Загранпаспорт · 35 × 45 мм",
            self.SCHENGEN_VISA_35x45: "Шенгенская виза · 35 × 45 мм",
            self.US_VISA_50x50: "Виза США · 50 × 50 мм",
        }[self]

    @property
    def size_px(self) -> tuple[int, int]:
        """Return the required 300 DPI raster dimensions."""
        return (591, 591) if self == self.US_VISA_50x50 else (413, 531)

    @property
    def size_cm(self) -> tuple[float, float]:
        """Return the physical size required for printing."""
        return (5.0, 5.0) if self == self.US_VISA_50x50 else (3.5, 4.5)


@dataclass(frozen=True)
class ImportedPhoto:
    """A verified local copy of a camera or disk image."""

    local_file_path: str
    width_px: int
    height_px: int
    captured_at: datetime


@dataclass(frozen=True)
class PrinterInfo:
    """A printer and its last known availability."""

    name: str
    is_default: bool
    is_online: bool


@dataclass(frozen=True)
class PrintJob:
    """A sized image and its requested copy count."""

    file_path: str
    printer_name: str
    width_cm: float
    height_cm: float
    copies: int


@dataclass(frozen=True)
class PrintResult:
    """The spooler result or a message suitable for an employee."""

    is_success: bool
    spooler_job_id: int = 0
    error_message: str = ""
