"""
Zalo API — Node.js bridge wrapper.
Routes all API calls through zca-js via zalo-api-bridge.js.
zca-js handles: AES encode/decode, cookie management, service maps, signing.
"""

import json, logging, subprocess, os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

BRIDGE_SCRIPT = Path(__file__).parent / "zalo-api-bridge.js"
BRIDGE_TIMEOUT = 30


class ZaloAPI:
    """Full Zalo API wrapper. Routes calls through Node.js bridge (zca-js)."""

    def __init__(self, session: Optional[dict] = None):
        """
        Args:
            session: Zalo session dict (not used directly, bridge reads from file).
                     Kept for API compatibility.
        """
        self._bridge = str(BRIDGE_SCRIPT)
        self._env = os.environ.copy()
        # Suppress Node.js warnings
        self._env.setdefault("NODE_NO_WARNINGS", "1")

    # ── Core bridge call ──

    def _call(self, method: str, *args, **kwargs) -> Any:
        """Call a zca-js method via the Node.js bridge."""
        if not BRIDGE_SCRIPT.exists():
            raise FileNotFoundError(f"Bridge script not found: {self._bridge}")

        cmd = ["node", self._bridge, method]

        if args and kwargs:
            call_args = list(args)
            call_args.append(kwargs)
        elif args:
            call_args = list(args)
        elif kwargs:
            call_args = [kwargs]
        else:
            call_args = None

        if call_args is not None:
            cmd.append(json.dumps(call_args, ensure_ascii=False))

        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=BRIDGE_TIMEOUT,
                cwd=str(BRIDGE_SCRIPT.parent), env=self._env,
            )
            if result.returncode != 0:
                err = result.stderr.strip().split('\n')[-1] if result.stderr else "unknown error"
                logger.error("Bridge %s failed: %s", method, err)
                return None

            # Parse stdout — find the JSON line (last non-empty line)
            for line in reversed(result.stdout.strip().split('\n')):
                if not line.strip():
                    continue
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue

            logger.error("Bridge %s: no JSON in output", method)
            return None

        except subprocess.TimeoutExpired:
            logger.error("Bridge %s timed out (%ds)", method, BRIDGE_TIMEOUT)
            return None
        except FileNotFoundError:
            logger.error("Node.js not found")
            return None
        except Exception as e:
            logger.error("Bridge %s error: %s", method, e)
            return None

    def _ok(self, data, label="") -> Dict:
        """Standard result wrapper."""
        if data is None:
            return {"success": False, "error": f"{label} returned no data"}
        if isinstance(data, dict) and data.get("error_code"):
            return {"success": False, "error": f"{label} error: {data}", "raw": data}
        return {"success": True, "data": data}

    # ────────────────────────────────────────────────────────────────
    # ACCOUNT & PROFILE
    # ────────────────────────────────────────────────────────────────

    def get_own_id(self) -> Optional[str]:
        return self._call("getOwnId")

    def fetch_account_info(self) -> Dict:
        return self._ok(self._call("fetchAccountInfo"), "fetch_account_info")

    def get_own_profile(self) -> Dict:
        info = self._call("fetchAccountInfo")
        if info and isinstance(info, dict):
            return {"success": True, "data": info.get("profile", info)}
        return {"success": False, "error": "No profile data"}

    def get_user_info(self, user_id: str) -> Dict:
        return self._ok(self._call("getUserInfo", {"userId": user_id}), "get_user_info")

    def get_multi_users_by_phones(self, phones: list) -> Dict:
        return self._ok(self._call("getMultiUsersByPhones", {"phones": phones}), "get_multi_users")

    def find_user(self, phone_number: str) -> Dict:
        """Find user by phone number."""
        return self._ok(self._call("findUser", phone_number), "find_user")

    def find_user_by_username(self, username: str) -> Dict:
        return self._ok(self._call("findUserByUsername", {"username": username}), "find_user_by_username")

    def update_profile(self, **kwargs) -> Dict:
        return self._ok(self._call("updateProfile", kwargs), "update_profile")

    def update_profile_bio(self, bio: str) -> Dict:
        return self._ok(self._call("updateProfileBio", {"bio": bio}), "update_profile_bio")

    def change_account_avatar(self, avatar_path: str) -> Dict:
        return self._ok(self._call("changeAccountAvatar", {"avatarPath": avatar_path}), "change_avatar")

    def get_avatar_list(self) -> Dict:
        return self._ok(self._call("getAvatarList"), "get_avatar_list")

    def get_qr(self) -> Dict:
        return self._ok(self._call("getQR"), "get_qr")

    # ────────────────────────────────────────────────────────────────
    # FRIENDS
    # ────────────────────────────────────────────────────────────────

    def get_all_friends(self) -> Dict:
        return self._ok(self._call("getAllFriends"), "get_all_friends")

    def get_close_friends(self) -> Dict:
        return self._ok(self._call("getCloseFriends"), "get_close_friends")

    def get_friend_recommendations(self) -> Dict:
        return self._ok(self._call("getFriendRecommendations"), "get_friend_recommendations")

    def get_sent_friend_requests(self) -> Dict:
        return self._ok(self._call("getSentFriendRequest"), "get_sent_friend_requests")

    def get_friend_request_status(self, user_id: str) -> Dict:
        return self._ok(self._call("getFriendRequestStatus", {"userId": user_id}), "friend_request_status")

    def send_friend_request(self, user_id: str, msg: str = "") -> Dict:
        return self._ok(self._call("sendFriendRequest", {"userId": user_id, "msg": msg}), "send_friend_request")

    def accept_friend_request(self, user_id: str) -> Dict:
        return self._ok(self._call("acceptFriendRequest", {"userId": user_id}), "accept_friend")

    def reject_friend_request(self, user_id: str) -> Dict:
        return self._ok(self._call("rejectFriendRequest", {"userId": user_id}), "reject_friend")

    def remove_friend(self, user_id: str) -> Dict:
        return self._ok(self._call("removeFriend", {"userId": user_id}), "unfriend")

    def undo_friend_request(self, user_id: str) -> Dict:
        return self._ok(self._call("undoFriendRequest", {"userId": user_id}), "undo_friend_request")

    def change_friend_alias(self, user_id: str, alias: str) -> Dict:
        return self._ok(self._call("changeFriendAlias", {"userId": user_id, "alias": alias}), "change_alias")

    def remove_friend_alias(self, user_id: str) -> Dict:
        return self._ok(self._call("removeFriendAlias", {"userId": user_id}), "remove_alias")

    def get_alias_list(self) -> Dict:
        return self._ok(self._call("getAliasList"), "get_alias_list")

    def get_friend_onlines(self) -> Dict:
        return self._ok(self._call("getFriendOnlines"), "get_friend_onlines")

    # ────────────────────────────────────────────────────────────────
    # BLOCK
    # ────────────────────────────────────────────────────────────────

    def block_user(self, user_id: str) -> Dict:
        return self._ok(self._call("blockUser", {"userId": user_id}), "block_user")

    def unblock_user(self, user_id: str) -> Dict:
        return self._ok(self._call("unblockUser", {"userId": user_id}), "unblock_user")

    # ────────────────────────────────────────────────────────────────
    # GROUPS
    # ────────────────────────────────────────────────────────────────

    def get_all_groups(self) -> Dict:
        return self._ok(self._call("getAllGroups"), "get_all_groups")

    def get_group_info(self, group_id: str) -> Dict:
        return self._ok(self._call("getGroupInfo", {"groupId": group_id}), "get_group_info")

    def get_group_members_info(self, group_id: str, member_ids: list) -> Dict:
        return self._ok(self._call("getGroupMembersInfo", {"groupId": group_id, "memberIds": member_ids}),
                        "get_group_members_info")

    def get_group_chat_history(self, group_id: str) -> Dict:
        return self._ok(self._call("getGroupChatHistory", {"groupId": group_id}), "get_group_chat_history")

    def create_group(self, name: str, members: list = None, description: str = None) -> Dict:
        p = {"name": name}
        if members: p["members"] = members
        if description: p["description"] = description
        return self._ok(self._call("createGroup", p), "create_group")

    def disperse_group(self, group_id: str) -> Dict:
        return self._ok(self._call("disperseGroup", {"groupId": group_id}), "disperse_group")

    def leave_group(self, group_id: str) -> Dict:
        return self._ok(self._call("leaveGroup", {"groupId": group_id}), "leave_group")

    def add_user_to_group(self, user_id: str, group_id: str) -> Dict:
        return self._ok(self._call("addUserToGroup", {"userId": user_id, "groupId": group_id}),
                        "add_user_to_group")

    def remove_user_from_group(self, user_id: str, group_id: str) -> Dict:
        return self._ok(self._call("removeUserFromGroup", {"userId": user_id, "groupId": group_id}),
                        "remove_user_from_group")

    def change_group_name(self, name: str, group_id: str) -> Dict:
        return self._ok(self._call("changeGroupName", {"name": name, "groupId": group_id}),
                        "change_group_name")

    def change_group_avatar(self, avatar_path: str, group_id: str) -> Dict:
        return self._ok(self._call("changeGroupAvatar", {"avatarPath": avatar_path, "groupId": group_id}),
                        "change_group_avatar")

    def change_group_owner(self, new_owner_id: str, group_id: str) -> Dict:
        return self._ok(self._call("changeGroupOwner", {"newOwnerId": new_owner_id, "groupId": group_id}),
                        "change_group_owner")

    def add_group_deputy(self, member_id: str, group_id: str) -> Dict:
        return self._ok(self._call("addGroupDeputy", {"memberId": member_id, "groupId": group_id}),
                        "add_group_deputy")

    def remove_group_deputy(self, member_id: str, group_id: str) -> Dict:
        return self._ok(self._call("removeGroupDeputy", {"memberId": member_id, "groupId": group_id}),
                        "remove_group_deputy")

    # ── Group Link ──

    def get_group_link_detail(self, group_id: str) -> Dict:
        return self._ok(self._call("getGroupLinkDetail", {"groupId": group_id}), "get_group_link")

    def get_group_link_info(self, link: str) -> Dict:
        return self._ok(self._call("getGroupLinkInfo", {"link": link}), "check_group_link")

    def join_group_link(self, link: str) -> Dict:
        return self._ok(self._call("joinGroupLink", {"link": link}), "join_group")

    def enable_group_link(self, group_id: str) -> Dict:
        return self._ok(self._call("enableGroupLink", {"groupId": group_id}), "enable_group_link")

    def disable_group_link(self, group_id: str) -> Dict:
        return self._ok(self._call("disableGroupLink", {"groupId": group_id}), "disable_group_link")

    # ── Group Invite Box ──

    def get_group_invite_box_list(self, group_id: str) -> Dict:
        return self._ok(self._call("getGroupInviteBoxList", {"groupId": group_id}), "invite_box_list")

    def invite_user_to_groups(self, user_id: str, group_ids: list) -> Dict:
        return self._ok(self._call("inviteUserToGroups", {"userId": user_id, "groupIds": group_ids}),
                        "invite_to_groups")

    # ── Pending Members ──

    def get_pending_group_members(self, group_id: str) -> Dict:
        return self._ok(self._call("getPendingGroupMembers", {"groupId": group_id}), "get_pending_members")

    def review_pending_member(self, member_id: str, group_id: str, approve: bool = True) -> Dict:
        return self._ok(self._call("reviewPendingMemberRequest",
                                   {"memberId": member_id, "groupId": group_id, "isApprove": approve}),
                        "review_pending_member")

    # ── Blocked Members ──

    def add_group_blocked_member(self, member_id: str, group_id: str) -> Dict:
        return self._ok(self._call("addGroupBlockedMember", {"memberId": member_id, "groupId": group_id}),
                        "block_group_member")

    def remove_group_blocked_member(self, member_id: str, group_id: str) -> Dict:
        return self._ok(self._call("removeGroupBlockedMember", {"memberId": member_id, "groupId": group_id}),
                        "unblock_group_member")

    def get_group_blocked_member(self, group_id: str) -> Dict:
        return self._ok(self._call("getGroupBlockedMember", {"groupId": group_id}), "get_blocked_members")

    # ────────────────────────────────────────────────────────────────
    # MESSAGES
    # ────────────────────────────────────────────────────────────────

    def delete_message(self, message) -> Dict:
        return self._ok(self._call("deleteMessage", message), "delete_message")

    def forward_message(self, message, target_id: str, is_group: bool = False) -> Dict:
        return self._ok(self._call("forwardMessage",
                                   {"message": message, "targetId": target_id, "isGroup": is_group}),
                        "forward_message")

    def undo(self, message) -> Dict:
        return self._ok(self._call("undo", message), "undo")

    # ────────────────────────────────────────────────────────────────
    # REACTIONS
    # ────────────────────────────────────────────────────────────────

    def add_reaction(self, reaction_type: int, icon: str, message, thread_id: str,
                     is_group: bool = False) -> Dict:
        return self._ok(self._call("addReaction",
                                   {"reactionType": reaction_type, "icon": icon, "message": message,
                                    "threadId": thread_id, "isGroup": is_group}), "add_reaction")

    # ────────────────────────────────────────────────────────────────
    # POLL
    # ────────────────────────────────────────────────────────────────

    def create_poll(self, question: str, options: list, group_id: str, **kwargs) -> Dict:
        p = {"question": question, "options": options, "groupId": group_id, **kwargs}
        return self._ok(self._call("createPoll", p), "create_poll")

    def vote_poll(self, poll_id, option_ids: list) -> Dict:
        return self._ok(self._call("votePoll", {"pollId": poll_id, "optionIds": option_ids}), "vote_poll")

    def lock_poll(self, poll_id) -> Dict:
        return self._ok(self._call("lockPoll", {"pollId": poll_id}), "lock_poll")

    def get_poll_detail(self, poll_id) -> Dict:
        return self._ok(self._call("getPollDetail", {"pollId": poll_id}), "get_poll_detail")

    def add_poll_options(self, poll_id, options: list) -> Dict:
        return self._ok(self._call("addPollOptions", {"pollId": poll_id, "options": options}), "add_poll_options")

    def share_poll(self, poll_id, target_id: str, is_group: bool = False) -> Dict:
        return self._ok(self._call("sharePoll", {"pollId": poll_id, "targetId": target_id, "isGroup": is_group}),
                        "share_poll")

    # ────────────────────────────────────────────────────────────────
    # STICKER
    # ────────────────────────────────────────────────────────────────

    def search_sticker(self, keyword: str, limit: int = 50) -> Dict:
        """Search stickers by keyword (string)."""
        return self._ok(self._call("searchSticker", keyword, limit), "search_sticker")

    def get_stickers(self, category_id: str) -> Dict:
        return self._ok(self._call("getStickers", {"categoryId": category_id}), "get_stickers")

    def get_stickers_detail(self, sticker_id: str) -> Dict:
        return self._ok(self._call("getStickersDetail", {"stickerId": sticker_id}), "get_stickers_detail")

    def get_sticker_category_detail(self, category_id: str) -> Dict:
        return self._ok(self._call("getStickerCategoryDetail", {"categoryId": category_id}),
                        "get_sticker_category")

    # ────────────────────────────────────────────────────────────────
    # NOTES & REMINDERS
    # ────────────────────────────────────────────────────────────────

    def create_note(self, group_id: str, content: str) -> Dict:
        return self._ok(self._call("createNote", {"groupId": group_id, "content": content}), "create_note")

    def edit_note(self, note_id: str, content: str) -> Dict:
        return self._ok(self._call("editNote", {"noteId": note_id, "content": content}), "edit_note")

    def get_list_board(self, group_id: str, board_type: int = 0, page: int = 1, count: int = 20) -> Dict:
        return self._ok(self._call("getListBoard",
                                   {"groupId": group_id, "type": board_type, "page": page, "count": count}),
                        "get_board_list")

    def get_pinned_messages(self, group_id: str, page=1, count=20) -> Dict:
        return self.get_list_board(group_id, board_type=2, page=page, count=count)

    def get_group_notes(self, group_id: str, page=1, count=20) -> Dict:
        return self.get_list_board(group_id, board_type=1, page=page, count=count)

    def get_group_polls(self, group_id: str, page=1, count=20) -> Dict:
        return self.get_list_board(group_id, board_type=3, page=page, count=count)

    def create_reminder(self, group_id: str, title: str, remind_at: int, **kwargs) -> Dict:
        p = {"groupId": group_id, "title": title, "remindAt": remind_at, **kwargs}
        return self._ok(self._call("createReminder", p), "create_reminder")

    def get_list_reminder(self, group_id: str) -> Dict:
        return self._ok(self._call("getListReminder", {"groupId": group_id}), "get_reminders")

    def edit_reminder(self, reminder_id: str, **kwargs) -> Dict:
        return self._ok(self._call("editReminder", {"reminderId": reminder_id, **kwargs}), "edit_reminder")

    def remove_reminder(self, reminder_id: str) -> Dict:
        return self._ok(self._call("removeReminder", {"reminderId": reminder_id}), "remove_reminder")

    # ────────────────────────────────────────────────────────────────
    # MUTE & SETTINGS
    # ────────────────────────────────────────────────────────────────

    def get_mute(self) -> Dict:
        return self._ok(self._call("getMute"), "get_mute")

    def set_mute(self, thread_id: str, is_mute: bool = True, is_group: bool = False) -> Dict:
        return self._ok(self._call("setMute",
                                   {"threadId": thread_id, "isMute": is_mute, "isGroup": is_group}),
                        "set_mute")

    def update_auto_delete_chat(self, thread_id: str, ttl: int, is_group: bool = False) -> Dict:
        return self._ok(self._call("updateAutoDeleteChat",
                                   {"threadId": thread_id, "ttl": ttl, "isGroup": is_group}),
                        "set_auto_delete")

    def get_auto_delete_chat(self, thread_id: str) -> Dict:
        return self._ok(self._call("getAutoDeleteChat", {"threadId": thread_id}), "get_auto_delete")

    def update_group_settings(self, group_id: str, **kwargs) -> Dict:
        return self._ok(self._call("updateGroupSettings", {"groupId": group_id, **kwargs}),
                        "update_group_settings")

    # ────────────────────────────────────────────────────────────────
    # CHAT MANAGEMENT
    # ────────────────────────────────────────────────────────────────

    def delete_chat(self, thread_id: str, is_group: bool = False) -> Dict:
        return self._ok(self._call("deleteChat", {"threadId": thread_id, "isGroup": is_group}), "delete_chat")

    def get_archived_chat_list(self) -> Dict:
        return self._ok(self._call("getArchivedChatList"), "get_archived_chats")

    def update_archived_chat_list(self, thread_id: str, archive: bool = True) -> Dict:
        return self._ok(self._call("updateArchivedChatList",
                                   {"threadId": thread_id, "isArchive": archive}), "archive_chat")

    def get_pin_conversations(self) -> Dict:
        return self._ok(self._call("getPinConversations"), "get_pin_conversations")

    def set_pinned_conversations(self, thread_ids: list) -> Dict:
        return self._ok(self._call("setPinnedConversations", {"threadIds": thread_ids}), "set_pinned")

    def get_hidden_conversations(self) -> Dict:
        return self._ok(self._call("getHiddenConversations"), "get_hidden_conversations")

    def set_hidden_conversations(self, thread_id: str, hidden: bool = True) -> Dict:
        return self._ok(self._call("setHiddenConversations",
                                   {"threadId": thread_id, "isHidden": hidden}), "set_hidden")

    def get_unread_mark(self) -> Dict:
        return self._ok(self._call("getUnreadMark"), "get_unread_mark")

    def add_unread_mark(self, thread_id: str) -> Dict:
        return self._ok(self._call("addUnreadMark", {"threadId": thread_id}), "add_unread_mark")

    def remove_unread_mark(self, thread_id: str) -> Dict:
        return self._ok(self._call("removeUnreadMark", {"threadId": thread_id}), "remove_unread_mark")

    # ────────────────────────────────────────────────────────────────
    # LABELS
    # ────────────────────────────────────────────────────────────────

    def get_labels(self) -> Dict:
        return self._ok(self._call("getLabels"), "get_labels")

    def update_labels(self, thread_id: str, labels: list) -> Dict:
        return self._ok(self._call("updateLabels", {"threadId": thread_id, "labels": labels}), "update_labels")

    # ────────────────────────────────────────────────────────────────
    # QUICK MESSAGES (canned responses)
    # ────────────────────────────────────────────────────────────────

    def get_quick_message_list(self) -> Dict:
        return self._ok(self._call("getQuickMessageList"), "get_quick_messages")

    def add_quick_message(self, name: str, content: str) -> Dict:
        return self._ok(self._call("addQuickMessage", {"name": name, "content": content}), "add_quick_message")

    def update_quick_message(self, msg_id: str, name: str, content: str) -> Dict:
        return self._ok(self._call("updateQuickMessage",
                                   {"id": msg_id, "name": name, "content": content}), "update_quick_message")

    def remove_quick_message(self, msg_id: str) -> Dict:
        return self._ok(self._call("removeQuickMessage", {"id": msg_id}), "remove_quick_message")

    # ────────────────────────────────────────────────────────────────
    # MISC
    # ────────────────────────────────────────────────────────────────

    def send_report(self, target_id: str, reason: int, content: str = "") -> Dict:
        return self._ok(self._call("sendReport",
                                   {"targetId": target_id, "reason": reason, "content": content}), "send_report")

    def parse_link(self, url: str) -> Dict:
        return self._ok(self._call("parseLink", {"url": url}), "parse_link")

    def last_online(self, user_id: str) -> Dict:
        return self._ok(self._call("lastOnline", {"userId": user_id}), "last_online")

    def get_context(self) -> Dict:
        """Get the internal context (secretKey, cookies, etc.)."""
        return self._ok(self._call("getContext"), "get_context")

    def get_cookie(self) -> Dict:
        return self._ok(self._call("getCookie"), "get_cookie")

    def get_settings(self) -> Dict:
        return self._ok(self._call("getSettings"), "get_settings")

    def update_active_status(self, active: bool = True) -> Dict:
        return self._ok(self._call("updateActiveStatus", {"isActive": active}), "update_active_status")

    def keep_alive(self) -> Dict:
        return self._ok(self._call("keepAlive"), "keep_alive")

    def get_friend_board_list(self, user_id: str) -> Dict:
        return self._ok(self._call("getFriendBoardList", {"userId": user_id}), "get_friend_board")

    def send_card(self, thread_id: str, is_group: bool = False) -> Dict:
        return self._ok(self._call("sendCard", {"threadId": thread_id, "isGroup": is_group}), "send_card")

    def upload_attachment(self, file_path: str) -> Dict:
        return self._ok(self._call("uploadAttachment", {"filePath": file_path}), "upload_attachment")

    def custom(self, method: str, params: dict) -> Any:
        """Call any zca-js method directly."""
        return self._call(method, params)
