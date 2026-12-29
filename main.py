import asyncio
import hashlib
import hmac
import json
import os
import random
import re
import string
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qsl
from flask import Flask, jsonify, render_template, render_template_string, request
import telebot
from telebot import types
from telethon import TelegramClient
from telethon.errors import FloodWaitError, SessionPasswordNeededError, UserAlreadyParticipantError
from telethon.sessions import StringSession
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest
from telethon.tl.functions.contacts import BlockRequest
from telethon.tl.functions.messages import (
    DeleteHistoryRequest,
    DeleteMessagesRequest,
    ImportChatInviteRequest,
    RequestWebViewRequest,
    SendMediaRequest,
    StartBotRequest,
)
from telethon.tl.types import InputMediaContact, User

BOT_TOKEN = os.getenv("BOT_TOKEN", "8797408738:AAFv1bHde80G5gNBvcp2O-dtdPZdgp-H228").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "7110803688"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://6yapf1jq7v.apps.bot-hosting.cloud").strip()
ACCOUNTS_FILE = "accounts.json"
UI_CONFIG_FILE = "ui_config.json"

DEFAULT_UI_CONFIG = {
    "per_row": 2,
    "color": "blue",
    "icons": {
        "add_account": "➕",
        "list_accounts": "📋",
        "join_channel": "📢",
        "start_bot": "🤖",
        "leave_channel": "🚪",
        "leave_bot": "🧹",
        "ui_settings": "🎨",
        "webapp": "🌐",
    },
}

COLOR_LABELS = {
    "blue": "🔵 أزرق",
    "black": "⚫ أسود",
    "green": "🟢 أخضر",
    "red": "🔴 أحمر",
}

VERIFY_KEYWORDS = [
    "تحقق", "اشتركت", "انضمامي", "موافق", "اوافق", "متابعه", "أتابع",
    "اتابع", "تمالاشتراك", "تأكيد", "تاكيد", "استمرار", "دخول", "check",
    "verify", "confirm", "agree", "العودة", "العوده", "رجوع", "back", "return"
]

RETURN_BTN_KEYWORDS = [
    "العودة إلى البوت", "العوده الي البوت", "العودة للبوت", "رجوع للبوت",
    "العودة", "العوده", "رجوع", "back to bot", "return"
]

BOT_PROMPT_KEYWORDS = [
    "توجه الى البوت", "توجه إلى البوت", "فتح البوت", "اذهب للبوت",
    "استخدام البوت", "start bot", "open bot"
]

MENU_PROMPT_PHRASES = [
    "اخترالخدمهالمطلوبه", "اخترمنالقائمه", "القائمهالرئيسيه", "قائمهالخياراتالرئيسيه",
    "الرصيدالحالي", "ايديحسابك", "اهلابكفيبوت", "مرحبابكفي", "اخترالقسم"
]

REGISTER_BTN_KEYWORDS = [
    "انشاء حساب", "إنشاء حساب", "تسجيل حساب", "حساب جديد", "تسجيل",
    "register", "sign up", "signup", "create account"
]

SKIP_TOP_BTN_KEYWORDS = [
    "شحن", "سحب", "كود", "هدية", "إهداء", "اهداء", "احالة", "إحالة",
    "تواصل", "رسالة", "ادمن", "أدمن", "شروط", "شروحات", "السجل",
    "apk", "موقع", "رجوع", "عودة", "back", "cancel", "إلغاء", "الغاء"
]

USERNAME_PROMPT_KEYWORDS = [
    "اسم المستخدم", "يوزر", "username", "user name", "اكتب الاسم", "أدخل الاسم",
    "اسم حسابك", "اسم الحساب", "حسابك الجديد", "بالأحرف الإنكليزية", "بالأحرف الإنجليزية"
]

PASSWORD_PROMPT_KEYWORDS = [
    "كلمة المرور", "كلمة السر", "باسوورد", "password", "pass", "رمز", "كود سري", "باس"
]

WEBAPP_KEYWORDS = [
    "تحقق", "تطبيق", "ويب", "webapp", "web app", "mini app", "فتح", "verify", "open"
]

def _generate_random_credentials():
    length = random.randint(8, 10)
    username = "".join(random.choices(string.ascii_lowercase, k=length))
    password = (
        random.choice(string.ascii_uppercase)
        + "".join(random.choices(string.ascii_letters + string.digits, k=9))
        + random.choice("!@#$%")
    )
    return username, password

def _eval_safe_math(expr: str):
    cleaned = (expr or "").replace("×", "*").replace("÷", "/").replace("−", "-")
    cleaned = re.sub(r"=\s*\??\s*$", "", cleaned).strip()
    if not re.fullmatch(r"[0-9+\-*/().\s]+", cleaned):
        return None
    if not re.search(r"[+\-*/]", cleaned):
        return None
    try:
        val = eval(cleaned, {"__builtins__": {}}, {})
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        return f"{val:.4f}".rstrip("0").rstrip(".")
    except Exception:
        return None

def _solve_math_from_text(text: str):
    if not text:
        return None
    candidates = re.findall(r"[0-9+\-*/×÷−().\s]{3,}(?:=\s*\??)?", text)
    for cand in candidates:
        res = _eval_safe_math(cand)
        if res is not None:
            return res
    return None

def _extract_text_captcha_code(text: str):
    if not text:
        return None
    low = text.lower()
    if not any(k in low for k in ("تحقق أمني", "تحقق امني", "أدخل الحروف", "ادخل الحروف", "captcha", "code")):
        return None

    for m in re.finditer(r"\[([A-Za-z0-9]{2,12})\]", text):
        token = m.group(1).strip()
        if token.lower() not in ("abc", "code", "bot"):
            return token

    m_after = re.search(r"(?:الظاهرة|التالية|code|كود)[:\s]*([A-Za-z0-9]{3,10})\b", text, re.IGNORECASE)
    if m_after:
        token = m_after.group(1).strip()
        if token.lower() not in ("abc", "code", "bot"):
            return token
    return None

async def _solve_text_code_captcha(client: TelegramClient, entity):
    msgs = await client.get_messages(entity, limit=4)
    for msg in msgs:
        txt = getattr(msg, "message", "") or ""
        code = _extract_text_captcha_code(txt)
        if code:
            await client.send_message(entity, code)
            await asyncio.sleep(2.2)
            return f"كود_تحقق:{code}"
    return None

def _ocr_image_bytes(img_bytes: bytes) -> str:
    if not img_bytes:
        return ""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf:
            tf.write(img_bytes)
            tmp_path = tf.name
        proc = subprocess.run(
            ["tesseract", tmp_path, "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception:
        pass
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
    return ""

async def _solve_inline_math_captcha(client: TelegramClient, entity):
    msgs = await client.get_messages(entity, limit=4)
    for msg in msgs:
        if not getattr(msg, "photo", None) or not msg.buttons:
            continue

        numeric_buttons = []
        refresh_pos = None
        for r_i, row in enumerate(msg.buttons):
            for c_i, btn in enumerate(row):
                b_txt = (getattr(btn, "text", None) or "").strip()
                if re.fullmatch(r"-?\d+(?:\.\d+)?", b_txt):
                    numeric_buttons.append((r_i, c_i, b_txt))
                elif any(k in b_txt for k in ("تحديث", "refresh", "reload")):
                    refresh_pos = (r_i, c_i)

        if not numeric_buttons:
            continue

        try:
            img_bytes = await asyncio.wait_for(client.download_media(msg, bytes), timeout=15)
        except Exception:
            img_bytes = b""

        ocr_txt = _ocr_image_bytes(img_bytes) if img_bytes else ""
        solved = _solve_math_from_text(ocr_txt)

        if solved is not None:
            for r_i, c_i, b_txt in numeric_buttons:
                if b_txt == str(solved):
                    try:
                        await msg.click(r_i, c_i)
                        await asyncio.sleep(2)
                        return f"كابتشا_أزرار:{b_txt}"
                    except Exception:
                        break

        r_i, c_i, b_txt = random.choice(numeric_buttons)
        try:
            await msg.click(r_i, c_i)
            await asyncio.sleep(2)
            return f"كابتشا_عشوائي:{b_txt}"
        except Exception:
            if refresh_pos:
                try:
                    await msg.click(*refresh_pos)
                    await asyncio.sleep(2)
                    return "كابتشا_تحديث"
                except Exception:
                    pass
    return None

async def _handle_math_or_image_challenge(client: TelegramClient, entity):
    txt_code_res = await _solve_text_code_captcha(client, entity)
    if txt_code_res:
        return txt_code_res

    btn_res = await _solve_inline_math_captcha(client, entity)
    if btn_res:
        return btn_res

    msgs = await client.get_messages(entity, limit=4)
    for msg in msgs:
        txt = getattr(msg, "message", "") or ""
        ans = _solve_math_from_text(txt)
        if ans is not None:
            await client.send_message(entity, ans)
            await asyncio.sleep(2)
            return f"معادلة:{ans}"

        if getattr(msg, "photo", None) and not msg.buttons:
            try:
                img_bytes = await asyncio.wait_for(client.download_media(msg, bytes), timeout=15)
            except Exception:
                img_bytes = b""
            ocr_txt = _ocr_image_bytes(img_bytes) if img_bytes else ""
            if ocr_txt:
                ans_img = _solve_math_from_text(ocr_txt)
                payload = ans_img if ans_img is not None else ocr_txt.splitlines()[0].strip()
                if payload:
                    await client.send_message(entity, payload)
                    await asyncio.sleep(2)
                    return f"صورة:{payload}"
    return None

async def _handle_webapp_verification(client: TelegramClient, entity):
    msgs = await client.get_messages(entity, limit=6)
    for msg in msgs:
        joined_msg = (getattr(msg, "message", "") or "").lower()
        has_verify_prompt = any(k in joined_msg for k in ("تحقق", "ويب", "webapp", "web app", "تطبيق"))

        if msg.buttons:
            for r_i, row in enumerate(msg.buttons):
                for c_i, btn in enumerate(row):
                    raw_btn = getattr(btn, "button", None)
                    btn_type = type(raw_btn).__name__ if raw_btn is not None else ""
                    b_txt = (getattr(btn, "text", None) or "").strip()
                    b_low = b_txt.lower()
                    url = (getattr(btn, "url", None) or getattr(raw_btn, "url", None) or "").strip()

                    is_webview_btn = btn_type in ("KeyboardButtonWebView", "KeyboardButtonSimpleWebView")
                    has_valid_url = url.startswith(("https://", "http://"))

                    if is_webview_btn and has_valid_url:
                        try:
                            webview = await asyncio.wait_for(
                                client(RequestWebViewRequest(
                                    peer=entity,
                                    bot=entity,
                                    platform="android",
                                    url=url,
                                )),
                                timeout=20,
                            )
                            await asyncio.sleep(2)
                            opened_url = getattr(webview, "url", url)
                            return f"webapp_فتح:{opened_url[:40]}"
                        except Exception:
                            try:
                                await msg.click(r_i, c_i)
                                await asyncio.sleep(2)
                                return f"webapp_click:{b_txt[:25]}"
                            except Exception as e:
                                return f"webapp_فشل:{e}"

                    if has_verify_prompt and any(k in b_low for k in WEBAPP_KEYWORDS):
                        try:
                            await msg.click(r_i, c_i)
                            await asyncio.sleep(2)
                            return f"verify_click:{b_txt[:25]}"
                        except Exception:
                            pass
    return None

def _extract_mandatory_bots(messages, main_bot_username=""):
    main_low = (main_bot_username or "").lstrip("@").lower()
    bots = []
    seen = set()

    def _add(val, param=""):
        raw = (val or "").strip()
        if not raw:
            return
        m_url = re.search(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})(?:\?([^\s]+))?", raw, re.IGNORECASE)
        if m_url:
            u = m_url.group(1)
            q = m_url.group(2) or ""
            if u.lower() not in (main_low, "joinchat", "share", "addstickers"):
                p = param
                if not p and q:
                    mp = re.search(r"(?:start|startapp)=([^&\s]+)", q, re.IGNORECASE)
                    if mp:
                        p = mp.group(1).strip()
                key = u.lower()
                if key not in seen:
                    seen.add(key)
                    bots.append((u, p))
            return
        if raw.startswith("@"):
            u = raw.lstrip("@")
            if u.lower() != main_low and u.lower().endswith("bot"):
                key = u.lower()
                if key not in seen:
                    seen.add(key)
                    bots.append((u, param))

    for msg in messages or []:
        txt = getattr(msg, "message", "") or ""
        for m in re.finditer(r"(?:https?://)?t\.me/[A-Za-z0-9_]{4,}(?:\?[^\s\)\]>]+)?", txt):
            _add(m.group(0))
        for m in re.finditer(r"@[A-Za-z0-9_]{3,}bot\b", txt, re.IGNORECASE):
            _add(m.group(0))

        rows_iter = getattr(msg, "buttons", None) or (
            msg.reply_markup.rows if getattr(msg, "reply_markup", None) and hasattr(msg.reply_markup, "rows") else []
        )
        for row in rows_iter:
            b_list = getattr(row, "buttons", []) if hasattr(row, "buttons") else row
            for btn in b_list:
                raw_btn = getattr(btn, "button", btn)
                url = getattr(btn, "url", None) or getattr(raw_btn, "url", None)
                b_txt = (getattr(btn, "text", None) or "").strip().lower()
                if url and ("t.me/" in url.lower()) and ("+" not in url) and ("joinchat" not in url.lower()):
                    if any(k in b_txt for k in BOT_PROMPT_KEYWORDS) or url.lower().endswith("bot") or "?start=" in url.lower():
                        _add(url)
    return bots

async def _handle_mandatory_bots_and_return(client: TelegramClient, entity, main_bot_username: str):
    msgs = await client.get_messages(entity, limit=6)
    if not msgs:
        return 0, False

    combined_txt = " ".join((getattr(m, "message", "") or "") for m in msgs).lower()
    has_bot_prompt = any(k in combined_txt for k in BOT_PROMPT_KEYWORDS)
    bots = _extract_mandatory_bots(msgs, main_bot_username)

    if not bots and not has_bot_prompt:
        return 0, False

    started_bots = 0
    for b_user, b_param in bots:
        try:
            b_entity = await client.get_entity(b_user)
            if not getattr(b_entity, "bot", False):
                continue
            if b_param:
                await client(StartBotRequest(bot=b_entity, peer=b_entity, start_param=b_param))
            else:
                await client.send_message(b_entity, "/start")
            started_bots += 1
            await asyncio.sleep(2.0)

            b_msgs = await client.get_messages(b_entity, limit=3)
            for bm in b_msgs:
                if not bm.buttons:
                    continue
                for r_i, row in enumerate(bm.buttons):
                    for c_i, btn in enumerate(row):
                        b_txt = (getattr(btn, "text", None) or "").strip().lower()
                        if any(k in b_txt for k in RETURN_BTN_KEYWORDS):
                            try:
                                await bm.click(r_i, c_i)
                                await asyncio.sleep(1.5)
                            except Exception:
                                pass
        except FloodWaitError:
            raise
        except Exception:
            continue

    clicked_return = False
    msgs_after = await client.get_messages(entity, limit=6)
    for m in msgs_after:
        if not m.buttons:
            continue
        for r_i, row in enumerate(m.buttons):
            for c_i, btn in enumerate(row):
                b_txt = (getattr(btn, "text", None) or "").strip().lower()
                if any(k in b_txt for k in RETURN_BTN_KEYWORDS):
                    try:
                        await m.click(r_i, c_i)
                        clicked_return = True
                        await asyncio.sleep(2.0)
                        break
                    except Exception:
                        pass
            if clicked_return:
                break
        if clicked_return:
            break

    if started_bots > 0 and not clicked_return:
        await client.send_message(entity, "/start")
        await asyncio.sleep(2.0)

    return started_bots, clicked_return

def _clean_verify_text(text):
    if not text:
        return ""
    text = str(text)
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text)
    text = re.sub(r"[إأآا]", "ا", text)
    text = re.sub(r"[ىي]", "ي", text)
    text = re.sub(r"ة", "ه", text)
    text = re.sub(r"[^\w\s]", "", text)
    return "".join(text.split()).lower()

def _parse_bot_target(raw_target: str, start_param: str = ""):
    text = (raw_target or "").strip()
    param = (start_param or "").strip()

    m_url = re.search(r"(?:https?://)?t\.me/([A-Za-z0-9_]+)(?:\?([^\s]+))?", text, re.IGNORECASE)
    if m_url:
        username = m_url.group(1)
        query = m_url.group(2) or ""
        if not param and query:
            m_param = re.search(r"(?:start|startapp)=([^&\s]+)", query, re.IGNORECASE)
            if m_param:
                param = m_param.group(1).strip()
        return username, param

    if "?start=" in text:
        username, extracted = text.split("?start=", 1)
        username = username.lstrip("@").split("?")[0].split("/")[0].strip()
        if not param:
            param = extracted.split("&")[0].strip()
        return username, param

    username = text.lstrip("@").split("?")[0].split("/")[0].strip()
    return username, param

def _extract_mandatory_channels(messages, bot_username=""):
    bot_low = (bot_username or "").lstrip("@").lower()
    targets = []
    seen = set()

    def _add(val):
        val = (val or "").strip()
        if not val:
            return
        if "t.me/+" in val or "t.me/joinchat/" in val:
            if val not in seen:
                seen.add(val)
                targets.append(val)
            return
        m = re.search(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})(?:\?|$|/)", val)
        if m:
            u = m.group(1)
            if u.lower() not in (bot_low, "joinchat", "share", "addstickers", "proxy", "socks"):
                key = f"@{u.lower()}"
                if key not in seen:
                    seen.add(key)
                    targets.append(f"@{u}")
            return
        if val.startswith("@") and len(val) >= 5:
            u = val.lstrip("@")
            if u.lower() != bot_low:
                key = f"@{u.lower()}"
                if key not in seen:
                    seen.add(key)
                    targets.append(f"@{u}")

    for msg in messages or []:
        txt = getattr(msg, "message", "") or ""
        for u in re.findall(r"(?:https?://)?t\.me/\+[A-Za-z0-9_-]+", txt):
            _add(u)
        for u in re.findall(r"(?:https?://)?t\.me/joinchat/[A-Za-z0-9_-]+", txt):
            _add(u)
        for u in re.findall(r"(?:https?://)?t\.me/[A-Za-z0-9_]{4,}", txt):
            _add(u)
        for u in re.findall(r"@[A-Za-z0-9_]{4,}", txt):
            _add(u)

        rows_iter = getattr(msg, "buttons", None) or (
            msg.reply_markup.rows if getattr(msg, "reply_markup", None) and hasattr(msg.reply_markup, "rows") else []
        )
        for row in rows_iter:
            b_list = getattr(row, "buttons", []) if hasattr(row, "buttons") else row
            for btn in b_list:
                raw_btn = getattr(btn, "button", btn)
                url = getattr(btn, "url", None) or getattr(raw_btn, "url", None)
                if url:
                    _add(url)
    return targets

async def handle_mandatory_channels_and_verify(client: TelegramClient, entity, bot_username: str, start_cmd: str, max_rounds: int = 4):
    joined_channels_total = 0
    clicked_verify_total = 0
    joined_targets = set()

    for _ in range(max_rounds):
        bot_msgs = await client.get_messages(entity, limit=5)
        if not bot_msgs:
            break

        channel_targets = _extract_mandatory_channels(bot_msgs, bot_username)
        new_joins = 0

        for target in channel_targets:
            t_key = target.lower()
            if t_key not in joined_targets:
                try:
                    await _join_channel(client, target)
                    joined_targets.add(t_key)
                    joined_channels_total += 1
                    new_joins += 1
                    await asyncio.sleep(1.5)
                except FloodWaitError:
                    raise
                except Exception:
                    joined_targets.add(t_key)

        clicked_verify = False
        for b_msg in bot_msgs:
            msg_clean = _clean_verify_text(getattr(b_msg, "message", "") or "")
            if any(mp in msg_clean for mp in MENU_PROMPT_PHRASES) and new_joins == 0:
                continue

            rows_iter = getattr(b_msg, "buttons", None) or (
                b_msg.reply_markup.rows if getattr(b_msg, "reply_markup", None) and hasattr(b_msg.reply_markup, "rows") else []
            )
            for r_i, row in enumerate(rows_iter):
                b_list = getattr(row, "buttons", []) if hasattr(row, "buttons") else row
                for c_i, btn in enumerate(b_list):
                    b_text = getattr(btn, "text", "") or getattr(getattr(btn, "button", None), "text", "")
                    b_clean = _clean_verify_text(b_text)
                    if any(k in b_clean for k in VERIFY_KEYWORDS):
                        try:
                            await b_msg.click(r_i, c_i)
                        except Exception:
                            try:
                                await btn.click()
                            except Exception:
                                pass
                        clicked_verify = True
                        clicked_verify_total += 1
                        await asyncio.sleep(2.2)
                        break
                if clicked_verify:
                    break
            if clicked_verify:
                break

        if new_joins > 0 and not clicked_verify:
            await client.send_message(entity, "/start")
            await asyncio.sleep(2.5)
        elif not new_joins and not clicked_verify:
            break

    return joined_channels_total, clicked_verify_total

bot = telebot.TeleBot(BOT_TOKEN)

def setup_blue_menu_button():
    commands = [
        types.BotCommand("start", "القائمة الرئيسية"),
        types.BotCommand("addaccount", "إضافة حساب"),
        types.BotCommand("list", "عرض الحسابات"),
        types.BotCommand("join", "اشتراك بقناة"),
        types.BotCommand("startbot", "تشغيل بوت / إحالة"),
        types.BotCommand("leavechannel", "مغادرة قناة"),
        types.BotCommand("leavebot", "مغادرة بوت"),
        types.BotCommand("cancel", "إيقاف العملية الجارية"),
    ]
    try:
        bot.set_my_commands(commands)
        bot.set_chat_menu_button(menu_button=types.MenuButtonCommands(type="commands"))
    except Exception:
        pass

LOOP = asyncio.new_event_loop()
threading.Thread(target=LOOP.run_forever, daemon=True).start()

def run_async(coro, timeout=None):
    return asyncio.run_coroutine_threadsafe(coro, LOOP).result(timeout=timeout)

ADD_STATES = {}
PICKER_SESSIONS = {}
PICKER_LOCK = threading.Lock()
ACTIVE_CANCEL_EVENTS = {}
ACTIVE_CLIENTS = {}
TASK_RUNNING = {}
CANCEL_LOCK = threading.Lock()
WEB_STATUS_LOGS = {}

def _register_client(chat_id: int, client: TelegramClient):
    with CANCEL_LOCK:
        ACTIVE_CLIENTS[chat_id] = client

def _unregister_client(chat_id: int):
    with CANCEL_LOCK:
        ACTIVE_CLIENTS.pop(chat_id, None)

def _force_stop_chat(chat_id: int) -> bool:
    stopped = False
    client_to_close = None
    with CANCEL_LOCK:
        ev = ACTIVE_CANCEL_EVENTS.get(chat_id)
        if ev is not None:
            ev.set()
            stopped = True
        client_to_close = ACTIVE_CLIENTS.get(chat_id)
        if TASK_RUNNING.get(chat_id):
            stopped = True
        WEB_STATUS_LOGS[chat_id] = "🛑 تم إرسال أمر الإيقاف الفوري..."
    if client_to_close is not None:
        try:
            asyncio.run_coroutine_threadsafe(client_to_close.disconnect(), LOOP)
        except Exception:
            pass
    return stopped

def is_admin_user(user_id):
    return user_id == ADMIN_ID

def is_admin(message):
    return message.from_user and is_admin_user(message.from_user.id)

def load_accounts():
    if not os.path.exists(ACCOUNTS_FILE):
        return []
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_accounts(data):
    with open(ACCOUNTS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_ui_config():
    cfg = {
        "per_row": DEFAULT_UI_CONFIG["per_row"],
        "color": DEFAULT_UI_CONFIG["color"],
        "icons": dict(DEFAULT_UI_CONFIG["icons"]),
    }
    if os.path.exists(UI_CONFIG_FILE):
        try:
            with open(UI_CONFIG_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw.get("per_row"), int) and raw["per_row"] in (1, 2, 3):
                cfg["per_row"] = raw["per_row"]
            if raw.get("color") in COLOR_LABELS:
                cfg["color"] = raw["color"]
            if isinstance(raw.get("icons"), dict):
                cfg["icons"].update({k: str(v) for k, v in raw["icons"].items() if v})
        except Exception:
            pass
    return cfg

def save_ui_config(cfg):
    with open(UI_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

def main_menu():
    cfg = load_ui_config()
    icons = cfg["icons"]
    per_row = max(1, min(3, int(cfg.get("per_row", 2))))

    buttons = [
        types.InlineKeyboardButton(f"{icons['add_account']} إضافة حساب", callback_data="menu:add_account"),
        types.InlineKeyboardButton(f"{icons['list_accounts']} الحسابات", callback_data="menu:list_accounts"),
        types.InlineKeyboardButton(f"{icons['join_channel']} اشتراك بقناة", callback_data="menu:join_channel"),
        types.InlineKeyboardButton(f"{icons['start_bot']} تشغيل بوت", callback_data="menu:start_bot"),
        types.InlineKeyboardButton(f"{icons.get('leave_channel','🚪')} مغادرة قناة", callback_data="menu:leave_channel"),
        types.InlineKeyboardButton(f"{icons.get('leave_bot','🧹')} مغادرة بوت", callback_data="menu:leave_bot"),
        types.InlineKeyboardButton(f"{icons['ui_settings']} تعديل الأزرار", callback_data="menu:ui_settings"),
    ]

    kb = types.InlineKeyboardMarkup()
    for i in range(0, len(buttons), per_row):
        kb.row(*buttons[i:i + per_row])

    if WEBAPP_URL.startswith("https://"):
        kb.row(
            types.InlineKeyboardButton(
                f"{icons.get('webapp', '🌐')} لوحة التحكم الاحترافية",
                web_app=types.WebAppInfo(url=WEBAPP_URL),
            )
        )
    return kb

def _ui_settings_text(cfg: dict) -> str:
    color_label = COLOR_LABELS.get(cfg.get("color", "blue"), "🔵 أزرق")
    per_row = cfg.get("per_row", 2)
    size_label = {1: "كبير (1 عمود)", 2: "متوسط (2 عمود)", 3: "مضغوط (3 أعمدة)"}.get(per_row, "متوسط")
    icons = cfg.get("icons", {})
    return (
        f"🎨 **إعدادات الأزرار**\n"
        f"• اللون/السمة: {color_label}\n"
        f"• الحجم/التخطيط: {size_label}\n"
        f"• الأيقونات: {icons.get('add_account','➕')} {icons.get('list_accounts','📋')} {icons.get('join_channel','📢')} {icons.get('start_bot','🤖')}"
    )

def _build_ui_settings_keyboard(cfg: dict):
    per_row = cfg.get("per_row", 2)
    color = cfg.get("color", "blue")
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton(("✓ " if color == "blue" else "") + "🔵 أزرق", callback_data="ui:color:blue"),
        types.InlineKeyboardButton(("✓ " if color == "black" else "") + "⚫ أسود", callback_data="ui:color:black"),
    )
    kb.row(
        types.InlineKeyboardButton(("✓ " if color == "green" else "") + "🟢 أخضر", callback_data="ui:color:green"),
        types.InlineKeyboardButton(("✓ " if color == "red" else "") + "🔴 أحمر", callback_data="ui:color:red"),
    )
    kb.row(
        types.InlineKeyboardButton(("✓ " if per_row == 1 else "") + "كبير (1)", callback_data="ui:size:1"),
        types.InlineKeyboardButton(("✓ " if per_row == 2 else "") + "متوسط (2)", callback_data="ui:size:2"),
        types.InlineKeyboardButton(("✓ " if per_row == 3 else "") + "مضغوط (3)", callback_data="ui:size:3"),
    )
    kb.row(
        types.InlineKeyboardButton("🔣 تغيير الأيقونات", callback_data="ui:icons"),
        types.InlineKeyboardButton("♻️ افتراضي", callback_data="ui:reset"),
    )
    kb.row(
        types.InlineKeyboardButton("🏠 رجوع للقائمة", callback_data="menu:home"),
    )
    return kb

def _build_accounts_manage_keyboard(accounts: list):
    kb = types.InlineKeyboardMarkup()
    for idx, acc in enumerate(accounts):
        name = acc.get("name", f"acc{idx+1}")
        kb.row(
            types.InlineKeyboardButton(f"👤 {name}", callback_data=f"acc:noop:{idx}"),
            types.InlineKeyboardButton("✏️ تغيير الاسم", callback_data=f"acc:rename:{idx}"),
            types.InlineKeyboardButton("🗑 حذف", callback_data=f"acc:del:{idx}"),
        )
    kb.row(
        types.InlineKeyboardButton("➕ إضافة حساب", callback_data="menu:add_account"),
        types.InlineKeyboardButton("🏠 الرئيسية", callback_data="menu:home"),
    )
    return kb

def _picker_text(sess: dict, accounts: list) -> str:
    mode_labels = {
        "channel": "اشتراك بقناة",
        "bot": "تشغيل بوت",
        "leave_channel": "مغادرة قناة",
        "leave_bot": "مغادرة بوت",
    }
    label = mode_labels.get(sess["mode"], sess["mode"])
    ref_txt = f"\nكود الإحالة: `{sess['start_param']}`" if sess["start_param"] else ""
    selected = sess["selected"]
    custom_count = sess.get("custom_count")
    if custom_count is not None:
        pool_size = len(selected) if selected else len(accounts)
        actual_count = min(custom_count, pool_size)
        count_txt = f"عشوائي {actual_count} (مخصص: {custom_count})"
    else:
        count_txt = f"{len(selected)} من {len(accounts)} (اختيار يدوي)"

    reg_txt = ""
    if sess["mode"] == "bot":
        reg_state = "مع إنشاء حساب (عشوائي)" if sess.get("register_account") else "بلا إنشاء حساب"
        reg_txt = f"\nالوضع: {reg_state}"

    return (
        f"اختر الحسابات لـ **{label}**:\n"
        f"الهدف: `{sess['target']}`{ref_txt}\n"
        f"التنفيذ: {count_txt}{reg_txt}"
    )

def _build_picker_keyboard(session_id: str, accounts: list, sess: dict):
    selected = sess["selected"]
    custom_count = sess.get("custom_count")
    kb = types.InlineKeyboardMarkup()
    for idx, acc in enumerate(accounts):
        name = acc.get("name", f"acc{idx+1}")
        mark = "☑️" if idx in selected else "⬜"
        kb.row(
            types.InlineKeyboardButton(f"{mark} {name}", callback_data=f"pick:tog:{session_id}:{idx}")
        )
    kb.row(
        types.InlineKeyboardButton("✅ تحديد الكل", callback_data=f"pick:all:{session_id}"),
        types.InlineKeyboardButton("⬜ إلغاء الكل", callback_data=f"pick:none:{session_id}"),
    )
    count_btn_label = f"🔢 تخصيص عدد ({custom_count})" if custom_count is not None else "🔢 تخصيص عدد"
    if sess["mode"] == "bot":
        reg_btn_label = "🔐 إنشاء حساب: مفعل" if sess.get("register_account") else "🔓 إنشاء حساب: معطل"
        kb.row(
            types.InlineKeyboardButton(count_btn_label, callback_data=f"pick:count:{session_id}"),
            types.InlineKeyboardButton(reg_btn_label, callback_data=f"pick:reg:{session_id}"),
        )
    else:
        kb.row(
            types.InlineKeyboardButton(count_btn_label, callback_data=f"pick:count:{session_id}"),
        )
    if custom_count is not None:
        pool_size = len(selected) if selected else len(accounts)
        run_count = min(custom_count, pool_size)
    else:
        run_count = len(selected)
    kb.row(
        types.InlineKeyboardButton(f"▶️ بدء ({run_count}/{len(accounts)})", callback_data=f"pick:run:{session_id}"),
        types.InlineKeyboardButton("🛑 إيقاف", callback_data=f"pick:cancel:{session_id}"),
    )
    return kb

def _open_account_picker(chat_id: int, user_id: int, mode: str, target: str, start_param: str = ""):
    accounts = load_accounts()
    if not accounts:
        bot.send_message(chat_id, "ما في حسابات مربوطة بعد.", reply_markup=main_menu())
        return

    session_id = f"{user_id}_{threading.get_ident()}_{random.randint(100, 999)}"
    selected = set(range(len(accounts)))
    sess = {
        "user_id": user_id,
        "chat_id": chat_id,
        "mode": mode,
        "target": target,
        "start_param": start_param,
        "selected": selected,
        "custom_count": None,
        "register_account": False,
        "message_id": None,
    }
    with PICKER_LOCK:
        PICKER_SESSIONS[session_id] = sess

    msg = bot.send_message(
        chat_id,
        _picker_text(sess, accounts),
        parse_mode="Markdown",
        reply_markup=_build_picker_keyboard(session_id, accounts, sess),
    )
    with PICKER_LOCK:
        if session_id in PICKER_SESSIONS:
            PICKER_SESSIONS[session_id]["message_id"] = msg.message_id

def _send_list_accounts(chat_id, reply_to_msg=None, message_id=None):
    accounts = load_accounts()
    if not accounts:
        text = "ما في حسابات مربوطة."
        kb = main_menu()
    else:
        text = f"الحسابات ({len(accounts)}):"
        kb = _build_accounts_manage_keyboard(accounts)

    if message_id is not None:
        try:
            bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=kb)
            return
        except Exception:
            pass

    if reply_to_msg:
        bot.reply_to(reply_to_msg, text, reply_markup=kb)
    else:
        bot.send_message(chat_id, text, reply_markup=kb)

def _start_add_account_wizard(chat_id, user_id, reply_to_msg=None):
    ADD_STATES[user_id] = {"step": "name"}
    text = "اكتب اسم للحساب (مثلاً `acc1`) أو /cancel للإلغاء:"
    if reply_to_msg:
        bot.reply_to(reply_to_msg, text)
    else:
        bot.send_message(chat_id, text)

def _ask_join_wizard(chat_id, user_id, reply_to_msg=None):
    ADD_STATES[user_id] = {"step": "join_target"}
    text = "أرسل يوزر القناة (`@channel`) أو رابط الدعوة:"
    if reply_to_msg:
        bot.reply_to(reply_to_msg, text)
    else:
        bot.send_message(chat_id, text)

def _ask_startbot_wizard(chat_id, user_id, reply_to_msg=None):
    ADD_STATES[user_id] = {"step": "bot_target"}
    text = "ارسل رابط البوت"
    if reply_to_msg:
        bot.reply_to(reply_to_msg, text)
    else:
        bot.send_message(chat_id, text)

def _ask_leave_channel_wizard(chat_id, user_id, reply_to_msg=None):
    ADD_STATES[user_id] = {"step": "leave_channel_target"}
    text = "أرسل يوزر القناة (`@channel`) أو رابطها للمغادرة:"
    if reply_to_msg:
        bot.reply_to(reply_to_msg, text)
    else:
        bot.send_message(chat_id, text)

def _ask_leave_bot_wizard(chat_id, user_id, reply_to_msg=None):
    ADD_STATES[user_id] = {"step": "leave_bot_target"}
    text = "أرسل يوزر البوت (`@bot`) أو رابطه للحظر وحذف المحادثة:"
    if reply_to_msg:
        bot.reply_to(reply_to_msg, text)
    else:
        bot.send_message(chat_id, text)

async def _send_login_code(api_id: int, api_hash: str, phone: str):
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.connect()
    sent = await client.send_code_request(phone)
    return client, sent.phone_code_hash

async def _sign_in_code(client: TelegramClient, phone: str, code: str, phone_code_hash: str):
    await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
    return client.session.save()

async def _sign_in_password(client: TelegramClient, password: str):
    await client.sign_in(password=password)
    return client.session.save()

async def _disconnect_client(client: TelegramClient):
    if client and client.is_connected():
        await client.disconnect()

async def _join_channel(client: TelegramClient, target: str):
    target = target.strip()
    if "+" in target or "joinchat/" in target:
        invite_hash = target.split("+")[-1].split("/")[-1].strip()
        try:
            await client(ImportChatInviteRequest(invite_hash))
            return "انضم عبر رابط الدعوة"
        except UserAlreadyParticipantError:
            return "مشترك مسبقاً"

    username = target.replace("https://t.me/", "").replace("http://t.me/", "").lstrip("@")
    entity = await client.get_entity(username)
    try:
        await client(JoinChannelRequest(entity))
        return f"اشترك بـ @{entity.username or username}"
    except UserAlreadyParticipantError:
        return "مشترك مسبقاً"

async def _leave_channel(client: TelegramClient, target: str):
    target = target.strip()
    if "+" in target or "joinchat/" in target:
        return "مغادرة الروابط الخاصة غير مدعومة مباشرة، استخدم @username"
    username = target.replace("https://t.me/", "").replace("http://t.me/", "").lstrip("@")
    entity = await client.get_entity(username)
    if isinstance(entity, User) or getattr(entity, "bot", False):
        return await _leave_bot(client, username, block_bot=True)
    await client(LeaveChannelRequest(entity))
    return f"غادر القناة @{entity.username or username}"

async def _leave_bot(client: TelegramClient, target: str, block_bot: bool = True):
    username, _ = _parse_bot_target(target, "")
    entity = await client.get_entity(username)
    input_peer = await client.get_input_entity(entity)

    if block_bot:
        await client(BlockRequest(input_peer))

    res = await client(DeleteHistoryRequest(peer=input_peer, max_id=0, revoke=True))
    pts_count = getattr(res, "pts_count", 0)

    msgs_left = await client.get_messages(input_peer, limit=50)
    if msgs_left:
        msg_ids = [m.id for m in msgs_left if getattr(m, "id", None)]
        if msg_ids:
            try:
                await client(DeleteMessagesRequest(id=msg_ids, revoke=True))
            except Exception:
                pass
        await client(DeleteHistoryRequest(peer=input_peer, max_id=0, revoke=False))

    after_msgs = await client.get_messages(input_peer, limit=1)
    remaining = len(after_msgs) if after_msgs else 0
    action = "حظر ومحاولة حذف محادثة" if block_bot else "محاولة حذف محادثة"
    return f"{action} البوت @{entity.username or username} (pts={pts_count}, متبقي={remaining})"

async def _share_phone_contact(client: TelegramClient, entity, fallback_phone: str = ""):
    me = await client.get_me()
    phone = (getattr(me, "phone", None) or fallback_phone or "").strip()
    if not phone:
        return False, "لم يتم العثور على رقم الهاتف"
    phone_formatted = phone if phone.startswith("+") else f"+{phone}"
    contact = InputMediaContact(
        phone_number=phone_formatted,
        first_name=(getattr(me, "first_name", None) or "User"),
        last_name=(getattr(me, "last_name", None) or ""),
        vcard="",
    )
    await client(SendMediaRequest(
        peer=entity,
        media=contact,
        message="",
        random_id=random.randrange(-2**63, 2**63 - 1),
    ))
    return True, "تم مشاركة الرقم"

async def _try_share_phone_if_requested(client: TelegramClient, entity, fallback_phone: str = ""):
    messages = await client.get_messages(entity, limit=5)
    for msg in messages:
        if not msg.buttons:
            continue
        for row in msg.buttons:
            for btn in row:
                raw_btn = getattr(btn, "button", None)
                btn_text = (getattr(btn, "text", None) or "").strip()
                is_phone_type = raw_btn is not None and type(raw_btn).__name__ == "KeyboardButtonRequestPhone"
                is_phone_text = any(k in btn_text for k in ("تأكيد رقم", "مشاركة الرقم", "رقم الهاتف", "هاتف"))
                if is_phone_type or is_phone_text:
                    return await _share_phone_contact(client, entity, fallback_phone=fallback_phone)
    return False, None

async def _click_top_action_button(client: TelegramClient, entity):
    msgs = await client.get_messages(entity, limit=6)
    for m in msgs:
        if not getattr(m, "buttons", None):
            continue
        for r_i, row in enumerate(m.buttons):
            for c_i, btn in enumerate(row):
                b_txt = (getattr(btn, "text", None) or "").strip()
                if not b_txt:
                    continue
                b_low = b_txt.lower()
                raw_btn = getattr(btn, "button", None)
                btn_type = type(raw_btn).__name__ if raw_btn is not None else ""
                url = (getattr(btn, "url", None) or getattr(raw_btn, "url", None) or "").strip()

                if url or btn_type == "KeyboardButtonUrl":
                    continue
                if any(k in b_low for k in SKIP_TOP_BTN_KEYWORDS):
                    continue

                if btn_type == "KeyboardButtonCallback":
                    await m.click(r_i, c_i)
                    return True, f"top_inline:{b_txt}"
                try:
                    await btn.click()
                    return True, f"top_btn:{b_txt}"
                except Exception:
                    await client.send_message(entity, b_txt)
                    return True, f"top_reply:{b_txt}"
    return False, None

async def _click_register_button(client: TelegramClient, entity):
    msgs = await client.get_messages(entity, limit=6)
    for m in msgs:
        if not m.buttons:
            continue
        for r_i, row in enumerate(m.buttons):
            for c_i, btn in enumerate(row):
                b_txt = (getattr(btn, "text", None) or "").strip()
                b_low = b_txt.lower()
                if any(k in b_low for k in REGISTER_BTN_KEYWORDS):
                    raw_btn = getattr(btn, "button", None)
                    btn_type = type(raw_btn).__name__ if raw_btn is not None else ""
                    if btn_type == "KeyboardButtonCallback":
                        await m.click(r_i, c_i)
                        return True, f"inline:{b_txt}"
                    try:
                        await btn.click()
                        return True, f"btn:{b_txt}"
                    except Exception:
                        await client.send_message(entity, b_txt)
                        return True, f"reply:{b_txt}"
    return False, None

async def _try_auto_register(client: TelegramClient, entity):
    top_clicked, top_info = await _click_top_action_button(client, entity)
    if top_clicked:
        await asyncio.sleep(2.5)

    clicked, click_info = await _click_register_button(client, entity)
    if not clicked:
        return f"{top_info} -> لا يوجد زر إنشاء حساب (توقف)" if top_clicked else None

    await asyncio.sleep(2.5)
    msgs_after_click = await client.get_messages(entity, limit=4)
    text_after = " ".join((getattr(m, "message", "") or "") for m in msgs_after_click).lower()

    if not any(k in text_after for k in USERNAME_PROMPT_KEYWORDS + PASSWORD_PROMPT_KEYWORDS):
        prefix = f"{top_info} -> " if top_clicked else ""
        return f"{prefix}{click_info} (بانتظار/بدون حقول)"

    username, password = _generate_random_credentials()
    sent_user = False
    sent_pass = False

    if any(k in text_after for k in USERNAME_PROMPT_KEYWORDS) and not any(k in text_after for k in PASSWORD_PROMPT_KEYWORDS):
        await client.send_message(entity, username)
        sent_user = True
        await asyncio.sleep(2.5)
        msgs_after_user = await client.get_messages(entity, limit=3)
        text_user = " ".join((getattr(m, "message", "") or "") for m in msgs_after_user).lower()
        if any(k in text_user for k in PASSWORD_PROMPT_KEYWORDS):
            await client.send_message(entity, password)
            sent_pass = True
    elif any(k in text_after for k in PASSWORD_PROMPT_KEYWORDS):
        await client.send_message(entity, password)
        sent_pass = True

    if sent_user or sent_pass:
        prefix = f"{top_info} -> " if top_clicked else ""
        return f"{prefix}{click_info} -> {username} / {password}"
    return None

async def _start_bot(client: TelegramClient, target: str, start_param: str = "", fallback_phone: str = "", register_account: bool = False):
    username, param = _parse_bot_target(target, start_param)
    entity = await client.get_entity(username)
    main_bot_user = entity.username or username

    if param:
        await client(StartBotRequest(bot=entity, peer=entity, start_param=param))
        status = f"شغّل البوت @{main_bot_user} (ref: {param})"
    else:
        await client.send_message(entity, "/start")
        status = f"شغّل البوت @{main_bot_user}"

    shared_phone_done = False

    for step_round in range(3):
        await asyncio.sleep(2.5 if step_round == 0 else 2.0)

        bots_started, clicked_ret = await _handle_mandatory_bots_and_return(client, entity, main_bot_user)
        if bots_started or clicked_ret:
            status += f" + 🤖 شغل {bots_started} بوت إجباري | ↩️ عودة:{'نعم' if clicked_ret else 'لا'}"

        webapp_res = await _handle_webapp_verification(client, entity)
        if webapp_res:
            status += f" + 🌐 {webapp_res}"

        challenge_res = await _handle_math_or_image_challenge(client, entity)
        if challenge_res:
            status += f" + 🧠 {challenge_res}"

        joined_c, clicked_v = await handle_mandatory_channels_and_verify(
            client, entity, main_bot_user, "/start", max_rounds=3
        )
        if joined_c or clicked_v:
            status += f" + 📢 انضم لـ {joined_c} قناة | ✅ نقر {clicked_v} زر تحقق"

        phone_ok, phone_reason = await _try_share_phone_if_requested(client, entity, fallback_phone=fallback_phone)
        if phone_ok and not shared_phone_done:
            shared_phone_done = True
            status += f" + 📱 {phone_reason}"
        elif phone_reason and not shared_phone_done and phone_reason != "لم يتم العثور على رقم الهاتف":
            status += f" ({phone_reason})"

        if joined_c or clicked_v or phone_ok or webapp_res or bots_started or clicked_ret or challenge_res:
            await asyncio.sleep(1.5)
            await client.send_message(entity, "/start")
            await asyncio.sleep(2.0)
        else:
            break

    if register_account:
        reg_res = await _try_auto_register(client, entity)
        if reg_res:
            status += f" + 🔐 {reg_res}"
        else:
            status += " + 🔐 لم يضغط/يطلب تسجيل"

    return status

async def _execute_selected(chat_id: int, mode: str, target: str, accounts: list, start_param: str = "", register_account: bool = False, on_progress=None, cancel_event: threading.Event = None):
    total = len(accounts)
    if total == 0:
        return ["ما في حسابات محددة."], False

    logs = []
    cancelled = False
    for idx, acc in enumerate(accounts, start=1):
        if cancel_event and cancel_event.is_set():
            cancelled = True
            logs.append("🛑 تم إيقاف العملية فوراً.")
            break

        client = TelegramClient(
            StringSession(acc["session"]),
            int(acc["api_id"]),
            acc["api_hash"],
        )
        _register_client(chat_id, client)
        try:
            await asyncio.wait_for(client.connect(), timeout=20)
            if cancel_event and cancel_event.is_set():
                cancelled = True
                logs.append("🛑 تم إيقاف العملية فوراً.")
                break
            if mode == "channel":
                res = await asyncio.wait_for(_join_channel(client, target), timeout=45)
            elif mode == "leave_channel":
                res = await asyncio.wait_for(_leave_channel(client, target), timeout=45)
            elif mode == "leave_bot":
                res = await asyncio.wait_for(_leave_bot(client, target, block_bot=True), timeout=45)
            else:
                res = await asyncio.wait_for(
                    _start_bot(
                        client,
                        target,
                        start_param=start_param,
                        fallback_phone=str(acc.get("phone", "")),
                        register_account=register_account,
                    ),
                    timeout=110,
                )
            line = f"✅ [{acc['name']}] {res}"
        except FloodWaitError as e:
            line = f"⏳ [{acc['name']}] FloodWait {e.seconds}s"
        except asyncio.TimeoutError:
            line = f"⏱ [{acc['name']}] انتهت المهلة"
        except Exception as e:
            if cancel_event and cancel_event.is_set():
                cancelled = True
                line = "🛑 تم إيقاف العملية فوراً."
                logs.append(line)
                break
            line = f"❌ [{acc['name']}] {e}"
        finally:
            _unregister_client(chat_id)
            try:
                await asyncio.wait_for(client.disconnect(), timeout=6)
            except Exception:
                pass

        logs.append(line)
        if on_progress:
            on_progress(idx, total, line)

        if idx < total:
            for _ in range(random.randint(4, 9)):
                if cancel_event and cancel_event.is_set():
                    cancelled = True
                    break
                await asyncio.sleep(0.5)
            if cancelled:
                logs.append("🛑 تم إيقاف العملية فوراً.")
                break
    return logs, cancelled

def _run_with_counter(chat_id: int, mode: str, target: str, start_param: str = "", selected_names=None, random_count=None, register_account=False, reply_markup=None):
    all_accounts = load_accounts()
    if not all_accounts:
        bot.send_message(chat_id, "ما في حسابات مربوطة بعد.", reply_markup=reply_markup or main_menu())
        return

    if selected_names is not None:
        name_set = set(selected_names)
        pool = [a for a in all_accounts if a.get("name") in name_set]
        if not pool and random_count is None:
            bot.send_message(chat_id, "ما اخترت أي حساب للتنفيذ.", reply_markup=reply_markup or main_menu())
            return
    else:
        pool = list(all_accounts)

    if random_count is not None:
        if not pool:
            pool = list(all_accounts)
        k = min(max(1, int(random_count)), len(pool))
        accounts = random.sample(pool, k)
    else:
        accounts = pool

    total = len(accounts)
    if total == 0:
        bot.send_message(chat_id, "ما اخترت أي حساب للتنفيذ.", reply_markup=reply_markup or main_menu())
        return

    cancel_event = threading.Event()
    with CANCEL_LOCK:
        ACTIVE_CANCEL_EVENTS[chat_id] = cancel_event
        TASK_RUNNING[chat_id] = True
        WEB_STATUS_LOGS[chat_id] = f"⏳ جاري التنفيذ... 0/{total}"

    labels = {
        "channel": "الانضمام",
        "bot": "تشغيل البوت",
        "leave_channel": "مغادرة القناة",
        "leave_bot": "مغادرة البوت",
    }
    action_label = labels.get(mode, "التنفيذ")
    status_msg = bot.send_message(chat_id, f"⏳ جاري {action_label}... 0/{total}")
    last_edit_done = 0

    def on_progress(done, count, last_line):
        nonlocal last_edit_done
        with CANCEL_LOCK:
            WEB_STATUS_LOGS[chat_id] = f"⏳ {done}/{count} — {last_line}"
        if done == count or (done - last_edit_done) >= 1:
            last_edit_done = done
            try:
                bot.edit_message_text(
                    f"⏳ جاري {action_label}... {done}/{count}\n{last_line}",
                    chat_id=chat_id,
                    message_id=status_msg.message_id,
                )
            except Exception:
                pass

    cancelled = False
    try:
        logs, cancelled = run_async(
            _execute_selected(
                chat_id,
                mode,
                target,
                accounts,
                start_param=start_param,
                register_account=register_account,
                on_progress=on_progress,
                cancel_event=cancel_event,
            ),
            timeout=max(180, total * 140),
        )
    except Exception as e:
        logs = [f"❌ انتهت المهلة أو حدث خطأ: {e}"]
    finally:
        _unregister_client(chat_id)
        with CANCEL_LOCK:
            TASK_RUNNING[chat_id] = False
            if ACTIVE_CANCEL_EVENTS.get(chat_id) is cancel_event:
                ACTIVE_CANCEL_EVENTS.pop(chat_id, None)

    header = "🛑 تم إيقاف العملية" if cancelled else f"✅ اكتمل ({total}/{total})"
    final_text = f"{header}:\n" + "\n".join(logs)
    with CANCEL_LOCK:
        WEB_STATUS_LOGS[chat_id] = final_text[:4000]
    try:
        bot.edit_message_text(
            final_text[:4000],
            chat_id=chat_id,
            message_id=status_msg.message_id,
            reply_markup=reply_markup or main_menu(),
        )
    except Exception:
        bot.send_message(chat_id, final_text[:4000], reply_markup=reply_markup or main_menu())

@bot.callback_query_handler(func=lambda call: True)
def handle_menu_callbacks(call):
    if not call.from_user or not is_admin_user(call.from_user.id):
        bot.answer_callback_query(call.id, "غير مصرح.", show_alert=True)
        return

    data = call.data or ""
    chat_id = call.message.chat.id
    uid = call.from_user.id

    if data.startswith("ui:"):
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        cfg = load_ui_config()

        if action == "color" and len(parts) > 2 and parts[2] in COLOR_LABELS:
            cfg["color"] = parts[2]
            save_ui_config(cfg)
            bot.answer_callback_query(call.id, f"اللون: {COLOR_LABELS[parts[2]]}")
        elif action == "size" and len(parts) > 2:
            try:
                sz = int(parts[2])
            except ValueError:
                sz = 2
            if sz in (1, 2, 3):
                cfg["per_row"] = sz
                save_ui_config(cfg)
                bot.answer_callback_query(call.id, f"التخطيط: {sz} عمود")
        elif action == "reset":
            cfg = {
                "per_row": DEFAULT_UI_CONFIG["per_row"],
                "color": DEFAULT_UI_CONFIG["color"],
                "icons": dict(DEFAULT_UI_CONFIG["icons"]),
            }
            save_ui_config(cfg)
            bot.answer_callback_query(call.id, "تمت الاستعادة للافتراضي")
        elif action == "icons":
            ADD_STATES[uid] = {"step": "ui_icons", "settings_msg_id": call.message.message_id}
            bot.answer_callback_query(call.id)
            bot.send_message(
                chat_id,
                "أرسل 4 أيقونات مفصولة بمسافة لـ (إضافة، الحسابات، قناة، بوت)\nمثال: `➕ 📋 📢 🤖`",
            )
            return

        try:
            bot.edit_message_text(
                _ui_settings_text(cfg),
                chat_id=chat_id,
                message_id=call.message.message_id,
                parse_mode="Markdown",
                reply_markup=_build_ui_settings_keyboard(cfg),
            )
        except Exception:
            pass
        return

    if data.startswith("acc:"):
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        try:
            idx = int(parts[2]) if len(parts) > 2 else -1
        except ValueError:
            idx = -1

        if action == "noop":
            bot.answer_callback_query(call.id)
            return

        accounts = load_accounts()
        if not (0 <= idx < len(accounts)):
            bot.answer_callback_query(call.id, "الحساب غير موجود.", show_alert=True)
            return

        if action == "del":
            removed = accounts.pop(idx)
            save_accounts(accounts)
            bot.answer_callback_query(call.id, f"تم حذف {removed.get('name')}")
            _send_list_accounts(chat_id, message_id=call.message.message_id)
            return

        if action == "rename":
            old_name = accounts[idx].get("name", f"acc{idx+1}")
            ADD_STATES[uid] = {
                "step": "rename_account",
                "acc_index": idx,
                "old_name": old_name,
                "list_msg_id": call.message.message_id,
            }
            bot.answer_callback_query(call.id)
            bot.send_message(chat_id, f"أرسل الاسم الجديد للحساب `{old_name}`:")
            return

    if data.startswith("pick:"):
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        session_id = parts[2] if len(parts) > 2 else ""

        with PICKER_LOCK:
            sess = PICKER_SESSIONS.get(session_id)
            if not sess or sess["user_id"] != uid:
                bot.answer_callback_query(call.id, "انتهت الجلسة.", show_alert=True)
                return

            accounts = load_accounts()
            selected = sess["selected"]

            if action == "tog" and len(parts) > 3:
                try:
                    idx = int(parts[3])
                except ValueError:
                    idx = -1
                if 0 <= idx < len(accounts):
                    if idx in selected:
                        selected.remove(idx)
                    else:
                        selected.add(idx)
                bot.answer_callback_query(call.id)
                try:
                    bot.edit_message_text(
                        _picker_text(sess, accounts),
                        chat_id=chat_id,
                        message_id=call.message.message_id,
                        parse_mode="Markdown",
                        reply_markup=_build_picker_keyboard(session_id, accounts, sess),
                    )
                except Exception:
                    pass
                return

            if action == "all":
                sess["selected"] = set(range(len(accounts)))
                bot.answer_callback_query(call.id, "تم تحديد الكل")
                try:
                    bot.edit_message_text(
                        _picker_text(sess, accounts),
                        chat_id=chat_id,
                        message_id=call.message.message_id,
                        parse_mode="Markdown",
                        reply_markup=_build_picker_keyboard(session_id, accounts, sess),
                    )
                except Exception:
                    pass
                return

            if action == "none":
                sess["selected"] = set()
                bot.answer_callback_query(call.id, "تم إلغاء التحديد")
                try:
                    bot.edit_message_text(
                        _picker_text(sess, accounts),
                        chat_id=chat_id,
                        message_id=call.message.message_id,
                        parse_mode="Markdown",
                        reply_markup=_build_picker_keyboard(session_id, accounts, sess),
                    )
                except Exception:
                    pass
                return

            if action == "reg":
                sess["register_account"] = not bool(sess.get("register_account"))
                state_msg = "إنشاء حساب: مفعل" if sess["register_account"] else "إنشاء حساب: معطل"
                bot.answer_callback_query(call.id, state_msg)
                try:
                    bot.edit_message_text(
                        _picker_text(sess, accounts),
                        chat_id=chat_id,
                        message_id=call.message.message_id,
                        parse_mode="Markdown",
                        reply_markup=_build_picker_keyboard(session_id, accounts, sess),
                    )
                except Exception:
                    pass
                return

            if action == "count":
                ADD_STATES[uid] = {"step": "picker_count", "session_id": session_id}
                bot.answer_callback_query(call.id)
                bot.send_message(
                    chat_id,
                    f"أرسل العدد المطلوب (1 - {len(accounts)}) ليتم الاختيار عشوائياً، أو `الكل` لإلغاء التخصيص:",
                )
                return

            if action == "cancel":
                PICKER_SESSIONS.pop(session_id, None)
                ADD_STATES.pop(uid, None)
                _force_stop_chat(chat_id)
                bot.answer_callback_query(call.id, "تم الإيقاف")
                try:
                    bot.edit_message_text("🛑 تم إلغاء الاختيار وإيقاف العملية.", chat_id=chat_id, message_id=call.message.message_id, reply_markup=main_menu())
                except Exception:
                    bot.send_message(chat_id, "🛑 تم إلغاء الاختيار وإيقاف العملية.", reply_markup=main_menu())
                return

            if action == "run":
                custom_count = sess.get("custom_count")
                if custom_count is None and not selected:
                    bot.answer_callback_query(call.id, "اختر حساباً واحداً أو خصص عدداً.", show_alert=True)
                    return
                chosen_names = [accounts[i].get("name") for i in sorted(selected) if i < len(accounts)]
                mode = sess["mode"]
                target = sess["target"]
                start_param = sess["start_param"]
                register_account = bool(sess.get("register_account"))
                PICKER_SESSIONS.pop(session_id, None)
                ADD_STATES.pop(uid, None)
                bot.answer_callback_query(call.id, "بدأ التنفيذ...")
                try:
                    bot.edit_message_text(
                        "▶️ جاري التنفيذ...",
                        chat_id=chat_id,
                        message_id=call.message.message_id,
                    )
                except Exception:
                    pass
                threading.Thread(
                    target=_run_with_counter,
                    args=(chat_id, mode, target, start_param, chosen_names, custom_count, register_account, main_menu()),
                    daemon=True,
                ).start()
                return

    bot.answer_callback_query(call.id)

    if data == "menu:add_account":
        _start_add_account_wizard(chat_id, uid)
    elif data == "menu:list_accounts":
        _send_list_accounts(chat_id)
    elif data == "menu:join_channel":
        _ask_join_wizard(chat_id, uid)
    elif data == "menu:start_bot":
        _ask_startbot_wizard(chat_id, uid)
    elif data == "menu:leave_channel":
        _ask_leave_channel_wizard(chat_id, uid)
    elif data == "menu:leave_bot":
        _ask_leave_bot_wizard(chat_id, uid)
    elif data == "menu:ui_settings":
        cfg = load_ui_config()
        bot.send_message(
            chat_id,
            _ui_settings_text(cfg),
            parse_mode="Markdown",
            reply_markup=_build_ui_settings_keyboard(cfg),
        )
    elif data == "menu:home":
        cfg = load_ui_config()
        color_lbl = COLOR_LABELS.get(cfg.get("color", "blue"), "🔵 أزرق")
        try:
            bot.edit_message_text(f"القائمة الرئيسية ({color_lbl}):", chat_id=chat_id, message_id=call.message.message_id, reply_markup=main_menu())
        except Exception:
            bot.send_message(chat_id, f"القائمة الرئيسية ({color_lbl}):", reply_markup=main_menu())

@bot.message_handler(commands=["cancel"])
def cmd_cancel(message):
    if not is_admin(message):
        return
    uid = message.from_user.id
    ADD_STATES.pop(uid, None)
    with PICKER_LOCK:
        for sid in [k for k, v in PICKER_SESSIONS.items() if v.get("user_id") == uid]:
            PICKER_SESSIONS.pop(sid, None)
    stopped = _force_stop_chat(message.chat.id)
    msg_txt = "🛑 تم إيقاف العملية الجارية فوراً." if stopped else "لا توجد عملية نشطة."
    bot.reply_to(message, msg_txt, reply_markup=main_menu())

@bot.message_handler(commands=["start"])
def cmd_start(message):
    if not is_admin(message):
        return
    ADD_STATES.pop(message.from_user.id, None)
    setup_blue_menu_button()
    cfg = load_ui_config()
    color_lbl = COLOR_LABELS.get(cfg.get("color", "blue"), "🔵 أزرق")
    bot.reply_to(message, f"القائمة الرئيسية ({color_lbl}):", reply_markup=main_menu())

@bot.message_handler(commands=["addaccount"])
def start_add_account(message):
    if not is_admin(message):
        return
    _start_add_account_wizard(message.chat.id, message.from_user.id, reply_to_msg=message)

@bot.message_handler(commands=["list"])
def cmd_list(message):
    if not is_admin(message):
        return
    _send_list_accounts(message.chat.id, reply_to_msg=message)

@bot.message_handler(commands=["del"])
def cmd_del(message):
    if not is_admin(message):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "الصيغة: /del الاسم")
        return
    name = parts[1].strip()
    accounts = load_accounts()
    new_accounts = [a for a in accounts if a["name"] != name]
    if len(new_accounts) == len(accounts):
        bot.reply_to(message, "الحساب غير موجود.")
        return
    save_accounts(new_accounts)
    bot.reply_to(message, f"🗑 تم حذف {name}.")

@bot.message_handler(commands=["join"])
def cmd_join(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "الصيغة: /join @channel [acc1,acc2]")
        return
    target = parts[1].strip()
    if len(parts) >= 3:
        names = [x.strip() for x in parts[2].split(",") if x.strip()]
        threading.Thread(
            target=_run_with_counter,
            args=(message.chat.id, "channel", target, "", names, None, False, main_menu()),
            daemon=True,
        ).start()
        return
    _open_account_picker(message.chat.id, message.from_user.id, "channel", target)

@bot.message_handler(commands=["startbot"])
def cmd_startbot(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "الصيغة: /startbot رابط_أو_معرف [ref_code]")
        return
    raw_target = parts[1].strip()
    extra_ref = parts[2].strip() if len(parts) > 2 else ""
    target, ref = _parse_bot_target(raw_target, extra_ref)
    _open_account_picker(message.chat.id, message.from_user.id, "bot", target, start_param=ref)

@bot.message_handler(commands=["leavechannel"])
def cmd_leave_channel(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "الصيغة: /leavechannel @channel")
        return
    _open_account_picker(message.chat.id, message.from_user.id, "leave_channel", parts[1].strip())

@bot.message_handler(commands=["leavebot"])
def cmd_leave_bot(message):
    if not is_admin(message):
        return
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "الصيغة: /leavebot @bot")
        return
    _open_account_picker(message.chat.id, message.from_user.id, "leave_bot", parts[1].strip())

@bot.message_handler(func=lambda m: is_admin(m) and m.from_user.id in ADD_STATES)
def handle_wizard(message):
    uid = message.from_user.id
    state = ADD_STATES[uid]
    step = state["step"]
    text = (message.text or "").strip()

    if step == "ui_icons":
        settings_msg_id = state.get("settings_msg_id")
        ADD_STATES.pop(uid, None)
        parts = text.split()
        if len(parts) < 4:
            bot.reply_to(message, "أرسل 4 أيقونات مفصولة بمسافة (مثال: `➕ 📋 📢 🤖`).", reply_markup=main_menu())
            return
        cfg = load_ui_config()
        cfg["icons"]["add_account"] = parts[0]
        cfg["icons"]["list_accounts"] = parts[1]
        cfg["icons"]["join_channel"] = parts[2]
        cfg["icons"]["start_bot"] = parts[3]
        save_ui_config(cfg)
        bot.reply_to(message, "✅ تم تحديث الأيقونات.", reply_markup=main_menu())
        if settings_msg_id is not None:
            try:
                bot.edit_message_text(
                    _ui_settings_text(cfg),
                    chat_id=message.chat.id,
                    message_id=settings_msg_id,
                    parse_mode="Markdown",
                    reply_markup=_build_ui_settings_keyboard(cfg),
                )
            except Exception:
                pass
        return

    if step == "rename_account":
        idx = state.get("acc_index", -1)
        old_name = state.get("old_name", "")
        list_msg_id = state.get("list_msg_id")
        ADD_STATES.pop(uid, None)
        if not text:
            bot.reply_to(message, "الاسم لا يمكن أن يكون فارغاً.", reply_markup=main_menu())
            return
        accounts = load_accounts()
        if not (0 <= idx < len(accounts)):
            bot.reply_to(message, "الحساب غير موجود.", reply_markup=main_menu())
            return
        accounts[idx]["name"] = text
        save_accounts(accounts)
        bot.reply_to(message, f"✅ تم تغيير اسم `{old_name}` إلى `{text}`.", reply_markup=main_menu())
        if list_msg_id is not None:
            _send_list_accounts(message.chat.id, message_id=list_msg_id)
        return

    if step == "picker_count":
        session_id = state.get("session_id")
        ADD_STATES.pop(uid, None)
        cleaned = text.lower()
        with PICKER_LOCK:
            sess = PICKER_SESSIONS.get(session_id)
            if not sess or sess["user_id"] != uid:
                bot.reply_to(message, "انتهت جلسة الاختيار.", reply_markup=main_menu())
                return
            accounts = load_accounts()
            if cleaned in ("الكل", "all", "*"):
                sess["custom_count"] = None
                bot.reply_to(message, "تم إلغاء تخصيص العدد (الاعتماد على التحديد اليدوي).")
            else:
                try:
                    num = int(cleaned)
                except ValueError:
                    bot.reply_to(message, "أرسل رقماً صحيحاً أكبر من 0 أو `الكل`.")
                    return
                if num <= 0:
                    bot.reply_to(message, "العدد لازم يكون أكبر من 0.")
                    return
                sess["custom_count"] = num
                bot.reply_to(message, f"تم تخصيص العدد: {num} (اختيار عشوائي).")
            try:
                bot.edit_message_text(
                    _picker_text(sess, accounts),
                    chat_id=sess["chat_id"],
                    message_id=sess["message_id"],
                    parse_mode="Markdown",
                    reply_markup=_build_picker_keyboard(session_id, accounts, sess),
                )
            except Exception:
                pass
        return

    if step == "join_target":
        ADD_STATES.pop(uid, None)
        _open_account_picker(message.chat.id, uid, "channel", text)
        return

    if step == "bot_target":
        ADD_STATES.pop(uid, None)
        parts = text.split()
        raw_target = parts[0] if parts else ""
        extra_ref = parts[1] if len(parts) > 1 else ""
        target, ref = _parse_bot_target(raw_target, extra_ref)
        _open_account_picker(message.chat.id, uid, "bot", target, start_param=ref)
        return

    if step == "leave_channel_target":
        ADD_STATES.pop(uid, None)
        _open_account_picker(message.chat.id, uid, "leave_channel", text)
        return

    if step == "leave_bot_target":
        ADD_STATES.pop(uid, None)
        _open_account_picker(message.chat.id, uid, "leave_bot", text)
        return

    if step == "name":
        state["name"] = text
        state["step"] = "api_id"
        bot.reply_to(message, "أرسل `api_id` (أرقام):")
    elif step == "api_id":
        try:
            state["api_id"] = int(text)
        except ValueError:
            bot.reply_to(message, "لازم يكون رقم صحيح. أعد إرسال `api_id`:")
            return
        state["step"] = "api_hash"
        bot.reply_to(message, "أرسل `api_hash`:")
    elif step == "api_hash":
        state["api_hash"] = text
        state["step"] = "phone"
        bot.reply_to(message, "أرسل رقم الهاتف مع مفتاح الدولة (مثلاً `+9639...`):")
    elif step == "phone":
        state["phone"] = text
        try:
            client, phone_code_hash = run_async(
                _send_login_code(state["api_id"], state["api_hash"], state["phone"]),
                timeout=30,
            )
            state["client"] = client
            state["phone_code_hash"] = phone_code_hash
            state["step"] = "code"
            bot.reply_to(message, "تم إرسال الكود على تلغرام. أرسل الكود:")
        except Exception as e:
            ADD_STATES.pop(uid, None)
            bot.reply_to(message, f"❌ فشل إرسال الكود: {e}", reply_markup=main_menu())
    elif step == "code":
        client = state["client"]
        try:
            session_str = run_async(
                _sign_in_code(client, state["phone"], text, state["phone_code_hash"]),
                timeout=30,
            )
            run_async(_disconnect_client(client), timeout=15)
            _save_new_account(state, session_str)
            ADD_STATES.pop(uid, None)
            bot.reply_to(message, f"✅ تم ربط الحساب `{state['name']}` بنجاح!", reply_markup=main_menu())
        except SessionPasswordNeededError:
            state["step"] = "password"
            bot.reply_to(message, "الحساب محمي بكلمة سر (2FA). أرسل كلمة السر:")
        except Exception as e:
            try:
                run_async(_disconnect_client(client), timeout=10)
            except Exception:
                pass
            ADD_STATES.pop(uid, None)
            bot.reply_to(message, f"❌ خطأ في الكود: {e}", reply_markup=main_menu())
    elif step == "password":
        client = state["client"]
        try:
            session_str = run_async(_sign_in_password(client, text), timeout=30)
            run_async(_disconnect_client(client), timeout=15)
            _save_new_account(state, session_str)
            ADD_STATES.pop(uid, None)
            bot.reply_to(message, f"✅ تم ربط الحساب `{state['name']}` بنجاح!", reply_markup=main_menu())
        except Exception as e:
            try:
                run_async(_disconnect_client(client), timeout=10)
            except Exception:
                pass
            ADD_STATES.pop(uid, None)
            bot.reply_to(message, f"❌ خطأ في كلمة السر: {e}", reply_markup=main_menu())

def _save_new_account(state: dict, session_str: str):
    accounts = [a for a in load_accounts() if a["name"] != state["name"]]
    accounts.append({
        "name": state["name"],
        "api_id": state["api_id"],
        "api_hash": state["api_hash"],
        "phone": state.get("phone", ""),
        "session": session_str,
    })
    save_accounts(accounts)

# ================= Flask WebApp Server =================
app = Flask(__name__)

PANEL_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>BLACK Pro Panel</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    :root {
      --bg: #050811; --card: #0c1322; --border: #1e3a5f; --accent: #2563eb;
      --accent-2: #06b6d4; --danger: #dc2626; --text: #f1f5f9; --muted: #94a3b8;
      --btn-pad: 12px 14px; --btn-font: 14px;
    }
    body.theme-black { --accent: #1e293b; --accent-2: #475569; --border: #334155; }
    body.theme-green { --accent: #15803d; --accent-2: #22c55e; --border: #166534; }
    body.theme-red { --accent: #b91c1c; --accent-2: #f97316; --border: #7f1d1d; }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 14px; font-family: system-ui, -apple-system, sans-serif;
      background: radial-gradient(circle at top, #0f2042 0%, var(--bg) 68%); color: var(--text);
    }
    .header {
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 14px; margin-bottom: 12px;
    }
    .badge { padding: 4px 10px; border-radius: 999px; font-size: 11px; background: rgba(37,99,235,.22); border: 1px solid var(--border); }
    .badge.live { background: rgba(22,163,74,.2); border-color: #22c55e; color: #86efac; }
    .badge.stop { background: rgba(220,38,38,.2); border-color: #ef4444; color: #fca5a5; }
    .tabs { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-bottom: 12px; }
    .tab { padding: 9px 6px; border-radius: 12px; background: var(--card); border: 1px solid var(--border); color: var(--muted); font-weight: 700; font-size: 12px; cursor: pointer; }
    .tab.active { background: linear-gradient(135deg, var(--accent), var(--accent-2)); color: #fff; border: none; }
    .panel { display: none; }
    .panel.active { display: block; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 14px; margin-bottom: 12px; }
    h3 { margin: 0 0 8px; font-size: 15px; }
    .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; }
    .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
    .grid.size-lg { grid-template-columns: 1fr; }
    .grid.size-sm { grid-template-columns: repeat(3, 1fr); }
    input, select, button { width: 100%; border-radius: 12px; font-size: var(--btn-font); }
    input, select { background: #060a14; color: var(--text); border: 1px solid var(--border); padding: 11px 12px; margin-bottom: 8px; }
    button { padding: var(--btn-pad); border: none; color: #fff; font-weight: 700; cursor: pointer; background: linear-gradient(135deg, var(--accent), var(--accent-2)); }
    button.ghost { background: #121c31; border: 1px solid var(--border); color: var(--text); }
    button.danger { background: linear-gradient(135deg, #991b1b, var(--danger)); }
    .acc-box { max-height: 190px; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; margin-bottom: 10px; }
    .acc-item {
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      background: #070d1a; border: 1px solid #192b48; border-radius: 12px; padding: 9px 10px;
    }
    .acc-left { display: flex; align-items: center; gap: 8px; }
    .acc-left input { width: auto; margin: 0; }
    .acc-actions { display: flex; gap: 6px; }
    .acc-actions button { width: auto; padding: 6px 10px; font-size: 12px; }
    .log {
      background: #04070e; border: 1px solid #172742; border-radius: 12px; padding: 12px;
      font-size: 12px; white-space: pre-wrap; min-height: 100px; max-height: 240px; overflow-y: auto; line-height: 1.6;
    }
    .toggle-card {
      display: flex; justify-content: space-between; align-items: center;
      background: #070d1a; border: 1px solid var(--border); border-radius: 12px; padding: 10px 12px; margin-bottom: 10px;
    }
    .toggle-card input { width: 20px; height: 20px; margin: 0; accent-color: var(--accent-2); }
  </style>
</head>
<body class="theme-blue">
  <div class="header">
    <div>
      <div style="font-weight:800;font-size:16px;">⚡ BLACK Control Center</div>
      <div id="adminInfo" style="font-size:12px;color:var(--muted);">جاري التحقق...</div>
    </div>
    <span id="stateBadge" class="badge">جاهز</span>
  </div>

  <div class="tabs">
    <button class="tab active" onclick="switchTab('ops', this)">🚀 اشتراك</button>
    <button class="tab" onclick="switchTab('leave', this)">🚪 مغادرة</button>
    <button class="tab" onclick="switchTab('accs', this)">👥 الحسابات</button>
    <button class="tab" onclick="switchTab('ui', this)">🎨 المظهر</button>
  </div>

  <div id="tab-ops" class="panel active">
    <div class="card">
      <h3>تشغيل بوت / اشتراك بقناة</h3>
      <select id="opsMode">
        <option value="bot">تشغيل بوت / إحالة</option>
        <option value="channel">اشتراك بقناة</option>
      </select>
      <input id="opsTarget" placeholder="رابط البوت أو القناة (مثال: https://t.me/bot?start=ref)" />
      <input id="opsCount" type="number" min="1" placeholder="عدد عشوائي (اختياري)" />
      <div class="toggle-card">
        <div>
          <div style="font-weight:700;font-size:13px;">🔐 إنشاء حساب عشوائي</div>
          <div style="font-size:11px;color:var(--muted);">يضغط أول زر علوي ثم يكمل إذا ظهر إنشاء حساب</div>
        </div>
        <input type="checkbox" id="regAcc" />
      </div>

      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
        <span style="font-size:13px;font-weight:700;">تحديد الحسابات:</span>
        <div style="display:flex;gap:6px;">
          <button class="ghost" style="width:auto;padding:5px 10px;font-size:11px;" onclick="toggleAll('ops', true)">الكل</button>
          <button class="ghost" style="width:auto;padding:5px 10px;font-size:11px;" onclick="toggleAll('ops', false)">إلغاء</button>
        </div>
      </div>
      <div class="acc-box" id="opsAccList"></div>

      <div class="grid" id="actionGrid">
        <button onclick="runTask('ops')">▶️ بدء التنفيذ</button>
        <button class="danger" onclick="stopTask()">🛑 إيقاف فوري</button>
      </div>
    </div>
  </div>

  <div id="tab-leave" class="panel">
    <div class="card">
      <h3>مغادرة قناة أو مغادرة بوت</h3>
      <select id="leaveMode">
        <option value="leave_channel">🚪 مغادرة قناة</option>
        <option value="leave_bot">🧹 حظر بوت وحذف المحادثة</option>
      </select>
      <input id="leaveTarget" placeholder="يوزر القناة أو البوت (مثال: @channel أو @bot)" />
      <input id="leaveCount" type="number" min="1" placeholder="عدد عشوائي (اختياري)" />

      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
        <span style="font-size:13px;font-weight:700;">تحديد الحسابات للمغادرة:</span>
        <div style="display:flex;gap:6px;">
          <button class="ghost" style="width:auto;padding:5px 10px;font-size:11px;" onclick="toggleAll('leave', true)">الكل</button>
          <button class="ghost" style="width:auto;padding:5px 10px;font-size:11px;" onclick="toggleAll('leave', false)">إلغاء</button>
        </div>
      </div>
      <div class="acc-box" id="leaveAccList"></div>

      <div class="grid">
        <button class="danger" onclick="runTask('leave')">🚪 تنفيذ المغادرة</button>
        <button class="ghost" onclick="stopTask()">🛑 إيقاف فوري</button>
      </div>
    </div>
  </div>

  <div id="tab-accs" class="panel">
    <div class="card">
      <h3>إدارة الحسابات المربوطة</h3>
      <div class="acc-box" style="max-height:300px;" id="manageAccList">جاري التحميل...</div>
      <button class="ghost" onclick="loadAccounts()">🔄 إعادة تحميل</button>
    </div>
  </div>

  <div id="tab-ui" class="panel">
    <div class="card">
      <h3>ألوان الواجهة والبوت</h3>
      <div class="grid">
        <button class="ghost" onclick="saveUI({color:'blue'})">🔵 أزرق</button>
        <button class="ghost" onclick="saveUI({color:'black'})">⚫ أسود</button>
        <button class="ghost" onclick="saveUI({color:'green'})">🟢 أخضر</button>
        <button class="ghost" onclick="saveUI({color:'red'})">🔴 أحمر</button>
      </div>
      <h3 style="margin-top:12px;">تخطيط الأزرار</h3>
      <div class="grid-3">
        <button class="ghost" onclick="saveUI({per_row:1})">كبير (1)</button>
        <button class="ghost" onclick="saveUI({per_row:2})">متوسط (2)</button>
        <button class="ghost" onclick="saveUI({per_row:3})">مضغوط (3)</button>
      </div>
      <h3 style="margin-top:12px;">حجم أزرار التنفيذ</h3>
      <div class="grid-3">
        <button class="ghost" onclick="setSize('lg')">L</button>
        <button class="ghost" onclick="setSize('md')">M</button>
        <button class="ghost" onclick="setSize('sm')">S</button>
      </div>
    </div>
  </div>

  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <h3 style="margin:0;">السجل المباشر</h3>
      <button class="ghost" style="width:auto;padding:5px 12px;font-size:12px;" onclick="pollStatus()">🔄 تحديث</button>
    </div>
    <div class="log" id="liveLog">في انتظار الأوامر...</div>
  </div>

  <script>
    const tg = window.Telegram.WebApp;
    tg.ready(); tg.expand();
    const initData = tg.initData || "";
    let accountsCache = [];

    function switchTab(name, btn) {
      document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
      document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById("tab-" + name).classList.add("active");
    }

    function setBadge(txt, cls="") {
      const b = document.getElementById("stateBadge");
      b.textContent = txt;
      b.className = "badge " + cls;
    }

    function applyTheme(color) {
      document.body.className = color === "blue" ? "theme-blue" : `theme-${color}`;
      localStorage.setItem("black_theme", color);
    }

    function setSize(sz) {
      const grid = document.getElementById("actionGrid");
      grid.classList.remove("size-lg", "size-sm");
      if (sz === "lg") { grid.classList.add("size-lg"); document.documentElement.style.setProperty("--btn-pad", "16px"); document.documentElement.style.setProperty("--btn-font", "16px"); }
      else if (sz === "sm") { grid.classList.add("size-sm"); document.documentElement.style.setProperty("--btn-pad", "9px 8px"); document.documentElement.style.setProperty("--btn-font", "12px"); }
      else { document.documentElement.style.setProperty("--btn-pad", "12px 14px"); document.documentElement.style.setProperty("--btn-font", "14px"); }
    }

    async function api(path, payload = null) {
      const res = await fetch(path, {
        method: payload ? "POST" : "GET",
        headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": initData },
        body: payload ? JSON.stringify(payload) : null,
      });
      return res.json();
    }

    function renderCheckBoxList(containerId, scope) {
      const box = document.getElementById(containerId);
      if (!accountsCache.length) { box.innerHTML = "<div style='color:var(--muted);font-size:12px;'>لا توجد حسابات.</div>"; return; }
      box.innerHTML = accountsCache.map(a => `
        <label class="acc-item" style="cursor:pointer;">
          <span class="acc-left">
            <input type="checkbox" class="chk-${scope}" data-name="${a.name}" checked />
            <span style="font-weight:700;font-size:13px;">${a.name}</span>
          </span>
          <span style="font-size:11px;color:var(--muted);">${a.phone || ""}</span>
        </label>
      `).join("");
    }

    function renderManageList() {
      const box = document.getElementById("manageAccList");
      if (!accountsCache.length) { box.innerHTML = "<div style='color:var(--muted);'>لا توجد حسابات مربوطة.</div>"; return; }
      box.innerHTML = accountsCache.map((a, i) => `
        <div class="acc-item">
          <div>
            <div style="font-weight:700;">${a.name}</div>
            <div style="font-size:11px;color:var(--muted);">${a.phone || "بدون رقم"}</div>
          </div>
          <div class="acc-actions">
            <button class="ghost" onclick="renameAcc(${i})">✏️</button>
            <button class="danger" onclick="delAcc(${i})">🗑</button>
          </div>
        </div>
      `).join("");
    }

    function toggleAll(scope, v) {
      document.querySelectorAll(`.chk-${scope}`).forEach(c => c.checked = v);
    }

    function getSelectedNames(scope) {
      return [...document.querySelectorAll(`.chk-${scope}:checked`)].map(c => c.dataset.name);
    }

    async function loadAccounts() {
      const data = await api("/api/accounts");
      if (!data.ok) {
        document.getElementById("adminInfo").textContent = "❌ " + data.error;
        return;
      }
      document.getElementById("adminInfo").textContent = `أدمن: ${data.admin_id} • ${data.accounts.length} حساب`;
      accountsCache = data.accounts || [];
      renderCheckBoxList("opsAccList", "ops");
      renderCheckBoxList("leaveAccList", "leave");
      renderManageList();
      if (data.ui && data.ui.color) applyTheme(data.ui.color);
    }

    async function renameAcc(idx) {
      const acc = accountsCache[idx];
      if (!acc) return;
      const name = prompt("الاسم الجديد:", acc.name);
      if (!name || !name.trim()) return;
      const r = await api("/api/accounts/rename", { index: idx, name: name.trim() });
      if (r.ok) loadAccounts();
    }

    async function delAcc(idx) {
      const acc = accountsCache[idx];
      if (!acc) return;
      if (!confirm("حذف الحساب " + acc.name + "؟")) return;
      const r = await api("/api/accounts/delete", { index: idx });
      if (r.ok) loadAccounts();
    }

    async function saveUI(patch) {
      const r = await api("/api/ui", patch);
      if (r.ok && r.ui) {
        applyTheme(r.ui.color);
        setBadge("تم الحفظ", "live");
      }
    }

    async function runTask(scope) {
      const isLeave = scope === "leave";
      const mode = document.getElementById(isLeave ? "leaveMode" : "opsMode").value;
      const target = document.getElementById(isLeave ? "leaveTarget" : "opsTarget").value.trim();
      const countVal = document.getElementById(isLeave ? "leaveCount" : "opsCount").value.trim();
      const register_account = !isLeave && document.getElementById("regAcc").checked;
      const selected_names = getSelectedNames(scope);
      if (!target) return alert("أدخل الهدف أولاً.");
      if (!selected_names.length && !countVal) return alert("اختر حساباً واحداً على الأقل أو أدخل عدداً عشوائياً.");
      setBadge("قيد التنفيذ", "live");
      const data = await api("/api/run", {
        mode, target, selected_names, register_account,
        random_count: countVal ? parseInt(countVal, 10) : null,
      });
      document.getElementById("liveLog").textContent = data.ok ? "✅ " + data.message : "❌ " + data.error;
    }

    async function stopTask() {
      const data = await api("/api/cancel", {});
      setBadge("متوقف", "stop");
      document.getElementById("liveLog").textContent = "🛑 " + (data.message || "تم الإيقاف");
    }

    async function pollStatus() {
      const data = await api("/api/status");
      if (!data.ok) return;
      if (data.running) setBadge("قيد التنفيذ", "live");
      else setBadge("جاهز", "");
      if (data.log) document.getElementById("liveLog").textContent = data.log;
    }

    const saved = localStorage.getItem("black_theme");
    if (saved) applyTheme(saved);
    loadAccounts();
    pollStatus();
    setInterval(pollStatus, 2000);
  </script>
</body>
</html>"""

def verify_telegram_init_data(init_data: str, max_age_sec: int = 86400):
    if not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    auth_date = int(pairs.get("auth_date", "0") or "0")
    if auth_date and (time.time() - auth_date) > max_age_sec:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    user_raw = pairs.get("user")
    if not user_raw:
        return None
    try:
        return json.loads(user_raw)
    except Exception:
        return None

def require_admin_web():
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    user = verify_telegram_init_data(init_data)
    if not user or int(user.get("id", 0)) != ADMIN_ID:
        return None
    return user

@app.route("/")
def web_index():
    tpl_path = os.path.join(app.root_path, "templates", "panel.html")
    if os.path.exists(tpl_path):
        return render_template("panel.html")
    return render_template_string(PANEL_HTML)

@app.route("/api/accounts")
def web_accounts():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    accs = load_accounts()
    safe_accs = [{"name": a.get("name"), "phone": a.get("phone", "")} for a in accs]
    return jsonify({"ok": True, "admin_id": ADMIN_ID, "accounts": safe_accs, "ui": load_ui_config()})

@app.route("/api/accounts/rename", methods=["POST"])
def web_rename_account():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    data = request.get_json(force=True, silent=True) or {}
    idx = int(data.get("index", -1))
    name = (data.get("name") or "").strip()
    accs = load_accounts()
    if not (0 <= idx < len(accs)) or not name:
        return jsonify({"ok": False, "error": "بيانات غير صالحة"}), 400
    accs[idx]["name"] = name
    save_accounts(accs)
    return jsonify({"ok": True})

@app.route("/api/accounts/delete", methods=["POST"])
def web_delete_account():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    data = request.get_json(force=True, silent=True) or {}
    idx = int(data.get("index", -1))
    accs = load_accounts()
    if not (0 <= idx < len(accs)):
        return jsonify({"ok": False, "error": "الحساب غير موجود"}), 404
    accs.pop(idx)
    save_accounts(accs)
    return jsonify({"ok": True})

@app.route("/api/ui", methods=["POST"])
def web_ui():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    data = request.get_json(force=True, silent=True) or {}
    cfg = load_ui_config()
    if data.get("color") in COLOR_LABELS:
        cfg["color"] = data["color"]
    if isinstance(data.get("per_row"), int) and data["per_row"] in (1, 2, 3):
        cfg["per_row"] = data["per_row"]
    save_ui_config(cfg)
    return jsonify({"ok": True, "ui": cfg})

@app.route("/api/status")
def web_status():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    with CANCEL_LOCK:
        running = bool(TASK_RUNNING.get(ADMIN_ID, False))
        log = WEB_STATUS_LOGS.get(ADMIN_ID, "")
    return jsonify({"ok": True, "running": running, "log": log})

@app.route("/api/run", methods=["POST"])
def web_run():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    data = request.get_json(force=True, silent=True) or {}
    mode = data.get("mode", "bot")
    target = (data.get("target") or "").strip()
    random_count = data.get("random_count")
    selected_names = data.get("selected_names")
    register_account = bool(data.get("register_account", False))
    if not target:
        return jsonify({"ok": False, "error": "الهدف مطلوب"}), 400

    threading.Thread(
        target=_run_with_counter,
        args=(ADMIN_ID, mode, target, "", selected_names, random_count, register_account, main_menu()),
        daemon=True,
    ).start()
    return jsonify({"ok": True, "message": f"بدأت مهمة ({mode}) على {target}"})

@app.route("/api/cancel", methods=["POST"])
def web_cancel():
    if not require_admin_web():
        return jsonify({"ok": False, "error": "غير مصرح"}), 403
    stopped = _force_stop_chat(ADMIN_ID)
    return jsonify({"ok": True, "message": "تم إيقاف العملية فوراً" if stopped else "لا توجد عملية نشطة"})

def _start_bot_polling():
    setup_blue_menu_button()
    print("Controller bot with interactive login is running...")
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=25, long_polling_timeout=25)
        except Exception as e:
            print(f"[Bot Polling Error] {e}")
            time.sleep(5)

threading.Thread(target=_start_bot_polling, daemon=True).start()

if __name__ == "__main__":
    port_raw = (
        os.getenv("SERVER_PORT")
        or os.getenv("PORT")
        or os.getenv("APP_PORT")
        or "5000"
    ).strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 5000
    print(f"Starting Flask WebApp on 0.0.0.0:{port}...")
    app.run(host="0.0.0.0", port=port)
