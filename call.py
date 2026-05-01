"""
Zalo Voice Call API.
Based on Za-go send_call.go (https://github.com/tranhaonguyendev/Za-go)

Supports: 1-on-1 calls, group calls, add user to group call, cancel group call
Endpoint: https://voicecall-wpa.chat.zalo.me/api/voicecall/
"""

import json, logging, time
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

VOICE_CALL_BASE = "https://voicecall-wpa.chat.zalo.me/api/voicecall"

DEFAULT_CODEC = json.dumps([{"dynamicFptime": 0, "frmPtime": 20, "name": "opus/16000/1", "payload": 112}])
DEFAULT_RTP = "171.244.25.88:4601"
DEFAULT_GROUP_CALL_NAME = "debug"
DEFAULT_MAX_USERS = 8


class ZaloCall:
    """
    Zalo voice call API.
    Uses session cookies for authentication.
    """

    def __init__(self, cookies: dict, imei: str = "", zpw_type: int = 0, encode_fn=None):
        """
        Args:
            cookies: Session cookies from zca-py
            imei: Device IMEI
            zpw_type: Login type
            encode_fn: Optional encode function from zca-py (for ZaloEncode)
        """
        self.cookies = self._normalize_cookies(cookies)
        self.imei = imei
        self.zpw_type = zpw_type
        self._encode_fn = encode_fn
        self.session = requests.Session()

    @staticmethod
    def _normalize_cookies(cookies) -> dict:
        if isinstance(cookies, dict):
            if "cookies" in cookies and isinstance(cookies["cookies"], dict):
                cookies = cookies["cookies"]
            return cookies
        return {}

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def _headers(self, content_type: str = "application/json") -> dict:
        return {
            "User-Agent": "ZaloPC/24.7.1 (Windows; 10; x64)",
            "Cookie": self._cookie_header(),
            "Accept": "application/json",
            "Content-Type": content_type,
            "Referer": "https://chat.zalo.me/",
            "Origin": "https://chat.zalo.me",
        }

    def _encode(self, params: dict) -> str:
        """Encode params using zca-py or fallback."""
        if self._encode_fn:
            try:
                return self._encode_fn(json.dumps(params))
            except Exception:
                pass

        # Try zca-py encode
        try:
            import importlib
            for mod_name in ["zca-py.util", "zca-py"]:
                try:
                    mod = importlib.import_module(mod_name)
                    for fn_name in ["ZaloEncode", "encode"]:
                        if hasattr(mod, fn_name):
                            return getattr(mod, fn_name)(json.dumps(params))
                except ImportError:
                    continue
        except Exception:
            pass

        import urllib.parse
        return urllib.parse.quote(json.dumps(params))

    def _post(self, url: str, params: dict, timeout: int = 15) -> Optional[Dict]:
        encoded = self._encode(params)
        full_url = f"{url}&params={encoded}" if "?" in url else f"{url}?params={encoded}"
        try:
            resp = self.session.post(full_url, headers=self._headers(), timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error("Zalo call: POST failed %s: %s", url, e)
            return None

    def _post_form(self, url: str, form_data: dict, query_params: dict = None, timeout: int = 15) -> Optional[Dict]:
        encoded = self._encode(form_data)
        headers = self._headers("application/x-www-form-urlencoded")

        qs = {"zpw_type": str(self.zpw_type)}
        if query_params:
            qs.update(query_params)
        qs["params"] = encoded

        full_url = url + "?" + "&".join(f"{k}={v}" for k, v in qs.items())
        try:
            resp = self.session.post(full_url, headers=headers, data="", timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error("Zalo call: form POST failed %s: %s", url, e)
            return None

    # ── 1-on-1 Call ────────────────────────────────────────────────────

    def send_call(self, target_id: str, call_id: str = None,
                  rtp_address: str = None, rtcp_address: str = None,
                  codec: str = None) -> Optional[Dict[str, Any]]:
        """
        Initiate a 1-on-1 voice call.
        
        Two-step process:
        1. requestcall — signal the callee
        2. request — establish the call with RTP/RTCP info
        """
        if not call_id:
            call_id = str(int(time.time() * 1000))
        if not rtp_address:
            rtp_address = DEFAULT_RTP
        if not rtcp_address:
            rtcp_address = DEFAULT_RTP
        if not codec:
            codec = DEFAULT_CODEC

        # Step 1: requestcall
        step1_params = {
            "calleeId": target_id,
            "callId": call_id,
            "codec": "[]\n",
            "typeRequest": 1,
            "imei": self.imei,
        }
        step1_url = f"{VOICE_CALL_BASE}/requestcall?zpw_ver=646&zpw_type={self.zpw_type}"
        data1 = self._post(step1_url, step1_params)

        if not data1:
            return {"success": False, "error": "requestcall failed"}

        error_code = data1.get("error_code", 0)
        if error_code and int(error_code) != 0:
            return {"success": False, "error": f"requestcall error: {data1}", "step1": data1}

        # Step 2: request (with RTP info)
        step2_params = {
            "calleeId": target_id,
            "rtcpAddress": rtcp_address,
            "rtpAddress": rtp_address,
            "codec": codec,
            "session": call_id,
            "callId": call_id,
            "imei": self.imei,
            "subCommand": 3,
        }
        step2_url = f"{VOICE_CALL_BASE}/request?zpw_ver=646&zpw_type={self.zpw_type}"
        data2 = self._post(step2_url, step2_params)

        if not data2:
            return {"success": False, "error": "request failed", "step1": data1}

        error_code2 = data2.get("error_code", 0)
        if error_code2 and int(error_code2) != 0:
            return {"success": False, "error": f"request error: {data2}", "step1": data1, "step2": data2}

        logger.info("Zalo call: initiated call to %s (callId=%s)", target_id, call_id)
        return {
            "success": True,
            "callId": call_id,
            "calleeId": target_id,
            "requestcall": data1,
            "request": data2,
        }

    # ── Group Call ─────────────────────────────────────────────────────

    def call_group(self, group_id: str, user_ids: List[str],
                   call_id: str = None, group_name: str = None) -> Optional[Dict[str, Any]]:
        """
        Initiate a group voice call.
        
        Two-step process:
        1. group/requestcall — signal all participants
        2. group/request — establish with server RTP info
        """
        if not call_id:
            call_id = str(int(time.time()))
        if not group_name:
            group_name = DEFAULT_GROUP_CALL_NAME

        user_ids = list(dict.fromkeys(uid.strip() for uid in user_ids if uid.strip()))
        if not user_ids:
            return {"success": False, "error": "userIDs is empty"}

        # Step 1: group/requestcall
        inner_data = json.dumps({
            "extraData": "",
            "groupAvatar": "",
            "groupId": group_id.strip(),
            "groupName": group_name,
            "maxUsers": DEFAULT_MAX_USERS,
            "noiseId": user_ids,
        })
        request_form = {
            "groupId": group_id.strip(),
            "callId": call_id,
            "typeRequest": 1,
            "data": inner_data,
            "partners": json.dumps(user_ids),
        }
        step1_url = f"{VOICE_CALL_BASE}/group/requestcall"
        data1 = self._post_form(step1_url, request_form, {"zpw_ver": 667})

        if not data1:
            return {"success": False, "error": "group requestcall failed"}

        # Parse response
        params_data = _parse_map(data1.get("params", data1.get("data", {})))
        if not params_data:
            # Might be direct data
            params_data = data1

        status = str(params_data.get("status", ""))
        if status == "2":
            msg = params_data.get("msg", "status 2")
            return {"success": False, "error": f"CallGroup failed: {msg}"}

        call_setting = _parse_map(params_data.get("callSetting", {}))
        if not call_setting:
            # Try without parsing — some responses are flat
            return {"success": True, "callId": call_id, "groupId": group_id,
                    "requestcall": data1, "note": "could not parse callSetting"}

        session_id = str(call_setting.get("session", ""))
        servers = call_setting.get("servers", [])

        if not session_id or not servers:
            msg = params_data.get("msg", "")
            return {"success": False, "error": f"missing session/servers: {msg}"}

        server = servers[0] if isinstance(servers, list) and servers else {}
        rtp_addr = server.get("rtpaddr", "")
        rtcp_addr = server.get("rtcpaddr", "")
        rtp_ipv6 = server.get("rtpaddrIPv6", "")
        rtcp_ipv6 = server.get("rtcpaddrIPv6", "")

        host_call = params_data.get("hostCall", "")
        partner_ids = params_data.get("partnerIds", [])
        first_partner = partner_ids[0] if isinstance(partner_ids, list) and partner_ids else ""
        max_users = int(params_data.get("maxUsers", DEFAULT_MAX_USERS)) or DEFAULT_MAX_USERS

        # Step 2: group/request
        call_payload_data = json.dumps({
            "groupAvatar": "",
            "groupName": group_name,
            "hostCall": host_call,
            "maxUsers": max_users,
            "noiseId": [first_partner] if first_partner else [],
        })
        call_payload = json.dumps({
            "codec": "",
            "data": call_payload_data,
            "extendData": "",
            "rtcpAddress": rtcp_addr,
            "rtcpAddressIPv6": rtcp_ipv6,
            "rtpAddress": rtp_addr,
            "rtpAddressIPv6": rtp_ipv6,
        })

        final_call_id = params_data.get("callId", call_id)
        request2_form = {
            "callId": final_call_id,
            "callType": 1,
            "data": call_payload,
            "session": session_id,
            "partners": json.dumps([first_partner] if first_partner else []),
            "groupId": group_id.strip(),
        }
        step2_url = f"{VOICE_CALL_BASE}/group/request"
        data2 = self._post_form(step2_url, request2_form, {"zpw_ver": 667})

        logger.info("Zalo call: group call in %s (callId=%s)", group_id, final_call_id)
        return {
            "success": True,
            "callId": final_call_id,
            "groupId": group_id,
            "session": session_id,
            "hostCall": host_call,
            "requestcall": data1,
            "request": data2,
        }

    def call_group_add(self, user_ids: List[str], call_id: str,
                       host_call: str, group_id: str) -> Optional[Dict[str, Any]]:
        """Add users to an existing group call."""
        user_ids = list(dict.fromkeys(uid.strip() for uid in user_ids if uid.strip()))
        if not user_ids:
            return {"success": False, "error": "userIDs is empty"}

        user_id = user_ids[0]
        outer_data = json.dumps({
            "codec": "",
            "data": json.dumps({
                "groupAvatar": "",
                "groupId": group_id,
                "groupName": DEFAULT_GROUP_CALL_NAME,
                "hostCall": host_call,
                "maxUsers": DEFAULT_MAX_USERS,
            }),
            "extendData": "",
            "rtcpAddress": "",
            "rtcpAddressIPv6": "",
            "rtpAddress": "",
            "rtpAddressIPv6": "",
        })
        form = {
            "callId": call_id,
            "callType": 1,
            "hostCall": host_call,
            "data": outer_data,
            "session": "",
            "partners": json.dumps([user_id]),
            "groupId": group_id.strip(),
        }
        url = f"{VOICE_CALL_BASE}/group/adduser"
        data = self._post_form(url, form, {"zpw_ver": 667})

        if not data:
            return {"success": False, "error": "adduser failed"}
        logger.info("Zalo call: added %s to group call %s", user_id, call_id)
        return {"success": True, "callId": call_id, "userId": user_id, "response": data}

    def call_group_cancel(self, call_id: str, host_call: str, group_id: str) -> Optional[Dict[str, Any]]:
        """Cancel a group call."""
        form = {
            "callId": call_id,
            "hostCall": host_call,
            "data": json.dumps({
                "callType": 1,
                "duration": 0,
                "extraData": "",
                "groupId": group_id,
            }),
        }
        url = f"{VOICE_CALL_BASE}/group/cancel"
        data = self._post_form(url, form, {"zpw_ver": 667})

        if not data:
            return {"success": False, "error": "cancel failed"}
        logger.info("Zalo call: cancelled group call %s", call_id)
        return {"success": True, "callId": call_id, "response": data}


def _parse_map(v) -> Optional[dict]:
    """Parse a value that might be a dict, JSON string, or nested."""
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        try:
            parsed = json.loads(v)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
    return None
