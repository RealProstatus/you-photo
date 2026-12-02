"""US-07 image and printer tests that do not require physical devices."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import PIL
import pytest
from PIL import Image

from desktop.hardware import printer_service
from desktop.hardware.camera_service import (
    CameraConnectionError,
    DocumentCropper,
    ImageIntegrityError,
    UsbCameraService,
)
from desktop.hardware.dto import DocumentStandard, PrintJob
from desktop.hardware.printer_service import WindowsPrinterService
from desktop.presenters.document_photo_presenter import DocumentPhotoPresenter

pytestmark = pytest.mark.desktop


def _image(path: Path) -> Path:
    with Image.new("RGB", (900, 900), "red") as image:
        image.paste("green", (200, 200, 700, 700))
        image.save(path)
    return path


@pytest.mark.parametrize(
    ("standard", "size"),
    [
        (DocumentStandard.RF_PASSPORT_35x45, (413, 531)),
        (DocumentStandard.FOREIGN_PASSPORT_35x45, (413, 531)),
        (DocumentStandard.SCHENGEN_VISA_35x45, (413, 531)),
        (DocumentStandard.US_VISA_50x50, (591, 591)),
    ],
)
def test_manual_document_crop_applies_explicit_rectangle_at_300_dpi(tmp_path, standard, size):
    source = _image(tmp_path / "source.jpg")
    crop_right = 200 + (350 if size == (413, 531) else 450)
    result = DocumentCropper().crop_and_resize(
        str(source),
        standard,
        (200, 200, crop_right, 650),
    )
    with Image.open(result) as image:
        assert image.size == size
        assert tuple(round(value) for value in image.info["dpi"]) == (300, 300)
        red, green, _blue = image.getpixel((image.width // 2, image.height // 2))
        assert green > red * 4
    with pytest.raises(ImageIntegrityError, match="внутри"):
        DocumentCropper().crop_and_resize(str(source), standard, (-1, 200, crop_right, 650))


def test_usb_uses_latest_image_and_cancel_keeps_originals(tmp_path):
    usb = tmp_path / "DCIM"
    usb.mkdir()
    old = _image(usb / "IMG_0999.jpg")
    newest = _image(usb / "IMG_0001.jpg")
    os.utime(old, (10, 10))
    os.utime(newest, (20, 20))
    camera = UsbCameraService(tmp_path / "work", mock_mode=True, import_dir=usb)
    presenter = DocumentPhotoPresenter(
        object(),
        camera,
        DocumentCropper(),
        WindowsPrinterService(mock_mode=True),
    )
    assert camera.is_camera_connected()
    photo, preview = presenter.import_photo()
    saved = Path(photo.local_file_path)
    assert preview.startswith(b"\xff\xd8")
    assert saved.read_bytes() == newest.read_bytes()
    assert photo.captured_at.timestamp() == 20
    exported = tmp_path / "external.jpg"
    presenter.export_for_editing(str(exported))
    assert exported.read_bytes() == newest.read_bytes()
    presenter.reset()
    assert presenter.order is None and not saved.exists()
    assert old.is_file() and newest.is_file() and exported.is_file()
    reused, _ = presenter.import_photo(str(exported))
    assert Path(reused.local_file_path).read_bytes() == exported.read_bytes()


def test_disconnected_usb_and_corrupt_file_leave_no_working_copy(tmp_path):
    camera = UsbCameraService(tmp_path / "scratch", mock_mode=True, import_dir=tmp_path / "missing")
    assert not camera.is_camera_connected()
    with pytest.raises(CameraConnectionError, match="фотоаппарат|Фотоаппарат"):
        camera.import_latest_photo()
    corrupt = tmp_path / "damaged.jpg"
    corrupt.write_bytes(b"not an image")
    with pytest.raises(ImageIntegrityError, match="снимок"):
        camera.import_from_path(corrupt)
    assert not (tmp_path / "scratch").exists()


def test_printer_reports_offline_and_accepts_repeated_prints(tmp_path):
    printer = WindowsPrinterService(mock_mode=True, mock_online=False)
    name = printer.list_available_printers()[0].name
    source = _image(tmp_path / "photo.jpg")
    job = PrintJob(str(source), name, 3.5, 4.5, 2)
    offline = printer.send_to_print(job)
    assert not offline.is_success and offline.spooler_job_id == 0
    assert "Принтер не готов" in offline.error_message
    printer.mock_online = True
    first = printer.send_to_print(job)
    second = printer.send_to_print(job)
    assert first.is_success and second.is_success
    assert first.spooler_job_id > 0 and second.spooler_job_id != first.spooler_job_id
    assert not printer.send_to_print(PrintJob(str(source), name, 3.5, 4.5, 0)).is_success


def test_win32_path_draws_physical_size_and_returns_actual_spooler_id(monkeypatch, tmp_path):
    calls = []
    caps = {88: 254, 90: 254, 8: 1000, 10: 1200}
    driver = SimpleNamespace(
        CreateDC=lambda name, printer, mode: 9,
        DeleteDC=lambda dc: calls.append(("deleted", dc)),
    )
    print_module = SimpleNamespace(
        GetDeviceCaps=lambda dc, cap: caps[cap],
        StartDoc=lambda dc, doc: 482,
        StartPage=lambda dc: calls.append(("page", dc)),
        EndPage=lambda dc: calls.append(("end-page", dc)),
        EndDoc=lambda dc: calls.append(("end-doc", dc)),
        AbortDoc=lambda dc: calls.append(("abort", dc)),
    )
    constants = SimpleNamespace(LOGPIXELSX=88, LOGPIXELSY=90, HORZRES=8, VERTRES=10)
    pillow_adapter = SimpleNamespace(
        Dib=lambda image: SimpleNamespace(draw=lambda dc, rect: calls.append(("draw", rect))),
    )
    monkeypatch.setitem(sys.modules, "win32gui", driver)
    monkeypatch.setitem(sys.modules, "win32print", print_module)
    monkeypatch.setitem(sys.modules, "win32con", constants)
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    monkeypatch.setattr(PIL, "ImageWin", pillow_adapter, raising=False)
    monkeypatch.setattr(printer_service, "sys", SimpleNamespace(platform="win32"))
    printer = WindowsPrinterService(mock_mode=False)
    monkeypatch.setattr(printer, "get_printer_status", lambda name: True)
    source = _image(tmp_path / "photo.jpg")
    result = printer.send_to_print(PrintJob(str(source), "Win32", 3.5, 4.5, 2))
    assert result.is_success and result.spooler_job_id == 482
    assert calls.count(("draw", (325, 375, 675, 825))) == 2
    assert calls.count(("end-doc", 9)) == 1 and calls[-1] == ("deleted", 9)
