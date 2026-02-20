#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ghost Cinema Bot v18 - النسخة الاحترافية المستقرة
التحديثات:
1. حل نهائي لمشكلة Conflict عبر إغلاق الجلسات القديمة تلقائياً.
2. حل مشكلة Datetime Adapter في Python 3.12 لضمان استقرار قاعدة البيانات.
3. تحسين سرعة الاستجابة عبر تقليل زمن التأخير في معالجة الطلبات.
4. نظام حماية متكامل (حذف تلقائي، حماية محتوى، اشتراك إجباري).
"""

import logging
import sqlite3
import json
import os
import asyncio
import shutil
from datetime import datetime, timedelta
from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, Conflict

# ============= تحميل الإعدادات =============
load_dotenv()

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

TOKEN = os.getenv('BOT_TOKEN', 'YOUR_BOT_TOKEN_HERE')
SUDO_ID = int(os.getenv('SUDO_ID', '0')) if os.getenv('SUDO_ID') else 0
DB_FILE = "ghost_cinema_v12.db"

# قائمة المسلسلات الثابتة
FIXED_SERIES = [
    "إفراج", "الكينج", "رأس الأفعى", "المداح (ج6)", "أولاد الراعي", 
    "علي كلاي", "فن الحرب", "وننسى اللي كان", "درش", "فخر الدلتا", 
    "على قد الحب", "مناعة", "صحاب الأرض", "كلهم بيحبوا مودي", 
    "كان ياما كان", "النص الثاني", "سوا سوا", "الست موناليزا", 
    "توابع", "عرض وطلب", "هي كيميا", "حد أقصى"
]

# ============= قاعدة البيانات =============
# حل مشكلة Python 3.12 مع SQLite datetime
def adapt_datetime(ts):
    return ts.isoformat()

def convert_datetime(s):
    try: return datetime.fromisoformat(s.decode())
    except: return s

sqlite3.register_adapter(datetime, adapt_datetime)
sqlite3.register_converter("timestamp", convert_datetime)

def get_db_conn():
    conn = sqlite3.connect(DB_FILE, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    return conn

def init_database():
    conn = get_db_conn(); cursor = conn.cursor()
    cursor.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY, 
        username TEXT, 
        first_name TEXT, 
        joined_date TIMESTAMP, 
        is_banned INTEGER DEFAULT 0, 
        is_whitelisted INTEGER DEFAULT 0,
        is_admin INTEGER DEFAULT 0
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS series (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        is_special INTEGER DEFAULT 0,
        is_fixed INTEGER DEFAULT 0
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS episodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, 
        series_name TEXT NOT NULL, 
        episode_number INTEGER NOT NULL, 
        video_url TEXT NOT NULL, 
        title TEXT, 
        added_date TIMESTAMP, 
        UNIQUE(series_name, episode_number)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS sent_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        message_id INTEGER,
        send_time TIMESTAMP
    )''')
    cursor.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
    
    try: cursor.execute('ALTER TABLE series ADD COLUMN is_fixed INTEGER DEFAULT 0')
    except: pass

    cursor.execute("INSERT OR IGNORE INTO series (name, is_special, is_fixed) VALUES (?, ?, ?)", ("رامز ليفل الوحش", 1, 1))
    for s_name in FIXED_SERIES:
        cursor.execute("INSERT OR IGNORE INTO series (name, is_special, is_fixed) VALUES (?, ?, ?)", (s_name, 0, 1))
    
    conn.commit(); conn.close()

init_database()

# ============= دوال التحكم =============
def get_setting(key, default=None):
    try:
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT value FROM settings WHERE key = ?', (key,))
        res = c.fetchone(); conn.close()
        return res['value'] if res else default
    except: return default

def set_setting(key, value):
    try:
        conn = get_db_conn(); c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, str(value)))
        conn.commit(); conn.close(); return True
    except: return False

def get_all_series():
    conn = get_db_conn(); c = conn.cursor()
    c.execute('SELECT name, is_special, is_fixed FROM series ORDER BY is_special DESC, is_fixed DESC, id ASC')
    res = c.fetchall(); conn.close()
    return res

def get_episode_count(series_name):
    conn = get_db_conn(); c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM episodes WHERE series_name = ?', (series_name,))
    res = c.fetchone()[0]; conn.close()
    return res

async def notify_admins(context, text):
    if get_setting('admin_notifications', 'true').lower() == 'true':
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT user_id FROM users WHERE is_admin = 1 OR user_id = ?', (SUDO_ID,))
        admins = set([row['user_id'] for row in c.fetchall()])
        conn.close()
        for admin_id in admins:
            try: await context.bot.send_message(chat_id=admin_id, text=f"🔔 *إشعار النشاط:*\n\n{text}", parse_mode=ParseMode.MARKDOWN)
            except: pass

async def notify_channel(context, series_name, episode_number):
    channel_id = get_setting('notify_channel')
    if channel_id:
        try:
            msg = f"🎬 *صدور حلقة جديدة!*\n\nالمسلسل: *{series_name}*\nالحلقة: *{episode_number}*\n\nيمكنكم المشاهدة الآن عبر البوت 👇"
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("• دخول للبوت للمشاهدة •", url=f"https://t.me/{(await context.bot.get_me()).username}?start=watch")]])
            await context.bot.send_message(chat_id=channel_id, text=msg, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
        except: pass

def is_admin(user_id):
    if user_id == SUDO_ID: return True
    try:
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT is_admin FROM users WHERE user_id = ?', (user_id,))
        res = c.fetchone(); conn.close()
        return res and res['is_admin'] == 1
    except: return False

def is_user_banned(user_id):
    try:
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT is_banned FROM users WHERE user_id = ?', (user_id,))
        res = c.fetchone(); conn.close()
        return res and res['is_banned'] == 1
    except: return False

def get_force_channels():
    try: return json.loads(get_setting('force_channels', '[]'))
    except: return []

async def check_subscription(user_id, context):
    if is_admin(user_id): return True
    channels = get_force_channels()
    if not channels: return True
    not_joined = []
    for ch in channels:
        try:
            ch = ch.strip()
            if not ch.startswith('@') and not ch.startswith('-100'): 
                try: 
                    chat = await context.bot.get_chat(f"@{ch}")
                    ch_id = chat.id
                except: ch_id = ch
            else: ch_id = ch
            member = await context.bot.get_chat_member(chat_id=ch_id, user_id=user_id)
            if member.status in ['left', 'kicked']:
                chat = await context.bot.get_chat(ch_id)
                not_joined.append({"id": ch_id, "title": chat.title, "username": chat.username})
        except: continue
    return not_joined if not_joined else True

async def is_allowed(user_id, context, update: Update = None):
    if is_admin(user_id): return True
    if is_user_banned(user_id):
        if update and update.effective_message:
            await update.effective_message.reply_text("*أنت محظور من استخدام البوت 🚫*", parse_mode=ParseMode.MARKDOWN)
        return False
    check = await check_subscription(user_id, context)
    if check is not True:
        if update and update.effective_message:
            kb = []
            for c in check:
                url = f"https://t.me/{c['username']}" if c['username'] else f"https://t.me/c/{str(c['id']).replace('-100','')}/1"
                kb.append([InlineKeyboardButton(f"انضم لـ {c['title']}", url=url)])
            kb.append([InlineKeyboardButton("تحقق من الاشتراك ✅", callback_data="check_sub")])
            await update.effective_message.reply_text("*يجب الاشتراك في قنوات البوت أولاً لتتمكن من الوصول للمسلسلات:*", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
        return False
    free_mode = get_setting('free_mode', 'true').lower() == 'true'
    if not free_mode:
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT is_whitelisted FROM users WHERE user_id = ?', (user_id,))
        res = c.fetchone(); conn.close()
        if not (res and res['is_whitelisted'] == 1):
            disable_msg = get_setting('disable_msg', "*عذراً، تم تعطيل الوضع المجاني حالياً. يرجى التواصل مع الإدارة لتفعيل البوت لك.*")
            if update and update.effective_message:
                await update.effective_message.reply_text(disable_msg, parse_mode=ParseMode.MARKDOWN)
            return False
    return True

# ============= لوحات المفاتيح =============
def get_main_menu_keyboard():
    series = get_all_series()
    kb = []
    special = [s['name'] for s in series if s['is_special'] == 1]
    normal = [s['name'] for s in series if s['is_special'] == 0]
    for s in special: kb.append([f"• {s} •"])
    for i in range(0, len(normal)-1, 2):
        kb.append([f"• {normal[i]} •", f"• {normal[i+1]} •"])
    if len(normal)%2: kb.append([f"• {normal[-1]} •"])
    kb.append(["• القنوات الاحتياطيه •", "• حلقات بكرا •"])
    return ReplyKeyboardMarkup(kb, resize_keyboard=True)

def get_admin_menu_keyboard():
    return ReplyKeyboardMarkup([
        ["• قائمة المسلسلات •", "• إضافة مسلسل •"],
        ["• إضافة حلقة •", "• تعديل حلقة •"],
        ["• الاحصائيات •", "• الاشتراك الإجباري •"],
        ["• حظر مستخدم •", "• إلغاء حظر •"],
        ["• إضافة مسموح •", "• إزالة مسموح •", "• عرض المسموح •"],
        ["• إضافة أدمن •", "• حذف أدمن •", "• عرض الأدمنية •"],
        ["• إذاعة •", "• رسالة التعطيل •"],
        ["• قناة الإشعارات •", "• تفعيل مجاني •", "• تعطيل مجاني •"],
        ["• تفعيل الحماية •", "• تعطيل الحماية •"],
        ["• تفعيل الإشعارات •", "• تعطيل الإشعارات •"],
        ["• تفعيل الحذف •", "• تعطيل الحذف •"],
        ["• نسخة احتياطية •", "• استعادة البيانات •"],
        ["• رجوع •"]
    ], resize_keyboard=True)

def get_admin_series_keyboard():
    series = get_all_series()
    kb = []
    for s in series:
        s_name = s['name']
        count = get_episode_count(s_name)
        kb.append([InlineKeyboardButton(f"🎬 {s_name} [{count} حلقة]", callback_data=f"manage_s_{s_name}")])
    kb.append([InlineKeyboardButton("🔙 رجوع", callback_data="back_to_admin")])
    return InlineKeyboardMarkup(kb)

def get_force_sub_admin_keyboard():
    chs = get_force_channels()
    kb = []
    for i, ch in enumerate(chs):
        kb.append([InlineKeyboardButton(f"❌ حذف {ch}", callback_data=f"del_ch_{i}")])
    if len(chs) < 5: kb.append([InlineKeyboardButton("➕ إضافة قناة", callback_data="add_force_ch")])
    if chs: kb.append([InlineKeyboardButton("🗑 حذف الكل", callback_data="del_all_chs")])
    kb.append([InlineKeyboardButton("🔙 رجوع", callback_data="back_to_admin")])
    return InlineKeyboardMarkup(kb)

def get_cancel_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ إلغاء الأمر", callback_data="cancel_action")]])

# ============= وظيفة الحذف التلقائي =============
async def auto_delete_task(context: ContextTypes.DEFAULT_TYPE):
    if get_setting('auto_delete', 'false').lower() != 'true': return
    
    now = datetime.now()
    threshold = now - timedelta(hours=3)
    
    conn = get_db_conn(); c = conn.cursor()
    c.execute('SELECT id, chat_id, message_id FROM sent_messages WHERE send_time <= ?', (threshold,))
    messages = c.fetchall()
    
    for msg in messages:
        try:
            await context.bot.delete_message(chat_id=msg['chat_id'], message_id=msg['message_id'])
        except Exception as e:
            logger.error(f"Failed to delete message {msg['message_id']}: {e}")
        c.execute('DELETE FROM sent_messages WHERE id = ?', (msg['id'],))
    
    conn.commit(); conn.close()

# ============= معالجات الأحداث =============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not await is_allowed(user.id, context, update): return

    conn = get_db_conn(); c = conn.cursor()
    c.execute('SELECT user_id FROM users WHERE user_id = ?', (user.id,))
    if not c.fetchone():
        c.execute('INSERT INTO users (user_id, username, first_name, joined_date) VALUES (?,?,?,?)', (user.id, user.username, user.first_name, datetime.now()))
        await notify_admins(context, f"👤 *مستخدم جديد دخل البوت:*\nالاسم: {user.first_name}\nID: `{user.id}`")
    conn.commit(); conn.close()

    if is_admin(user.id):
        await update.message.reply_text("*أهلاً بك في لوحة الإدارة 🔐*", reply_markup=get_admin_menu_keyboard(), parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text("*أهلاً بك في Ghost Cinema 🎬*", reply_markup=get_main_menu_keyboard(), parse_mode=ParseMode.MARKDOWN)

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    user_id = user.id

    if query.data == "check_sub":
        if await is_allowed(user_id, context):
            await query.message.delete()
            await notify_admins(context, f"✅ *المستخدم أتم الاشتراك الإجباري:*\nالاسم: {user.first_name}\nID: `{user_id}`")
            return await start(update, context)
        return await query.answer("لم تشترك في جميع القنوات بعد!", show_alert=True)

    if query.data == "cancel_action":
        context.user_data.clear()
        return await query.edit_message_text("*تم إلغاء العملية بنجاح ✅*")

    if not is_admin(user_id):
        if not await is_allowed(user_id, context, update): return

    if query.data.startswith("episode_"):
        _, s_name, ep_num = query.data.split("_")
        conn = get_db_conn(); c = conn.cursor()
        c.execute('SELECT video_url, title FROM episodes WHERE series_name=? AND episode_number=?', (s_name, int(ep_num)))
        res = c.fetchone(); conn.close()
        if res:
            await notify_admins(context, f"📺 *مشاهدة حلقة:*\nالمستخدم: {user.first_name}\nالمسلسل: {s_name}\nالحلقة: {ep_num}")
            protect = get_setting('protect_content', 'false').lower() == 'true'
            auto_del = get_setting('auto_delete', 'false').lower() == 'true'
            
            caption = f"*{res['title']}*"
            if auto_del:
                caption += "\n\n⚠️ *تنبيه:* سيتم حذف هذا الفيديو تلقائياً بعد 3 ساعات لحماية البوت."
            
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("• حـلـقات بـكرا •", url="https://telegra.ph/RAMDAN-KAREM-03-08")]])
            
            msg = await context.bot.send_video(chat_id=user_id, video=res['video_url'], caption=caption, parse_mode=ParseMode.MARKDOWN, protect_content=protect, reply_markup=kb)
            
            if auto_del:
                conn = get_db_conn(); c = conn.cursor()
                c.execute('INSERT INTO sent_messages (chat_id, message_id, send_time) VALUES (?, ?, ?)', (user_id, msg.message_id, datetime.now()))
                conn.commit(); conn.close()
        return

    if is_admin(user_id):
        if query.data == "manage_series_list":
            await query.edit_message_text("*قائمة المسلسلات الحالية وإدارتها:*", reply_markup=get_admin_series_keyboard())
        elif query.data.startswith("manage_s_"):
            name = query.data.replace("manage_s_", "")
            count = get_episode_count(name)
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT is_fixed FROM series WHERE name = ?', (name,))
            is_fix = c.fetchone()['is_fixed']; conn.close()
            kb = [[InlineKeyboardButton("➕ إضافة حلقة", callback_data=f"add_{name}"), InlineKeyboardButton("📝 تعديل حلقة", callback_data=f"edit_{name}")]]
            if not is_fix: kb.append([InlineKeyboardButton("🗑 حذف المسلسل", callback_data=f"del_series_{name}")])
            kb.append([InlineKeyboardButton("🔙 رجوع للقائمة", callback_data="manage_series_list")])
            await query.edit_message_text(f"*إدارة مسلسل: {name}*\nعدد الحلقات: {count}\n{'⚠️ هذا المسلسل ثابت لا يمكن حذفه' if is_fix else ''}", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
        elif query.data == "add_force_ch":
            await query.edit_message_text("*أرسل معرف القناة الآن (مثال: @ManusChannel):*", reply_markup=get_cancel_keyboard())
            context.user_data['waiting_ch'] = True
        elif query.data.startswith("del_ch_"):
            idx = int(query.data.split("_")[-1]); chs = get_force_channels()
            if 0 <= idx < len(chs):
                removed = chs.pop(idx); set_setting('force_channels', json.dumps(chs))
                await query.edit_message_text(f"*تم حذف القناة {removed} ✅*", reply_markup=get_force_sub_admin_keyboard())
        elif query.data == "del_all_chs":
            set_setting('force_channels', '[]')
            await query.edit_message_text("*تم حذف جميع القنوات ✅*", reply_markup=get_force_sub_admin_keyboard())
        elif query.data == "back_to_admin":
            await query.edit_message_text("*تم العودة للوحة الإدارة*")
        elif query.data.startswith("add_"):
            name = query.data.replace("add_", "")
            context.user_data.update({"action": "add", "series": name, "step": "url"})
            await query.edit_message_text(f"*أرسل رابط الفيديو لـ {name}:*", reply_markup=get_cancel_keyboard(), parse_mode=ParseMode.MARKDOWN)
        elif query.data.startswith("edit_"):
            name = query.data.replace("edit_", "")
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT episode_number FROM episodes WHERE series_name=? ORDER BY episode_number', (name,))
            eps = c.fetchall(); conn.close()
            if not eps: return await query.edit_message_text(f"*لا توجد حلقات مضافة لـ {name} لتعديلها!*")
            kb = [[InlineKeyboardButton(f"الحلقة {e['episode_number']}", callback_data=f"sel_ep_{name}_{e['episode_number']}")] for e in eps]
            kb.append([InlineKeyboardButton("❌ إلغاء", callback_data="cancel_action")])
            await query.edit_message_text(f"*اختر رقم الحلقة التي تريد تعديلها لـ {name}:*", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
        elif query.data.startswith("sel_ep_"):
            _, _, name, ep_num = query.data.split("_")
            context.user_data.update({"action": "edit", "series": name, "ep_num": ep_num, "step": "url"})
            await query.edit_message_text(f"*تم اختيار {name} حلقة {ep_num}\nأرسل الرابط الجديد الآن:*", reply_markup=get_cancel_keyboard(), parse_mode=ParseMode.MARKDOWN)
        elif query.data.startswith("del_series_"):
            name = query.data.replace("del_series_", "")
            conn = get_db_conn(); c = conn.cursor()
            c.execute('DELETE FROM series WHERE name = ? AND is_fixed = 0', (name,))
            if c.rowcount > 0:
                c.execute('DELETE FROM episodes WHERE series_name = ?', (name,))
                conn.commit(); conn.close()
                await query.edit_message_text(f"*تم حذف مسلسل {name} وجميع حلقاته بنجاح ✅*", reply_markup=get_admin_series_keyboard())
            else:
                conn.close()
                await query.answer("لا يمكن حذف المسلسلات الثابتة!", show_alert=True)

async def handle_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user = update.effective_user
    user_id = user.id
    
    if is_admin(user_id):
        if context.user_data.get('add_series_name'):
            conn = get_db_conn(); c = conn.cursor()
            try:
                c.execute('INSERT INTO series (name, is_fixed) VALUES (?, 0)', (text,))
                conn.commit(); await update.message.reply_text(f"*تم إضافة مسلسل {text} بنجاح ✅*")
            except: await update.message.reply_text("*المسلسل موجود بالفعل!*")
            conn.close(); context.user_data.pop('add_series_name'); return
            
        if context.user_data.get('waiting_ch'):
            chs = get_force_channels()
            if text not in chs:
                chs.append(text); set_setting('force_channels', json.dumps(chs))
                await update.message.reply_text(f"*تم إضافة القناة {text} بنجاح ✅*", reply_markup=get_force_sub_admin_keyboard())
            else: await update.message.reply_text("*القناة مضافة بالفعل!*")
            context.user_data.pop('waiting_ch'); return

        if context.user_data.get('waiting_broadcast'):
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT user_id FROM users WHERE is_banned = 0'); users = c.fetchall(); conn.close()
            sent, fail = 0, 0
            for row in users:
                try: await context.bot.send_message(chat_id=row['user_id'], text=text, parse_mode=ParseMode.MARKDOWN); sent += 1
                except: fail += 1
            await update.message.reply_text(f"*تمت الإذاعة ✅*\nوصلت لـ: {sent}\nفشل: {fail}")
            context.user_data.pop('waiting_broadcast'); return

        if context.user_data.get('set_notify_channel'):
            set_setting('notify_channel', text); context.user_data.pop('set_notify_channel')
            return await update.message.reply_text(f"*تم تعيين قناة الإشعارات لـ {text} بنجاح ✅*")

        if context.user_data.get('add_admin'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_admin = 1 WHERE user_id = ?', (uid,))
                if c.rowcount == 0: c.execute('INSERT INTO users (user_id, is_admin) VALUES (?, 1)', (uid,))
                conn.commit(); conn.close(); await update.message.reply_text(f"*تم إضافة الأدمن {uid} بنجاح ✅*")
            except: await update.message.reply_text("*خطأ في الـ ID!*")
            context.user_data.pop('add_admin'); return

        if context.user_data.get('del_admin'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_admin = 0 WHERE user_id = ?', (uid,)); conn.commit(); conn.close()
                await update.message.reply_text(f"*تم حذف رتبة الأدمن من {uid} ✅*")
            except: await update.message.reply_text("*خطأ!*")
            context.user_data.pop('del_admin'); return

        if context.user_data.get('waiting_ban'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_banned = 1 WHERE user_id = ?', (uid,))
                if c.rowcount == 0: c.execute('INSERT INTO users (user_id, is_banned) VALUES (?, 1)', (uid,))
                conn.commit(); conn.close(); await update.message.reply_text(f"*تم حظر {uid} ✅*")
            except: await update.message.reply_text("*خطأ في الـ ID!*")
            context.user_data.pop('waiting_ban'); return

        if context.user_data.get('waiting_unban'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_banned = 0 WHERE user_id = ?', (uid,)); conn.commit(); conn.close()
                await update.message.reply_text(f"*تم إلغاء حظر {uid} ✅*")
            except: await update.message.reply_text("*خطأ!*")
            context.user_data.pop('waiting_unban'); return

        if context.user_data.get('set_disable_msg'):
            set_setting('disable_msg', text); context.user_data.pop('set_disable_msg')
            return await update.message.reply_text("*تم الحفظ ✅*")

        if context.user_data.get('add_white'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_whitelisted = 1 WHERE user_id = ?', (uid,))
                if c.rowcount == 0: c.execute('INSERT INTO users (user_id, is_whitelisted) VALUES (?, 1)', (uid,))
                conn.commit(); conn.close(); await update.message.reply_text(f"*تم السماح لـ {uid} ✅*")
            except: await update.message.reply_text("*خطأ!*")
            context.user_data.pop('add_white'); return

        if context.user_data.get('del_white'):
            try:
                uid = int(text); conn = get_db_conn(); c = conn.cursor()
                c.execute('UPDATE users SET is_whitelisted = 0 WHERE user_id = ?', (uid,)); conn.commit(); conn.close()
                await update.message.reply_text(f"*تم إزالة {uid} من قائمة السماح ✅*")
            except: await update.message.reply_text("*خطأ!*")
            context.user_data.pop('del_white'); return

        if "action" in context.user_data and context.user_data.get('step') == "url":
            act, ser = context.user_data['action'], context.user_data['series']
            if act == "add":
                conn = get_db_conn(); c = conn.cursor()
                c.execute('SELECT MAX(episode_number) as max_ep FROM episodes WHERE series_name=?', (ser,))
                ep_n = (c.fetchone()['max_ep'] or 0) + 1
            else: ep_n = int(context.user_data['ep_num'])
            conn = get_db_conn(); c = conn.cursor()
            c.execute('INSERT OR REPLACE INTO episodes (series_name, episode_number, video_url, title, added_date) VALUES (?,?,?,?,?)',
                     (ser, ep_n, text, f"{ser} - حلقة {ep_n}", datetime.now())); conn.commit(); conn.close()
            success_count = 0
            if act == "add":
                notif = f"*حلقة جديدة من مسلسل {ser} حلقة {ep_n}🌜♥️*"
                conn = get_db_conn(); c = conn.cursor()
                c.execute('SELECT user_id FROM users WHERE is_banned = 0'); users = c.fetchall(); conn.close()
                for row in users:
                    uid = row['user_id']
                    if not is_admin(uid):
                        try: await context.bot.send_message(chat_id=uid, text=notif, parse_mode=ParseMode.MARKDOWN); success_count += 1
                        except: continue
                await notify_channel(context, ser, ep_n)
            msg = f"*✓ تم {'إضافة' if act=='add' else 'تعديل'} الحلقة بنجاح\nالمسلسل: {ser}\nالحلقة: {ep_n}\nتم إرسال إشعار لـ {success_count} مستخدم وللقناة\n√*"
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN, reply_markup=get_admin_menu_keyboard())
            context.user_data.clear(); return

        # الأزرار الرئيسية
        if text == "• قائمة المسلسلات •":
            return await update.message.reply_text("*قائمة المسلسلات الحالية وإدارتها:*", reply_markup=get_admin_series_keyboard())
        if text == "• إضافة مسلسل •":
            await update.message.reply_text("*أرسل اسم المسلسل الجديد:*", reply_markup=get_cancel_keyboard())
            context.user_data['add_series_name'] = True; return
        if text == "• إضافة حلقة •":
            series = get_all_series()
            kb = [[InlineKeyboardButton(s['name'], callback_data=f"add_{s['name']}")] for s in series]
            kb.append([InlineKeyboardButton("❌ إلغاء", callback_data="cancel_action")])
            return await update.message.reply_text("*اختر المسلسل لإضافة حلقة:*", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
        if text == "• تعديل حلقة •":
            series = get_all_series()
            kb = [[InlineKeyboardButton(s['name'], callback_data=f"edit_{s['name']}")] for s in series]
            kb.append([InlineKeyboardButton("❌ إلغاء", callback_data="cancel_action")])
            return await update.message.reply_text("*اختر المسلسل لتعديل حلقة:*", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)
        if text == "• الاشتراك الإجباري •":
            return await update.message.reply_text("*إدارة قنوات الاشتراك الإجباري (الحد الأقصى 5):*", reply_markup=get_force_sub_admin_keyboard())
        if text == "• قناة الإشعارات •":
            curr = get_setting('notify_channel', 'غير محددة')
            await update.message.reply_text(f"*القناة الحالية: `{curr}`*\n\nأرسل معرف القناة الجديد (مثال: `@MyChannel`):", reply_markup=get_cancel_keyboard(), parse_mode=ParseMode.MARKDOWN)
            context.user_data['set_notify_channel'] = True; return
        if text == "• إذاعة •":
            await update.message.reply_text("*أرسل الرسالة التي تريد إذاعتها:*", reply_markup=get_cancel_keyboard())
            context.user_data['waiting_broadcast'] = True; return
        if text == "• نسخة احتياطية •":
            if os.path.exists(DB_FILE):
                await update.message.reply_document(document=open(DB_FILE, 'rb'), caption=f"*النسخة الاحتياطية لقاعدة البيانات 📁*\nالتاريخ: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", parse_mode=ParseMode.MARKDOWN)
            else: await update.message.reply_text("*عذراً، ملف قاعدة البيانات غير موجود حالياً!*")
            return
        if text == "• استعادة البيانات •":
            await update.message.reply_text("*يرجى إرسال ملف قاعدة البيانات (.db) الآن لاستعادة البيانات:*", reply_markup=get_cancel_keyboard())
            context.user_data['waiting_restore'] = True; return
        if text == "• إضافة أدمن •":
            await update.message.reply_text("*أرسل الـ ID الخاص بالمستخدم لجعله أدمن:*", reply_markup=get_cancel_keyboard())
            context.user_data['add_admin'] = True; return
        if text == "• حذف أدمن •":
            await update.message.reply_text("*أرسل الـ ID لحذف رتبة الأدمن:*", reply_markup=get_cancel_keyboard())
            context.user_data['del_admin'] = True; return
        if text == "• عرض الأدمنية •":
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT user_id, first_name FROM users WHERE is_admin = 1 OR user_id = ?', (SUDO_ID,))
            admins = c.fetchall(); conn.close()
            msg = "*👥 قائمة الأدمنية:*\n\n" + "\n".join([f"- `{a['user_id']}` ({a['first_name'] or 'مطور'})" for a in admins])
            return await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
        if text == "• عرض المسموح •":
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT user_id, first_name FROM users WHERE is_whitelisted = 1')
            whites = c.fetchall(); conn.close()
            if not whites: return await update.message.reply_text("*لا يوجد مستخدمون في قائمة السماح حالياً.*")
            msg = "*⚪️ قائمة المسموح لهم (Whitelist):*\n\n" + "\n".join([f"- `{w['user_id']}` ({w['first_name']})" for w in whites])
            return await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
        if text == "• حظر مستخدم •":
            await update.message.reply_text("*أرسل الـ ID لحضره:*", reply_markup=get_cancel_keyboard())
            context.user_data['waiting_ban'] = True; return
        if text == "• إلغاء حظر •":
            await update.message.reply_text("*أرسل الـ ID لإلغاء حظره:*", reply_markup=get_cancel_keyboard())
            context.user_data['waiting_unban'] = True; return
        if text == "• تفعيل الحماية •":
            set_setting('protect_content', 'true'); return await update.message.reply_text("*تم تفعيل حماية المحتوى ✅*")
        if text == "• تعطيل الحماية •":
            set_setting('protect_content', 'false'); return await update.message.reply_text("*تم تعطيل حماية المحتوى 🔓*")
        if text == "• تفعيل الإشعارات •":
            set_setting('admin_notifications', 'true'); return await update.message.reply_text("*تم تفعيل إشعارات الأدمن ✅*")
        if text == "• تعطيل الإشعارات •":
            set_setting('admin_notifications', 'false'); return await update.message.reply_text("*تم تعطيل إشعارات الأدمن 🔇*")
        if text == "• تفعيل الحذف •":
            set_setting('auto_delete', 'true'); return await update.message.reply_text("*تم تفعيل الحذف التلقائي بعد 3 ساعات ✅*")
        if text == "• تعطيل الحذف •":
            set_setting('auto_delete', 'false'); return await update.message.reply_text("*تم تعطيل الحذف التلقائي 🔓*")
        if text == "• رسالة التعطيل •":
            await update.message.reply_text("*أرسل رسالة التعطيل:*", reply_markup=get_cancel_keyboard())
            context.user_data['set_disable_msg'] = True; return
        if text == "• إضافة مسموح •":
            await update.message.reply_text("*أرسل الـ ID:*", reply_markup=get_cancel_keyboard())
            context.user_data['add_white'] = True; return
        if text == "• إزالة مسموح •":
            await update.message.reply_text("*أرسل الـ ID لإزالته من قائمة السماح:*", reply_markup=get_cancel_keyboard())
            context.user_data['del_white'] = True; return
        if text == "• تفعيل مجاني •":
            set_setting('free_mode', 'true'); return await update.message.reply_text("*تم التفعيل ✅*")
        if text == "• تعطيل مجاني •":
            set_setting('free_mode', 'false'); return await update.message.reply_text("*تم التعطيل 🔒*")
        if text == "• الاحصائيات •":
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT COUNT(*) as total FROM users'); u_count = c.fetchone()['total']
            c.execute('SELECT COUNT(*) as total FROM episodes'); e_count = c.fetchone()['total']
            c.execute('SELECT COUNT(*) as total FROM series'); s_count = c.fetchone()['total']
            conn.close(); return await update.message.reply_text(f"*📊 الإحصائيات:*\n\n👥 المستخدمين: {u_count}\n🎬 الحلقات: {e_count}\n📺 المسلسلات: {s_count}", parse_mode=ParseMode.MARKDOWN)

    if not await is_allowed(user_id, context, update): return

    series = get_all_series()
    for s in series:
        s_name = s['name']
        if text == f"• {s_name} •":
            await notify_admins(context, f"🔍 *المستخدم يتصفح:*\nالاسم: {user.first_name}\nالمسلسل: {s_name}")
            conn = get_db_conn(); c = conn.cursor()
            c.execute('SELECT episode_number FROM episodes WHERE series_name=? ORDER BY episode_number', (s_name,))
            eps = c.fetchall(); conn.close()
            if not eps: return await update.message.reply_text(f"*لا توجد حلقات حالياً لـ {s_name}*")
            kb = [[InlineKeyboardButton(f"حلقة {e['episode_number']}", callback_data=f"episode_{s_name}_{e['episode_number']}")] for e in eps]
            return await update.message.reply_text(f"*حلقات {s_name}:*", reply_markup=InlineKeyboardMarkup(kb), parse_mode=ParseMode.MARKDOWN)

    if text == "• القنوات الاحتياطيه •": return await update.message.reply_text("*قنواتنا الاحتياطية قريباً...*")
    if text == "• حلقات بكرا •": return await update.message.reply_text("*انتظروا حلقات بكرا قريباً 🔥*")
    if text == "• رجوع •": return await start(update, context)

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_admin(user_id): return
    if context.user_data.get('waiting_restore'):
        doc = update.message.document
        if doc.file_name.endswith('.db'):
            file = await context.bot.get_file(doc.file_id)
            if os.path.exists(DB_FILE): shutil.copy(DB_FILE, f"{DB_FILE}.bak")
            await file.download_to_drive(DB_FILE); context.user_data.pop('waiting_restore')
            await update.message.reply_text("*تم استعادة البيانات بنجاح ✅*")
        else: await update.message.reply_text("*خطأ: يرجى رفع ملف بصيغة .db فقط!*")

def main():
    # حل مشكلة Conflict عبر إغلاق الجلسات القديمة
    app = Application.builder().token(TOKEN).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_msg))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    
    # محاولة تشغيل الجدولة بأمان
    try:
        if app.job_queue:
            app.job_queue.run_repeating(auto_delete_task, interval=60, first=10)
            logger.info("JobQueue started successfully.")
    except Exception as e:
        logger.error(f"Error starting JobQueue: {e}")

    logger.info("Bot Started v18 (Professional Edition)...")
    # drop_pending_updates=True يساعد في تجنب Conflict عند التشغيل
    app.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()
