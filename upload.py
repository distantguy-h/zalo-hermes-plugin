"""
Zalo chunked file upload system.
Inspired by Za-go (https://github.com/tranhaonguyendev/Za-go)

Supports: images, voice, video, GIF, generic files
Upload to: https://tt-files-wpa.chat.zalo.me/api/
"""

import json, logging, math, os, time
from typing import Optional, Dict, Any

import requests

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────

CHUNK_SIZE = 3 * 1024 * 1024       # 3 MB
MAX_FILE_SIZE = 9 * 10**7          # 9 MB (zca-py limit)
MAX_RETRIES = 5
TIMEOUT = 30

BASE_UPLOAD_URL = "https://tt-files-wpa.chat.zalo.me/api"

# Endpoint suffixes per file type
UPLOAD_ENDPOINTS = {
    "image":  "photo_original/upload",
    "aac":    "voice/upload",
    "video":  "asyncfile/upload",
    "gif":    "gif?",
    "others": "asyncfile/upload",
}

SEND_IMAGE_ENDPOINT = "photo_original/send"

# zpw_ver per type
ZPW_VER_IMAGE = 645
ZPW_VER_ATTACHMENT = 649

# Thread type params
THREAD_TYPE_DM = {"type": 2}      # type=2 for DM
THREAD_TYPE_GROUP = {"type": 11}  # type=11 for group


# ── File type detection ─────────────────────────────────────────────────

def pick_file_type(filename: str, file_size: int = 0) -> str:
    """Determine upload category from file extension."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("jpg", "jpeg", "png", "webp", "bmp"):
        return "image"
    if ext in ("mp3", "aac", "m4a", "flac", "ogg", "wav"):
        if file_size > 0 and file_size <= MAX_FILE_SIZE:
            return "aac"
        return "others"
    if ext in ("mp4", "mov", "avi", "mkv", "webm"):
        return "video"
    if ext == "gif":
        return "gif"
    return "others"


# ── Upload builder ──────────────────────────────────────────────────────

def _build_upload_base(thread_id: str, is_group: bool) -> tuple:
    """Return (base_path, query_params, extra_params) for upload URL."""
    if is_group:
        return "group/", dict(THREAD_TYPE_GROUP), {"grid": thread_id}
    return "message/", dict(THREAD_TYPE_DM), {"toid": thread_id}


def _build_upload_url(base_path: str, file_type: str, query_params: dict,
                      encoded_params: str, zpw_ver: int, zpw_type: int = 0) -> str:
    """Build full upload URL with query params."""
    suffix = UPLOAD_ENDPOINTS.get(file_type, UPLOAD_ENDPOINTS["others"])
    # gif suffix already ends with ?
    separator = "" if suffix.endswith("?") else "?"
    url = f"{BASE_UPLOAD_URL}/{base_path}{suffix}"
    params = {
        **query_params,
        "zpw_ver": str(zpw_ver),
        "zpw_type": str(zpw_type),
        "params": encoded_params,
    }
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return f"{url}{separator}{qs}"


# ── ZaloUpload ──────────────────────────────────────────────────────────

class ZaloUpload:
    """
    Handles chunked file uploads to Zalo servers.
    Uses cookies from zca-py session for authentication.
    """

    def __init__(self, cookies: dict, imei: str = "", zpw_type: int = 0):
        """
        Args:
            cookies: Session cookies from zca-py ZaloAPI
            imei: Device IMEI (used in payload)
            zpw_type: Login type (0=default)
        """
        self.cookies = self._normalize_cookies(cookies)
        self.imei = imei
        self.zpw_type = zpw_type
        self.session = requests.Session()

    @staticmethod
    def _normalize_cookies(cookies) -> dict:
        """Normalize cookies to simple dict {name: value}."""
        if isinstance(cookies, dict):
            if "cookies" in cookies and isinstance(cookies["cookies"], dict):
                cookies = cookies["cookies"]
            return cookies
        return {}

    def _get_cookie_header(self) -> str:
        """Build cookie header string."""
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    # ── Upload methods ──

    def upload_image(self, file_path: str, thread_id: str, is_group: bool = False) -> Optional[Dict[str, Any]]:
        """
        Upload a single image (single-chunk).
        Returns: {photoId, clientFileId, normalUrl, thumbUrl, hdUrl} or None
        """
        file_size = os.path.getsize(file_path)
        filename = os.path.basename(file_path)
        client_id = str(int(time.time() * 1000))

        base_path, query_params, extra_params = _build_upload_base(thread_id, is_group)

        payload = {
            "totalChunk": 1,
            "fileName": filename,
            "clientId": client_id,
            "totalSize": file_size,
            "imei": self.imei,
            "isE2EE": 0,
            "jxl": 0,
            "chunkId": 1,
            **extra_params,
        }

        try:
            encoded = self._encode_params(payload)
        except Exception as e:
            logger.error("Zalo upload: encode failed: %s", e)
            return None

        url = _build_upload_url(base_path, "image", query_params, encoded, ZPW_VER_IMAGE, self.zpw_type)

        try:
            with open(file_path, "rb") as f:
                file_data = f.read()
        except Exception as e:
            logger.error("Zalo upload: read file failed: %s", e)
            return None

        result = self._post_chunk(url, file_data, filename)
        if result:
            result["fileType"] = "image"
            logger.info("Zalo upload: image uploaded (photoId=%s)", result.get("photoId"))
        return result

    def upload_attachment(self, file_path: str, thread_id: str, is_group: bool = False) -> Optional[Dict[str, Any]]:
        """
        Upload a file with chunking (voice, video, generic files).
        Returns: {fileId, fileUrl, fileName, totalSize, fileType} or None
        """
        file_size = os.path.getsize(file_path)
        filename = os.path.basename(file_path)
        file_type = pick_file_type(filename, file_size)
        client_id = str(int(time.time() * 1000))
        total_chunks = max(1, math.ceil(file_size / CHUNK_SIZE))

        base_path, query_params, extra_params = _build_upload_base(thread_id, is_group)
        zpw_ver = ZPW_VER_ATTACHMENT

        logger.info("Zalo upload: %s (%s, %d bytes, %d chunks)",
                     filename, file_type, file_size, total_chunks)

        result = None
        with open(file_path, "rb") as f:
            for chunk_id in range(1, total_chunks + 1):
                chunk_data = f.read(CHUNK_SIZE)
                if not chunk_data:
                    break

                payload = {
                    "totalChunk": total_chunks,
                    "fileName": filename,
                    "fileType": file_type,
                    "clientId": client_id,
                    "totalSize": file_size,
                    "imei": self.imei,
                    "isE2EE": 0,
                    "jxl": 0,
                    "chunkId": chunk_id,
                    **extra_params,
                }

                try:
                    encoded = self._encode_params(payload)
                except Exception as e:
                    logger.error("Zalo upload: encode chunk %d failed: %s", chunk_id, e)
                    return None

                url = _build_upload_url(base_path, file_type, query_params, encoded, zpw_ver, self.zpw_type)

                chunk_result = None
                for attempt in range(MAX_RETRIES):
                    chunk_result = self._post_chunk(url, chunk_data, filename)
                    if chunk_result:
                        break
                    logger.warning("Zalo upload: chunk %d attempt %d failed, retrying", chunk_id, attempt + 1)
                    time.sleep(1)

                if not chunk_result:
                    logger.error("Zalo upload: chunk %d failed after %d retries", chunk_id, MAX_RETRIES)
                    return None

                result = chunk_result

                # Check if async upload needs callback wait
                file_id = chunk_result.get("fileId", "-1")
                if file_id and file_id != "-1":
                    logger.info("Zalo upload: async file uploaded (fileId=%s)", file_id)
                    result["fileType"] = file_type
                    result["fileUrl"] = chunk_result.get("fileUrl", "")
                    result["fileName"] = filename
                    result["totalSize"] = file_size
                    return result

        if result:
            result["fileType"] = file_type
            result["fileName"] = filename
            result["totalSize"] = file_size
            logger.info("Zalo upload: completed (%s)", filename)

        return result

    def upload(self, file_path: str, thread_id: str, is_group: bool = False) -> Optional[Dict[str, Any]]:
        """Auto-detect file type and upload."""
        filename = os.path.basename(file_path)
        file_size = os.path.getsize(file_path)
        file_type = pick_file_type(filename, file_size)

        if file_type == "image":
            return self.upload_image(file_path, thread_id, is_group)
        return self.upload_attachment(file_path, thread_id, is_group)

    def send_image(self, file_path: str, thread_id: str, is_group: bool = False,
                   caption: str = "") -> Optional[Dict[str, Any]]:
        """
        Upload + send image in one step.
        Returns the full send response or None.
        """
        # Step 1: Upload
        upload_result = self.upload_image(file_path, thread_id, is_group)
        if not upload_result:
            return None

        # Step 2: Send
        return self._send_uploaded_image(upload_result, thread_id, is_group, caption)

    def _send_uploaded_image(self, upload_result: dict, thread_id: str, is_group: bool,
                             caption: str = "") -> Optional[Dict[str, Any]]:
        """Send an already-uploaded image."""
        base_path, query_params, extra_params = _build_upload_base(thread_id, is_group)

        photo_id = upload_result.get("photoId", str(int(time.time() * 1000)))
        client_file_id = upload_result.get("clientFileId", str(int(time.time() * 1000) - 1000))
        normal_url = upload_result.get("normalUrl", "")
        thumb_url = upload_result.get("thumbUrl", "")
        hd_url = upload_result.get("hdUrl", "")

        payload = {
            "photoId": photo_id,
            "clientId": client_file_id,
            "desc": caption,
            "width": 2560,
            "height": 2560,
            "rawUrl": normal_url,
            "thumbUrl": thumb_url,
            "hdUrl": hd_url,
            "thumbSize": str(upload_result.get("thumbSize", 0)),
            "fileSize": str(upload_result.get("totalSize", 0)),
            "hdSize": str(upload_result.get("hdSize", 0)),
            "zsource": -1,
            "jcp": json.dumps({"sendSource": 1, "convertible": "jxl"}),
            "ttl": 0,
            "imei": self.imei,
            **extra_params,
        }

        if normal_url:
            payload["normalUrl"] = normal_url

        try:
            encoded = self._encode_params(payload)
        except Exception as e:
            logger.error("Zalo upload: encode send payload failed: %s", e)
            return None

        url = f"{BASE_UPLOAD_URL}/{base_path}{SEND_IMAGE_ENDPOINT}"
        qs = "&".join(f"{k}={v}" for k, v in {
            **query_params,
            "zpw_ver": str(ZPW_VER_IMAGE),
            "zpw_type": str(self.zpw_type),
            "nretry": "0",
            "params": encoded,
        }.items())
        url = f"{url}?{qs}"

        try:
            resp = self.session.post(url, headers=self._headers(), timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            logger.info("Zalo upload: image sent (photoId=%s)", photo_id)
            return data
        except Exception as e:
            logger.error("Zalo upload: send image failed: %s", e)
            return None

    # ── Internal helpers ──

    def _headers(self) -> dict:
        return {
            "User-Agent": "ZaloPC/24.7.1 (Windows; 10; x64)",
            "Cookie": self._get_cookie_header(),
            "Accept": "application/json",
            "Referer": "https://chat.zalo.me/",
            "Origin": "https://chat.zalo.me",
        }

    def _post_chunk(self, url: str, chunk_data: bytes, filename: str) -> Optional[Dict[str, Any]]:
        """Post a single chunk as multipart/form-data."""
        try:
            headers = self._headers()
            headers.pop("Content-Type", None)

            files = {
                "chunkContent": (filename, chunk_data, "application/octet-stream"),
            }
            resp = self.session.post(url, headers=headers, files=files, timeout=TIMEOUT)
            resp.raise_for_status()

            try:
                data = resp.json()
            except Exception:
                text = resp.text.strip()
                try:
                    data = json.loads(text)
                except Exception:
                    logger.warning("Zalo upload: non-JSON response: %s", text[:200])
                    return {}

            if isinstance(data, dict):
                if data.get("error") or data.get("error_code"):
                    logger.error("Zalo upload: API error: %s", data)
                    return None
                return data

            return {}
        except requests.exceptions.RequestException as e:
            logger.error("Zalo upload: chunk POST failed: %s", e)
            return None
        except Exception as e:
            logger.error("Zalo upload: unexpected error: %s", e)
            return None

    def _encode_params(self, params: dict) -> str:
        """
        Encode params for Zalo API.
        Tries to use zca-py's encoding if available, otherwise JSON-encodes.
        """
        try:
            import importlib
            zalo_mod = importlib.import_module("zca-py")
            if hasattr(zalo_mod, "ZaloEncode"):
                return zalo_mod.ZaloEncode(json.dumps(params))
            if hasattr(zalo_mod, "encode"):
                return zalo_mod.encode(json.dumps(params))
        except ImportError:
            pass

        # Fallback: try util module
        try:
            import importlib
            util = importlib.import_module("zca-py.util")
            if hasattr(util, "ZaloEncode"):
                return util.ZaloEncode(json.dumps(params))
            if hasattr(util, "encode"):
                return util.encode(json.dumps(params))
        except (ImportError, AttributeError):
            pass

        # Last resort: just URL-encode the JSON
        import urllib.parse
        return urllib.parse.quote(json.dumps(params))
