from app import fields

ENUMS = {}


def setup_module(_):
    fields.F_TYPE, fields.F_NAME, fields.F_AREA, fields.F_DISCOUNT, fields.F_MANAGER = 1, 2, 3, 4, 5
    fields.MANAGERS = {"Иван": ["иван", "ваня"], "Мария": ["мария", "маша"]}
    ENUMS.update({1: {"Ламинат": 11, "Плинтус": 12, "Другое": 13}, 5: {"Иван": 51, "Мария": 52}})


def test_only_known_values_go_to_crm():
    data = {"product_types": ["Ламинат", "Мебель"], "product_name": " Quick-Step Impressive ", "area": "38 м²",
            "discount": None, "manager_name": "Ваня"}
    out = fields.to_amo(data, ENUMS)
    assert out[1] == [{"enum_id": 11}]                       # «Мебель» нет в списке CRM — отброшено
    assert out[2] == [{"value": "Quick-Step Impressive"}]
    assert out[3] == [{"value": "38 м²"}]
    assert 4 not in out                                      # скидку не называли
    assert out[5] == [{"enum_id": 51}]                       # «Ваня» -> «Иван»


def test_unknown_or_ambiguous_manager_is_skipped():
    assert fields.manager_enum("Пётр") is None
    assert fields.manager_enum(None) is None


def test_filled_fields_are_not_overwritten():
    update = {1: [{"enum_id": 11}], 2: [{"value": "x"}]}
    lead = {"custom_fields_values": [{"field_id": 2, "values": [{"value": "вписал менеджер"}]}]}
    assert fields.only_empty(update, lead) == {1: [{"enum_id": 11}]}


def test_describe_for_logs():
    assert fields.describe({1: [{"enum_id": 12}], 3: [{"value": "6 м²"}]}, ENUMS) == {"Тип товара": "Плинтус", "Метраж": "6 м²"}
