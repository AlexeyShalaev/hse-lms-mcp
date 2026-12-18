# Расписание РУЗ (любая группа или преподаватель)

РУЗ — система расписания занятий ВШЭ. Пакет читает из неё расписание любой учебной группы и любого преподавателя.
Вход не нужен: пароль и сессия не используются. Пакет только читает.

Своё расписание удобнее смотреть через личный кабинет: `hse-lms lk schedule` или MCP-инструмент `lk_get_schedule`.
Там только ваши занятия, с выбранными вами потоками. РУЗ нужен, чтобы посмотреть чужую группу, преподавателя или
расписание на весь модуль.

## Откуда данные

Сам ruz.hse.ru открывается только из сети ВШЭ: Wi-Fi HSE.Student или VPN. Снаружи любой адрес, и `/api/...` тоже,
перенаправляет на страницу [www.hse.ru/eduland/schedule](https://www.hse.ru/eduland/schedule/).

Те же данные открыто показывает www.hse.ru: страница «Расписание» у каждой образовательной программы и вкладка
«Расписание» на странице сотрудника. Пакет берёт их из того же JSON API, что и эти страницы:

| Запрос | Что отдаёт |
|---|---|
| `GET /n/api/timetable2/lessons?fromdate&todate&receiverType=3&groupoid=<id>` | занятия группы |
| `GET /n/api/timetable2/lessons?fromdate&todate&receiverType=1&lectureroid=<id>` | занятия преподавателя |
| `GET /n/api/timetable2/settings/<unit>` | время пар кампуса и даты модулей |
| `GET /n/api/timetable2/lecturer?oid=<id>` | страница сотрудника по id преподавателя |
| `<сайт программы>/timetable` | HTML: группы по курсам с их id |
| `www.hse.ru/org/persons/<id>` | HTML: id преподавателя в расписании (`data-oids`) |
| `POST /n/gql`, `educationPrograms` | поиск образовательных программ |
| `POST /n/gqlu`, `orgPersons` | поиск сотрудников, от 3 букв |

- Даты в запросе: `ГГГГ.ММ.ДД`.
- `todate` не дальше 180 дней от `fromdate`. Длинный период клиент сам делит на части.
- Ответ всегда HTTP 200: `{Count, Lessons, StatusCode}`. Код 21 (группа) или 22 (преподаватель) значит «нет данных».
  Так выглядит и неизвестный id, и период без занятий: сайт их не различает.
- Расписание студента, аудитории и поиск по e-mail снаружи закрыты: сайт отвечает «Поле Email адрес обязательно».

## Как найти id

| Кого ищем | Шаги |
|---|---|
| Группу | `programs` по названию программы, затем `program <url>`: группы по курсам с id |
| Преподавателя | `teachers` по фамилии, затем `schedule person <person_id>` |
| Преподавателя из занятия | у каждого занятия в `lecturers` есть `id`: `schedule lecturer <id>` |

## CLI

```bash
hse-lms ruz programs "прикладная математика" --level bachelor   # программы и их сайты
hse-lms ruz program https://www.hse.ru/ba/ami/                  # группы с id, время пар
hse-lms ruz schedule group 12345                                # неделя с сегодняшнего дня
hse-lms ruz schedule group 12345 --from 2027-01-11 --days 14
hse-lms ruz teachers Иванов                                     # сотрудники и их person_id
hse-lms ruz schedule person 1234567                             # расписание преподавателя
hse-lms ruz --json schedule lecturer 4321                       # по id из занятия
```

`--json` перед командой даёт машиночитаемый вывод, `--en` — английские названия, где они есть.

## SDK

```python
from datetime import date

from hse_lms import Ruz

with Ruz() as ruz:
    program = ruz.programs("прикладная математика", level="bachelor")[0]
    tt = ruz.program(program.url)
    group = tt.courses[0].groups[0]
    for x in ruz.schedule("group", group.id, date(2027, 1, 11), days=7):
        print(x.day, x.begin, x.end, x.auditorium, x.kind, x.discipline, [p.name for p in x.lecturers])
```

| Метод | Что возвращает |
|---|---|
| `programs(query, level=None, limit=20)` | `list[RuzProgram]`: название, уровень, кампус, форма, сайт программы |
| `program(url)` | `RuzProgramTimetable`: группы по курсам с id, время пар кампуса, модули с датами |
| `teachers(query, limit=10)` | `list[RuzTeacher]`: `person_id`, ФИО, страница, должности |
| `schedule(kind, id, start=None, days=7)` | `list[RuzLesson]`: занятия по дням |
| `lecturer_ids(person_id)` | id преподавателя в расписании по странице сотрудника |
| `lecturer_pages(ids)` | страница сотрудника для каждого id преподавателя |
| `settings(unit)` | сырые настройки расписания подразделения (кешируются) |

`kind` в `schedule`:

- `group` — id группы из `program`;
- `lecturer` — id преподавателя из занятия;
- `person` — `person_id` из `teachers`. У сотрудника может быть несколько id в расписании, клиент сливает их.

`days` от 1 до 366. Время пар — местное время кампуса.

В занятии (`RuzLesson`): дата, начало и конец, номер пары, дисциплина, вид занятия, аудитория, корпус, `online`,
преподаватели с id и почтой, группы или потоки с id, подгруппа, ссылки на онлайн-занятие, примечание.

В расписании группы видны все потоки, которые к ней привязаны. Например, все группы английского языка. Свой поток
показывает личный кабинет.

## MCP

`ruz_search_programs`, `ruz_get_program`, `ruz_search_teachers`, `ruz_get_schedule`. Все только читают.

## Вежливость к серверу

Клиент ждёт 0,5 с между запросами. Не скачивайте расписание всех групп подряд: берите нужную группу и нужный период.
