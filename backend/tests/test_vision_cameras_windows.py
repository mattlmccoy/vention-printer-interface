"""Windows camera identification from OS metadata (no camera is opened).

FIXTURE CAVEAT (data-contract rule): these records are built from the documented `Win32_PnPEntity`
CIM schema (`Get-CimInstance Win32_PnPEntity | Select Name,PNPDeviceID,PNPClass,Status |
ConvertTo-Json`), NOT captured from the lab PC — there was no access to it when this was written.
They are SHAPE-ONLY tests. Replace with a real capture from the Windows PC once available.
"""

import json
import subprocess
from unittest.mock import patch

from vention_printer_interface.vision.cameras import (
    _dshow_path_to_instance_id,
    _dshow_video_instance_ids,
    _metadata_devices,
    _parse_windows_cameras,
)

CAMERAS = "vention_printer_interface.vision.cameras"

# REAL capture from the lab Windows PC, 2026-11-13:
#   Get-CimInstance Win32_PnPEntity | ? PNPClass -in Camera,Image |
#     Select Name,PNPClass,Service,Status,PNPDeviceID
# and DirectShow's video-input order (ffmpeg -list_devices true -f dshow, and
# _dshow_video_instance_ids on that PC agreed). Note the DirectShow order is the REVERSE of the PnP
# order, and the scanner's name contains none of the "scan|printer|fax|mfp" words.
LAB_ELP_29 = {"Name": "20MP U3 Camera", "PNPClass": "Camera", "Service": "usbvideo",
              "Status": "OK", "PNPDeviceID": "USB\\VID_32E4&PID_2020&MI_00\\9&29384057&0&0000"}
LAB_EPSON = {"Name": "EPSON Perfection V39II", "PNPClass": "Image", "Service": "usbscan",
             "Status": "OK", "PNPDeviceID": "USB\\VID_04B8&PID_013F\\XBZY085244"}
LAB_ELP_2B = {"Name": "20MP U3 Camera", "PNPClass": "Camera", "Service": "usbvideo",
              "Status": "OK", "PNPDeviceID": "USB\\VID_32E4&PID_2020&MI_00\\9&2B92123F&0&0000"}
LAB_PC_PNP = [LAB_ELP_29, LAB_EPSON, LAB_ELP_2B]
LAB_PC_DSHOW = ["USB\\VID_32E4&PID_2020&MI_00\\9&2B92123F&0&0000",
                "USB\\VID_32E4&PID_2020&MI_00\\9&29384057&0&0000"]

ELP_A = {"Name": "ELP 4K USB Camera", "PNPClass": "Camera", "Status": "OK",
         "PNPDeviceID": "USB\\VID_32E4&PID_2020&MI_00\\7&1A2B3C4D&0&0000"}
ELP_B = {"Name": "ELP 4K USB Camera", "PNPClass": "Camera", "Status": "OK",
         "PNPDeviceID": "USB\\VID_32E4&PID_2020&MI_00\\7&5E6F7A8B&0&0000"}
BUILTIN = {"Name": "Integrated Camera", "PNPClass": "Camera", "Status": "OK",
           "PNPDeviceID": "USB\\VID_04F2&PID_B6D9&MI_00\\6&11111111&0&0000"}
SCANNER = {"Name": "EPSON Scanner", "PNPClass": "Image", "Status": "OK",
           "PNPDeviceID": "USB\\VID_04B8&PID_0142\\5&22222222&0&4"}
HUB = {"Name": "USB Root Hub", "PNPClass": "USB", "Status": "OK",
       "PNPDeviceID": "USB\\ROOT_HUB30\\4&33333333&0&0"}


def test_parse_lists_cameras_with_names_stable_ids_and_vid_pid() -> None:
    devs = _parse_windows_cameras([ELP_A, ELP_B, BUILTIN, SCANNER, HUB])
    names = [d["name"] for d in devs]
    # scanner + USB hub are dropped; the built-in stays (listed, but not assignable)
    assert names == ["ELP 4K USB Camera", "ELP 4K USB Camera", "Integrated Camera"]
    assert [d["index"] for d in devs] == [0, 1, 2]
    # PnP instance path is stable across reboots and tells two identical ELPs apart
    assert devs[0]["stable_id"] == "win-pnp:" + ELP_A["PNPDeviceID"]
    assert devs[0]["stable_id"] != devs[1]["stable_id"]
    # VID:PID in DECIMAL, matching macOS (VendorID_13028), so the identical-model guard agrees
    assert devs[0]["vid_pid"] == f"{0x32E4}:{0x2020}"
    # identification only — never opened, so access is not yet verified
    assert all(d["has_frame"] is None and d["probed"] is False for d in devs)


def test_lab_pc_scanner_without_scan_in_its_name_is_not_a_camera() -> None:
    # The EPSON Perfection V39II (Image class, usbscan driver) was listed as camera index 1 and
    # index-fallback made it the science camera.
    devs = _parse_windows_cameras(LAB_PC_PNP)
    assert [d["name"] for d in devs] == ["20MP U3 Camera", "20MP U3 Camera"]
    assert [d["index"] for d in devs] == [0, 1]


def test_image_class_camera_on_the_uvc_driver_is_kept() -> None:
    old_driver = {**LAB_ELP_29, "PNPClass": "Image"}  # pre-1709 drivers file UVC under "Image"
    assert len(_parse_windows_cameras([old_driver])) == 1


def test_index_follows_directshow_order_not_pnp_order() -> None:
    devs = {d["stable_id"]: d["index"] for d in _parse_windows_cameras(LAB_PC_PNP, LAB_PC_DSHOW)}
    assert devs == {"win-pnp:" + LAB_ELP_2B["PNPDeviceID"]: 0,
                    "win-pnp:" + LAB_ELP_29["PNPDeviceID"]: 1}


def test_directshow_match_is_case_insensitive_and_keeps_virtual_camera_slots() -> None:
    # A virtual camera (no hardware path -> None) still takes DirectShow index 0.
    lower_case = {**LAB_ELP_29, "PNPDeviceID": LAB_ELP_29["PNPDeviceID"].lower()}
    devs = _parse_windows_cameras([lower_case], [None, LAB_ELP_29["PNPDeviceID"]])
    assert [d["index"] for d in devs] == [1]


def test_camera_directshow_does_not_offer_is_dropped() -> None:
    devs = _parse_windows_cameras(LAB_PC_PNP, LAB_PC_DSHOW[:1])
    assert [d["stable_id"] for d in devs] == ["win-pnp:" + LAB_ELP_2B["PNPDeviceID"]]


def test_without_directshow_order_index_falls_back_to_pnp_order() -> None:
    assert [d["index"] for d in _parse_windows_cameras(LAB_PC_PNP, None)] == [0, 1]
    assert [d["index"] for d in _parse_windows_cameras(LAB_PC_PNP, [])] == [0, 1]


def test_dshow_device_path_to_instance_id() -> None:
    path = ("\\\\?\\usb#vid_32e4&pid_2020&mi_00#9&2b92123f&0&0000#"
            "{65e8773d-8f56-11d0-a3b9-00a0c9223196}\\global")
    assert _dshow_path_to_instance_id(path) == "USB\\VID_32E4&PID_2020&MI_00\\9&2B92123F&0&0000"
    assert _dshow_path_to_instance_id(None) is None
    assert _dshow_path_to_instance_id("OBS Virtual Camera") is None
    assert _dshow_path_to_instance_id("\\\\?\\too#short") is None


def test_dshow_order_is_none_off_windows() -> None:
    with patch("platform.system", return_value="Darwin"):
        assert _dshow_video_instance_ids() is None


def test_parse_marks_builtin_camera_not_assignable() -> None:
    devs = {d["name"]: d for d in _parse_windows_cameras([ELP_A, BUILTIN])}
    assert devs["ELP 4K USB Camera"]["assignable"] is True
    assert devs["Integrated Camera"]["assignable"] is False


def test_parse_accepts_a_single_object() -> None:
    # PowerShell's ConvertTo-Json emits a bare object (not a list) when exactly one device matches.
    devs = _parse_windows_cameras(ELP_A)
    assert len(devs) == 1 and devs[0]["name"] == "ELP 4K USB Camera"


def test_parse_tolerates_junk() -> None:
    assert _parse_windows_cameras(None) == []
    assert _parse_windows_cameras([1, "x", {"PNPClass": "Camera"}]) == [
        {"index": 0, "stable_id": "idx:0", "name": None, "vid_pid": None, "assignable": False,
         "status": None, "has_frame": None, "probed": False}
    ]


def test_metadata_devices_on_windows_queries_powershell_without_opening_cameras() -> None:
    fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps([ELP_A, ELP_B]))
    with patch("platform.system", return_value="Windows"), \
         patch("subprocess.run", return_value=fake) as run, \
         patch(f"{CAMERAS}._dshow_video_instance_ids", return_value=None):
        devs = _metadata_devices()
    assert [d["name"] for d in devs] == ["ELP 4K USB Camera", "ELP 4K USB Camera"]
    cmd = " ".join(run.call_args.args[0])
    assert "powershell" in cmd.lower() and "Win32_PnPEntity" in cmd
    assert "Service" in cmd  # needed to tell a scanner's Image-class driver from UVC


def test_metadata_devices_on_windows_lists_in_directshow_order() -> None:
    fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps(LAB_PC_PNP))
    with patch("platform.system", return_value="Windows"), \
         patch("subprocess.run", return_value=fake), \
         patch(f"{CAMERAS}._dshow_video_instance_ids", return_value=LAB_PC_DSHOW):
        devs = _metadata_devices()
    assert [(d["index"], d["stable_id"]) for d in devs] == [
        (0, "win-pnp:" + LAB_ELP_29["PNPDeviceID"].replace("29384057", "2B92123F")),
        (1, "win-pnp:" + LAB_ELP_29["PNPDeviceID"]),
    ]


def test_metadata_devices_on_windows_never_raises() -> None:
    with patch("platform.system", return_value="Windows"), \
         patch("subprocess.run", side_effect=OSError("powershell missing")):
        assert _metadata_devices() == []
