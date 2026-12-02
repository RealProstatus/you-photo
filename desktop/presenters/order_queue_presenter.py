"""Workstation order actions shared by the queue and integration tests."""

from pathlib import Path
from tempfile import TemporaryDirectory

from desktop.api_client.rest_client import RestApiClient
from desktop.hardware.dto import PrintJob
from desktop.hardware.printer_service import WindowsPrinterService


class OrderQueuePresenter:
    """Keep order and file operations independent of Qt widgets."""

    def __init__(self, api_client: RestApiClient, printer_service: WindowsPrinterService) -> None:
        self.api = api_client
        self.printer = printer_service

    def refresh_queue(self, filters: dict | None = None) -> list[dict]:
        """Return the matching employee queue from the server."""
        return self.api.list_orders(filters)

    @staticmethod
    def _destination(directory: Path, name: str) -> Path:
        safe_name = Path(name.replace("\\", "/")).name
        if not safe_name or safe_name in {".", ".."}:
            safe_name = "фотография"
        initial = directory / safe_name
        destination = initial
        suffix_number = 1
        while destination.exists():
            destination = initial.with_name(f"{initial.stem}-{suffix_number}{initial.suffix}")
            suffix_number += 1
        return destination

    def download_order_photos(self, order_id: str, target_dir: str) -> list[Path]:
        """Save each authorized order photo without replacing an existing file."""
        directory = Path(target_dir)
        if not directory.is_dir():
            raise ValueError("Выберите существующую папку для сохранения фотографий.")
        files = self.api.get_order(order_id)["photos"]
        downloads = []
        for photo in files:
            if url := photo.get("download_url"):
                destination = self._destination(directory, photo["original_name"])
                downloads.append(self.api.download_photo(url, destination))
        return downloads

    def print_order(self, order_id: str, printer_name: str) -> list[int]:
        """Queue all printable items using their stored output sizes and quantities."""
        order = self.api.get_order(order_id)
        if order["status"] != "PRINTING":
            raise ValueError("Перед печатью переведите заказ в статус «В печати».")
        photos = {str(photo["id"]): photo for photo in order["photos"]}
        jobs = []
        with TemporaryDirectory(prefix="youphoto-print-") as workdir:
            for item in order["items"]:
                photo = photos.get(str(item["photo_id"]))
                if photo is None or not photo.get("download_url"):
                    raise ValueError("Для одной из позиций исходная фотография недоступна.")
                path = self._destination(Path(workdir), photo["original_name"])
                self.api.download_photo(photo["download_url"], path)
                result = self.printer.send_to_print(
                    PrintJob(
                        str(path),
                        printer_name,
                        float(item["width_cm"]),
                        float(item["height_cm"]),
                        int(item["quantity"]),
                    )
                )
                if not result.is_success:
                    prefix = f"Уже отправлено заданий: {len(jobs)}. " if jobs else ""
                    raise RuntimeError(prefix + result.error_message)
                jobs.append(result.spooler_job_id)
        return jobs
