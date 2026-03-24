"""
Telegram interactive bot to manually trigger the AutoBlog pipeline.
"""
import asyncio

from loguru import logger
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from autoblog.config import settings
from autoblog.main import run_pipeline


async def run_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /run command."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        await update.message.reply_text("Unauthorized.")
        return

    keyboard = [
        [
            InlineKeyboardButton("1 Post", callback_data="run_1"),
            InlineKeyboardButton("3 Posts", callback_data="run_3"),
            InlineKeyboardButton(f"Default ({settings.TOPICS_PER_RUN})", callback_data="run_default"),
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "🚀 *Manual Pipeline Trigger*\n"
        "How many posts would you like to harvest, write, and publish right now?",
        reply_markup=reply_markup,
        parse_mode="Markdown",
    )


async def run_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline keyboard button presses."""
    query = update.callback_query
    await query.answer()

    data = query.data
    num_posts = None
    if data == "run_1":
        num_posts = 1
    elif data == "run_3":
        num_posts = 3

    posts_str = f"{num_posts} post(s)" if num_posts else f"the default {settings.TOPICS_PER_RUN} posts"

    # Send acknowledgment and edit inline keyboard away
    await query.edit_message_text(
        text=f"⚙️ Action acknowledged! Starting background pipeline to generate {posts_str}..."
    )

    # Schedule the pipeline as a background task
    asyncio.create_task(run_pipeline(override_num_posts=num_posts))


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /status command."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        return
    
    from autoblog.modules import database as db
    try:
        stats = await db.get_run_stats(days=7)
        msg = (
            "📊 *AutoBlog Status (Last 7 Days)*\n\n"
            f"🔹 Topics Selected: {stats.get('total_topics_selected', 0):,}\n"
            f"🔹 Posts Written: {stats.get('total_posts_written', 0):,}\n"
            f"✅ Posts Published: {stats.get('total_posts_published', 0):,}\n"
            f"❌ Errors Encountered: {stats.get('total_errors', 0):,}\n\n"
            f"⚙️ `PUBLISH_MODE`: {settings.PUBLISH_MODE}\n"
            f"⏱️ `SCHEDULE`: {settings.PIPELINE_RUN_TIME} IST"
        )
    except Exception as exc:
        msg = f"Failed to get DB stats: {exc}"
        
    await update.message.reply_text(msg, parse_mode="Markdown")


async def errors_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /errors command."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        return
        
    from autoblog.modules import database as db
    import html
    
    try:
        errors = await db.get_recent_errors(days=7)
        if not errors:
            await update.message.reply_text("✨ Great news! No errors encountered in the last 7 days.")
            return
            
        recent = errors[:10]
        msg = f"❌ <b>Recent Errors</b> ({len(errors)} total in 7 days)\n\n"
        
        for i, err in enumerate(recent, 1):
            module = html.escape(err.get("module", "unknown"))
            topic = html.escape(err.get("topic", "N/A"))
            detail = html.escape(err.get("error", "unknown error")[:200])
            
            msg += f"<b>{i}. Module:</b> <code>{module}</code>\n"
            msg += f"📝 <b>Topic:</b> {topic[:50]}\n"
            msg += f"⚠️ <b>Error:</b> <code>{detail}</code>\n\n"
            
        if len(errors) > 10:
            msg += f"<i>...and {len(errors) - 10} more. Check server logs for full details.</i>"
            
        await update.message.reply_text(msg, parse_mode="HTML")
    except Exception as exc:
        await update.message.reply_text(f"Failed to get errors: {exc}")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /help command."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        return
        
    msg = (
        "🤖 *AutoBlog Commands*\n\n"
        "➤ /run — Manually start the pipeline and select how many posts to write.\n"
        "➤ /status — Check pipeline status and database statistics.\n"
        "➤ /errors — View recent pipeline errors.\n"
        "➤ /republish — Retry sending previously failed drafts to Blogger.\n"
        "➤ /help — Show this message."
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


async def _send_repub_page(update_or_query, context, page: int):
    from autoblog.modules import database as db
    from autoblog.models.schemas import PostStatus
    
    drafts = await db.get_unpublished_posts()
    only_drafts = sorted([p for p in drafts if p.status == PostStatus.DRAFT.value], key=lambda p: p.id, reverse=True)
    
    if not only_drafts:
        msg = "✨ No failed drafts found in the database. Everything is published!"
        if hasattr(update_or_query, 'message') and update_or_query.message:
            await update_or_query.message.reply_text(msg)
        else:
            await update_or_query.edit_message_text(msg)
        return

    per_page = 5
    total = len(only_drafts)
    start_idx = page * per_page
    end_idx = start_idx + per_page
    page_drafts = only_drafts[start_idx:end_idx]
    
    keyboard = []
    for draft in page_drafts:
        btn_text = f"🔄 {draft.title[:35]}..."
        keyboard.append([InlineKeyboardButton(btn_text, callback_data=f"rep_id_{draft.id}")])
    
    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"rep_pg_{page-1}"))
    if end_idx < total:
        nav_buttons.append(InlineKeyboardButton("Next ➡️", callback_data=f"rep_pg_{page+1}"))
        
    if nav_buttons:
        keyboard.append(nav_buttons)
        
    keyboard.append([
        InlineKeyboardButton("❌ Cancel", callback_data="rep_cancel"), 
        InlineKeyboardButton("🚀 All", callback_data="rep_id_all")
    ])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    msg = f"📂 *Pending DRAFT Posts* ({total} total)\nShowing {start_idx+1}-{min(end_idx, total)}:"
    
    if hasattr(update_or_query, 'message') and update_or_query.message:
        await update_or_query.message.reply_text(msg, reply_markup=reply_markup, parse_mode="Markdown")
    else:
        await update_or_query.edit_message_text(msg, reply_markup=reply_markup, parse_mode="Markdown")

async def republish_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /republish command to retry failed drafts."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        return
    
    await _send_repub_page(update, context, page=0)


async def repub_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline keyboard pagination or firing for republishing."""
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "rep_cancel":
        await query.edit_message_text("❌ Republishing cancelled.")
        return
        
    if data.startswith("rep_pg_"):
        page = int(data.split("_")[2])
        await _send_repub_page(query, context, page)
        return
        
    if data.startswith("rep_id_"):
        from autoblog.main import retry_failed_drafts
        
        id_str = data.split("_")[2]
        if id_str == "all":
            await query.edit_message_text("🔄 Rescuing ALL failed drafts in the background...")
            asyncio.create_task(retry_failed_drafts())
        else:
            post_id = int(id_str)
            await query.edit_message_text(f"🔄 Rescuing single draft (ID #{post_id}) in the background...")
            asyncio.create_task(retry_failed_drafts(post_id=post_id))


async def unknown_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catch-all for unknown commands and messages."""
    if str(update.effective_chat.id) != settings.TELEGRAM_CHAT_ID:
        return
        
    await update.message.reply_text(
        "❓ I didn't understand that command.\n\n"
        "Please type /help to see what I can do for you!"
    )


async def start_telegram_bot() -> None:
    """Initialise and start the Telegram bot loop asynchronously."""
    if not settings.TELEGRAM_BOT_TOKEN:
        logger.warning("TELEGRAM_BOT_TOKEN not set. Telegram interactive commands disabled.")
        return

    application = Application.builder().token(settings.TELEGRAM_BOT_TOKEN).build()

    application.add_handler(CommandHandler("run", run_cmd))
    application.add_handler(CommandHandler("status", status_cmd))
    application.add_handler(CommandHandler("errors", errors_cmd))
    application.add_handler(CommandHandler("republish", republish_cmd))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CallbackQueryHandler(run_callback, pattern="^run_"))
    application.add_handler(CallbackQueryHandler(repub_callback, pattern="^rep_"))
    
    # Catch any messages that weren't captured by the specific commands
    application.add_handler(MessageHandler(filters.COMMAND | filters.TEXT, unknown_cmd))

    logger.info("Initializing Telegram bot listener...")
    await application.initialize()
    await application.start()
    await application.updater.start_polling()
    logger.info("Telegram bot is running natively and listening for /run!")
