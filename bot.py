import asyncio
import inspect
import logging
import os
import re
from urllib.parse import quote_plus

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

import search_phone

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# غيّرها إلى True إذا تبي تشوف أسماء المصادر الفاضية في التقرير
SHOW_EMPTY_SOURCES = False


def _escape_md(text: str) -> str:
    """تجنب كسر تنسيق Markdown في تيليجرام."""
    return re.sub(r"([_*`\[])", r"\\\1", str(text))


async def run_phone_search(phone: str) -> dict:
    """يستدعي دالة البحث الموجودة في search_phone.py بأمان."""
    candidate_names = [
        "search_phone_number",
        "lookup_phone",
        "check_phone",
        "search_phone",
        "analyze_phone",
        "run",
    ]

    func = None
    for name in candidate_names:
        attr = getattr(search_phone, name, None)
        if callable(attr):
            func = attr
            break

    if func is None:
        raise AttributeError(
            "لم أجد دالة بحث داخل search_phone.py. عدّل candidate_names في bot.py لاسم الدالة عندك."
        )

    if inspect.iscoroutinefunction(func):
        result = await func(phone)
    else:
        result = await asyncio.to_thread(func, phone)

    return result if isinstance(result, dict) else {"raw": result}


def format_osint_report(data: dict, show_empty: bool = False) -> str:
    info = data.get("phone_info") or {}
    tz = info.get("timezone")
    if isinstance(tz, (list, tuple)):
        tz_text = ", ".join(str(x) for x in tz if x) or "-"
    else:
        tz_text = str(tz) if tz else "-"

    lines = [
        "📱 *تقرير فحص الرقم \\(OSINT\\)*",
        f"• الدولي: `{_escape_md(info.get('international') or '-')}`",
        f"• المحلي: `{_escape_md(info.get('national') or '-')}`",
        f"• الدولة: {_escape_md(info.get('country') or '-')}",
        f"• المشغّل: {_escape_md(info.get('carrier') or '-')}",
        f"• المنطقة الزمنية: {_escape_md(tz_text)}",
        "",
        "🔎 *المصادر الخارجية:*",
    ]

    sources = [
        ("numverify", "Numverify"),
        ("hudsonrock", "HudsonRock"),
        ("google", "Google"),
        ("github", "GitHub"),
        ("reddit", "Reddit"),
        ("duckduckgo", "DuckDuckGo"),
    ]

    added_sources = 0
    for key, label in sources:
        val = data.get(key)
        is_empty = val is None or val == [] or val == {} or val == ""

        if is_empty:
            if show_empty:
                lines.append(f"• {label}: لا توجد نتائج")
                added_sources += 1
            continue

        added_sources += 1
        if isinstance(val, list):
            lines.append(f"• {label}: {len(val)} نتيجة")
            for item in val[:3]:
                if isinstance(item, dict):
                    title = item.get("title") or item.get("url") or str(item)
                    lines.append(f"  - {_escape_md(title[:90])}")
                else:
                    lines.append(f"  - {_escape_md(str(item)[:90])}")
        elif isinstance(val, dict):
            lines.append(f"• {label}: متوفر \\({len(val)} حقل\\)")
        else:
            lines.append(f"• {label}: {_escape_md(str(val)[:120])}")

    if added_sources == 0:
        lines.append("• لا توجد نتائج خارجية حاليًا \\(استخدم أزرار البحث بالأسفل\\)")

    return "\n".join(lines)


def build_osint_keyboard(phone_info: dict, fallback_phone: str) -> tuple[str, InlineKeyboardMarkup]:
    e164 = (phone_info.get("e164") or fallback_phone or "").strip()
    digits = re.sub(r"\D", "", e164)
    national_digits = re.sub(r"\D", "", str(phone_info.get("national") or ""))

    variants = list(dict.fromkeys([v for v in [e164, digits, national_digits] if v]))
    query_variants = " OR ".join(f'"{v}"' for v in variants) if variants else fallback_phone

    note = "\n".join([
        "",
        "📨 *فحص تيليجرام والبحث العلني:*",
        f"• الصيغ: `{_escape_md(', '.join(variants) or '-')}`",
    ])

    rows = [
        [
            InlineKeyboardButton(
                "🔍 Google",
                url=f"https://www.google.com/search?q={quote_plus(query_variants)}",
            ),
            InlineKeyboardButton(
                "🦆 DuckDuckGo",
                url=f"https://duckduckgo.com/?q={quote_plus(query_variants)}",
            ),
        ],
        [
            InlineKeyboardButton(
                "💻 GitHub",
                url=f"https://github.com/search?q={quote_plus(digits or e164)}&type=code",
            ),
            InlineKeyboardButton(
                "💬 Reddit",
                url=f"https://www.reddit.com/search/?q={quote_plus(digits or e164)}",
            ),
        ],
    ]

    if digits:
        rows.append([
            InlineKeyboardButton(
                "📲 فهرسة Telegram (Web)",
                url=(
                    "https://www.google.com/search?q="
                    + quote_plus(f'site:t.me "{digits}" OR site:telegram.me "{digits}"')
                ),
            )
        ])

    return note, InlineKeyboardMarkup(rows)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "أهلاً بك! أرسل رقم الهاتف (مثال: +966552968849) لفحصه وتجهيز تقرير OSINT."
        )


async def handle_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    raw_text = update.message.text.strip()
    cleaned = re.sub(r"[^\d+]", "", raw_text)

    if len(re.sub(r"\D", "", cleaned)) < 7:
        await update.message.reply_text("أرسل رقم هاتف صحيح بصيغة دولية مثل: +966552968849")
        return

    status_msg = await update.message.reply_text("⏳ جاري فحص الرقم وتجهيز التقرير...")

    try:
        data = await run_phone_search(cleaned)
        phone_info = data.get("phone_info") or {"e164": cleaned}

        report = format_osint_report(data, show_empty=SHOW_EMPTY_SOURCES)
        tg_section, keyboard = build_osint_keyboard(phone_info, cleaned)
        final_text = (report + tg_section)[:4000]

        await status_msg.edit_text(
            final_text,
            parse_mode="Markdown",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logger.exception("OSINT search failed")
        await status_msg.edit_text(f"⚠️ تعذّر إتمام الفحص: {exc}")


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("متغير البيئة TELEGRAM_BOT_TOKEN غير موجود.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_phone))

    logger.info("Bot started with polling.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
