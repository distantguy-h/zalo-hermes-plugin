"""
Zalo Personal Account Platform Adapter for Hermes Agent.
Inspired by Za-go (https://github.com/tranhaonguyendev/Za-go)

Login: QR (via Node.js bridge) or Phone/Password/IMEI (via zca-py)
Features: rich text, mentions, media, reactions, group mgmt, friend mgmt
"""

import json, logging, os, re, subprocess, threading, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .upload import ZaloUpload, pick_file_type
from .call import ZaloCall
from .api import ZaloAPI

logger = logging.getLogger(__name__)

from gateway.platforms.base import BasePlatformAdapter, SendResult, MessageEvent, MessageType
from gateway.session import SessionSource
from gateway.config import PlatformConfig, Platform

# ── Lazy imports ──────────────────────────────────────────────────────────

def _zalo_mod():
    import importlib
    return importlib.import_module("zca-py")

def _models():
    import importlib
    return importlib.import_module("zca-py.models")

def _message():
    import importlib
    return importlib.import_module("zca-py._message")

def _tt(group: bool):
    return _models().ThreadType.GROUP if group else _models().ThreadType.USER

# ── Rich text (Za-go style) ──────────────────────────────────────────────

def _utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2

def _parse_rich_text(text: str) -> Tuple[str, list]:
    """Parse **bold** *italic* __underline__ ~~strike~~ ==yellow== !!red!! ++green++"""
    styles, plain = [], ""
    patterns = [
        (r'\*\*(.+?)\*\*', "b"), (r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', "i"),
        (r'__(.+?)__', "u"), (r'~~(.+?)~~', "s"),
        (r'==(.+?)==', "c_ffff00"), (r'!!(.+?)!!', "c_ff0000"), (r'\+\+(.+?)\+\+', "c_00ff00"),
    ]
    combined = '|'.join(f'({p[0]})' for p in patterns)
    pos = 0
    for m in re.compile(combined, re.DOTALL).finditer(text):
        plain += text[pos:m.start()]
        for i, (_, st) in enumerate(patterns):
            val = m.group(i + 1)
            if val is not None:
                off = _utf16_len(plain)
                plain += val
                styles.append({"s": off, "l": _utf16_len(plain) - off, "st": st})
                break
        pos = m.end()
    plain += text[pos:]
    return plain, styles

# ── Paths & Session ──────────────────────────────────────────────────────

def _hermes_home():
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except ImportError:
        return Path.home() / ".hermes"

def _session_path():
    return _hermes_home() / "zalo_session.json"

def _bridge_script():
    return Path(__file__).parent / "zalo-qr-login.js"

def _load_session():
    p = _session_path()
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception as e:
            logger.warning("Zalo: load session failed: %s", e)
    return None

def _save_session(data: dict):
    try:
        _session_path().write_text(json.dumps(data, indent=2))
        logger.info("Zalo: session saved")
    except Exception as e:
        logger.warning("Zalo: save session failed: %s", e)

# ── QR Login via Node.js bridge ──────────────────────────────────────────

def _qr_login():
    bridge = _bridge_script()
    if not bridge.exists():
        logger.error("Zalo: bridge script not found: %s", bridge)
        return None
    logger.info("Zalo: scan QR code with Zalo app!")
    try:
        r = subprocess.run(["node", str(bridge)], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            logger.error("Zalo: bridge error: %s", r.stderr[:500])
            return None
        for line in r.stdout.strip().split("\n"):
            try:
                d = json.loads(line)
                if d.get("success"):
                    logger.info("Zalo: QR login OK (uid=%s)", d.get("uid"))
                    return d.get("session", {})
            except json.JSONDecodeError:
                continue
        logger.error("Zalo: bridge returned no valid JSON")
        return None
    except subprocess.TimeoutExpired:
        logger.error("Zalo: QR login timed out")
        return None
    except FileNotFoundError:
        logger.error("Zalo: 'node' not found")
        return None
    except Exception as e:
        logger.error("Zalo: QR login error: %s", e)
        return None

# ── Phone Login via zca-py ───────────────────────────────────────────────

def _phone_login(phone: str, password: str, imei: str):
    try:
        ZaloAPI = _zalo_mod().ZaloAPI
    except ImportError:
        logger.error("Zalo: zca-py not installed")
        return None
    cookies = _load_session()
    cd = cookies.get("cookies") if cookies else None
    for attempt_cookies in [cd, None]:
        if attempt_cookies is None and cd is not None:
            logger.info("Zalo: retrying without saved cookies")
        try:
            api = ZaloAPI(phone=phone, password=password, imei=imei,
                          session_cookies=attempt_cookies, auto_login=True)
            if api.isLoggedIn():
                session = {
                    "uid": str(api.uid), "cookies": api.getSession() or {},
                    "savedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "phone-login",
                }
                _save_session(session)
                logger.info("Zalo: phone login OK (uid=%s)", session["uid"])
                return session
        except Exception as e:
            logger.error("Zalo: phone login error: %s", e)
    return None

# ── ZaloClient ───────────────────────────────────────────────────────────

class ZaloClient:
    """Thin wrapper over zca-py ZaloAPI with all features exposed."""

    def __init__(self, session: dict):
        self.session = session
        self.api = None
        self._own_id = session.get("uid")
        self._listen_thread = None
        self._callbacks = {}  # name -> callable
        self._uploader: Optional[ZaloUpload] = None

    @property
    def own_id(self):
        return self._own_id

    @property
    def uploader(self) -> Optional[ZaloUpload]:
        """Lazy-init ZaloUpload from session cookies."""
        if self._uploader is None and self.session.get("cookies"):
            self._uploader = ZaloUpload(
                cookies=self.session["cookies"],
                imei=self.session.get("imei", ""),
            )
        return self._uploader

    @property
    def caller(self) -> Optional[ZaloCall]:
        """Lazy-init ZaloCall from session cookies."""
        if not hasattr(self, '_caller_obj'):
            self._caller_obj = None
        if self._caller_obj is None and self.session.get("cookies"):
            self._caller_obj = ZaloCall(
                cookies=self.session["cookies"],
                imei=self.session.get("imei", ""),
            )
        return self._caller_obj

    @property
    def api_client(self) -> Optional[ZaloAPI]:
        """Lazy-init ZaloAPI (Node.js bridge) for extended API calls."""
        if not hasattr(self, '_api_obj'):
            self._api_obj = None
        if self._api_obj is None:
            self._api_obj = ZaloAPI(session=self.session)
        return self._api_obj

    def init_api(self) -> bool:
        try:
            ZaloAPI = _zalo_mod().ZaloAPI
        except ImportError:
            return False
        cookies = self.session.get("cookies", {})
        if not cookies:
            return False
        try:
            self.api = ZaloAPI(phone="", password="", imei="",
                               session_cookies=cookies, auto_login=False)
            if self.api.setSession(cookies) and self.api.isLoggedIn():
                self._own_id = str(self.api.uid)
                logger.info("Zalo: API ready (uid=%s)", self._own_id)
                return True
            return False
        except Exception as e:
            logger.error("Zalo: API init error: %s", e)
            return False

    def _safe(self, fn, *a, **kw):
        """Call API method safely, return result or None."""
        if not self.api:
            return None
        try:
            return fn(*a, **kw)
        except Exception as e:
            logger.error("Zalo API error: %s", e)
            return None

    # ── Send methods ──

    def send_message(self, tid, text, is_group=False, mention_uids=None, ttl=0):
        M = _message().Message
        msg = M(text=text)
        result = self._safe(self.api.sendMessage, msg, tid, _tt(is_group), ttl=ttl)
        return self._extract_msgid(result)

    def send_rich_message(self, tid, text, is_group=False, ttl=0):
        plain, styles = _parse_rich_text(text)
        M = _message().Message
        if styles:
            style_json = json.dumps({"styles": styles, "ver": 0})
            msg = M(text=plain, style=style_json)
        else:
            msg = M(text=plain)
        result = self._safe(self.api.sendMessage, msg, tid, _tt(is_group), ttl=ttl)
        return self._extract_msgid(result)

    def send_image(self, tid, path, is_group=False, caption=None, ttl=0):
        M = _message().Message
        msg = M(text=caption) if caption else None
        result = self._safe(self.api.sendLocalImage, path, tid, _tt(is_group), message=msg, ttl=ttl)
        return self._extract_msgid(result)

    def send_multi_image(self, tid, paths, is_group=False, caption=None, ttl=0):
        M = _message().Message
        msg = M(text=caption) if caption else None
        result = self._safe(self.api.sendMultiLocalImage, paths, tid, _tt(is_group), message=msg, ttl=ttl)
        return self._extract_msgid(result)

    def send_file(self, tid, url, is_group=False, filename="file", filesize=None, ext="bin", ttl=0):
        result = self._safe(self.api.sendRemoteFile, url, tid, _tt(is_group),
                            fileName=filename, fileSize=filesize, extension=ext, ttl=ttl)
        return self._extract_msgid(result)

    def send_voice(self, tid, url, is_group=False, filesize=None, ttl=0):
        result = self._safe(self.api.sendRemoteVoice, url, tid, _tt(is_group), fileSize=filesize, ttl=ttl)
        return self._extract_msgid(result)

    def send_video(self, tid, url, thumb_url, duration, is_group=False, caption=None, ttl=0):
        M = _message().Message
        msg = M(text=caption) if caption else None
        result = self._safe(self.api.sendRemoteVideo, url, thumb_url, duration,
                            tid, _tt(is_group), message=msg, ttl=ttl)
        return self._extract_msgid(result)

    def send_gif(self, tid, path, thumb_url, is_group=False, name="anim.gif", w=500, h=500, ttl=0):
        result = self._safe(self.api.sendLocalGif, path, thumb_url, tid, _tt(is_group),
                            gifName=name, width=w, height=h, ttl=ttl)
        return self._extract_msgid(result)

    def send_sticker(self, tid, sticker_id, cate_id, sticker_type=0, is_group=False, ttl=0):
        result = self._safe(self.api.sendSticker, sticker_type, sticker_id, cate_id,
                            tid, _tt(is_group), ttl=ttl)
        return self._extract_msgid(result)

    def send_custom_sticker(self, tid, static_url, anim_url, is_group=False, w=None, h=None, ttl=0):
        result = self._safe(self.api.sendCustomSticker, static_url, anim_url,
                            tid, _tt(is_group), width=w, height=h, ttl=ttl)
        return self._extract_msgid(result)

    def send_link(self, tid, url, title, is_group=False, thumb=None, desc=None, caption=None, ttl=0):
        M = _message().Message
        msg = M(text=caption) if caption else None
        result = self._safe(self.api.sendLink, url, title, tid, _tt(is_group),
                            thumbnailUrl=thumb, desc=desc, message=msg, ttl=ttl)
        return self._extract_msgid(result)

    def send_reaction(self, tid, msg_obj, icon, is_group=False, rtype=75):
        result = self._safe(self.api.sendReaction, msg_obj, icon, tid, _tt(is_group), reactionType=rtype)
        return self._extract_msgid(result)

    def reply_message(self, tid, text, reply_msg, is_group=False, ttl=0):
        M = _message().Message
        msg = M(text=text)
        result = self._safe(self.api.replyMessage, msg, reply_msg, tid, _tt(is_group), ttl=ttl)
        return self._extract_msgid(result)

    # ── Upload & Send local files ──

    def upload_and_send_image(self, tid, file_path, is_group=False, caption=""):
        """Upload + send image via ZaloUpload (bypasses zca-py)."""
        u = self.uploader
        if not u:
            return self.send_image(tid, file_path, is_group, caption)
        result = u.send_image(file_path, tid, is_group, caption)
        if result:
            return self._extract_msgid(result)
        return self.send_image(tid, file_path, is_group, caption)

    def upload_file(self, tid, file_path, is_group=False):
        """Upload any file via ZaloUpload. Returns upload result dict."""
        u = self.uploader
        if not u:
            logger.warning("Zalo: upload unavailable, no uploader")
            return None
        return u.upload(file_path, tid, is_group)

    def send_local_file(self, tid, file_path, is_group=False, caption=None, ttl=0):
        """Upload a local file and send it as message."""
        u = self.uploader
        if not u:
            logger.warning("Zalo: upload unavailable, no uploader")
            return None
        file_type = pick_file_type(os.path.basename(file_path), os.path.getsize(file_path))

        # Image: upload + send in one
        if file_type == "image":
            result = u.send_image(file_path, tid, is_group, caption or "")
            return self._extract_msgid(result) if result else None

        # Other files: upload, then send via zca-py with URL
        upload_result = u.upload(file_path, tid, is_group)
        if not upload_result:
            return None

        file_url = upload_result.get("fileUrl", "")
        file_name = upload_result.get("fileName", os.path.basename(file_path))
        file_size = upload_result.get("totalSize", 0)

        if file_type == "aac":
            return self.send_voice(tid, file_url, is_group, filesize=file_size, ttl=ttl)
        elif file_type == "video":
            thumb = upload_result.get("thumbUrl", "")
            return self.send_video(tid, file_url, thumb, 0, is_group, caption, ttl=ttl)
        else:
            ext = file_name.rsplit(".", 1)[-1] if "." in file_name else "bin"
            return self.send_file(tid, file_url, is_group, filename=file_name,
                                  filesize=file_size, ext=ext, ttl=ttl)

    # ── Voice Call ──

    def send_call(self, target_id: str, call_id: str = None) -> Optional[Dict]:
        """Initiate a 1-on-1 voice call to target_id."""
        if not self.caller:
            return {"success": False, "error": "caller not initialized (no cookies)"}
        return self.caller.send_call(target_id, call_id)

    def send_group_call(self, group_id: str, user_ids: List[str],
                        call_id: str = None, group_name: str = None) -> Optional[Dict]:
        """Initiate a group voice call."""
        if not self.caller:
            return {"success": False, "error": "caller not initialized (no cookies)"}
        return self.caller.call_group(group_id, user_ids, call_id, group_name)

    def add_to_group_call(self, user_ids: List[str], call_id: str,
                          host_call: str, group_id: str) -> Optional[Dict]:
        """Add users to an existing group call."""
        if not self.caller:
            return {"success": False, "error": "caller not initialized (no cookies)"}
        return self.caller.call_group_add(user_ids, call_id, host_call, group_id)

    def cancel_group_call(self, call_id: str, host_call: str, group_id: str) -> Optional[Dict]:
        """Cancel a group call."""
        if not self.caller:
            return {"success": False, "error": "caller not initialized (no cookies)"}
        return self.caller.call_group_cancel(call_id, host_call, group_id)

    # ── Extended API (via ZaloAPI Node.js bridge) ──

    def _api_call(self, method_name: str, *args, **kwargs) -> Dict:
        """Generic proxy to ZaloAPI methods (Node.js bridge)."""
        if not self.api_client:
            return {"success": False, "error": "api_client not initialized"}
        fn = getattr(self.api_client, method_name, None)
        if not fn:
            return {"success": False, "error": f"unknown method: {method_name}"}
        return fn(*args, **kwargs)

    # Profile
    def get_own_profile(self):
        return self._api_call("get_own_profile")

    def get_user_info(self, user_id):
        return self._api_call("get_user_info", user_id)

    def find_user(self, keyword):
        return self._api_call("find_user", keyword)

    # Friends
    def get_all_friends(self):
        return self._api_call("get_all_friends")

    def send_friend_request(self, user_id, msg=""):
        return self._api_call("send_friend_request", user_id, msg)

    def accept_friend_request(self, user_id):
        return self._api_call("accept_friend_request", user_id)

    def remove_friend(self, user_id):
        return self._api_call("remove_friend", user_id)

    def get_close_friends(self):
        return self._api_call("get_close_friends")

    def get_friend_recommendations(self):
        return self._api_call("get_friend_recommendations")

    def change_friend_alias(self, user_id, alias):
        return self._api_call("change_friend_alias", user_id, alias)

    def get_friend_onlines(self):
        return self._api_call("get_friend_onlines")

    # Block
    def block_user(self, user_id):
        return self._api_call("block_user", user_id)

    def unblock_user(self, user_id):
        return self._api_call("unblock_user", user_id)

    # Groups
    def get_all_groups(self):
        return self._api_call("get_all_groups")

    def get_group_info(self, group_id):
        return self._api_call("get_group_info", group_id)

    def get_group_members_info(self, group_id, member_ids):
        return self._api_call("get_group_members_info", group_id, member_ids)

    def get_group_chat_history(self, group_id):
        return self._api_call("get_group_chat_history", group_id)

    def create_group(self, name, members=None, description=None):
        return self._api_call("create_group", name, members, description)

    def change_group_name(self, name, group_id):
        return self._api_call("change_group_name", name, group_id)

    def change_group_owner(self, new_owner_id, group_id):
        return self._api_call("change_group_owner", new_owner_id, group_id)

    def add_group_deputy(self, member_id, group_id):
        return self._api_call("add_group_deputy", member_id, group_id)

    def remove_group_deputy(self, member_id, group_id):
        return self._api_call("remove_group_deputy", member_id, group_id)

    def add_user_to_group(self, user_id, group_id):
        return self._api_call("add_user_to_group", user_id, group_id)

    def remove_user_from_group(self, user_id, group_id):
        return self._api_call("remove_user_from_group", user_id, group_id)

    def leave_group(self, group_id):
        return self._api_call("leave_group", group_id)

    def get_group_link(self, group_id):
        return self._api_call("get_group_link_detail", group_id)

    def check_group_link(self, link):
        return self._api_call("get_group_link_info", link)

    def join_group(self, link):
        return self._api_call("join_group_link", link)

    def enable_group_link(self, group_id):
        return self._api_call("enable_group_link", group_id)

    def disable_group_link(self, group_id):
        return self._api_call("disable_group_link", group_id)

    def get_pending_group_members(self, group_id):
        return self._api_call("get_pending_group_members", group_id)

    def review_pending_member(self, member_id, group_id, approve=True):
        return self._api_call("review_pending_member", member_id, group_id, approve)

    def add_group_blocked_member(self, member_id, group_id):
        return self._api_call("add_group_blocked_member", member_id, group_id)

    def remove_group_blocked_member(self, member_id, group_id):
        return self._api_call("remove_group_blocked_member", member_id, group_id)

    def get_group_blocked_member(self, group_id):
        return self._api_call("get_group_blocked_member", group_id)

    def update_group_settings(self, group_id, **kwargs):
        return self._api_call("update_group_settings", group_id, **kwargs)

    # Reactions
    def add_reaction(self, reaction_type, icon, message, thread_id, is_group=False):
        return self._api_call("add_reaction", reaction_type, icon, message, thread_id, is_group)

    # Poll
    def create_poll(self, question, options, group_id, **kwargs):
        return self._api_call("create_poll", question, options, group_id, **kwargs)

    def vote_poll(self, poll_id, option_ids):
        return self._api_call("vote_poll", poll_id, option_ids)

    def lock_poll(self, poll_id):
        return self._api_call("lock_poll", poll_id)

    # Sticker
    def search_sticker(self, keyword):
        return self._api_call("search_sticker", keyword)

    # Notes & Board
    def get_pinned_messages(self, group_id, page=1, count=20):
        return self._api_call("get_pinned_messages", group_id, page, count)

    def get_group_notes(self, group_id, page=1, count=20):
        return self._api_call("get_group_notes", group_id, page, count)

    def get_group_polls(self, group_id, page=1, count=20):
        return self._api_call("get_group_polls", group_id, page, count)

    def create_note(self, group_id, content):
        return self._api_call("create_note", group_id, content)

    # Reminders
    def create_reminder(self, group_id, title, remind_at, **kwargs):
        return self._api_call("create_reminder", group_id, title, remind_at, **kwargs)

    def get_list_reminder(self, group_id):
        return self._api_call("get_list_reminder", group_id)

    # Mute & Settings
    def set_mute(self, thread_id, is_mute=True, is_group=False):
        return self._api_call("set_mute", thread_id, is_mute, is_group)

    def update_auto_delete_chat(self, thread_id, ttl, is_group=False):
        return self._api_call("update_auto_delete_chat", thread_id, ttl, is_group)

    # Chat Management
    def get_archived_chat_list(self):
        return self._api_call("get_archived_chat_list")

    def get_pin_conversations(self):
        return self._api_call("get_pin_conversations")

    def get_unread_mark(self):
        return self._api_call("get_unread_mark")

    # Report
    def send_report(self, target_id, reason, content=""):
        return self._api_call("send_report", target_id, reason, content)

    # Account
    def update_profile(self, **kwargs):
        return self._api_call("update_profile", **kwargs)

    # Misc
    def parse_link(self, url):
        return self._api_call("parse_link", url)

    def last_online(self, user_id):
        return self._api_call("last_online", user_id)

    # ── Delivery / Read / Typing / Undo ──

    def mark_delivered(self, msg_id, cli_msg_id, sender_id, tid, is_group=False):
        return self._safe(self.api.markAsDelivered, msg_id, cli_msg_id, sender_id, tid, _tt(is_group))

    def mark_read(self, msg_id, cli_msg_id, sender_id, tid, is_group=False):
        return self._safe(self.api.markAsRead, msg_id, cli_msg_id, sender_id, tid, _tt(is_group))

    def set_typing(self, tid, is_group=False):
        return self._safe(self.api.setTyping, tid, _tt(is_group))

    def undo_message(self, msg_id, cli_msg_id, tid, is_group=False):
        return self._safe(self.api.undoMessage, msg_id, cli_msg_id, tid, _tt(is_group))

    # ── Group management ──

    def create_group(self, name, desc=None, members=None):
        return self._safe(self.api.createGroup, name=name, description=desc, members=members or [])

    def disperse_group(self, gid):
        return self._safe(self.api.disperseGroup, gid)

    def add_users_to_group(self, gids, gid):
        return self._safe(self.api.addUsersToGroup, gids, gid)

    def kick_users_from_group(self, gids, gid):
        return self._safe(self.api.kickUsersInGroup, gids, gid)

    def change_group_name(self, name, gid):
        return self._safe(self.api.changeGroupName, name, gid)

    def change_group_avatar(self, path, gid):
        return self._safe(self.api.changeGroupAvatar, path, gid)

    def change_group_owner(self, new_admin, gid):
        return self._safe(self.api.changeGroupOwner, new_admin, gid)

    def add_group_admins(self, members, gid):
        return self._safe(self.api.addGroupAdmins, members, gid)

    def remove_group_admins(self, members, gid):
        return self._safe(self.api.removeGroupAdmins, members, gid)

    def leave_group(self, gid):
        return self._safe(self.api.disperseGroup, gid)

    def create_poll(self, question, options, gid, **kw):
        return self._safe(self.api.createPoll, question, options, gid, **kw)

    def pin_msg(self, msg_obj, gid):
        return self._safe(self.api.pinGroupMsg, msg_obj, gid)

    def unpin_msg(self, pin_id, pin_time, gid):
        return self._safe(self.api.unpinGroupMsg, pin_id, pin_time, gid)

    def delete_group_msg(self, msg_id, owner_id, cli_msg_id, gid):
        return self._safe(self.api.deleteGroupMsg, msg_id, owner_id, cli_msg_id, gid)

    # ── Friend management ──

    def fetch_friends(self):
        return self._safe(self.api.fetchAllFriends)

    def send_friend_request(self, uid, msg="", lang="vi"):
        return self._safe(self.api.sendFriendRequest, uid, msg, language=lang)

    def accept_friend(self, uid, lang="vi"):
        return self._safe(self.api.acceptFriendRequest, uid, language=lang)

    def block_user(self, uid):
        return self._safe(self.api.blockUser, uid)

    def unblock_user(self, uid):
        return self._safe(self.api.unblockUser, uid)

    # ── User/Group info ──

    def get_user_info(self, uid):
        return self._safe(self.api.fetchUserInfo, uid)

    def get_group_info(self, gid):
        return self._safe(self.api.fetchGroupInfo, gid)

    def get_account_info(self):
        return self._safe(self.api.fetchAccountInfo)

    # ── Listening ──

    def start_listening(self, on_message, on_delivery=None, on_seen=None, on_event=None, on_error=None):
        if not self.api:
            return

        def _msg_cb(mid=None, author_id=None, message=None, message_object=None,
                     thread_id=None, thread_type=None, **kw):
            try:
                on_message(mid=mid, author_id=str(author_id) if author_id else None,
                           message=message, message_object=message_object,
                           thread_id=str(thread_id) if thread_id else None,
                           thread_type=thread_type)
            except Exception as e:
                logger.error("Zalo: msg callback error: %s", e)

        self.api.onMessage = _msg_cb

        if on_delivery:
            self.api.onMessageDelivered = lambda *a, **kw: self._safe_cb(on_delivery, *a, **kw)
        if on_seen:
            self.api.onMarkedSeen = lambda *a, **kw: self._safe_cb(on_seen, *a, **kw)
        if on_event:
            self.api.onEvent = lambda *a, **kw: self._safe_cb(on_event, *a, **kw)
        if on_error:
            self.api.onErrorCallBack = lambda *a, **kw: self._safe_cb(on_error, *a, **kw)

        def _listen():
            try:
                logger.info("Zalo: starting WebSocket listener")
                self.api.listen(delay=1, thread=True, type="websocket")
            except Exception as e:
                logger.error("Zalo: listener crashed: %s", e)

        self._listen_thread = threading.Thread(target=_listen, daemon=True)
        self._listen_thread.start()
        logger.info("Zalo: listener thread started")

    def _safe_cb(self, fn, *a, **kw):
        try:
            fn(*a, **kw)
        except Exception as e:
            logger.error("Zalo: callback error: %s", e)

    def stop_listening(self):
        if self.api:
            try:
                self.api.stopListening()
            except Exception:
                pass
        logger.info("Zalo: listener stopped")

    # ── Helpers ──

    @staticmethod
    def _extract_msgid(result):
        if result is None:
            return None
        if hasattr(result, 'msgId'):
            return str(result.msgId)
        if isinstance(result, dict):
            return str(result.get('msgId', result.get('data', {}).get('msgId', '')))
        return str(int(time.time() * 1000))


# ── ZaloAdapter ──────────────────────────────────────────────────────────

class ZaloAdapter(BasePlatformAdapter):
    """Zalo personal account adapter for Hermes Agent gateway."""

    def __init__(self, config, **kwargs):
        super().__init__(config=config, platform=Platform("zalo"))
        extra = getattr(config, "extra", {}) or {}
        self.login_method = os.getenv("ZALO_LOGIN_METHOD", "").lower() or extra.get("login_method", "qr").lower()
        self.phone = os.getenv("ZALO_PHONE") or extra.get("phone", "")
        self.password = os.getenv("ZALO_PASSWORD") or extra.get("password", "")
        self.imei = os.getenv("ZALO_IMEI") or extra.get("imei", "")
        self.allowed_users = extra.get("allowed_users", [])
        self.max_msg_len = int(extra.get("max_message_length", 2000))
        self._client: Optional[ZaloClient] = None
        self._chat_type_cache: Dict[str, str] = {}

    @property
    def name(self):
        return "Zalo"

    # ── Connection ──

    def connect(self) -> bool:
        session = _load_session() if _load_session() and _load_session().get("cookies") else None

        if not session:
            if self.login_method == "phone":
                if not all([self.phone, self.password, self.imei]):
                    self._set_fatal_error("config_missing", "Phone login requires PHONE+PASSWORD+IMEI", retryable=False)
                    return False
                session = _phone_login(self.phone, self.password, self.imei)
            else:
                logger.info("=" * 50)
                logger.info("ZALO QR LOGIN: Scan QR code with Zalo app")
                logger.info("=" * 50)
                session = _qr_login()

        if not session:
            self._set_fatal_error("login_failed", "Login failed", retryable=True)
            return False

        self._client = ZaloClient(session)
        if not self._client.init_api():
            logger.warning("Zalo: session expired, re-login")
            _session_path().unlink(missing_ok=True)
            session = _phone_login(self.phone, self.password, self.imei) if self.login_method == "phone" else _qr_login()
            if not session:
                self._set_fatal_error("login_failed", "Re-login failed", retryable=True)
                return False
            self._client = ZaloClient(session)
            if not self._client.init_api():
                self._set_fatal_error("api_init_failed", "API init failed", retryable=True)
                return False

        self._client.start_listening(
            on_message=self._on_zalo_message,
            on_delivery=self._on_delivery,
            on_seen=self._on_seen,
            on_event=self._on_event,
            on_error=self._on_error,
        )
        self._mark_connected()
        logger.info("Zalo: connected (uid=%s)", self._client.own_id)
        return True

    def disconnect(self):
        self._mark_disconnected()
        if self._client:
            self._client.stop_listening()
            self._client = None

    # ── Sending ──

    async def send(self, chat_id, content, reply_to=None, metadata=None) -> SendResult:
        if not self._client:
            return SendResult(success=False, error="Not connected")
        is_group = self._is_group(chat_id, metadata)
        if len(content) > self.max_msg_len:
            content = content[:self.max_msg_len - 3] + "..."
        mid = self._client.send_rich_message(chat_id, content, is_group)
        return SendResult(success=bool(mid), message_id=mid or "") if mid else SendResult(success=False, error="Send failed")

    async def send_image(self, chat_id, image_url, caption=None) -> SendResult:
        if not self._client:
            return SendResult(success=False, error="Not connected")
        is_group = self._is_group(chat_id)
        path = image_url
        tmp_file = None
        if not os.path.exists(image_url):
            import requests, tempfile
            try:
                r = requests.get(image_url, timeout=30)
                r.raise_for_status()
                ext = image_url.rsplit(".", 1)[-1][:4] if "." in image_url else "jpg"
                with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
                    tmp.write(r.content)
                    path = tmp.name
                    tmp_file = path
            except Exception as e:
                return SendResult(success=False, error=f"Download failed: {e}")
        try:
            # Try direct upload first (faster, bypasses zca-py)
            mid = self._client.upload_and_send_image(chat_id, path, is_group, caption or "")
        except Exception:
            mid = None
        if not mid:
            # Fallback to zca-py
            mid = self._client.send_image(chat_id, path, is_group, caption)
        if tmp_file:
            try:
                os.unlink(tmp_file)
            except Exception:
                pass
        return SendResult(success=bool(mid), message_id=mid or "") if mid else SendResult(success=False, error="Image send failed")

    async def send_file(self, chat_id, file_path, caption=None) -> SendResult:
        """Send a local file (auto-detects type: image, video, voice, generic)."""
        if not self._client:
            return SendResult(success=False, error="Not connected")
        is_group = self._is_group(chat_id)
        if not os.path.exists(file_path):
            return SendResult(success=False, error=f"File not found: {file_path}")
        try:
            mid = self._client.send_local_file(chat_id, file_path, is_group, caption)
        except Exception as e:
            return SendResult(success=False, error=f"Upload failed: {e}")
        return SendResult(success=bool(mid), message_id=mid or "") if mid else SendResult(success=False, error="File send failed")

    async def send_typing(self, chat_id, metadata=None):
        if self._client:
            self._client.set_typing(chat_id, self._is_group(chat_id, metadata))

    async def send_call(self, target_id: str) -> Dict[str, Any]:
        """Initiate a 1-on-1 voice call."""
        if not self._client:
            return {"success": False, "error": "not connected"}
        return self._client.send_call(target_id)

    async def send_group_call(self, group_id: str, user_ids: List[str]) -> Dict[str, Any]:
        """Initiate a group voice call."""
        if not self._client:
            return {"success": False, "error": "not connected"}
        return self._client.send_group_call(group_id, user_ids)

    async def cancel_group_call(self, call_id: str, host_call: str, group_id: str) -> Dict[str, Any]:
        """Cancel a group call."""
        if not self._client:
            return {"success": False, "error": "not connected"}
        return self._client.cancel_group_call(call_id, host_call, group_id)

    # ── Extended API async wrappers ──

    def _nc(self):
        """Not connected shorthand."""
        return {"success": False, "error": "not connected"}

    # Profile
    async def get_own_profile(self) -> Dict:
        return self._client.get_own_profile() if self._client else self._nc()

    async def get_user_info(self, user_id) -> Dict:
        return self._client.get_user_info(user_id) if self._client else self._nc()

    async def find_user(self, keyword) -> Dict:
        return self._client.find_user(keyword) if self._client else self._nc()

    # Friends
    async def get_all_friends(self) -> Dict:
        return self._client.get_all_friends() if self._client else self._nc()

    async def send_friend_request(self, user_id, msg="") -> Dict:
        return self._client.send_friend_request(user_id, msg) if self._client else self._nc()

    async def accept_friend_request(self, user_id) -> Dict:
        return self._client.accept_friend_request(user_id) if self._client else self._nc()

    async def remove_friend(self, user_id) -> Dict:
        return self._client.remove_friend(user_id) if self._client else self._nc()

    async def get_close_friends(self) -> Dict:
        return self._client.get_close_friends() if self._client else self._nc()

    async def change_friend_alias(self, user_id, alias) -> Dict:
        return self._client.change_friend_alias(user_id, alias) if self._client else self._nc()

    async def get_friend_onlines(self) -> Dict:
        return self._client.get_friend_onlines() if self._client else self._nc()

    # Block
    async def block_user(self, user_id) -> Dict:
        return self._client.block_user(user_id) if self._client else self._nc()

    async def unblock_user(self, user_id) -> Dict:
        return self._client.unblock_user(user_id) if self._client else self._nc()

    # Groups
    async def get_all_groups(self) -> Dict:
        return self._client.get_all_groups() if self._client else self._nc()

    async def get_group_info(self, group_id) -> Dict:
        return self._client.get_group_info(group_id) if self._client else self._nc()

    async def get_group_members_info(self, group_id, member_ids) -> Dict:
        return self._client.get_group_members_info(group_id, member_ids) if self._client else self._nc()

    async def get_group_chat_history(self, group_id) -> Dict:
        return self._client.get_group_chat_history(group_id) if self._client else self._nc()

    async def create_group(self, name, members=None, description=None) -> Dict:
        return self._client.create_group(name, members, description) if self._client else self._nc()

    async def change_group_name(self, name, group_id) -> Dict:
        return self._client.change_group_name(name, group_id) if self._client else self._nc()

    async def leave_group(self, group_id) -> Dict:
        return self._client.leave_group(group_id) if self._client else self._nc()

    async def join_group(self, link) -> Dict:
        return self._client.join_group(link) if self._client else self._nc()

    async def get_group_link(self, group_id) -> Dict:
        return self._client.get_group_link(group_id) if self._client else self._nc()

    async def check_group_link(self, link) -> Dict:
        return self._client.check_group_link(link) if self._client else self._nc()

    async def disable_group_link(self, group_id) -> Dict:
        return self._client.disable_group_link(group_id) if self._client else self._nc()

    async def enable_group_link(self, group_id) -> Dict:
        return self._client.enable_group_link(group_id) if self._client else self._nc()

    async def get_pending_group_members(self, group_id) -> Dict:
        return self._client.get_pending_group_members(group_id) if self._client else self._nc()

    async def review_pending_member(self, member_id, group_id, approve=True) -> Dict:
        return self._client.review_pending_member(member_id, group_id, approve) if self._client else self._nc()

    async def add_group_blocked_member(self, member_id, group_id) -> Dict:
        return self._client.add_group_blocked_member(member_id, group_id) if self._client else self._nc()

    async def remove_group_blocked_member(self, member_id, group_id) -> Dict:
        return self._client.remove_group_blocked_member(member_id, group_id) if self._client else self._nc()

    async def update_group_settings(self, group_id, **kwargs) -> Dict:
        return self._client.update_group_settings(group_id, **kwargs) if self._client else self._nc()

    # Reactions
    async def add_reaction(self, reaction_type, icon, message, thread_id, is_group=False) -> Dict:
        return self._client.add_reaction(reaction_type, icon, message, thread_id, is_group) if self._client else self._nc()

    # Poll
    async def create_poll(self, question, options, group_id, **kwargs) -> Dict:
        return self._client.create_poll(question, options, group_id, **kwargs) if self._client else self._nc()

    async def vote_poll(self, poll_id, option_ids) -> Dict:
        return self._client.vote_poll(poll_id, option_ids) if self._client else self._nc()

    async def lock_poll(self, poll_id) -> Dict:
        return self._client.lock_poll(poll_id) if self._client else self._nc()

    # Sticker
    async def search_sticker(self, keyword, limit=50) -> Dict:
        return self._client.search_sticker(keyword, limit) if self._client else self._nc()

    # Notes & Board
    async def get_pinned_messages(self, group_id, page=1, count=20) -> Dict:
        return self._client.get_pinned_messages(group_id, page, count) if self._client else self._nc()

    async def get_group_notes(self, group_id, page=1, count=20) -> Dict:
        return self._client.get_group_notes(group_id, page, count) if self._client else self._nc()

    async def get_group_polls(self, group_id, page=1, count=20) -> Dict:
        return self._client.get_group_polls(group_id, page, count) if self._client else self._nc()

    async def create_note(self, group_id, content) -> Dict:
        return self._client.create_note(group_id, content) if self._client else self._nc()

    # Reminders
    async def create_reminder(self, group_id, title, remind_at, **kwargs) -> Dict:
        return self._client.create_reminder(group_id, title, remind_at, **kwargs) if self._client else self._nc()

    async def get_list_reminder(self, group_id) -> Dict:
        return self._client.get_list_reminder(group_id) if self._client else self._nc()

    # Mute & Settings
    async def set_mute(self, thread_id, is_mute=True, is_group=False) -> Dict:
        return self._client.set_mute(thread_id, is_mute, is_group) if self._client else self._nc()

    async def update_auto_delete_chat(self, thread_id, ttl, is_group=False) -> Dict:
        return self._client.update_auto_delete_chat(thread_id, ttl, is_group) if self._client else self._nc()

    # Chat Management
    async def get_archived_chat_list(self) -> Dict:
        return self._client.get_archived_chat_list() if self._client else self._nc()

    async def get_pin_conversations(self) -> Dict:
        return self._client.get_pin_conversations() if self._client else self._nc()

    async def get_unread_mark(self) -> Dict:
        return self._client.get_unread_mark() if self._client else self._nc()

    # Report
    async def send_report(self, target_id, reason, content="") -> Dict:
        return self._client.send_report(target_id, reason, content) if self._client else self._nc()

    # Account
    async def update_profile(self, **kwargs) -> Dict:
        return self._client.update_profile(**kwargs) if self._client else self._nc()

    # Misc
    async def parse_link(self, url) -> Dict:
        return self._client.parse_link(url) if self._client else self._nc()

    async def last_online(self, user_id) -> Dict:
        return self._client.last_online(user_id) if self._client else self._nc()

    async def get_chat_info(self, chat_id) -> Dict[str, Any]:
        if not self._client:
            return {"name": chat_id, "type": "dm"}
        for fn, tp in [(self._client.get_user_info, "dm"), (self._client.get_group_info, "group")]:
            info = fn(chat_id)
            if info:
                name = ""
                if isinstance(info, dict):
                    name = info.get("name", info.get("displayName", info.get("groupName", "")))
                elif hasattr(info, "name"):
                    name = info.name
                return {"name": name or chat_id, "type": tp, "chat_id": chat_id}
        return {"name": chat_id, "type": "dm", "chat_id": chat_id}

    # ── Incoming messages ──

    def _on_zalo_message(self, mid, author_id, message, message_object, thread_id, thread_type, **kw):
        try:
            if self._client and author_id == self._client.own_id:
                return
            if not message and not message_object:
                return

            is_group = False
            if thread_type:
                TT = _models().ThreadType
                try:
                    is_group = (thread_type == TT.GROUP)
                except Exception:
                    is_group = str(thread_type).lower() in ("group", "1")

            chat_type = "group" if is_group else "dm"
            self._chat_type_cache[thread_id] = chat_type

            text = message or ""
            if not text and message_object:
                text = str(message_object)
            if not text:
                return

            # Mark as read
            if mid and author_id:
                self._client.mark_read(mid, mid, author_id, thread_id, is_group)

            source = self.build_source(
                chat_id=thread_id, chat_name=str(thread_id), chat_type=chat_type,
                user_id=author_id or "", user_name=author_id or "",
                message_id=mid or str(int(time.time() * 1000)),
            )
            event = MessageEvent(
                text=text, message_type=MessageType.TEXT, source=source,
                raw_message=message_object, message_id=mid or str(int(time.time() * 1000)),
            )
            self.handle_message(event)
        except Exception as e:
            logger.error("Zalo: msg handler error: %s", e, exc_info=True)

    def _on_delivery(self, msg_ids, thread_id, thread_type, ts, **kw):
        logger.debug("Zalo: delivered %s in %s", msg_ids, thread_id)

    def _on_seen(self, msg_ids, thread_id, thread_type, ts, **kw):
        logger.debug("Zalo: seen %s in %s", msg_ids, thread_id)

    def _on_event(self, event_data, event_type, **kw):
        logger.info("Zalo: event %s", event_type)

    def _on_error(self, error, ts, **kw):
        err_str = str(error).lower() if error else ""
        if "login" in err_str:
            logger.error("Zalo: session expired (ts=%d)", ts)
        else:
            logger.error("Zalo: ws error at %d: %s", ts, error)

    def _is_group(self, chat_id, metadata=None):
        if metadata and metadata.get("thread_type") == "group":
            return True
        return self._chat_type_cache.get(chat_id) == "group"


# ── Plugin hooks ─────────────────────────────────────────────────────────

def check_requirements() -> bool:
    try:
        import importlib
        importlib.import_module("zca-py")
        return True
    except ImportError:
        pass
    return _bridge_script().exists()

def validate_config(config):
    extra = getattr(config, "extra", {}) or {}
    method = os.getenv("ZALO_LOGIN_METHOD", "").lower() or extra.get("login_method", "qr").lower()
    if method == "phone":
        phone = os.getenv("ZALO_PHONE") or extra.get("phone", "")
        password = os.getenv("ZALO_PASSWORD") or extra.get("password", "")
        imei = os.getenv("ZALO_IMEI") or extra.get("imei", "")
        if not phone: return "ZALO_PHONE required for phone login"
        if not password: return "ZALO_PASSWORD required for phone login"
        if not imei: return "ZALO_IMEI required for phone login"
    return None

def is_connected(config):
    extra = getattr(config, "extra", {}) or {}
    method = os.getenv("ZALO_LOGIN_METHOD", "").lower() or extra.get("login_method", "qr").lower()
    if method == "phone":
        return bool(os.getenv("ZALO_PHONE") or extra.get("phone", ""))
    return True

def interactive_setup():
    try:
        from hermes_cli.gateway import get_env_value, save_env_value
        from hermes_cli.prompts import prompt, prompt_yes_no, print_info, print_success, print_warning
    except ImportError:
        print("Set env vars manually: ZALO_LOGIN_METHOD=qr")
        return
    print_info("\U0001f4ac Zalo Setup (v0.2 — Za-go inspired)")
    print_warning("\u26a0 Unofficial — account may get banned!")
    use_qr = prompt_yes_no("Use QR code login?", True)
    if use_qr:
        save_env_value("ZALO_LOGIN_METHOD", "qr")
        print_success("QR login configured!")
    else:
        save_env_value("ZALO_LOGIN_METHOD", "phone")
        phone = prompt("Phone (+84901234567)")
        if phone: save_env_value("ZALO_PHONE", phone.strip())
        password = prompt("Password", password=True)
        if password: save_env_value("ZALO_PASSWORD", password)
        imei = prompt("IMEI")
        if imei: save_env_value("ZALO_IMEI", imei.strip())
    allow_all = prompt_yes_no("Allow all users?", True)
    if allow_all:
        save_env_value("ZALO_ALLOW_ALL_USERS", "true")
    else:
        allowed = prompt("Allowed user IDs (comma-separated)")
        if allowed: save_env_value("ZALO_ALLOWED_USERS", allowed.replace(" ", ""))
    print_success("Done! Restart: hermes gateway restart")

def register(ctx):
    ctx.register_platform(
        name="zalo", label="Zalo",
        adapter_factory=lambda cfg: ZaloAdapter(cfg),
        check_fn=check_requirements,
        validate_config=validate_config,
        is_connected=is_connected,
        required_env=[],
        install_hint="pip install zca-py && npm install zca-js",
        setup_fn=interactive_setup,
        allowed_users_env="ZALO_ALLOWED_USERS",
        allow_all_env="ZALO_ALLOW_ALL_USERS",
        max_message_length=2000,
        emoji="\U0001f4ac",
        pii_safe=False,
        allow_update_command=True,
        platform_hint=(
            "You are chatting via Zalo. Supports rich text (**bold**, *italic*, __underline__, "
            "~~strike~~, ==yellow==, !!red!!, ++green++), images, files, voice, video, GIF, "
            "stickers, reactions, links, group management. Messages limited to ~2000 chars."
        ),
    )