"""离线验证真实发票标注转换、图片抽取和一致率计算。"""

import csv
import json
from pathlib import Path

from reportlab.pdfgen import canvas

from app.extraction.cache import ExtractionCache
from app.extraction.extract import extract_invoice
from app.schemas import Invoice
from eval.eval_real import compare_field, evaluate, read_cases, save_results
from eval.rate_limit import RateLimitedClient
from eval.real.compare_labels import compare_labels
from eval.real.convert_zzsfp_human import convert_annotations, convert_files, question_field
from eval.real.convert_zzsptfp import classify_ambiguous_amount, convert_directory, convert_record


# ---------- 样本与假客户端 ----------

INVOICE = Invoice(
    invoice_no="12345678", issue_date="2016-06-12", seller="销售（甲）", buyer="购买方",
    item="手机", pre_tax_amount=100, tax_rate=0.17, tax_amount=17, total_amount=117,
)


class FakeClient:
    """只记录媒体类型与字节，绝不访问网络。"""

    model = "fake"

    def __init__(self, responses: list[str | Exception]) -> None:
        self.responses = iter(responses)
        self.calls = []

    def generate_json(self, prompt, schema, pdf_bytes=None, mime_type="application/pdf"):
        self.calls.append((pdf_bytes, mime_type, prompt))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def label(image: str, **changes) -> dict:
    row = {"image": image, "label_source": "ernie", "invoice_code": "1234567890", **INVOICE.model_dump(mode="json")}
    row.update(changes)
    return row


# ---------- 标注转换 ----------

def test_convert_nested_flat_and_missing(tmp_path: Path) -> None:
    source = tmp_path / "ner"
    images = tmp_path / "images"
    source.mkdir()
    images.mkdir()
    nested = {
        "发票信息": {"发票编号": "01234567", "发票代码": "1234567890", "开票日期": "2016年06月12日"},
        "购买方信息": {"名称": "买方"}, "销售方信息": {"名称": "卖方"},
        "货物或应税劳务、服务名称": [{"名称": "手机", "税率": "17%"}, {"名称": "折行", "税率": ""}],
        "合计": {"金额": "￥100.00", "税额": "¥17.00"}, "价税合计(小写)": "117.00",
    }
    flat = {
        "发票号码": "87654321", "开票日期": "2016-06-12", "购买方": {"名称": "买"},
        "销售方": {"名称": "卖"}, "货物或应税劳务服务名称": "服务", "税率": "免税",
        "金额合计": {"金额": "100", "合计税额": "0", "价税合计（小写）": "99"},
    }
    for name, data in (("a", nested), ("b", flat), ("c", {"发票编号": "00000001"})):
        (source / f"{name}_ner.json").write_text(json.dumps({"image": "/foreign/path", "data": data}), encoding="utf-8")
    rows = convert_directory(source, tmp_path / "labels.jsonl", images, tmp_path)
    assert rows[0]["image"] == "images/a.jpg"
    assert rows[0]["label_source"] == "ernie"
    assert rows[0]["invoice_no"] == "01234567" and rows[0]["item"] == "手机"
    assert (rows[0]["pre_tax_amount"], rows[0]["tax_amount"], rows[0]["total_amount"]) == (100, 17, 117)
    assert rows[0]["tax_rate"] == 0.17 and rows[0]["label_issues"] == []
    assert rows[0]["label_notes"] == []
    assert rows[1]["tax_rate"] == 0 and "金额+税额≠价税合计" in rows[1]["label_issues"]
    assert rows[1]["invoice_code"] is None and "缺少invoice_code" in rows[1]["label_issues"]
    assert rows[2]["seller"] is None and "缺少seller" in rows[2]["label_issues"]
    assert len((tmp_path / "labels.jsonl").read_text().splitlines()) == 3


def test_missing_total_is_not_guessed() -> None:
    data = {"金额合计": {"金额合计（小写）": "￥699.00"}, "货物或应税劳务信息": {"名称": "手机", "金额": "597.44"}}
    row = convert_record(data, "image.jpg")
    assert row["pre_tax_amount"] == 597.44 and row["total_amount"] is None
    assert "缺少total_amount" in row["label_issues"]
    assert row["label_notes"] == ["金额取自唯一货物行"]


def test_unique_goods_row_and_ambiguous_total() -> None:
    detail = {"名称": "手机", "金额": "2987.18", "税额": "507.82", "税率": "17%"}
    data = {
        "发票信息": {"发票号码": "13108071", "发票代码": "4400154130"},
        "货物或应税劳务、服务信息": [detail, {"名称": "名称折行", "金额": "", "税额": ""}],
        "金额合计": {"金额总计（小写）": "￥3495.00", "金额总计（大写）": "叁仟肆佰玖拾伍圆整"},
    }
    row = convert_record(data, "b106.jpg")
    assert (row["pre_tax_amount"], row["tax_amount"], row["total_amount"]) == (2987.18, 507.82, 3495)
    assert row["label_notes"] == ["金额取自唯一货物行"]
    assert all(f"缺少{field}" not in row["label_issues"]
               for field in ("pre_tax_amount", "tax_amount", "total_amount"))
    assert classify_ambiguous_amount("￥3495.00", detail) == (None, 3495)
    assert classify_ambiguous_amount("￥2987.18", detail) == (2987.18, None)
    assert classify_ambiguous_amount("￥3000.00", detail) == (None, None)


def test_two_goods_rows_do_not_fill_missing_totals() -> None:
    data = {"货物或应税劳务信息": [
        {"名称": "手机", "金额": "100", "税额": "17"},
        {"名称": "配件", "金额": "50", "税额": "8.5"},
    ]}
    row = convert_record(data, "two.jpg")
    assert row["pre_tax_amount"] is None and row["tax_amount"] is None
    assert row["label_notes"] == []
    assert "缺少pre_tax_amount" in row["label_issues"]


def test_reversed_invoice_number_is_flagged_without_swapping() -> None:
    for number in ("4400154130", "123456789012"):
        row = convert_record({"发票编号": number, "发票代码": "12270242"}, "b1.jpg")
        assert row["invoice_no"] is None and row["invoice_code"] == "12270242"
        assert "发票号码与发票代码疑似填反" in row["label_issues"]


def test_human_question_variants_and_unmarked_fields(tmp_path: Path) -> None:
    pairs = (
        ("No", "00123456"), ("开叠日期：", "2016年06月12日"), ("名称：", "购买方"),
        ("金颈", "￥100.00"), ("税率", "17%"), ("税颜", "￥17.00"),
        ("价税合计", "￥117.00"), ("地址电话", "不应读取"),
    )
    annotations = [entry for index, (question, answer) in enumerate(pairs)
                   for entry in ({"id": index * 2, "label": "question", "transcription": question,
                                  "linking": [[index * 2, index * 2 + 1]]},
                                 {"id": index * 2 + 1, "label": "answer", "transcription": answer,
                                  "linking": [[index * 2, index * 2 + 1]]})]
    row = convert_annotations(annotations, "imgs/a.jpg")
    assert row["label_source"] == "human" and row["invoice_no"] == "00123456"
    assert row["issue_date"] == "2016-06-12" and row["buyer"] == "购买方"
    assert (row["pre_tax_amount"], row["tax_rate"], row["tax_amount"], row["total_amount"]) == (100, 0.17, 17, 117)
    assert all(row[field] is None for field in ("invoice_code", "seller", "item"))
    assert row["label_issues"] == []
    for typo in ("金颈", "全领", "金镇", "税颜", "税领", "税颈", "开日期", "开票日期："):
        assert question_field(typo) is not None
    assert question_field("地址电话") is None
    annotations[7]["transcription"] = "#100.00"
    assert "pre_tax_amount 答案含看不清的字" in convert_annotations(annotations, "imgs/a.jpg")["label_issues"]
    source = tmp_path / "zzsfp"
    (source / "imgs").mkdir(parents=True)
    for file in ("train.json", "val.json"):
        (source / file).write_text("a.jpg\t" + json.dumps(annotations, ensure_ascii=False) + "\n", encoding="utf-8")
    rows = convert_files([source / "train.json", source / "val.json"], source / "imgs", tmp_path / "labels.jsonl", tmp_path)
    assert len(rows) == 2 and rows[0]["image"] == "zzsfp/imgs/a.jpg"


# ---------- 抽取与比较 ----------

def test_image_mime_and_pdf_unchanged(tmp_path: Path) -> None:
    client = FakeClient([INVOICE.model_dump_json()] * 4)
    cache = ExtractionCache(tmp_path / "cache.db")
    for suffix, mime in (("jpg", "image/jpeg"), ("jpeg", "image/jpeg"), ("png", "image/png")):
        image = tmp_path / f"a.{suffix}"
        image.write_bytes(suffix.encode())
        result = extract_invoice(image, client, "v3", cache)
        assert result.source == "image" and result.raw_text == ""
        assert client.calls[-1][0:2] == (suffix.encode(), mime)
        assert extract_invoice(image, client, "v3", cache).cached is True
    pdf = tmp_path / "a.pdf"
    canvas.Canvas(str(pdf)).save()
    result = extract_invoice(pdf, client)
    assert result.source == "pdf" and client.calls[-1][1] == "application/pdf"


def test_comparison_tolerances_and_null() -> None:
    assert compare_field("pre_tax_amount", 100, 100.01) is True
    assert compare_field("pre_tax_amount", 100, 100.02) is False
    assert compare_field("tax_rate", 0.17, 0.171) is True
    assert compare_field("seller", "销售（甲）", "销 售(甲)") is True
    assert compare_field("item", "手机", "小米手机") is True
    assert compare_field("seller", None, "任意") is None


# ---------- 评测流程 ----------

def test_evaluate_and_disagreement_csv(tmp_path: Path) -> None:
    images = []
    for name in ("a", "b", "c"):
        image = tmp_path / f"{name}.jpg"
        image.write_bytes(name.encode())
        images.append(image.name)
    labels = [label(images[0]), label(images[1], buyer="另一购买方", tax_amount=None), label(images[2])]
    client = RateLimitedClient(FakeClient([INVOICE.model_dump_json(), INVOICE.model_dump_json(), RuntimeError("offline")]), interval=0)
    case_path = tmp_path / "real.jsonl"
    result = evaluate(labels, tmp_path, client, case_path=case_path)
    assert result["extracted"] == 2 and result["call_failures"] == 1
    assert result["field_counts"]["tax_amount"] == 1
    assert result["field_scores"]["buyer"] == 0.5
    assert result["invoice_score"] == 0.5
    assert result["metric_name"] == "与文心标注一致率"
    assert len(result["disagreements"]) == 1
    _, csv_path = save_results(result, tmp_path, "test", case_path)
    with csv_path.open(encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    assert rows[0] == {"image": "b.jpg", "field": "buyer", "model_value": "购买方", "wenxin_value": "另一购买方", "human_value": ""}
    assert [case["image"] for case in read_cases(case_path)] == ["a.jpg", "b.jpg"]
    resumed = evaluate(labels, tmp_path, RateLimitedClient(FakeClient([INVOICE.model_dump_json()]), interval=0),
                       case_path=case_path, prior_cases=read_cases(case_path))
    assert resumed["total"] == 3 and resumed["call_failures"] == 0


def test_human_metric_image_override_and_label_comparison(tmp_path: Path) -> None:
    smaller = tmp_path / "smaller"
    smaller.mkdir()
    (smaller / "a.jpg").write_bytes(b"small")
    human = label("original/a.jpg", label_source="human", seller=None, item=None, invoice_code=None)
    client = FakeClient([INVOICE.model_dump_json()])
    result = evaluate([human], tmp_path, RateLimitedClient(client, interval=0), image_dir=smaller)
    assert client.calls[0][0] == b"small"
    assert result["metric_name"] == "人工标注准确率" and result["field_counts"]["seller"] == 0
    _, csv_path = save_results(result, tmp_path, "human", tmp_path / "cases.jsonl")
    assert "human_label_value" in csv_path.read_text(encoding="utf-8-sig")
    ernie = label("reduced/a.jpg", buyer="不同购买方")
    checked = compare_labels({"a.jpg": human}, {"a.jpg": ernie})
    assert checked["field_counts"]["seller"] == 0
    assert checked["field_agreement_with_human"]["buyer"] == 0
    assert checked["disagreements"][0]["field"] == "buyer"


def test_human_money_fixes_ocr_misread_currency_sign():
    """人工标注里 ￥ 被认成别的字、小数点被认成 - 时，数字清楚就接受。"""
    from eval.real.convert_zzsfp_human import human_money

    assert human_money("手2987.18") == 2987.18
    assert human_money("鄂507.82") == 507.82
    assert human_money("￥3495-00") == 3495.0
    assert human_money("手29#7.18") is None
    assert human_money("约2987") is None
