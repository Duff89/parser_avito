from unittest.mock import MagicMock, patch

from dto import AvitoConfig
from models import Item
from parser.http.client import HttpClient
from parser_cls import AvitoParse


PAYLOAD = {
    "success": {
        "mobile": {
            "description": "  Полное описание\nи вторая строка  ",
            "stats": {"views": {"total": 1198, "today": 9}},
        }
    }
}


def make_parser(*, views=False, description=False):
    parser = AvitoParse.__new__(AvitoParse)
    parser.config = AvitoConfig(
        urls=["https://www.avito.ru/test"],
        parse_views=views,
        parse_description=description,
    )
    parser.stop_event = None
    parser.proxy = MagicMock()
    parser.proxy.get_httpx_proxy.return_value = "http://user:pass@proxy.example:8080"
    parser.good_request_count = 0
    parser.bad_request_count = 0
    return parser


def test_card_request_uses_cookie_aware_client_and_mobile_headers():
    client = HttpClient.__new__(HttpClient)
    client.request = MagicMock()
    response = MagicMock()
    response.status_code = 200
    response.text = '{"success": {}}'
    response.json.return_value = PAYLOAD
    client.request.return_value = response

    payload = client.fetch_item_data(8367324903)

    assert payload == PAYLOAD
    client.request.assert_called_once()
    args, kwargs = client.request.call_args
    assert args == ("GET", "https://m.avito.ru/api/1/card/items/8367324903")
    headers = kwargs["headers"]
    assert headers["accept"] == "application/json, text/plain, */*"
    assert headers["referer"] == "https://m.avito.ru/"
    assert headers["sec-ch-ua-mobile"] == "?1"
    assert headers["sec-ch-ua-platform"] == '"Android"'
    assert "Mobile Safari" in headers["user-agent"]


def test_card_request_logs_status_code():
    client = HttpClient.__new__(HttpClient)
    client.request = MagicMock()
    response = MagicMock(status_code=200, text='{"success": {}}')
    response.json.return_value = PAYLOAD
    client.request.return_value = response

    with patch("parser.http.client.logger.info") as log_info:
        assert client.fetch_item_data(8367324903) == PAYLOAD

    log_info.assert_called_once_with("Карточка 8367324903: HTTP 200")


def test_card_request_delegates_errors_to_cookie_aware_client():
    parser = make_parser()
    parser.http = MagicMock()
    parser.http.fetch_item_data.side_effect = RuntimeError("HTTP requests were unsuccessful")
    ad = Item(id=8367324903)

    assert parser._enrich_ads([ad], views=True, description=False) == [ad]

    parser.http.fetch_item_data.assert_called_once_with(8367324903)
    assert parser.bad_request_count == 1
    assert parser.good_request_count == 0


def test_views_and_description_use_one_card_request():
    parser = make_parser(views=True, description=True)
    parser.http = MagicMock()
    parser.http.fetch_item_data.return_value = PAYLOAD
    ad = Item(id=8367324903, description="Короткий текст...")

    with patch("parser_cls.time.sleep"):
        parser.parse_description(parser.parse_views([ad]))

    assert ad.description == "Полное описание\nи вторая строка"
    assert (ad.total_views, ad.today_views) == (1198, 9)
    parser.http.fetch_item_data.assert_called_once_with(8367324903)


def test_views_log_id_progress_and_counts():
    parser = make_parser(views=True)
    parser.http = MagicMock()
    parser.http.fetch_item_data.return_value = PAYLOAD
    ads = [Item(id=1224335), Item(id=1224336)]

    with patch("parser_cls.time.sleep"), patch("parser_cls.logger.info") as log_info:
        parser.parse_views(ads)

    log_info.assert_any_call("id 1224335 (1/2) - 1198 просмотров всего, 9 сегодня")
    log_info.assert_any_call("id 1224336 (2/2) - 1198 просмотров всего, 9 сегодня")


def test_description_only_does_not_set_views():
    parser = make_parser(description=True)
    parser.http = MagicMock()
    parser.http.fetch_item_data.return_value = PAYLOAD
    ad = Item(id=8367324903, description="Короткий текст...")

    with patch("parser_cls.time.sleep"):
        parser.parse_description([ad])

    assert ad.description == "Полное описание\nи вторая строка"
    assert ad.total_views is None
    assert ad.today_views is None


def test_mobile_stats_from_sample_response():
    payload = {
        "success": {
            "mobile": {"stats": {"views": {"today": 36, "total": 66056}}}
        }
    }

    assert AvitoParse._extract_item_details(payload) == (None, 66056, 36)


def test_view_response_falls_back_to_card_stats():
    payload = {
        "success": {
            "view": {
                "scenario": {
                    "beduin": {
                        "main": {
                            "params": {
                                "metaDataAndStats": {
                                    "views": {"total": "1 529 просмотров"}
                                },
                                "description": {
                                    "segments": [{"text": "Полное описание"}]
                                },
                            }
                        }
                    }
                }
            }
        }
    }

    assert AvitoParse._extract_item_details(payload) == (
        "Полное описание", 1529, None
    )


def test_missing_stats_does_not_break_description():
    assert AvitoParse._extract_item_details(
        {"success": {"mobile": {"description": "Текст"}}}
    ) == ("Текст", None, None)


def test_unicode_digits_in_views_do_not_break_extraction():
    payload = {
        "success": {
            "mobile": {
                "stats": {"views": {"total": "1 198", "today": "0"}},
                "description": "Текст",
            }
        }
    }

    assert AvitoParse._extract_item_details(payload) == ("Текст", 1198, 0)


def test_zero_today_views_is_not_treated_as_missing():
    payload = {
        "success": {
            "view": {
                "scenario": {
                    "beduin": {
                        "main": {
                            "params": {
                                "metaDataAndStats": {"views": {"today": 0, "total": 5}}
                            }
                        }
                    }
                }
            }
        }
    }

    assert AvitoParse._extract_item_details(payload) == (None, 5, 0)
