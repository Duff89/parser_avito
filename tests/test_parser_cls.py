import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from dto import AvitoConfig
from models import Item, IvaStep, IvaComponent
from parser_cls import AvitoParse


def test_add_promotion_to_ads():
    step_null_vas = IvaStep(
        componentData=IvaComponent(component="c", payload=None),
        payload={"vas": None},
        default=False
    )
    step_promoted = IvaStep(
        componentData=IvaComponent(component="c", payload=None),
        payload={"vas": [{"title": "Продвинуто"}]},
        default=False
    )

    ad1 = Item(id=1, iva=None)
    ad2 = Item(id=2, iva={"DateInfoStep": [step_null_vas]})
    ad3 = Item(id=3, iva={"DateInfoStep": [step_promoted]})

    ads = AvitoParse._add_promotion_to_ads([ad1, ad2, ad3])

    assert ads[0].isPromotion is False
    assert ads[1].isPromotion is False
    assert ads[2].isPromotion is True


def test_parse_does_not_set_gui_stop_event_on_one_time_start():
    """
    GUI сам закрывает окно после одиночного запуска. Если parser.parse()
    выставляет общий stop_event, воркер выходит по нему раньше и окно остаётся.
    """
    stop_event = threading.Event()
    config = AvitoConfig(
        urls=[],
        output_dir=Path("result"),
        one_time_start=True,
    )

    parser = AvitoParse.__new__(AvitoParse)
    parser.config = config
    parser.stop_event = stop_event
    parser.notifier = MagicMock()
    parser.good_request_count = 0
    parser.bad_request_count = 0
    parser.result_storage = MagicMock()

    with patch("parser_cls.build_result_storage", return_value=MagicMock()):
        parser.parse()

    parser.notifier.notify.assert_called_once()
    assert stop_event.is_set() is False


def test_clean_null_ads_drops_non_numeric_ids():
    ad_int = Item(id=101)
    ad_none = Item(id=None)
    ad_zero = Item(id=0)
    ad_dict = Item(id={"id": 7})

    cleaned = AvitoParse._clean_null_ads([ad_int, ad_none, ad_zero, ad_dict])
    assert [ad.id for ad in cleaned] == [101]


def test_clean_null_ads():
    ad1 = Item(id=101)
    ad2 = Item(id=None)
    ad3 = Item(id=0)

    cleaned = AvitoParse._clean_null_ads([ad1, ad2, ad3])
    assert len(cleaned) == 1
    assert cleaned[0].id == 101


def test_is_viewed_handles_none_price():
    parser = AvitoParse.__new__(AvitoParse)
    parser.db_handler = MagicMock()
    parser.db_handler.record_exists.return_value = True

    ad_none_price = Item(id=555, priceDetailed=None)
    result = parser.is_viewed(ad_none_price)

    assert result is True
    parser.db_handler.record_exists.assert_called_once_with(record_id=555, price=0)


def test_html_fallback_sets_seller_name_and_description():
    parser = AvitoParse.__new__(AvitoParse)
    parser.stop_event = None
    parser.good_request_count = 0
    parser.bad_request_count = 0
    parser.http = MagicMock()
    parser.http.fetch_item_data.side_effect = RuntimeError("blocked")

    ad = Item(id=1, urlPath="/item/1", description="анонс")
    html = (
        '<div data-marker="seller-info/name">Иван</div>'
        '<div data-marker="item-description/text">Полное описание</div>'
    )
    parser.fetch_data = lambda url: html

    with patch("parser_cls.time.sleep"):
        parser._enrich_ads([ad], views=False, description=True)

    assert ad.sellerName == "Иван"
    assert ad.description == "Полное описание"
