"""Import camera images and apply the employee's manual document crop."""

import os
import shutil
import sys
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from desktop.config import hardware_mock
from desktop.hardware.dto import DocumentStandard, ImportedPhoto

FORMAT_SUFFIXES = {"JPEG": ".jpg", "PNG": ".png", "HEIF": ".heic", "HEIC": ".heic", "TIFF": ".tiff"}
SUPPORTED_SUFFIXES = {".jpg", ".jpeg", ".png", ".heif", ".heic", ".tif", ".tiff"}
MAX_PHOTO_BYTES = 50 * 1024 * 1024
register_heif_opener()


class CameraConnectionError(RuntimeError):
    """A camera or its storage could not be reached."""


class ImageIntegrityError(ValueError):
    """An uploaded or camera-supplied image could not be decoded safely."""


@contextmanager
def photo_image(path: Path):
    """Load a supported image in its visually correct orientation."""
    try:
        if not 0 < path.stat().st_size <= MAX_PHOTO_BYTES:
            raise ImageIntegrityError("Размер снимка должен быть от 1 байта до 50 МБ.")
        with Image.open(path) as source:
            if source.format not in FORMAT_SUFFIXES:
                raise ImageIntegrityError("Поддерживаются только JPEG, PNG, HEIC и TIFF.")
            image = ImageOps.exif_transpose(source)
            image.load()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        if isinstance(error, ImageIntegrityError):
            raise
        raise ImageIntegrityError(
            "Не удалось прочитать снимок. Проверьте файл или импортируйте заново."
        ) from error
    try:
        yield image
    finally:
        image.close()


class UsbCameraService:
    """Copy the latest camera image from WIA or a removable DCIM volume."""

    def __init__(
        self,
        work_directory: Path,
        *,
        mock_mode: bool | None = None,
        import_dir: Path | None = None,
    ) -> None:
        self.work_directory = Path(work_directory)
        self.mock_mode = hardware_mock() if mock_mode is None else mock_mode
        mock_path = os.getenv("YOUPHOTO_CAMERA_IMPORT_DIR")
        self.import_dir = Path(import_dir) if import_dir else Path(mock_path) if mock_path else None

    def is_camera_connected(self) -> bool:
        """Return whether the configured test source or a USB camera is present."""
        if self.import_dir is not None or self.mock_mode:
            return self.import_dir is not None and self.import_dir.is_dir()
        if sys.platform != "win32":
            return False
        if self._removable_sources():
            return True
        try:
            with self._wia_cameras() as cameras:
                return bool(cameras)
        except (ImportError, OSError, CameraConnectionError):
            return False

    def import_latest_photo(self) -> ImportedPhoto:
        """Copy the most recent available camera image into the scratch folder."""
        try:
            directories = (
                [self.import_dir] if self.import_dir is not None else self._removable_sources()
            )
            newest = max(
                (
                    path
                    for root in directories
                    for path in root.rglob("*")
                    if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
                ),
                key=lambda path: (path.stat().st_mtime, path.name),
                default=None,
            )
            if newest is not None:
                return self.import_from_path(newest)
            if not self.mock_mode and self.import_dir is None and sys.platform == "win32":
                return self._import_wia()
        except OSError as error:
            raise CameraConnectionError(
                "Связь с фотоаппаратом прервана. Повторите импорт."
            ) from error
        raise CameraConnectionError(
            "Фотоаппарат не обнаружен или на нём нет снимков. Проверьте USB или выберите файл."
        )

    def import_from_path(self, source: Path | str) -> ImportedPhoto:
        """Validate and copy a disk image without modifying the original."""
        source = Path(source)
        stamp = datetime.fromtimestamp(source.stat().st_mtime, tz=UTC)
        with photo_image(source) as image:
            width, height = image.size
        with Image.open(source) as image:
            suffix = FORMAT_SUFFIXES[image.format]
        self.work_directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(suffix=suffix, dir=self.work_directory, delete=False) as target:
            copied = Path(target.name)
        try:
            shutil.copyfile(source, copied)
            with photo_image(copied) as image:
                width, height = image.size
        except (OSError, ValueError):
            copied.unlink(missing_ok=True)
            raise
        return ImportedPhoto(str(copied), width, height, stamp)

    @staticmethod
    def _removable_sources() -> list[Path]:
        if sys.platform != "win32":
            return []
        from win32file import DRIVE_REMOVABLE, GetDriveType, GetLogicalDriveStrings

        return [
            Path(drive) / "DCIM"
            for drive in GetLogicalDriveStrings().split("\x00")
            if drive and GetDriveType(drive) == DRIVE_REMOVABLE and (Path(drive) / "DCIM").is_dir()
        ]

    @staticmethod
    @contextmanager
    def _wia_cameras():
        import pythoncom
        from win32com.client import Dispatch

        pythoncom.CoInitialize()
        try:
            devices = Dispatch("WIA.DeviceManager").DeviceInfos
            yield [device for device in devices if device.Type == 2]  # CameraDeviceType
        except pythoncom.com_error as error:
            raise CameraConnectionError("Не удалось подключиться к фотоаппарату по USB.") from error
        finally:
            pythoncom.CoUninitialize()

    def _import_wia(self) -> ImportedPhoto:
        import pythoncom

        def property_value(item, key, default=""):
            try:
                return item.Properties.Item(key).Value
            except pythoncom.com_error:
                return default

        self.work_directory.mkdir(parents=True, exist_ok=True)
        with self._wia_cameras() as cameras:
            candidates = []
            # Keep connections alive until the selected item has finished transferring.
            connections = [camera.Connect() for camera in cameras]
            queue = [item for device in connections for item in device.Items]
            while queue:
                item = queue.pop()
                name = str(property_value(item, 4099, item.ItemID))  # WIA_IPA_FULL_ITEM_NAME
                flags = int(property_value(item, 4101, 0))  # WIA_IPA_ITEM_FLAGS
                if flags & 4:  # WiaItemTypeFolder
                    with suppress(pythoncom.com_error):
                        queue.extend(item.Items)
                elif flags & 1 or Path(name).suffix.lower() in SUPPORTED_SUFFIXES:
                    candidates.append((str(property_value(item, 4100)), name, item))
            if not candidates:
                raise CameraConnectionError("На подключённом фотоаппарате нет доступных снимков.")
            latest = max(candidates, key=lambda value: value[:2])[2]
            transferred = latest.Transfer()
            suffix = "." + str(transferred.FileExtension).lower().lstrip(".")
            if suffix not in SUPPORTED_SUFFIXES:
                raise ImageIntegrityError("Поддерживаются только JPEG, PNG, HEIC и TIFF.")
            with NamedTemporaryFile(suffix=suffix, dir=self.work_directory, delete=False) as file:
                path = Path(file.name)
            path.unlink()  # WIA requires a destination that does not exist.
            try:
                transferred.SaveFile(str(path))
                return self.import_from_path(path)
            finally:
                path.unlink(missing_ok=True)


class DocumentCropper:
    """Render a manual crop at the DPI and dimensions of its chosen template."""

    dpi_target = 300

    def crop_and_resize(
        self,
        image_path: str,
        standard: DocumentStandard,
        crop_box: tuple[int, int, int, int],
    ) -> str:
        """Apply a manual selection to the oriented image and store a JPEG."""
        standard = DocumentStandard(standard)
        source = Path(image_path)
        with photo_image(source) as image:
            left, top, right, bottom = crop_box
            if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
                raise ImageIntegrityError("Рамка кадрирования должна находиться внутри снимка.")
            width, height = standard.size_px
            frame = image.crop(crop_box)
            tolerance = max(width, height)
            if abs(frame.width * height - frame.height * width) > tolerance:
                raise ImageIntegrityError("Пропорции рамки должны совпадать с форматом документа.")
            cropped = frame.resize((width, height), Image.Resampling.LANCZOS).convert("RGB")
            with NamedTemporaryFile(suffix=".jpg", dir=source.parent, delete=False) as target:
                path = Path(target.name)
                try:
                    cropped.save(target, format="JPEG", dpi=(self.dpi_target,) * 2, quality=95)
                except OSError:
                    path.unlink(missing_ok=True)
                    raise
        return str(path)

    @staticmethod
    def preview(image_path: str) -> bytes:
        """Render a compact orientation-aware preview for the crop widget."""
        with photo_image(Path(image_path)) as image:
            image.thumbnail((1000, 800))
            with BytesIO() as preview:
                image.convert("RGB").save(preview, format="JPEG", quality=90)
                return preview.getvalue()
