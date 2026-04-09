"""
Gift Shop Bot — АВТОМАТИЧЕСКАЯ отправка подарков
Оплата: CryptoBot → автоотправка через Telethon
Админ получает ТОЛЬКО уведомление (без кнопок)
"""

import asyncio
import logging
import sys
import time
import uuid
import aiohttp
from typing import Dict, Any, Optional

from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from telethon import TelegramClient
from telethon.tl.types import InputPeerSelf, InputPeerUser, InputInvoiceStarGift
from telethon.tl.functions.payments import GetStarsStatusRequest, GetPaymentFormRequest, SendStarsFormRequest

# ─────────────────── CONFIG ───────────────────
BOT_TOKEN   = "8674687974:AAFwDICxo3y4ckcE3XoI6kYPbQXcWyoCMsk"
ADMIN_ID    = 8505294108          # твой Telegram ID
CRYPTOBOT_KEY = "564860:AAqbWsyLUKBRTL2Rj9Nymi4QrYGqfD4jRtT"
SUPPORT_URL = "https://t.me/remottag"

# Telethon конфиг (аккаунт который будет отправлять подарки)
TELEGRAM_API_ID = 39993916
TELEGRAM_API_HASH = "57609a335a397874ce714cacb608de38"
TELEGRAM_SESSION = "amingifts"  # файл сессии

# ─────────────────── GIFTS ────────────────────
# ОБЪЕДИНЁННЫЙ список подарков из обоих кодов
GIFTS: Dict[str, Dict] = {
    "💓": {"gift_id": 5170145012310081615, "value": 15,  "name": ""},
    "🧸": {"gift_id": 5170233102089322756, "value": 15,  "name": ""},
    "🎁": {"gift_id": 5170250947678437525, "value": 25,  "name": ""},
    "🌹": {"gift_id": 5168103777563050263, "value": 25,  "name": ""},
    "🎂": {"gift_id": 5170144170496491616, "value": 50,  "name": ""},
    "💐": {"gift_id": 5170314324215857265, "value": 50,  "name": ""},
    "🍾": {"gift_id": 6028601630662853006, "value": 50,  "name": ""},
    "🚀": {"gift_id": 5170564780938756245, "value": 100, "name": ""},
    "🏆": {"gift_id": 5168043875654172773, "value": 100, "name": ""},
    "💍": {"gift_id": 5170690322832818290, "value": 100, "name": ""},
    "💎": {"gift_id": 5170521118301225164, "value": 100, "name": ""},
}

# цена одной звезды в долларах
STAR_PRICE_USD = 0.017

# ─────────────────── STATES ───────────────────
class OrderFSM(StatesGroup):
    waiting_recipient = State()
    waiting_payment = State()

class StarOrderFSM(StatesGroup):
    waiting_amount = State()
    waiting_recipient = State()
    waiting_payment = State()

class AuthFSM(StatesGroup):
    waiting_phone = State()
    waiting_code = State()
    waiting_2fa = State()

# ─────────────────── STORAGE ──────────────────
orders: Dict[str, Dict] = {}
star_orders: Dict[str, Dict] = {}

# ─────────────────── SESSION STATE ────────────
session_info = {
    "authorized": False,
    "stars": 0,
    "username": None,
    "first_name": None,
    "last_checked": 0,
    "phone_code_hash": None,
}
admin_panel_msg: Dict[int, int] = {}   # chat_id → message_id для live-обновления

# ─────────────────── TELEGRAM CLIENT ──────────
telegram_client: Optional[TelegramClient] = None

def make_client() -> TelegramClient:
    return TelegramClient(
        session=TELEGRAM_SESSION,
        api_id=TELEGRAM_API_ID,
        api_hash=TELEGRAM_API_HASH,
        device_model="iPhone 15 Pro",
        system_version="iOS 17.0",
        app_version="10.0.0",
        lang_code="en",
        system_lang_code="en-US"
    )

async def init_telegram_client():
    """Инициализация Telethon клиента"""
    global telegram_client
    telegram_client = make_client()
    await telegram_client.connect()
    if not await telegram_client.is_user_authorized():
        logging.warning("Telethon не авторизован")
        session_info["authorized"] = False
        return False
    me = await telegram_client.get_me()
    session_info["authorized"] = True
    session_info["username"] = me.username
    session_info["first_name"] = me.first_name
    logging.info(f"Telethon авторизован: {me.first_name} (@{me.username})")
    return True

async def get_stars_balance() -> int:
    global telegram_client
    try:
        if telegram_client is None or not await telegram_client.is_user_authorized():
            return 0
        stars_result = await telegram_client(GetStarsStatusRequest(peer=InputPeerSelf()))
        balance = getattr(stars_result, "balance", None)
        return balance.amount if balance and hasattr(balance, "amount") else 0
    except Exception as e:
        logging.error(f"get_stars_balance: {e}")
        return 0

async def session_monitor_loop(bot):
    """Каждую секунду обновляет session_info и уведомляет если мало звёзд"""
    low_stars_notified = False
    while True:
        try:
            if telegram_client and await telegram_client.is_user_authorized():
                stars = await get_stars_balance()
                session_info["authorized"] = True
                session_info["stars"] = stars
                session_info["last_checked"] = time.time()
                if stars < 10 and not low_stars_notified:
                    low_stars_notified = True
                    try:
                        await bot.send_message(
                            ADMIN_ID,
                            f"⚠️ <b>Мало звёзд на аккаунте!</b>\n\n"
                            f"Баланс: <b>{stars} ⭐</b>\n"
                            f"Пополни аккаунт <b>@{session_info.get('username','?')}</b>!",
                            parse_mode="HTML"
                        )
                    except Exception:
                        pass
                elif stars >= 10:
                    low_stars_notified = False
            else:
                session_info["authorized"] = False
                session_info["stars"] = 0
                session_info["last_checked"] = time.time()
        except Exception as e:
            logging.error(f"session_monitor_loop: {e}")
        await asyncio.sleep(1)

async def send_gift_via_telethon(recipient_username: str, gift_emoji: str) -> bool:
    """Отправить Star Gift через Telethon"""
    global telegram_client
    
    if telegram_client is None:
        logging.error("Telegram клиент не инициализирован")
        return False
    
    if gift_emoji not in GIFTS:
        logging.error(f"Подарок {gift_emoji} не найден")
        return False
    
    gift_info = GIFTS[gift_emoji]
    gift_id = gift_info["gift_id"]
    gift_name = gift_info["name"]
    
    try:
        # Проверяем баланс звёзд
        stars_result = await telegram_client(GetStarsStatusRequest(peer=InputPeerSelf()))
        balance = getattr(stars_result, "balance", None)
        current_stars = balance.amount if balance and hasattr(balance, 'amount') else 0
        
        if current_stars < gift_info["value"]:
            logging.error(f"Недостаточно звёзд. Нужно: {gift_info['value']}, есть: {current_stars}")
            return False
        
        # Получаем пользователя по username
        recipient = await telegram_client.get_entity(recipient_username)
        recipient_input = InputPeerUser(user_id=recipient.id, access_hash=recipient.access_hash)
        
        # Создаём инвойс
        invoice = InputInvoiceStarGift(
            peer=recipient_input,
            gift_id=gift_id
        )
        
        # Получаем форму оплаты
        payment_form = await telegram_client(GetPaymentFormRequest(invoice=invoice))
        
        # Отправляем подарок
        await telegram_client(SendStarsFormRequest(
            form_id=payment_form.form_id,
            invoice=invoice
        ))
        
        logging.info(f"✅ Подарок {gift_emoji} {gift_name} отправлен на {recipient_username}")
        return True
        
    except Exception as e:
        logging.error(f"Ошибка отправки подарка: {e}")
        return False

# ─────────────────── CRYPTOBOT ────────────────
class CryptoBot:
    BASE = "https://pay.crypt.bot/api"

    def __init__(self, api_key: str):
        self.api_key = api_key
        self._cache: Optional[list] = None
        self._cache_ts = 0

    def _headers(self):
        return {"Crypto-Pay-API-Token": self.api_key, "Content-Type": "application/json"}

    async def _get_rates(self) -> Optional[list]:
        if self._cache and time.time() - self._cache_ts < 300:
            return self._cache
        async with aiohttp.ClientSession() as s:
            async with s.get(f"{self.BASE}/getExchangeRates", headers=self._headers()) as r:
                if r.status == 200:
                    d = await r.json()
                    if d.get("ok"):
                        self._cache = [x for x in d["result"] if x.get("is_valid")]
                        self._cache_ts = time.time()
                        return self._cache
        return None

    async def create_invoice(self, usd_amount: float, description: str, asset: str = "USDT") -> Dict[str, Any]:
        crypto_amount = round(usd_amount, 2)
        payload = f"gift_{uuid.uuid4().hex[:12]}"
        data = {"asset": asset, "amount": str(crypto_amount), "description": description, "payload": payload}
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{self.BASE}/createInvoice", headers=self._headers(), json=data) as r:
                if r.status == 200:
                    d = await r.json()
                    if d.get("ok"):
                        inv = d["result"]
                        return {
                            "success": True,
                            "invoice_id": str(inv["invoice_id"]),
                            "payload": payload,
                            "pay_url": inv["pay_url"],
                            "crypto_amount": crypto_amount,
                            "asset": asset,
                        }
        return {"success": False, "error": "Ошибка CryptoBot API"}

    async def check_paid(self, invoice_id: str) -> bool:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"{self.BASE}/getInvoices",
                headers=self._headers(),
                params={"invoice_ids": invoice_id}
            ) as r:
                if r.status == 200:
                    d = await r.json()
                    if d.get("ok"):
                        items = d["result"].get("items", [])
                        if items and items[0].get("status") == "paid":
                            return True
        return False

crypto = CryptoBot(CRYPTOBOT_KEY)

# ─────────────────── KEYBOARDS ────────────────

def kb_main(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="⭐ Звёзды", callback_data="star_shop")],
        [InlineKeyboardButton(text="🎁 Подарки", callback_data="shop")],
        [
            InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
            InlineKeyboardButton(text="🆘 Поддержка", url=SUPPORT_URL),
        ],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="⚙️ Админ панель", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_gifts() -> InlineKeyboardMarkup:
    rows = []
    items = list(GIFTS.items())
    for i in range(0, len(items), 2):
        row = []
        for emoji, info in items[i:i+2]:
            price = round(info["value"] * STAR_PRICE_USD, 3)
            row.append(InlineKeyboardButton(
                text=f"{emoji} {info['name']} — {info['value']}⭐ (${price})",
                callback_data=f"gift:{emoji}"
            ))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_cancel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="main_menu")]
    ])

# Пресеты звёзд для магазина звёзд
STAR_PRESETS = [50, 100, 150, 250, 500, 1000, 2500, 5000, 10000]

def kb_star_shop() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(STAR_PRESETS), 3):
        row = []
        for amount in STAR_PRESETS[i:i+3]:
            price = round(amount * STAR_PRICE_USD, 2)
            row.append(InlineKeyboardButton(
                text=f"{amount}⭐ — ${price}",
                callback_data=f"star_buy:{amount}"
            ))
        rows.append(row)
    rows.append([InlineKeyboardButton(text="✏️ Своё количество", callback_data="star_custom")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_payment(pay_url: str, invoice_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Оплатить", url=pay_url)],
        [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"check:{invoice_id}")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cancel_order:{invoice_id}")],
    ])


# ─────────────────── ROUTER ───────────────────
router = Router()


# ── /start ──
@router.message(Command("start"))
async def cmd_start(message: types.Message):
    await message.answer(
    "👋 <b>Добро пожаловать в наш магазин!</b>\n\n"
    "<blockquote>В нашем боте вы сможете купить различные товары по очень приятным ценам</blockquote>",
    reply_markup=kb_main(message.from_user.id)
)


# ── главное меню (callback) ──
@router.callback_query(F.data == "main_menu")
async def cb_main_menu(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "👋 <b>Добро пожаловать в наш магазин!</b>\n\n"
        "<blockquote>В нашем боте вы сможете купить различные товары по очень приятным ценам</blockquote>",
        reply_markup=kb_main(call.from_user.id)
    )


@router.callback_query(F.data == "profile")
async def cb_profile(call: types.CallbackQuery):
    u = call.from_user
    text = (
        f"👤 <b>Твой профиль</b>\n\n"
        f"🆔 ID: <code>{u.id}</code>\n"
        f"👋 Имя: <b>{u.full_name}</b>\n"
        f"🔗 Username: @{u.username or '—'}\n\n"
        )
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")]
    ]))


@router.callback_query(F.data == "star_shop")
async def cb_star_shop(call: types.CallbackQuery):
    await call.message.edit_text(
        "⭐ <b>Магазин звёзд</b>\n\n"
        f"Курс: <b>1 звезда = ${STAR_PRICE_USD}</b>\n"
        "Минимум: <b>50 ⭐</b> | Максимум: <b>10 000 ⭐</b>\n\n"
        "Выбери количество или введи своё:",
        reply_markup=kb_star_shop()
    )

@router.callback_query(F.data == "star_custom")
async def cb_star_custom(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(StarOrderFSM.waiting_amount)
    await call.message.edit_text(
        "✏️ <b>Введи количество звёзд</b>\n\n"
        "От <b>50</b> до <b>10 000</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="star_shop")]
        ])
    )

@router.message(StarOrderFSM.waiting_amount)
async def msg_star_amount(message: types.Message, state: FSMContext):
    try:
        amount = int(message.text.strip())
    except ValueError:
        await message.answer("❌ Введи число, например: <b>500</b>")
        return
    if amount < 50 or amount > 10000:
        await message.answer("❌ От <b>50</b> до <b>10 000</b> звёзд.")
        return
    await _ask_star_recipient(message, state, amount)

@router.callback_query(F.data.startswith("star_buy:"))
async def cb_star_buy(call: types.CallbackQuery, state: FSMContext):
    amount = int(call.data.split(":")[1])
    await state.set_state(StarOrderFSM.waiting_recipient)
    await state.update_data(star_amount=amount)
    price = round(amount * STAR_PRICE_USD, 2)
    await call.message.edit_text(
        f"⭐ <b>{amount} звёзд</b> — <b>${price}</b>\n\n"
        f"Введи <b>username</b> получателя (например @username):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="star_shop")]
        ])
    )

async def _ask_star_recipient(message: types.Message, state: FSMContext, amount: int):
    await state.set_state(StarOrderFSM.waiting_recipient)
    await state.update_data(star_amount=amount)
    price = round(amount * STAR_PRICE_USD, 2)
    await message.answer(
        f"⭐ <b>{amount} звёзд</b> — <b>${price}</b>\n\n"
        f"Введи <b>username</b> получателя (например @username):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="star_shop")]
        ])
    )

@router.message(StarOrderFSM.waiting_recipient)
async def msg_star_recipient(message: types.Message, state: FSMContext):
    recipient = message.text.strip()
    if not recipient.startswith("@"):
        recipient = "@" + recipient

    data = await state.get_data()
    amount = data["star_amount"]
    price_usd = round(amount * STAR_PRICE_USD, 2)

    desc = f"Покупка {amount}⭐ для {recipient}"
    result = await crypto.create_invoice(price_usd, desc)

    if not result["success"]:
        await message.answer(f"⚠️ Ошибка: {result.get('error')}", reply_markup=kb_main(message.from_user.id))
        await state.clear()
        return

    invoice_id = result["invoice_id"]
    star_orders[invoice_id] = {
        "user_id": message.from_user.id,
        "username": message.from_user.username or str(message.from_user.id),
        "recipient": recipient,
        "amount": amount,
        "price_usd": price_usd,
        "crypto": f"{result['crypto_amount']} {result['asset']}",
        "status": "pending",
    }

    await state.update_data(invoice_id=invoice_id)
    await state.set_state(StarOrderFSM.waiting_payment)

    await message.answer(
        f"🧾 <b>Счёт создан</b>\n\n"
        f"⭐ Звёзд: <b>{amount}</b>\n"
        f"📤 Получатель: <b>{recipient}</b>\n"
        f"💰 Сумма: <b>${price_usd}</b> → <b>{result['crypto_amount']} {result['asset']}</b>\n\n"
        f"Оплати по кнопке ниже, затем нажми «✅ Я оплатил»:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Оплатить", url=result["pay_url"])],
            [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"star_check:{invoice_id}")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data=f"star_cancel:{invoice_id}")],
        ])
    )

@router.callback_query(F.data.startswith("star_check:"))
async def cb_star_check(call: types.CallbackQuery, state: FSMContext, bot: Bot):
    invoice_id = call.data.split(":")[1]
    order = star_orders.get(invoice_id)

    if not order or order["user_id"] != call.from_user.id:
        await call.answer("Заказ не найден", show_alert=True)
        return
    if order["status"] != "pending":
        await call.answer("Заказ уже обработан", show_alert=True)
        return

    paid = await crypto.check_paid(invoice_id)
    if not paid:
        await call.answer("❌ Оплата не найдена. Попробуй ещё раз.", show_alert=True)
        return

    order["status"] = "paid"
    await state.clear()

    await call.message.edit_text(
        f"✅ <b>Оплата получена!</b>\n\n"
        f"⭐ <b>{order['amount']} звёзд</b> для {order['recipient']}\n\n"
        f"Звёзды будут отправлены в ближайшее время. 🚀",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")]
        ])
    )

    admin_log = (
        f"⭐ <b>НОВЫЙ ЗАКАЗ — ЗВЁЗДЫ</b>\n\n"
        f"👤 Покупатель: @{order['username']} (ID: <code>{order['user_id']}</code>)\n"
        f"⭐ Кол-во: <b>{order['amount']}</b>\n"
        f"📤 Получатель: <b>{order['recipient']}</b>\n"
        f"💰 Сумма: <b>${order['price_usd']}</b> ({order['crypto']})\n"
        f"🆔 Invoice: <code>{invoice_id}</code>\n"
        f"✅ Статус: <b>ОПЛАЧЕНО — нужна ручная отправка</b>"
    )
    try:
        await bot.send_message(chat_id=ADMIN_ID, text=admin_log, parse_mode=ParseMode.HTML)
    except Exception as e:
        logging.error(f"Лог звёзд не отправлен: {e}")

@router.callback_query(F.data.startswith("star_cancel:"))
async def cb_star_cancel(call: types.CallbackQuery, state: FSMContext):
    invoice_id = call.data.split(":")[1]
    order = star_orders.get(invoice_id)
    if order and order["user_id"] == call.from_user.id:
        order["status"] = "cancelled"
    await state.clear()
    await call.message.edit_text("❌ Заказ отменён.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")]
    ]))


@router.callback_query(F.data == "shop")
async def cb_shop(call: types.CallbackQuery):
    await call.message.edit_text(
        "🎁 <b>Выберите подарок:</b>\n\n"
        "После оплаты подарок уйдёт автоматически!",
        reply_markup=kb_gifts()
    )


@router.callback_query(F.data.startswith("gift:"))
async def cb_gift_select(call: types.CallbackQuery, state: FSMContext):
    emoji = call.data.split(":")[1]
    gift = GIFTS.get(emoji)
    if not gift:
        await call.answer("Подарок не найден", show_alert=True)
        return

    price = round(gift["value"] * STAR_PRICE_USD, 3)
    await state.update_data(gift_emoji=emoji)
    await state.set_state(OrderFSM.waiting_recipient)

    await call.message.edit_text(
        f"🎁 <b>{emoji} {gift['name']}</b>\n"
        f"Цена: <b>{gift['value']}⭐ = ${price}</b>\n\n"
        f"Введи <b>username</b> получателя (например @username):",
        reply_markup=kb_cancel()
    )


@router.message(OrderFSM.waiting_recipient)
async def msg_recipient(message: types.Message, state: FSMContext, bot: Bot):
    recipient = message.text.strip()
    if not recipient.startswith("@"):
        recipient = "@" + recipient

    data = await state.get_data()
    emoji = data["gift_emoji"]
    gift = GIFTS[emoji]
    price_usd = round(gift["value"] * STAR_PRICE_USD, 3)

    desc = f"Подарок {emoji} {gift['name']} для {recipient}"
    result = await crypto.create_invoice(price_usd, desc)

    if not result["success"]:
        await message.answer(f"⚠️ Ошибка: {result.get('error')}", reply_markup=kb_main(message.from_user.id))
        await state.clear()
        return

    invoice_id = result["invoice_id"]
    orders[invoice_id] = {
        "user_id": message.from_user.id,
        "username": message.from_user.username or str(message.from_user.id),
        "gift_emoji": emoji,
        "gift_name": gift["name"],
        "gift_id": gift["gift_id"],
        "recipient": recipient,
        "price_usd": price_usd,
        "stars": gift["value"],
        "crypto": f"{result['crypto_amount']} {result['asset']}",
        "paid": False,
        "status": "pending",
    }

    await state.update_data(invoice_id=invoice_id)
    await state.set_state(OrderFSM.waiting_payment)

    await message.answer(
        f"🧾 <b>Счёт создан</b>\n\n"
        f"Подарок: {emoji} <b>{gift['name']}</b>\n"
        f"Получатель: <b>{recipient}</b>\n"
        f"Сумма: <b>{gift['value']}⭐ = ${price_usd}</b> → <b>{result['crypto_amount']} {result['asset']}</b>\n\n"
        f"Оплати по кнопке ниже, затем нажми «✅ Я оплатил»:",
        reply_markup=kb_payment(result["pay_url"], invoice_id)
    )


@router.callback_query(F.data.startswith("check:"))
async def cb_check_payment(call: types.CallbackQuery, state: FSMContext, bot: Bot):
    invoice_id = call.data.split(":")[1]
    order = orders.get(invoice_id)

    if not order or order["user_id"] != call.from_user.id:
        await call.answer("Заказ не найден", show_alert=True)
        return

    if order["status"] != "pending":
        await call.answer("Заказ уже обработан", show_alert=True)
        return

    paid = await crypto.check_paid(invoice_id)
    if not paid:
        await call.answer("❌ Оплата не найдена. Попробуй ещё раз.", show_alert=True)
        return

    # ОПЛАЧЕНО! АВТОМАТИЧЕСКИ ОТПРАВЛЯЕМ ПОДАРОК
    await call.message.edit_text(
        f"✅ <b>Оплата подтверждена!</b>\n\n"
        f"🎁 Отправляю подарок {order['gift_emoji']} {order['gift_name']} на {order['recipient']}...\n"
        f"Это может занять несколько секунд."
    )

    # Отправляем подарок через Telethon
    send_success = await send_gift_via_telethon(order["recipient"], order["gift_emoji"])

    if send_success:
        order["status"] = "sent"
        await call.message.edit_text(
            f"✅ <b>Подарок отправлен!</b>\n\n"
            f"🎁 {order['gift_emoji']} <b>{order['gift_name']}</b>\n"
            f"📤 Получатель: {order['recipient']}\n\n"
            f"Спасибо за покупку! 💝",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")]
            ])
        )
    else:
        order["status"] = "failed"
        await call.message.edit_text(
            f"⚠️ <b>Ошибка отправки!</b>\n\n"
            f"Подарок не удалось отправить автоматически.\n"
            f"Обратитесь в поддержку: {SUPPORT_URL}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")]
            ])
        )

    await state.clear()

    # 📋 ОТПРАВЛЯЕМ АДМИНУ ТОЛЬКО ЛОГ (БЕЗ КНОПОК)
    admin_log = (
        f"📋 <b>ЛОГ ПРОДАЖИ</b>\n\n"
        f"👤 Покупатель: @{order['username']} (ID: <code>{order['user_id']}</code>)\n"
        f"🎁 Подарок: {order['gift_emoji']} <b>{order['gift_name']}</b>\n"
        f"📤 Получатель: {order['recipient']}\n"
        f"💰 Сумма: {order['stars']}⭐ (${order['price_usd']})\n"
        f"🆔 Invoice: <code>{invoice_id}</code>\n"
        f"✅ Статус: {'ОТПРАВЛЕНО АВТОМАТИЧЕСКИ' if send_success else '❌ПИЗДЕЦ'}"
    )
    try:
        await bot.send_message(chat_id=ADMIN_ID, text=admin_log, parse_mode=ParseMode.HTML)
    except Exception as e:
        logging.error(f"Не удалось отправить лог админу: {e}")


@router.callback_query(F.data.startswith("cancel_order:"))
async def cb_cancel_order(call: types.CallbackQuery, state: FSMContext):
    invoice_id = call.data.split(":")[1]
    order = orders.get(invoice_id)
    if order and order["user_id"] == call.from_user.id:
        order["status"] = "cancelled"
    await state.clear()
    await call.message.edit_text("❌ Заказ отменён.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")]
    ]))


def build_admin_text() -> str:
    auth = session_info["authorized"]
    stars = session_info["stars"]
    uname = session_info.get("username") or "?"
    fname = session_info.get("first_name") or "?"
    ts = session_info["last_checked"]
    checked = time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "—"

    total = len(orders)
    paid = sum(1 for o in orders.values() if o["status"] in ("paid", "sent"))
    sent = sum(1 for o in orders.values() if o["status"] == "sent")
    failed = sum(1 for o in orders.values() if o["status"] == "failed")

    stars_line = f"{'⚠️' if stars < 10 else '⭐'} Звёзды: <b>{stars}</b>" + (" — МАЛО!" if stars < 10 else "")

    if auth:
        sess_line = f"🟢 <b>Авторизован</b> | @{uname} ({fname})"
    else:
        sess_line = "🔴 <b>Не авторизован</b>"

    return (
        f"⚙️ <b>Админ панель</b>\n\n"
        f"🔑 Сессия: {sess_line}\n"
        f"{stars_line}\n"
        f"🕐 Обновлено: <code>{checked}</code>\n\n"
        f"📦 Всего заказов: <b>{total}</b>\n"
        f"💰 Оплачено: <b>{paid}</b>\n"
        f"✅ Отправлено: <b>{sent}</b>\n"
        f"⚠️ Ошибок: <b>{failed}</b>"
    )

def build_admin_kb(authorized: bool) -> InlineKeyboardMarkup:
    rows = []
    if not authorized:
        rows.append([InlineKeyboardButton(text="🔐 Авторизовать сессию", callback_data="auth_start")])
    rows.append([InlineKeyboardButton(text="🔄 Обновить", callback_data="admin_panel")])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.callback_query(F.data == "admin_panel")
async def cb_admin_panel(call: types.CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    await call.message.edit_text(
        build_admin_text(),
        reply_markup=build_admin_kb(session_info["authorized"])
    )

# ─────────────────── AUTH FLOW ────────────────
def kb_phone_digit(entered: str) -> InlineKeyboardMarkup:
    rows = []
    for row_digits in [["1","2","3"],["4","5","6"],["7","8","9"],["⌫","0","✅"]]:
        rows.append([InlineKeyboardButton(text=d, callback_data=f"ph:{d}") for d in row_digits])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def kb_code_digit(entered: str) -> InlineKeyboardMarkup:
    rows = []
    for row_digits in [["1","2","3"],["4","5","6"],["7","8","9"],["⌫","0","✅"]]:
        rows.append([InlineKeyboardButton(text=d, callback_data=f"cd:{d}") for d in row_digits])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.callback_query(F.data == "auth_start")
async def cb_auth_start(call: types.CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(AuthFSM.waiting_phone)
    await state.update_data(phone_entered="")
    await call.message.edit_text(
        "📱 <b>Введи номер телефона</b>\n\n"
        "Номер: <code>+</code>\n\n"
        "Используй кнопки ниже:",
        reply_markup=kb_phone_digit("")
    )

@router.callback_query(AuthFSM.waiting_phone, F.data.startswith("ph:"))
async def cb_phone_digit(call: types.CallbackQuery, state: FSMContext):
    d = call.data.split(":", 1)[1]
    data = await state.get_data()
    entered = data.get("phone_entered", "")

    if d == "⌫":
        entered = entered[:-1]
    elif d == "✅":
        if len(entered) < 7:
            await call.answer("Слишком короткий номер!", show_alert=True)
            return
        phone = "+" + entered
        await call.message.edit_text(f"📡 Отправляю код на <code>{phone}</code>...")
        global telegram_client
        try:
            if telegram_client is None:
                telegram_client = make_client()
            if not telegram_client.is_connected():
                await telegram_client.connect()
            result = await telegram_client.send_code_request(phone)
            session_info["phone_code_hash"] = result.phone_code_hash
            await state.update_data(phone=phone, code_entered="")
            await state.set_state(AuthFSM.waiting_code)
            await call.message.edit_text(
                f"✅ Код отправлен на <code>{phone}</code>\n\n"
                f"Код: <code>_____</code>\n\n"
                f"Введи код кнопками:",
                reply_markup=kb_code_digit("")
            )
        except Exception as e:
            await call.message.edit_text(
                f"❌ Ошибка: <code>{e}</code>",
                reply_markup=build_admin_kb(False)
            )
            await state.clear()
        return
    else:
        if len(entered) < 15:
            entered += d

    await state.update_data(phone_entered=entered)
    await call.message.edit_text(
        f"📱 <b>Введи номер телефона</b>\n\n"
        f"Номер: <code>+{entered}</code>\n\n"
        f"Используй кнопки ниже:",
        reply_markup=kb_phone_digit(entered)
    )

@router.callback_query(AuthFSM.waiting_code, F.data.startswith("cd:"))
async def cb_code_digit(call: types.CallbackQuery, state: FSMContext):
    d = call.data.split(":", 1)[1]
    data = await state.get_data()
    entered = data.get("code_entered", "")
    phone = data.get("phone", "")

    if d == "⌫":
        entered = entered[:-1]
    elif d == "✅" or len(entered) == 5:
        # если нажали ✅ или автовввод при 5 цифрах — пробуем войти
        if d != "⌫" and d != "✅":
            entered += d  # добавляем последнюю цифру перед автовходом
        if len(entered) < 5:
            await call.answer("Код из 5 цифр!", show_alert=True)
            return
        await call.message.edit_text(f"🔐 Проверяю код <code>{entered}</code>...")
        try:
            await telegram_client.sign_in(
                phone=phone,
                code=entered,
                phone_code_hash=session_info["phone_code_hash"]
            )
            me = await telegram_client.get_me()
            session_info["authorized"] = True
            session_info["username"] = me.username
            session_info["first_name"] = me.first_name
            await state.clear()
            await call.message.edit_text(
                f"✅ <b>Авторизован!</b>\n\n"
                f"Аккаунт: @{me.username} ({me.first_name})",
                reply_markup=build_admin_kb(True)
            )
        except Exception as e:
            err = str(e)
            if "SessionPasswordNeeded" in err or "Two-steps" in err.lower() or "password" in err.lower():
                await state.set_state(AuthFSM.waiting_2fa)
                await call.message.edit_text(
                    "🔒 <b>Требуется пароль 2FA</b>\n\n"
                    "Введи пароль текстом (он будет скрыт):"
                )
            else:
                await call.message.edit_text(
                    f"❌ Ошибка: <code>{err}</code>",
                    reply_markup=build_admin_kb(False)
                )
                await state.clear()
        return
    else:
        if len(entered) < 5:
            entered += d

    await state.update_data(code_entered=entered)
    display = entered + "_" * (5 - len(entered))

    # автовход если набралось 5 цифр
    if len(entered) == 5:
        await state.update_data(code_entered=entered)
        await call.message.edit_text(f"🔐 Проверяю код <code>{entered}</code>...")
        try:
            await telegram_client.sign_in(
                phone=phone,
                code=entered,
                phone_code_hash=session_info["phone_code_hash"]
            )
            me = await telegram_client.get_me()
            session_info["authorized"] = True
            session_info["username"] = me.username
            session_info["first_name"] = me.first_name
            await state.clear()
            await call.message.edit_text(
                f"✅ <b>Авторизован!</b>\n\nАккаунт: @{me.username} ({me.first_name})",
                reply_markup=build_admin_kb(True)
            )
        except Exception as e:
            err = str(e)
            if "SessionPasswordNeeded" in err or "password" in err.lower():
                await state.set_state(AuthFSM.waiting_2fa)
                await call.message.edit_text("🔒 <b>Требуется пароль 2FA</b>\n\nВведи пароль текстом:")
            else:
                await call.message.edit_text(f"❌ Ошибка: <code>{err}</code>", reply_markup=build_admin_kb(False))
                await state.clear()
        return

    await call.message.edit_text(
        f"🔑 <b>Введи код из SMS/Telegram</b>\n\n"
        f"Код: <code>{display}</code>\n\n"
        f"Введи кнопками (5 цифр — войдёт автоматически):",
        reply_markup=kb_code_digit(entered)
    )

@router.message(AuthFSM.waiting_2fa)
async def msg_2fa(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    password = message.text.strip()
    try:
        await message.delete()
    except Exception:
        pass
    try:
        await telegram_client.sign_in(password=password)
        me = await telegram_client.get_me()
        session_info["authorized"] = True
        session_info["username"] = me.username
        session_info["first_name"] = me.first_name
        await state.clear()
        await message.answer(
            f"✅ <b>Авторизован с 2FA!</b>\n\nАккаунт: @{me.username} ({me.first_name})",
            reply_markup=build_admin_kb(True)
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка 2FA: <code>{e}</code>\n\nПопробуй снова:", parse_mode="HTML")



# ─────────────────── MAIN ─────────────────────
async def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)

    # Инициализируем Telethon клиент
    telethon_ok = await init_telegram_client()
    if not telethon_ok:
        logging.warning("⚠️ Telethon не авторизован — авторизуй через админку бота.")

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    # Запускаем мониторинг сессии каждую секунду
    asyncio.create_task(session_monitor_loop(bot))

    logging.info("Бот запущен. Автоотправка подарков: " + ("ДА" if telethon_ok else "НЕТ"))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
