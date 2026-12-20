import importlib
import inspect
import logging
import os
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(level=logging.INFO)


def _find_tool_class():
    """يبحث داخل search_phone.py عن أول كلاس يحتوي على analyze_phone."""
    module = importlib.import_module("search_phone")
    for _, obj in inspect.getmembers(module, inspect.isclass):
        if obj.__module__ == module.__name__ and callable(getattr(obj, "analyze_phone", None)):
            return obj
    raise ImportError("لم يتم العثور على كلاس يحتوي على analyze_phone داخل search_phone.py")


def _extract_result(tool_obj: object) -> str:
    """يقرأ النتائج المخزنة داخل الكائن (self) بعد التنفيذ."""
    preferred_attrs = ("result", "results", "output", "data", "report", "info", "summary")
    for attr in preferred_attrs:
        if hasattr(tool_obj, attr):
            val = getattr(tool_obj, attr)
            if val not in (None, "", {}, []):
                return str(val)

    fields = {
        k: v
        for k, v in vars(tool_obj).items()
        if not k.startswith("_") and v is not None and v != ""
    }
    if not fields:
        return "تم تنفيذ الفحص، لكن لم يتم العثور على بيانات محفوظة داخل الكائن."

    return "\n".join(f"{k}: {v}" for k, v in fields.items())


def run_search_phone(raw_input: str) -> str:
    number = raw_input.strip()
    if not number:
        return "أرسل رقم الهاتف أولاً."

    ToolClass = _find_tool_class()
    tool = ToolClass()
    tool.analyze_phone(number, region="pe")
    return _extract_result(tool)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            "أهلاً بك! أرسل رقم الهاتف لفحصه عبر الأداة."
        )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    output = run_search_phone(update.message.text)
    await update.message.reply_text(output[:4000])


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN غير موجود في إعدادات Render")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()


if __name__ == "__main__":
    main()
