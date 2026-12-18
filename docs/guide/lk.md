# Личный кабинет (lk.hse.ru)

[lk.hse.ru](https://lk.hse.ru) — единый личный кабинет ВШЭ (внутри он называется SmartPoint). Он собирает данные
из многих систем университета. Пакет читает из него:

- расписание занятий;
- учебные программы: группу, курс, статус;
- стипендии;
- уведомления и новости;
- единый список заявок. В нём заявки из сервис-деска pmo.hse.ru, BPM-формы bpm.hse.ru (например, воинский учёт)
  и задачи Camunda.

Только чтение. Подать, отменить или изменить заявку пакет не умеет.

## Вход

Отдельно входить не нужно. lk.hse.ru использует тот же Keycloak, что и edu.hse.ru (client `elk`):
`saml.hse.ru` → `lk.hse.ru/api/keycloak-auth/`. Эта страница отдаёт сайту токен доступа: JWT, живёт сутки.
Пока жива SSO-сессия, пароль не нужен.

API `lk.hse.ru/api/*` принимает этот токен в заголовке `Authorization: Bearer`, куки не нужны.

Токен хранится рядом с сессией в `lk.json` (права 600), пока он действителен. Когда он истекает, сайт отвечает 401,
и клиент один раз получает новый токен через SSO.

## CLI

```bash
hse-lms lk schedule                    # расписание на неделю
hse-lms lk schedule --from 2026-12-21 --days 14
hse-lms lk profile                     # ФИО, роли, программы
hse-lms lk grants                      # стипендии
hse-lms lk notifications --unread
hse-lms lk news --limit 5
hse-lms lk claims                      # все заявки: номер, дата, статус, система, услуга
hse-lms lk tasks                       # задачи BPM, назначенные вам
hse-lms lk sections                    # разделы кабинета, доступные аккаунту
```

## SDK

```python
from hse_lms import Lk

lk = Lk()  # или Lk(lms), или Lk(token="...") с токеном из localStorage
for x in lk.schedule(days=7):
    print(x.day, x.begin, x.end, x.room, x.name)

for c in lk.claims():
    print(c.number, c.state, c.system, c.service)
```

| Метод | Что возвращает |
|---|---|
| `profile()` | `LkProfile`: ФИО, e-mail, роли, программы |
| `programs()` | `list[LkProgram]`: программа, курс, группа, форма и уровень, статус, кредиты, GPA и рейтинг, если есть |
| `schedule(start=None, days=7)` | `list[LkLesson]`: день, время, курс, вид занятия, аудитория, корпус, преподаватель, ссылки |
| `grants()` | `list[LkGrant]`: стипендия, приказ, срок. Без сумм |
| `notifications(unread_only=False, limit=20)` | `LkNotifications`: всего, непрочитанных, уведомления текстом со ссылками |
| `news(limit=15)` | `list[LkNews]` |
| `claims(limit=100)` / `tasks(limit=100)` | `list[LkClaim]`: номер, услуга, состояние, даты, исполнитель, система, ссылка |
| `sections(include_dpo=False)` | `list[LkSection]`: страницы кабинета и их виджеты |
| `get(path, params)` | сырой JSON любого GET под `lk.hse.ru/api/` |

Сайт отдаёт расписание окнами по 7 дней. `schedule` склеивает окна, но берёт не больше 62 дней.
Расписание другой группы или преподавателя смотрите в [РУЗ](ruz.md), там вход не нужен.
`claims` и `tasks` запрашиваются только по e-mail из вашего токена.

## Чего пакет не делает

- Не подаёт, не отменяет и не меняет заявки и задачи.
- Не читает медицинские данные (`get-disease`).
- Не читает полный профиль (`get-profile`): там дата рождения, гражданство, медосмотр. `profile()` берёт из
  `get-user` только ФИО, e-mail и роли.
- Не читает историю входов.
- Не трогает раздел ДПО (`/dpo/*`).

GPA, рейтинг и КУД в кабинете обычно пустые. Сами оценки лежат в «ЯУчусь» (istudy.hse.ru).

## MCP

`lk_get_profile`, `lk_get_schedule`, `lk_list_grants`, `lk_list_notifications`, `lk_list_news`,
`lk_list_claims`, `lk_list_tasks`, `lk_list_sections`. Все только для чтения.
