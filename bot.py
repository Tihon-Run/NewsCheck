
import os
import re
import html
import asyncio
import logging
from urllib.parse import quote, urlparse

import requests
import feedparser
from bs4 import BeautifulSoup

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ==================================================
# НАСТРОЙКИ
# ==================================================

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; NewsCheck/3.0)"
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

# Домены известных информационных и официальных организаций.
# Список можно расширять.
TRUSTED_DOMAINS = {
    "reuters.com",
    "apnews.com",
    "bbc.com",
    "bbc.co.uk",
    "dw.com",
    "france24.com",
    "theguardian.com",
    "nytimes.com",
    "washingtonpost.com",
    "nasa.gov",
    "esa.int",
    "who.int",
    "un.org",
    "gov.uk",
    "interfax.ru",
    "tass.ru",
    "rbc.ru",
    "kommersant.ru",
    "vedomosti.ru",
    "ria.ru",
    "fontanka.ru",
    "tass.com",
    "meduza.io",
    "themoscowtimes.com",
}

STOP_WORDS = {
    "это", "как", "что", "для", "при", "или", "его",
    "ее", "её", "они", "она", "оно", "так", "уже",
    "еще", "ещё", "нет", "да", "был", "была", "были",
    "будет", "будут", "стал", "стала", "стали",
    "который", "которая", "которые", "этот", "эта",
    "эти", "того", "также", "после", "перед", "между",
    "через", "всего", "может", "могут", "сообщает",
    "сообщили", "заявил", "заявила", "рассказал",
    "рассказала", "сегодня", "вчера", "завтра",
    "год", "года", "году", "лет", "человек",
    "по", "на", "в", "во", "из", "от", "до", "за",
    "с", "со", "к", "ко", "о", "об", "и", "а",
    "но", "не", "ни", "же", "ли", "бы", "то",
    "мы", "вы", "я", "он", "их", "им", "мне",
    "нас", "вас", "этого", "этой", "этим",
    "свой", "свои", "своего", "своей",
}

SUSPICIOUS_WORDS = {
    "сенсация",
    "сенсационный",
    "шок",
    "шокирующий",
    "срочно",
    "невероятно",
    "скандал",
    "тайно",
    "скрывают",
    "шокирующая",
    "сенсационно",
}

# ==================================================
# ОБРАБОТКА ТЕКСТА
# ==================================================

def tokenize(text):
    words = re.findall(r"[а-яёa-z0-9]+", text.lower())

    return [
        word
        for word in words
        if word not in STOP_WORDS and len(word) >= 3
    ]


def get_keywords(text):
    """
    Сохраняет порядок слов.
    Не использует set для формирования поискового запроса.
    """

    words = tokenize(text)

    result = []
    seen = set()

    for word in words:
        if word not in seen:
            result.append(word)
            seen.add(word)

    return result


def make_search_queries(text):
    """
    Создаёт несколько поисковых запросов:
    1. Исходный текст.
    2. Основные ключевые слова.
    3. Короткую точную фразу.
    """

    queries = []
    keywords = get_keywords(text)

    original = re.sub(r"\s+", " ", text).strip()

    if original:
        queries.append(original[:220])

    if keywords:
        queries.append(" ".join(keywords[:8]))

    if len(keywords) >= 4:
        phrase = " ".join(keywords[:4])
        queries.append(f'"{phrase}"')

    # Удаляем повторяющиеся запросы.
    unique = []
    seen = set()

    for query in queries:
        query = query.strip()

        if query and query not in seen:
            unique.append(query)
            seen.add(query)

    return unique[:3]


# ==================================================
# ПОЛУЧЕНИЕ ТЕКСТА ИЗ ССЫЛКИ
# ==================================================

def extract_url(text):
    match = re.search(r"https?://\S+", text)

    if not match:
        return None

    return match.group(0).rstrip(".,!?)\"]}")


def get_page_text(url):
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=15,
        )

        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")

        for element in soup([
            "script",
            "style",
            "nav",
            "footer",
            "header",
            "aside",
            "noscript",
        ]):
            element.decompose()

        title = ""

        if soup.title:
            title = soup.title.get_text(" ", strip=True)

        paragraphs = []

        for paragraph in soup.find_all("p"):
            content = paragraph.get_text(" ", strip=True)

            if len(content) > 40:
                paragraphs.append(content)

        article = " ".join(paragraphs)

        return (title + " " + article)[:5000]

    except Exception as error:
        logging.warning("Ошибка открытия страницы: %s", error)
        return None


# ==================================================
# ИНФОРМАЦИЯ ОБ ИСТОЧНИКАХ
# ==================================================

def get_domain(url):
    if not url:
        return ""

    try:
        domain = urlparse(url).netloc.lower()
        return domain.removeprefix("www.")

    except Exception:
        return ""


def is_trusted_domain(domain):
    if not domain:
        return False

    return any(
        domain == trusted or domain.endswith("." + trusted)
        for trusted in TRUSTED_DOMAINS
    )


def get_source(entry):
    source = entry.get("source", {})

    publisher = source.get("title", "Источник не указан")
    source_url = source.get("href", "")
    domain = get_domain(source_url)

    return publisher, domain


# ==================================================
# ОЦЕНКА РЕЛЕВАНТНОСТИ
# ==================================================

def calculate_relevance(original_text, title, summary):
    """
    Сравнивает содержание исходного сообщения
    с заголовком и описанием публикации.

    Это оценка тематического совпадения,
    а не проверка истинности.
    """

    original_words = set(get_keywords(original_text))

    title_words = set(get_keywords(title))
    summary_words = set(get_keywords(summary))

    if not original_words:
        return 0, 0

    title_matches = original_words.intersection(title_words)
    summary_matches = original_words.intersection(summary_words)

    all_matches = title_matches.union(summary_matches)

    # Заголовок имеет больший вес, чем описание.
    weighted_matches = (
        len(title_matches) * 1.5
        + len(summary_matches) * 0.5
    )

    score = weighted_matches / max(len(original_words), 1)

    return min(score, 1.0), len(all_matches)


# ==================================================
# ПОИСК GOOGLE NEWS
# ==================================================

def search_google_news(query):
    url = "https://news.google.com/rss/search"

    params = {
        "q": query,
        "hl": "ru",
        "gl": "RU",
        "ceid": "RU:ru",
    }

    try:
        response = requests.get(
            url,
            params=params,
            headers=HEADERS,
            timeout=15,
        )

        response.raise_for_status()

        feed = feedparser.parse(response.content)

        return feed.entries

    except Exception as error:
        logging.warning("Ошибка Google News: %s", error)
        return []


def find_relevant_news(text):
    queries = make_search_queries(text)

    results = {}

    for query in queries:
        logging.info("Поисковый запрос: %s", query)

        entries = search_google_news(query)

        for entry in entries:
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            summary = BeautifulSoup(
                entry.get("summary", ""),
                "html.parser",
            ).get_text(" ", strip=True)

            if not title or not link:
                continue

            relevance, matched_words = calculate_relevance(
                text,
                title,
                summary,
            )

            # Более мягкий фильтр.
            # Не отбрасываем публикации только из-за
            # небольшого количества совпавших слов.
            if matched_words < 2:
                continue

            if relevance < 0.12:
                continue

            publisher, domain = get_source(entry)

            results[link] = {
                "title": title,
                "link": link,
                "summary": summary,
                "publisher": publisher,
                "domain": domain,
                "trusted": is_trusted_domain(domain),
                "relevance": relevance,
                "published": entry.get("published", ""),
            }

    sorted_results = sorted(
        results.values(),
        key=lambda item: (
            item["trusted"],
            item["relevance"],
        ),
        reverse=True,
    )

    return sorted_results[:7]


# ==================================================
# АНАЛИЗ РЕЗУЛЬТАТОВ
# ==================================================

def analyze_text(text, results):
    warnings = []

    lower_text = text.lower()

    suspicious = [
        word
        for word in SUSPICIOUS_WORDS
        if word in lower_text
    ]

    if suspicious:
        warnings.append(
            "Обнаружены эмоциональные или сенсационные формулировки."
        )

    if len(get_keywords(text)) < 4:
        warnings.append(
            "Сообщение короткое: контекста может быть недостаточно."
        )

    # Считаем разные домены, а не количество ссылок.
    trusted_sources = {
        item["domain"]
        for item in results
        if item["trusted"] and item["domain"]
    }

    all_sources = {
        item["domain"]
        for item in results
        if item["domain"]
    }

    if len(trusted_sources) >= 2:
        status = "Есть подтверждающие публикации"

        explanation = (
            "Найдены материалы как минимум двух разных "
            "известных источников по теме сообщения. "
            "Это положительный признак, но содержание "
            "источников требует отдельной проверки."
        )

    elif len(trusted_sources) == 1:
        status = "Есть публикация известного источника"

        explanation = (
            "Найден материал на одном из известных ресурсов. "
            "Для более уверенного вывода нужны дополнительные "
            "независимые подтверждения."
        )

    elif len(all_sources) >= 2:
        status = "Найдены публикации по теме"

        explanation = (
            "Обнаружены материалы нескольких источников, "
            "но их надёжность не удалось уверенно установить."
        )

    elif len(results) >= 1:
        status = "Найдена похожая публикация"

        explanation = (
            "Обнаружен материал по теме, однако одного "
            "результата недостаточно для подтверждения сообщения."
        )

    else:
        status = "Недостаточно данных"

        explanation = (
            "Не удалось найти достаточно релевантных публикаций. "
            "Это не означает, что сообщение ложное."
        )

    return status, explanation, warnings


# ==================================================
# ФОРМИРОВАНИЕ ОТВЕТА
# ==================================================

def build_answer(text, results):
    status, explanation, warnings = analyze_text(text, results)

    answer = (
        "🔎 <b>NewsCheck — результат проверки</b>\n\n"
        f"📊 <b>Предварительная оценка:</b>\n"
        f"<b>{html.escape(status)}</b>\n\n"
        f"{html.escape(explanation)}\n"
    )

    if warnings:
        answer += "\n⚠️ <b>Замечания:</b>\n"

        for warning in warnings:
            answer += f"• {html.escape(warning)}\n"

    if results:
        answer += "\n📰 <b>Найденные публикации:</b>\n"

        for index, item in enumerate(results, start=1):
            title = html.escape(item["title"][:250])
            publisher = html.escape(item["publisher"])
            link = html.escape(item["link"], quote=True)

            if item["trusted"]:
                source_label = "Известный источник"
            else:
                source_label = "Источник не классифицирован"

            answer += (
                f"\n<b>{index}. {publisher}</b>\n"
                f"{title}\n"
                f"<i>{source_label}</i>\n"
                f'<a href="{link}">Открыть публикацию</a>\n'
            )

    else:
        answer += (
            "\n📰 Подходящих публикаций не найдено.\n"
            "Отсутствие результатов не доказывает ложность сообщения."
        )

    answer += (
        "\n\n<i>Важно: NewsCheck выполняет предварительный "
        "автоматический анализ. Тематическое совпадение публикаций "
        "не является доказательством достоверности новости.</i>"
    )

    return answer


# ==================================================
# TELEGRAM
# ==================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔎 <b>NewsCheck</b>\n\n"
        "Отправь мне текст новости или ссылку на публикацию.\n\n"
        "Я выполню предварительный анализ и поищу "
        "материалы по этой теме.\n\n"
        "Бот не выносит окончательный вердикт "
        "о достоверности информации.",
        parse_mode="HTML",
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    await update.message.reply_text(
        "Как пользоваться NewsCheck:\n\n"
        "1. Отправь текст новости.\n"
        "2. Или отправь ссылку на публикацию.\n"
        "3. Дождись результатов поиска.\n\n"
        "Бот покажет найденные публикации и "
        "предварительную оценку.",
    )


async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()

    if len(text) < 10:
        await update.message.reply_text(
            "Сообщение слишком короткое. "
            "Отправь более полный текст новости."
        )
        return

    if len(text) > 5000:
        await update.message.reply_text(
            "Сообщение слишком длинное. Максимум — 5000 символов."
        )
        return

    status_message = await update.message.reply_text(
        "🔎 Анализирую сообщение и ищу публикации..."
    )

    url = extract_url(text)

    if url:
        page_text = await asyncio.to_thread(
            get_page_text,
            url,
        )

        if page_text and len(page_text.strip()) > 50:
            text_for_search = page_text
        else:
            text_for_search = text
    else:
        text_for_search = text

    results = await asyncio.to_thread(
        find_relevant_news,
        text_for_search,
    )

    answer = build_answer(text_for_search, results)

    try:
        await status_message.edit_text(
            answer,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )

    except Exception as error:
        logging.exception("Ошибка отправки результата: %s", error)

        await status_message.edit_text(
            "Не удалось сформировать ответ. Попробуй отправить "
            "сообщение ещё раз."
        )


# ==================================================
# ЗАПУСК
# ==================================================

def main():
    if not TOKEN:
        raise RuntimeError(
            "Не найден TELEGRAM_BOT_TOKEN. "
            "Проверь GitHub Secrets."
        )

    application = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(4)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("help", help_command)
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message,
        )
    )

    logging.info("NewsCheck запущен")

    application.run_polling()


if __name__ == "__main__":
    main()
