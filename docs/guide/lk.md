# Личный кабинет (lk.hse.ru)

[lk.hse.ru](https://lk.hse.ru) — единый личный кабинет ВШЭ (внутри он называется SmartPoint). Он собирает данные
из многих систем университета. Пакет читает из него:

- расписание занятий и ближайшие пары;
- учебные программы: группу, курс, статус;
- стипендии;
- уведомления, объявления и новости;
- единый список заявок. В нём заявки из сервис-деска pmo.hse.ru, BPM-формы bpm.hse.ru (например, воинский учёт)
  и задачи Camunda;
- каталог сервисов и поля форм заявок;
- справочник сотрудников и подразделений, ваши контакты;
- справку (FAQ).

Пакет умеет и немного менять:

- отмечать уведомления и объявления прочитанными;
- добавлять и убирать контакты и избранные сервисы;
- отправлять вопрос команде ЕЛК.

У каждого такого действия есть `dry_run`: он показывает, что уйдёт на сайт, и ничего не отправляет.

Подать заявку пакет не умеет. Он показывает поля формы, чтобы подготовить ответы, а подаёте вы в браузере.
Почему так, написано ниже, в разделе «Формы заявок».

## Вход

Отдельно входить не нужно. lk.hse.ru использует тот же Keycloak, что и edu.hse.ru (client `elk`):
`saml.hse.ru` → `lk.hse.ru/api/keycloak-auth/`. Эта страница отдаёт сайту токен доступа: JWT, живёт сутки.
Пока жива SSO-сессия, пароль не нужен.

API `lk.hse.ru/api/*` принимает этот токен в заголовке `Authorization: Bearer`, куки не нужны.

Токен хранится рядом с сессией в `lk.json` (права 600), пока он действителен. Когда он истекает, сайт отвечает 401,
и клиент один раз получает новый токен через SSO.

## CLI

Чтение:

```bash
hse-lms lk schedule                    # расписание на неделю
hse-lms lk schedule --from 2026-12-21 --days 14
hse-lms lk next                        # пары ближайшего учебного дня
hse-lms lk profile                     # ФИО, роли, программы
hse-lms lk grants                      # стипендии
hse-lms lk notifications --unread
hse-lms lk unread                      # число непрочитанных уведомлений
hse-lms lk important                   # важные уведомления с главной страницы
hse-lms lk announcements --unread      # объявления
hse-lms lk news --limit 5
hse-lms lk news-item <url>             # текст новости, опубликованной в самом кабинете
hse-lms lk claims                      # все заявки: номер, дата, статус, система, услуга
hse-lms lk tasks                       # задачи BPM, назначенные вам
hse-lms lk sections                    # разделы кабинета, доступные аккаунту
hse-lms lk services                    # каталог сервисов, верхний уровень
hse-lms lk services "ELK  - ELK_CSS_DOOR"            # одна папка каталога
hse-lms lk services --search справка   # поиск сервисов
hse-lms lk services --mine             # избранные сервисы
hse-lms lk services --popular global   # популярные сервисы
hse-lms lk form student-service-first --type 14624   # поля формы заявки, ничего не отправляет
hse-lms lk staff Иванов                # поиск сотрудников
hse-lms lk staff --unit 1015           # сотрудники подразделения
hse-lms lk person 123456              # карточка сотрудника (или e-mail вместо id)
hse-lms lk contacts                    # ваши контакты
hse-lms lk units                       # подразделения верхнего уровня
hse-lms lk units --search "компьютерных наук"
hse-lms lk units --path 1015           # путь от верха до подразделения
hse-lms lk faq                         # разделы справки
hse-lms lk faq elk                     # вопросы и ответы раздела
hse-lms lk faq --search справка
```

Изменения. Каждая команда спрашивает подтверждение, `--dry-run` только показывает запрос, `--yes` не спрашивает:

```bash
hse-lms lk mark-read 123               # уведомление прочитано
hse-lms lk mark-announcement 45        # объявление прочитано (--unread вернёт обратно)
hse-lms lk add-contact 123456         # добавить сотрудника в контакты
hse-lms lk remove-contact 123456
hse-lms lk add-service 3288            # сервис в избранное
hse-lms lk remove-service 3288
hse-lms lk feedback "Не открывается расписание" --dry-run   # вопрос команде ЕЛК
hse-lms lk feedback --file message.txt
```

## SDK

```python
from hse_lms import Lk

lk = Lk()  # или Lk(lms), или Lk(token="...") с токеном из localStorage
for x in lk.schedule(days=7):
    print(x.day, x.begin, x.end, x.room, x.name)

for c in lk.claims():
    print(c.number, c.state, c.system, c.service)

for s in lk.search_services("справка"):
    print(s.name, s.form_slug, s.form_type)

form = lk.claim_form("student-service-first", "14624")
for f in form.fields:
    print(f.title, f.required, [o.value for o in f.options])

plan = lk.send_feedback("Не открывается расписание", dry_run=True)
print(plan.body)
```

Чтение:

| Метод | Что возвращает |
|---|---|
| `profile()` | `LkProfile`: ФИО, e-mail, роли, программы |
| `programs()` | `list[LkProgram]`: программа, курс, группа, форма и уровень, статус, кредиты, GPA и рейтинг, если есть |
| `schedule(start=None, days=7)` | `list[LkLesson]`: день, время, курс, вид занятия, аудитория, корпус, преподаватель, ссылки |
| `next_classes()` | `list[LkLesson]`: пары ближайшего дня, где они есть |
| `grants()` | `list[LkGrant]`: стипендия, приказ, срок. Без сумм |
| `notifications(unread_only=False, limit=20)` | `LkNotifications`: всего, непрочитанных, уведомления текстом со ссылками |
| `unread_count()` | число непрочитанных уведомлений |
| `important_notifications()` | `list[LkNotification]`: важные непрочитанные, блок на главной |
| `announcements(unread_only=False, limit=20)` | `LkAnnouncements`: объявления, закреплённые и важные сверху |
| `news(limit=15)` | `list[LkNews]` |
| `news_item(url)` | `LkNewsItem`: текст новости кабинета. Новости с www.hse.ru — просто ссылки |
| `claims(limit=100)` / `tasks(limit=100)` | `list[LkClaim]`: номер, услуга, состояние, даты, исполнитель, система, ссылка |
| `sections(include_dpo=False)` | `list[LkSection]`: страницы кабинета и их виджеты |
| `services(folder=None)` | `LkCatalog`: один уровень каталога, папки и сервисы |
| `search_services(query, limit=20)` | `list[LkService]`: сервисы по словам, с путём по папкам |
| `my_services()` | `list[LkService]`: избранные сервисы и ваши ссылки |
| `popular_services(ranking="global", limit=16)` | `list[LkService]`: популярные по университету или у вас (`personal`) |
| `claim_form(service, form_type=None, all_fields=False)` | `LkClaimForm`: поля формы заявки, лимит заявок, ссылка для подачи |
| `staff(query=None, unit_id=None, limit=10, offset=0)` | `LkPeople`: сотрудники по имени или по подразделению |
| `person(user_id=None, email=None)` | `LkPerson`: должности, руководители, кабинеты, рабочие телефоны |
| `contacts()` | `list[LkPerson]`: ваши контакты |
| `units(parent_id=None)` | `list[LkUnit]`: подразделения внутри `parent_id` или верхнего уровня |
| `unit_tree(unit_id)` | `list[LkUnit]`: путь от верха университета до подразделения |
| `search_units(query)` | `list[LkUnit]`: подразделения по названию, с вышестоящими |
| `faq(category=None)` | `LkFaq`: разделы справки или вопросы одного раздела |
| `search_faq(query)` | `list[LkFaqItem]` |
| `get(path, params)` | сырой JSON любого GET под `lk.hse.ru/api/` |

Изменения. Все возвращают `LkWrite`: что за действие, метод, путь и тело запроса, `sent`:

| Метод | Что делает |
|---|---|
| `mark_notification_read(id, dry_run=False)` | отмечает уведомление прочитанным |
| `mark_announcement_read(id, read=True, dry_run=False)` | отмечает объявление прочитанным или снова непрочитанным. Закреплённые не меняются |
| `add_contact(user_id)` / `remove_contact(user_id)` | добавляет сотрудника в контакты или убирает |
| `add_favorite_service(id)` / `remove_favorite_service(id)` | добавляет сервис в избранное или убирает |
| `send_feedback(text, topic="elk", dry_run=False)` | отправляет вопрос команде ЕЛК от вашего имени и e-mail. Ответ придёт на почту |

Сайт отдаёт расписание окнами по 7 дней. `schedule` склеивает окна, но берёт не больше 62 дней.
Расписание другой группы или преподавателя смотрите в [РУЗ](ruz.md), там вход не нужен.
`claims` и `tasks` запрашиваются только по e-mail из вашего токена.

## Формы заявок

Заявки кабинета (справки, выписки, заявления) — это формы на formily. Сервис в каталоге с полем `form_slug`
открывает такую форму. Его адрес выглядит так: `/student-service/student-service-first?components=14624`.
Здесь `student-service-first` — форма, `14624` — тип заявки (`form_type`).

`claim_form` читает схему формы (`formily/get-form`) и показывает поля: название, обязательность, варианты ответа,
файлы. Ещё он узнаёт у сайта лимит: можно ли сейчас подать ещё одну заявку этого типа (`allowed`, `limit`).

Одна форма обслуживает десятки типов заявок. Какие поля показать и чем их заполнить, решают скрипты в браузере.
Пакет их не выполняет. Поэтому:

- `for_type` — подсказка: поле не зависит от типа или его скрипт упоминает этот тип;
- `prefilled` — сайт сам заполняет поле вашими данными (программа, факультет, группа);
- `hidden` — поле никогда не показывается.

Подать заявку пакет не может, и это сделано нарочно. Для отправки нужно повторить работу скриптов формы:

- подтянуть ваши данные из `/mdm-gate/elk/get-person-education-info` и других справочников;
- скрыть поля, которые не относятся к типу;
- загрузить файлы в хранилище (`UploadElkS3`);
- собрать переменные процесса `studservice-mainProcess`: `xSlug`, `xEntryType`, `xLocale` и значения полей;
- отправить их в `POST /rest-api/camunda-gateway/process/start`.

Ошибка в любом шаге — это неверная заявка от вашего имени. Поэтому пакет помогает подготовить ответы, а подаёте
заявку вы сами по ссылке из `note`.

## Чего пакет не делает

- Не подаёт, не отменяет и не меняет заявки и задачи (см. «Формы заявок»).
- Не читает медицинские данные: `get-disease`, `set-disease`, медосмотры `get-body-check-*`,
  `set-body-check-request`. Это данные о здоровье.
- Не трогает запись к психологу (`*psychologist*`): это тоже личное.
- Не читает чувствительные поля профиля (`get-profile`): дату рождения, гражданство, пол. `profile()` берёт из
  `get-user` только ФИО, e-mail и роли.
- Не читает историю входов и устройств (`get-action-history-*`).
- Не меняет телефон, e-mail, пароль и простую электронную подпись, не регистрирует и не шлёт SMS-коды:
  это вход в аккаунт и подпись документов.
- Не трогает договоры ГПХ и их подпись (`*gph*`, `sign-gph-doc-*`): это подпись юридических документов.
- Не входит под чужим именем (`impersonate`) и не меняет список обучающихся (`set-learners`): это функции
  администраторов.
- Не трогает раздел ДПО (`/dpo/*`): это отдельный магазин программ.
- У сотрудников показывает только рабочие контакты. Дату рождения, пол, мобильный и личную почту пакет отбрасывает.

Некоторые методы сайта студенту закрыты (сайт отвечает 403): плановые отсутствия, мероприятия, периоды
аттестации, старый поиск сотрудников и подразделений. Пакет их не использует.

GPA, рейтинг и КУД в кабинете обычно пустые. Сами оценки лежат в «ЯУчусь» (istudy.hse.ru).

## MCP

Чтение: `lk_get_profile`, `lk_get_schedule`, `lk_get_next_classes`, `lk_list_grants`, `lk_list_notifications`,
`lk_list_important_notifications`, `lk_list_announcements`, `lk_list_news`, `lk_get_news_item`, `lk_list_claims`,
`lk_list_tasks`, `lk_list_sections`, `lk_list_services`, `lk_search_services`, `lk_get_claim_form`,
`lk_search_staff`, `lk_get_person`, `lk_list_contacts`, `lk_list_units`, `lk_get_unit_tree`, `lk_get_faq`,
`lk_search_faq`.

Изменения: `lk_mark_notification_read`, `lk_mark_announcement_read`, `lk_add_contact`, `lk_remove_contact`,
`lk_add_favorite_service`, `lk_remove_favorite_service`, `lk_send_feedback`. У всех есть `dry_run`. Их выключает
`HSE_LMS_READ_ONLY=1` или `HSE_LMS_DISABLED_TOOLS` (например, `lk_send_feedback`).
