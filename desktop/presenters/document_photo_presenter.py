"""Manual in-salon document photo workflow."""

import shutil
from pathlib import Path

from desktop.api_client.rest_client import RestApiClient
from desktop.hardware.camera_service import DocumentCropper, UsbCameraService
from desktop.hardware.dto import DocumentStandard, ImportedPhoto, PrintJob, PrintResult
from desktop.hardware.printer_service import WindowsPrinterService


class DocumentPhotoPresenter:
    """Manage a local photograph until an employee confirms the in-salon order."""

    def __init__(
        self,
        api: RestApiClient,
        camera: UsbCameraService,
        cropper: DocumentCropper,
        printer: WindowsPrinterService,
    ) -> None:
        self.api = api
        self.camera = camera
        self.cropper = cropper
        self.printer = printer
        self.photo: ImportedPhoto | None = None
        self.cropped: str | None = None
        self.order: dict | None = None
        self.deferred_pickup_code: str | None = None
        self._standard: DocumentStandard | None = None
        self._copies = 0

    def import_photo(self, path: str | None = None) -> tuple[ImportedPhoto, bytes]:
        """Verify and preview a new copy while keeping any previous image on failure."""
        photo = self.camera.import_from_path(path) if path else self.camera.import_latest_photo()
        try:
            preview = self.cropper.preview(photo.local_file_path)
        except (OSError, ValueError):
            Path(photo.local_file_path).unlink(missing_ok=True)
            raise
        self.reset()
        self.photo = photo
        return photo, preview

    def export_for_editing(self, destination: str) -> None:
        """Copy the imported original to the employee's selected edit location."""
        if self.photo is None:
            raise ValueError("Сначала импортируйте снимок.")
        shutil.copyfile(self.photo.local_file_path, destination)

    def quote(self, standard: DocumentStandard, copies: int) -> str:
        """Return the backend's price for the selected template and quantity."""
        return str(self.api.document_quote(standard, copies)["total_price"])

    def confirm_and_print(
        self,
        standard: DocumentStandard,
        copies: int,
        crop_box: tuple[int, int, int, int],
        printer_name: str,
    ) -> tuple[dict, PrintResult]:
        """Create exactly one order for the captured image and attempt printing."""
        if self.order is not None:
            raise ValueError("Заказ уже создан. Для повторной печати используйте его карточку.")
        if self.photo is None:
            raise ValueError("Сначала импортируйте снимок.")
        if self.cropped:
            Path(self.cropped).unlink(missing_ok=True)
        self.cropped = self.cropper.crop_and_resize(self.photo.local_file_path, standard, crop_box)
        self.order = self.api.create_document_order(self.cropped, standard, copies)
        self.deferred_pickup_code = self.order.get("pickup_code")
        self._standard = standard
        self._copies = copies
        return self.order, self.retry_print(printer_name)

    def retry_print(self, printer_name: str) -> PrintResult:
        """Reprint an unfinished document order without creating a duplicate."""
        if self.order is None or self.cropped is None or self._standard is None:
            raise ValueError("Сначала подтвердите заказ.")
        if self.order["status"] != "PRINTING":
            raise ValueError("Повторная печать доступна для заказа со статусом «В печати».")
        width, height = self._standard.size_cm
        return self.printer.send_to_print(
            PrintJob(
                self.cropped,
                printer_name,
                width,
                height,
                self._copies,
            )
        )

    def confirm_printed(self) -> dict:
        """Record the employee's confirmation that the physical output is ready."""
        if not self.order:
            raise ValueError("Сначала подтвердите заказ.")
        self.order = self.api.update_order_status(self.order["id"], "READY_FOR_PICKUP")
        return self.order

    def complete_now(self) -> dict:
        """Record an immediate paid handover after physical printing."""
        if not self.order:
            raise ValueError("Сначала подтвердите заказ.")
        self.order = self.api.complete_pickup(self.order["id"], "", paid=True, immediate=True)
        self.deferred_pickup_code = None
        return self.order

    def reset(self) -> None:
        """Discard scratch files and clear the session without deleting a server order."""
        if self.photo is not None:
            Path(self.photo.local_file_path).unlink(missing_ok=True)
        if self.cropped is not None:
            Path(self.cropped).unlink(missing_ok=True)
        self.photo = None
        self.cropped = None
        self.order = None
        self.deferred_pickup_code = None
        self._standard = None
        self._copies = 0
