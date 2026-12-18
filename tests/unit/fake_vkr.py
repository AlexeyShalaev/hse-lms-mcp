"""A fake www.hse.ru/n/vkr/api (public catalog of graduation theses) and the full-text file host."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx

from hse_lms import Vkr

FILE_URL = "https://lms.hse.ru/ap_service.php?getwork=1&guid=00000000-0000-0000-0000-000000000001"
DOCX = b"PK\x03\x04 fake docx body"

WORK_A: dict[str, Any] = {
    "id": 101,
    "show": 0,
    "year": 2024,
    "level": "Магистратура",
    "title": "Модель   прогнозирования спроса",
    "rating": 10,
    "orgUnit": {"url": "https://www.hse.ru/org/url/1001", "title": "Факультет тестовых наук"},
    "student": "Тестов Тест Тестович",
    "supervisors": [{"url": "https://www.hse.ru/org/persons/7", "name": "Руководителев Р. Р."}, {"name": " "}],
    "hasEnVersion": True,
    "learnProgram": {"title": "Науки о данных", "url": "https://hse.ru/ma/data/"},
}
WORK_B: dict[str, Any] = {
    "id": 102,
    "year": "2023",
    "level": "Бакалавриат",
    "title": "Нейросети с нуля",
    "rating": None,
    "orgUnit": None,
    "student": "-",
    "supervisors": None,
    "learnProgram": {"title": "Прикладной анализ данных"},
}
DETAIL_A = {
    **WORK_A,
    "abstract": "Цель работы\r\nпостроить модель.",
    "file": {"url": FILE_URL, "date": "2026-05-12T22:59:59"},
    "lang": "ru",
}
DETAIL_A_EN = {**DETAIL_A, "title": "Demand forecasting model", "abstract": "The aim", "lang": "en"}
DETAIL_B = {**WORK_B, "abstract": "", "file": None, "lang": "ru"}

FILTER = {
    "faculties": {
        "label": "Кампус/факультет",
        "data": [
            {
                "title": "НИУ ВШЭ - Москва",
                "id": 1,
                "faculties": [
                    {"id": 1001, "title": "Факультет тестовых наук"},
                    {"id": 1002, "title": "Факультет гуманитарных наук"},
                ],
            },
            {"title": "НИУ ВШЭ - Пермь", "id": 2, "faculties": [{"id": 2001, "title": "Пермский факультет"}]},
            "junk",
        ],
    },
    "programs": {
        "label": "Программа",
        "data": [
            {"value": "p11;p12", "title": "Науки о данных"},
            {"value": "p13", "title": "Прикладной анализ данных"},
            {"value": "p14", "title": "Анализ данных в биологии"},
        ],
    },
    "years": {"label": "Год защиты", "data": [2024, 2023, "x"]},
    "ratings": {"label": "Оценка", "data": [{"title": "От 9", "value": 9}, {"title": "10", "value": 10}]},
    "titles": {"label": "Название работы"},
}
SUGGEST = {
    "titles": ["Модель прогнозирования спроса"],
    "students": ["Тестов Тест Тестович", ""],
    "supervisors": ["Руководителев Р. Р."],
}


class FakeVkr:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], str | None]] = []
        self.search_reply: Any = None
        self.file_status = 200
        self.file_body = DOCX
        self.file_headers: dict[str, str] = {
            "content-type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "content-disposition": "attachment; filename*=UTF-8''..%2Ftestov_model.docx",
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        q = dict(parse_qsl(url.query))
        lang = request.headers.get("x-portal-language")
        self.calls.append((f"{url.hostname}{url.path}", q, lang))
        if url.hostname == "lms.hse.ru":
            return httpx.Response(self.file_status, content=self.file_body, headers=self.file_headers)
        path = url.path.removeprefix("/n/vkr/api")
        if path == "/":
            if self.search_reply is not None:
                return self._json(self.search_reply)
            if q.get("title") == "nothing":
                return self._json({"lang": "ru", "success": False, "error": {"code": 404, "message": "ВКР не найдены"}})
            return self._json(
                {
                    "lang": "ru",
                    "success": True,
                    "data": [WORK_A, WORK_B, {"id": None}],
                    "total": 12,
                    "totalPages": 2,
                    "currentPage": int(q.get("page", 1)),
                }
            )
        if path == "/filter":
            return self._json(FILTER)
        if path.lstrip("/") in SUGGEST:
            return self._json(SUGGEST[path.lstrip("/")])
        details = {"/101": DETAIL_A_EN if lang == "en" else DETAIL_A, "/102": DETAIL_B}
        if path in details:
            return self._json(details[path])
        return httpx.Response(404, text="<html>not found</html>", headers={"content-type": "text/html"})

    @staticmethod
    def _json(data: Any) -> httpx.Response:
        return httpx.Response(
            200, content=json.dumps(data).encode(), headers={"content-type": "application/json; charset=utf-8"}
        )


def make_vkr(fake: FakeVkr, **kwargs: Any) -> Vkr:
    return Vkr(transport=httpx.MockTransport(fake.handler), min_interval=0, **kwargs)
