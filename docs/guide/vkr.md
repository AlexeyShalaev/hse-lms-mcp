# Каталог ВКР (www.hse.ru/edu/vkr)

[www.hse.ru/edu/vkr](https://www.hse.ru/edu/vkr/) — открытый каталог выпускных квалификационных работ ВШЭ, около
130 тысяч работ с 2013 года. По каждой работе есть название, автор, руководитель, факультет, программа, год,
иногда оценка и всегда аннотация. Полный текст выложен, если автор разрешил.

Каталог публичный: вход не нужен, пароль и сессия не используются. Пакет только читает.

## Как устроен сайт

Страница — Vue-приложение поверх JSON API `www.hse.ru/n/vkr/api`:

| Запрос | Что отдаёт |
|---|---|
| `GET /n/vkr/api/?title&author&supervisor&faculty&program&year&level&rating&text_available&language&page` | 10 работ на страницу, `total`, `totalPages`. Ничего не нашлось: `success: false`, код 404 |
| `GET /n/vkr/api/<id>` | одна работа с аннотацией и `file.url`, если полный текст выложен |
| `GET /n/vkr/api/filter` | кампусы с факультетами, программы, годы, оценки |
| `GET /n/vkr/api/{titles,students,supervisors}?q=` | подсказки при вводе: список строк, не больше 100 |

- Все фильтры работают как «И».
- `rating=N` значит «N и выше».
- Заголовок `x-portal-language: en` возвращает английские название и аннотацию, если они есть (`hasEnVersion`).
- Полный текст скачивается с `lms.hse.ru/ap_service.php?getwork=1&guid=…` без входа.

## CLI

```bash
hse-lms vkr search --supervisor Трушин --level master --min-rating 9
hse-lms vkr search --faculty "Факультет компьютерных наук" --year 2025 --title "языковые модели" --page 2
hse-lms vkr search --program "Науки о данных" --full-text    # только работы с выложенным текстом
hse-lms vkr work 927268257                                   # аннотация и ссылка на текст
hse-lms vkr work 927268257 --en                              # по-английски
hse-lms vkr filters --search компьютерн                      # id факультетов и программ
hse-lms vkr suggest supervisor Петров                        # точное написание имени
hse-lms vkr download 1158312687 -o ~/Downloads               # полный текст
```

`--json` перед командой даёт машиночитаемый вывод.

## SDK

```python
from hse_lms import Vkr

with Vkr() as vkr:
    page = vkr.search(faculty="Факультет компьютерных наук", level="master", min_rating=10, year=2024)
    print(page.total, page.pages)
    for w in page.works:
        print(w.id, w.title, w.student, [p.name for p in w.supervisors])

    w = vkr.work(page.works[0].id)
    print(w.abstract, w.file_url)
```

| Метод | Что возвращает |
|---|---|
| `search(title, student, supervisor, faculty, program, year, level, min_rating, full_text, language, page)` | `VkrPage`: всего, страница, страниц, `works` (без аннотаций) |
| `work(id, lang=None)` | `VkrWork` с аннотацией, `file_url` и `file_date` |
| `filters()` | `VkrFilters`: кампусы с факультетами, программы, годы, оценки (кешируется) |
| `suggest(kind, query)` | `list[str]`: `kind` = `title`, `student` или `supervisor` |
| `download(id, dest_dir=".")` | `Path` сохранённого файла |

`faculty` принимает id из `filters()` или название; `program` — значение вида `p123` или название. Название
ищется сначала точно, потом по части. Если подходит несколько, `ValueError` перечислит их.

`Vkr(lang="en")` переключает все ответы на английский.

## MCP

`vkr_search`, `vkr_get_work`, `vkr_list_filters`, `vkr_suggest`, `vkr_download_work`. Первые четыре только читают,
`vkr_download_work` сохраняет файл в каталог загрузок сервера (`HSE_LMS_DOWNLOAD_DIR/vkr`).

## Вежливость к серверу

Клиент ждёт 0,5 с между запросами. Не обходите все страницы выдачи без нужды: у факультета могут быть тысячи работ,
сужайте поиск фильтрами.
