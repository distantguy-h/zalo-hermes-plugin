<div align="center">

# 🔌 Zalo Hermes Plugin

**Zalo personal account gateway for [Hermes Agent](https://github.com/nous-research/hermes)**

Connect your Zalo account to Hermes — send messages, manage groups, make voice calls, upload files, and more.

[![Zalo](https://img.shields.io/badge/Platform-Zalo-008FE5?style=flat-square)](https://zalo.me)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue?style=flat-square)](https://python.org)
[![Node.js 18+](https://img.shields.io/badge/Node.js-18+-339933?style=flat-square)](https://nodejs.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE)

</div>

---

## ✨ Features

- 💬 **Messaging** — Text, images, files, voice, video, GIF, stickers, reactions, links
- 🎨 **Rich formatting** — Bold, italic, underline, strikethrough, colored text, custom font size
- 👥 **Group management** — Create, kick, admin, poll, pin, link invite, deputy management
- 🤝 **Friend management** — Add, block, unblock, alias, online status
- 📞 **Voice calls** — 1-on-1 and group calls via RTP
- 📤 **File uploads** — Chunked upload (3MB/chunk, max 9MB) with auto-detection
- 📋 **Polls** — Create, vote, lock, add options
- 📝 **Notes & Reminders** — Group notes, pinned messages, scheduled reminders
- 🔍 **Search** — Users by phone/username, stickers
- 🛡️ **53+ API methods** covering all major Zalo features

---

## ⚠️ Disclaimer

This is **unofficial** and **experimental**. Zalo may lock or ban your account.
Use at your own risk. This project is not affiliated with Zalo/VNG.

---

## 📁 Project Structure

```
zalo-hermes-plugin/
├── adapter.py            Core plugin — ZaloClient + ZaloAdapter
├── api.py                53+ API methods via Node.js bridge
├── call.py               Voice call (1-on-1 + group)
├── upload.py             Chunked file upload
├── zalo-api-bridge.js    Node.js bridge → zca-js
├── zalo-qr-login.js      QR code login
├── plugin.yaml           Plugin metadata
├── package.json          Node.js dependencies
└── __init__.py            Python package init
```

---

## 🚀 Installation

### 1. Clone

```bash
git clone https://github.com/distantguy-h/zalo-hermes-plugin.git
cd zalo-hermes-plugin
```

### 2. Install dependencies

```bash
# Python
pip install zca-py pycryptodome

# Node.js
npm install
```

### 3. Login

```bash
# QR code login (recommended)
node zalo-qr-login.js
# → Scan with Zalo mobile app
# → Session saved to ~/.hermes/zalo_session.json
```

Or configure phone login via environment variables:

```bash
export ZALO_LOGIN_METHOD=phone
export ZALO_PHONE=+84901234567
export ZALO_PASSWORD=your_password
export ZALO_IMEI=your_imei
```

### 4. Configure Hermes

Add to your Hermes config (`~/.hermes/config.yaml`):

```yaml
platforms:
  - name: zalo
```

Then restart: `hermes gateway restart`

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────┐
│          Hermes Agent (Python)               │
│                                             │
│  adapter.py  ──►  zca-py  ──► Zalo WS      │
│      │                (messages, typing)     │
│      │                                      │
│  api.py  ──► subprocess  ──► zca-js         │
│  call.py     (Node bridge)   (53+ APIs)     │
│  upload.py                   (AES, signing) │
└─────────────────────────────────────────────┘
```

**Why a Node.js bridge?** zca-js handles AES encode/decode, service maps, parameter signing, and cookie management — too complex to replicate in Python. The bridge provides a clean subprocess interface while zca-js does the heavy lifting.

---

## 📖 API Reference

### Account & Profile

| Method | Description |
|---|---|
| `get_own_id()` | Get your user ID |
| `fetch_account_info()` | Full account info |
| `get_own_profile()` | Your profile |
| `get_user_info(user_id)` | Another user's profile |
| `find_user(phone_number)` | Find user by phone |
| `find_user_by_username(username)` | Find by Zalo name |
| `update_profile(**kwargs)` | Update your profile |
| `change_account_avatar(path)` | Change avatar |
| `get_qr()` | Your personal QR |

### Friends

| Method | Description |
|---|---|
| `get_all_friends()` | Friend list |
| `get_close_friends()` | Close friends |
| `get_friend_recommendations()` | Friend suggestions |
| `get_friend_onlines()` | Online friends |
| `send_friend_request(user_id, msg)` | Send friend request |
| `accept_friend_request(user_id)` | Accept request |
| `reject_friend_request(user_id)` | Reject request |
| `remove_friend(user_id)` | Unfriend |
| `change_friend_alias(user_id, alias)` | Set nickname |
| `block_user(user_id)` | Block user |
| `unblock_user(user_id)` | Unblock user |

### Groups

| Method | Description |
|---|---|
| `get_all_groups()` | All groups |
| `get_group_info(group_id)` | Group info |
| `get_group_members_info(gid, ids)` | Member details |
| `get_group_chat_history(group_id)` | Chat history |
| `create_group(name, members, desc)` | Create group |
| `leave_group(group_id)` | Leave group |
| `add_user_to_group(uid, gid)` | Add member |
| `remove_user_from_group(uid, gid)` | Remove member |
| `change_group_name(name, gid)` | Rename group |
| `change_group_owner(new_id, gid)` | Transfer ownership |
| `add_group_deputy(mid, gid)` | Add deputy |
| `remove_group_deputy(mid, gid)` | Remove deputy |

### Group Links

| Method | Description |
|---|---|
| `get_group_link_detail(gid)` | Invite link info |
| `get_group_link_info(link)` | Check invite link |
| `join_group_link(link)` | Join via link |
| `enable_group_link(gid)` | Enable invites |
| `disable_group_link(gid)` | Disable invites |

### Polls

| Method | Description |
|---|---|
| `create_poll(question, options, gid)` | Create poll |
| `vote_poll(poll_id, option_ids)` | Cast vote |
| `lock_poll(poll_id)` | Lock poll |
| `get_poll_detail(poll_id)` | Poll details |
| `add_poll_options(poll_id, options)` | Add options |

### Stickers

| Method | Description |
|---|---|
| `search_sticker(keyword, limit)` | Search stickers |
| `get_stickers(category_id)` | Stickers by category |
| `get_stickers_detail(sticker_id)` | Sticker details |

### Notes & Reminders

| Method | Description |
|---|---|
| `create_note(gid, content)` | Create note |
| `edit_note(note_id, content)` | Edit note |
| `get_pinned_messages(gid)` | Pinned messages |
| `get_group_notes(gid)` | Group notes |
| `get_group_polls(gid)` | Group polls |
| `create_reminder(gid, title, time)` | Create reminder |
| `get_list_reminder(gid)` | Reminder list |

### Chat Management

| Method | Description |
|---|---|
| `set_mute(tid, is_mute, is_group)` | Mute/unmute |
| `update_auto_delete_chat(tid, ttl)` | Auto-delete settings |
| `get_archived_chat_list()` | Archived chats |
| `get_pin_conversations()` | Pinned chats |
| `get_unread_mark()` | Unread marks |
| `delete_chat(tid, is_group)` | Delete chat |
| `parse_link(url)` | Link preview |
| `last_online(user_id)` | Last seen time |
| `custom(method, params)` | Call any zca-js method |

### Voice Calls

| Method | Description |
|---|---|
| `send_call(target_id)` | 1-on-1 call |
| `send_group_call(gid, user_ids)` | Group call |
| `add_to_group_call(cid, host, gid, uid)` | Add to call |
| `cancel_group_call(cid, host, gid)` | Cancel group call |

---

## 🔧 Node.js Bridge

The bridge (`zalo-api-bridge.js`) supports multiple modes:

```bash
# Single API call
node zalo-api-bridge.js fetchAccountInfo
node zalo-api-bridge.js getUserInfo '{"userId":"123"}'
node zalo-api-bridge.js findUser '["0395223653"]'

# Batch mode (stdin)
echo '[{"m":"getAllFriends"},{"m":"getAllGroups"}]' | node zalo-api-bridge.js --batch

# Server mode (persistent JSON-RPC)
node zalo-api-bridge.js --serve
```

---

## 🔑 Environment Variables

| Variable | Default | Description |
|---|---|---|
| `ZALO_LOGIN_METHOD` | `qr` | Login method: `qr` or `phone` |
| `ZALO_PHONE` | — | Phone number (phone login) |
| `ZALO_PASSWORD` | — | Password (phone login) |
| `ZALO_IMEI` | — | Device IMEI (phone login) |
| `ZALO_SESSION` | `~/.hermes/zalo_session.json` | Session file path |
| `ZALO_ALLOW_ALL_USERS` | `false` | Accept messages from anyone |
| `ZALO_ALLOWED_USERS` | — | Comma-separated allowed user IDs |

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.

---

<div align="center">

Made with ❤️ by **DistantGuy**

</div>
