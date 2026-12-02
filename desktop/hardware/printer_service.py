"""Send a photo at its physical dimensions to the Windows print spooler."""

import itertools
import math
import sys
from contextlib import suppress
from pathlib import Path

from desktop.config import hardware_mock
from desktop.hardware.camera_service import photo_image
from desktop.hardware.dto import PrinterInfo, PrintJob, PrintResult


class WindowsPrinterService:
    """Provide Win32 printing and a deterministic local test adapter."""

    def __init__(self, *, mock_mode: bool | None = None, mock_online: bool = True) -> None:
        self.mock_mode = hardware_mock() if mock_mode is None else mock_mode
        self.mock_online = mock_online
        self._job_ids = itertools.count(1)

    def list_available_printers(self) -> list[PrinterInfo]:
        """List installed Windows printers and their readiness."""
        if self.mock_mode:
            return [PrinterInfo("Тестовый принтер", True, self.mock_online)]
        if sys.platform != "win32":
            return []

        import pywintypes
        import win32print

        try:
            default = win32print.GetDefaultPrinter()
        except pywintypes.error:
            default = ""
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        try:
            printers = win32print.EnumPrinters(flags, None, 2)
        except pywintypes.error as error:
            raise RuntimeError("Не удалось получить список принтеров Windows.") from error
        return [
            PrinterInfo(
                entry["pPrinterName"], entry["pPrinterName"] == default, self._online(entry)
            )
            for entry in printers
        ]

    def get_printer_status(self, printer_name: str) -> bool:
        """Check whether a named printer can accept a new job."""
        return any(
            printer.name == printer_name and printer.is_online
            for printer in self.list_available_printers()
        )

    def send_to_print(self, job: PrintJob) -> PrintResult:
        """Return the spooler ID after submitting the document and all copies."""
        try:
            if (
                not isinstance(job.copies, int)
                or isinstance(job.copies, bool)
                or job.copies < 1
                or not math.isfinite(job.width_cm)
                or job.width_cm <= 0
                or not math.isfinite(job.height_cm)
                or job.height_cm <= 0
            ):
                return PrintResult(False, error_message="Укажите положительный размер и тираж.")
            if not self.get_printer_status(job.printer_name):
                return PrintResult(
                    False,
                    error_message="Принтер не готов. Проверьте подключение, бумагу и очередь печати.",
                )
            with photo_image(Path(job.file_path)) as image:
                if self.mock_mode:
                    return PrintResult(True, next(self._job_ids))
                return PrintResult(True, self._spool(job, image))
        except (OSError, RuntimeError, ValueError, ImportError) as error:
            message = str(error) if isinstance(error, (RuntimeError, ValueError)) else ""
            return PrintResult(False, error_message=message or "Не удалось напечатать снимок.")

    @staticmethod
    def _online(entry: dict) -> bool:
        import win32print

        unavailable = (
            win32print.PRINTER_STATUS_PAUSED
            | win32print.PRINTER_STATUS_ERROR
            | win32print.PRINTER_STATUS_PAPER_JAM
            | win32print.PRINTER_STATUS_PAPER_OUT
            | win32print.PRINTER_STATUS_PAPER_PROBLEM
            | win32print.PRINTER_STATUS_OFFLINE
            | win32print.PRINTER_STATUS_NOT_AVAILABLE
            | win32print.PRINTER_STATUS_NO_TONER
            | win32print.PRINTER_STATUS_USER_INTERVENTION
            | win32print.PRINTER_STATUS_DOOR_OPEN
        )
        return not (
            entry["Status"] & unavailable
            or entry["Attributes"] & win32print.PRINTER_ATTRIBUTE_WORK_OFFLINE
        )

    @staticmethod
    def _spool(job: PrintJob, image) -> int:
        import pywintypes
        import win32con
        import win32gui
        import win32print
        from PIL import Image, ImageWin

        dc = None
        started = False
        try:
            dc = win32gui.CreateDC("WINSPOOL", job.printer_name, None)
            dpi_x = win32print.GetDeviceCaps(dc, win32con.LOGPIXELSX)
            dpi_y = win32print.GetDeviceCaps(dc, win32con.LOGPIXELSY)
            page_width = win32print.GetDeviceCaps(dc, win32con.HORZRES)
            page_height = win32print.GetDeviceCaps(dc, win32con.VERTRES)
            width = max(1, round(job.width_cm / 2.54 * dpi_x))
            height = max(1, round(job.height_cm / 2.54 * dpi_y))
            if width > page_width or height > page_height:
                if height > page_width or width > page_height or dpi_x != dpi_y:
                    raise ValueError("Размер фото не помещается на бумаге, настроенной в драйвере.")
                image = image.transpose(Image.Transpose.ROTATE_90)
                width, height = height, width
            left = (page_width - width) // 2
            top = (page_height - height) // 2
            bounds = (left, top, left + width, top + height)
            bitmap = ImageWin.Dib(image.convert("RGB"))
            # Use GDI StartDoc so the returned ID refers to the actual Windows job.
            job_id = win32print.StartDoc(dc, ("YouPhoto", None, None, 0))
            started = True
            for _ in range(job.copies):
                win32print.StartPage(dc)
                bitmap.draw(int(dc), bounds)
                win32print.EndPage(dc)
            win32print.EndDoc(dc)
            started = False
            return job_id
        except pywintypes.error as error:
            raise RuntimeError(
                "Драйвер печати вернул ошибку. Проверьте принтер и повторите."
            ) from error
        finally:
            if dc is not None:
                if started:
                    with suppress(pywintypes.error):
                        win32print.AbortDoc(dc)
                with suppress(pywintypes.error):
                    win32gui.DeleteDC(dc)
