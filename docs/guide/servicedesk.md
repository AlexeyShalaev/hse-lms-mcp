# Обращения в сервис-деск (pmo.hse.ru)

[pmo.hse.ru](https://pmo.hse.ru/servicedesk/customer/portals) — сервис-деск ВШЭ на Jira Service Management.
Там подают заявки и обращения: справки, общежитие, стипендии, техподдержка (в том числе по Smart LMS).
Пакет читает ваши обращения с их статусами и ответами сотрудников, а также каталог порталов и поля форм.

Только чтение. Создать обращение пакет не умеет. Это официальные заявления, часто с документами, поэтому
подавать их нужно самому в браузере. Агент может помочь подготовить ответы на поля формы.

## Вход

Отдельно входить не нужно. pmo.hse.ru использует тот же Keycloak, что и edu.hse.ru:
`pmo.hse.ru/login.jsp` → `saml.hse.ru` → `pmo.hse.ru/plugins/servlet/oidc/callback`. Пока жива SSO-сессия,
пароль не нужен. Куки сохраняются в тот же `session.json`.

Читаем через документированный Atlassian API `/rest/servicedeskapi`. Без входа сайт отвечает на него 429
(«Превышено ограничение по скорости»). Клиент понимает это как «нужно войти» и проходит цепочку.

## CLI

```bash
hse-lms desk requests                      # все ваши обращения: ключ, дата, статус, тема
hse-lms desk requests --status OPEN_REQUESTS --search справк
hse-lms desk request ITSUPP-70734          # поля обращения и переписка
hse-lms desk desks                         # порталы
hse-lms desk types 186 --search общежит    # виды заявок портала
hse-lms desk fields 186 4012               # поля формы и допустимые значения
```

## SDK

```python
from hse_lms import ServiceDesk

desk = ServiceDesk()  # или ServiceDesk(lms)
for r in desk.requests(status="OPEN_REQUESTS"):
    print(r.key, r.status, r.summary)

detail = desk.request("ITSUPP-70734")
for c in detail.comments:
    print(c.created, c.author, c.body)
```

| Метод | Что возвращает |
|---|---|
| `requests(status, ownership, search, limit)` | `list[SdRequest]`: ключ, тема, статус, даты, ссылка, заполненные поля |
| `request(key)` | `SdRequestDetail`: то же плюс комментарии |
| `desks()` | `list[ServiceDeskInfo]`: порталы |
| `request_types(service_desk_id, search=None)` | `list[SdRequestType]` |
| `request_type_fields(service_desk_id, request_type_id)` | `list[SdField]`: поле, обязательность, варианты |
| `get(path, params)` | сырой JSON любого GET под `pmo.hse.ru` |

У некоторых форм поля появляются и прячутся на лету: так работают Behaviours плагина ScriptRunner, например
в заявке на соцстипендию после выбора кампуса. `request_type_fields` отдаёт их все сразу.

## MCP

`servicedesk_list_requests`, `servicedesk_get_request`, `servicedesk_list_desks`,
`servicedesk_list_request_types`, `servicedesk_get_request_type_fields`. Все только для чтения.
