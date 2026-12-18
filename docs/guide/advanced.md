# Свой сервер и сдача заданий

## MCP-сервер по HTTP

Один сервер обслуживает один аккаунт. На нелокальном адресе сервер не запустится без `HSE_LMS_MCP_TOKEN`
(или явного `--no-auth`, если перед ним стоит ваша собственная авторизация).

```bash
docker run -d --name hse-lms -p 8000:8000 \
  -e HSE_LMS_MCP_TOKEN="$(openssl rand -hex 32)" \
  -e HSE_LMS_USERNAME=you@edu.hse.ru \
  -e HSE_LMS_PASSWORD_FILE=/run/secrets/hse_password \
  -v hse-lms-data:/data \
  -v ./hse_password:/run/secrets/hse_password:ro \
  ghcr.io/alexeyshalaev/hse-lms-mcp:latest
```

Клиент подключается к `https://<ваш-хост>/mcp` с заголовком `Authorization: Bearer <токен>`. Ставьте сервер за HTTPS:
Caddy, nginx или ingress. В образе сессия лежит в томе `/data`, скачанные файлы в `/data/downloads`.

Без Docker:

```bash
HSE_LMS_MCP_TOKEN=... hse-lms-mcp --transport http --host 0.0.0.0 --port 8000
```

## Сдача заданий

Сдача задания:

- SDK: `Lms(allow_write=True).submit_assignment(cmid, ["report.pdf"])`;
- CLI: `hse-lms submit <cmid> report.pdf` покажет задание и спросит подтверждение (`--yes` пропускает вопрос);
  `--replace` заменяет уже сданные файлы;
- MCP: инструмент `submit_assignment` включён по умолчанию; отключается `HSE_LMS_DISABLED_TOOLS=submit_assignment`,
  `HSE_LMS_READ_ONLY=1` или `HSE_LMS_ALLOW_SUBMIT=0`. Для удалённого сервера файлы передаются в base64
  (`files: [{name, content_base64}]`), `replace: true` заменяет сданное.

Что происходит:

1. Если в ответе уже есть файлы, сдача отклоняется, пока не передан `replace=True` (`--replace` в CLI).
2. Число файлов, размер и расширения проверяются по настройкам задания до загрузки, ещё до любых изменений.
3. При замене старые файлы удаляются из черновой копии ответа. Если черновик не совпадает со сданным,
   ничего не трогается и будет `SubmissionError`.
4. Новые файлы загружаются в черновую область, форма сохраняется одним запросом: до сохранения сданный
   ответ в LMS не меняется.
5. Каждый файл скачивается обратно и сверяется по SHA-256; при замене проверяется, что старых файлов не осталось.
   Если что-то не так, будет `SubmissionError`.

Если задание требует отдельной кнопки «Отправить на проверку», в статусе будет `needs_final_submit: true`.
Нажмите её в браузере.

## Как устроен вход

```text
edu.hse.ru/auth/oidckc/
  -> saml.hse.ru/realms/hse (Keycloak, client smart-lms-edu, response_mode=form_post)
     -> форма входа, если SSO-сессии нет
  -> POST обратно на edu.hse.ru/auth/oidckc/
  -> новая MoodleSession
```

- Сессия Moodle умирает примерно через 8 часов простоя, SSO-сессия Keycloak живёт дольше. Пока она жива, новая
  `MoodleSession` выдаётся без пароля.
- Клиент идёт только по https на edu.hse.ru и saml.hse.ru. Любой другой редирект даёт `UnsafeRedirectError`.
  У `Sop`, `ServiceDesk` и `Lk` свои списки: lms.hse.ru и lk.hse.ru, pmo.hse.ru, lk.hse.ru, плюс saml.hse.ru.
- Та же SSO-сессия Keycloak открывает lk.hse.ru и lms.hse.ru (client `elk`) и pmo.hse.ru (client `jira-pmo-openid`),
  поэтому `Sop`, `ServiceDesk` и `Lk` переиспользуют клиент `Lms` и его `session.json`.
- Если Keycloak покажет второй фактор, капчу или незнакомую страницу, будет `LoginError` с названием страницы.

## Тесты своего кода

`Lms(transport=httpx.MockTransport(handler))` подменяет сеть целиком: так устроены тесты самой библиотеки.
