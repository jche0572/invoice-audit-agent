"""检查合成数据本身是对的：标准答案要和数据里实际注入的错误一致。

如果这里出错，后面所有评测数字都不可信，所以先测它。
"""

import json
from pathlib import Path

import pytest

from app.policy_rules import rules_for
from app.schemas import Category, Claim, Decision, ErrorType, Label
from data.generate import (
    CATEGORY_SPEC,
    NON_REIMBURSABLE_ITEMS,
    generate,
)

N = 40


@pytest.fixture(scope="module")
def dataset(tmp_path_factory) -> tuple[Path, list[Claim], list[Label], set[str]]:
    out = tmp_path_factory.mktemp("gen")
    generate(n=N, seed=123, error_rate=0.5, out_dir=out)
    claims = [Claim.model_validate_json(line) for line in (out / "claims.jsonl").read_text("utf-8").splitlines()]
    labels = [Label.model_validate_json(line) for line in (out / "labels.jsonl").read_text("utf-8").splitlines()]
    history = {h["invoice_no"] for h in json.loads((out / "reimbursed_history.json").read_text("utf-8"))}
    return out, claims, labels, history


def item_category(item: str) -> Category | None:
    """根据发票项目反查所属类别；不予报销项目返回 None。"""
    for cat, spec in CATEGORY_SPEC.items():
        if item in spec["items"]:
            return cat
    return None


def amounts_balance(label: Label) -> bool:
    inv = label.invoice
    sum_ok = abs(inv.pre_tax_amount + inv.tax_amount - inv.total_amount) <= 0.01
    tax_ok = abs(inv.pre_tax_amount * inv.tax_rate - inv.tax_amount) <= 0.01
    return sum_ok and tax_ok


def within_limit(claim: Claim, label: Label) -> bool:
    total = label.invoice.total_amount
    rules = rules_for(claim.submit_date)
    if claim.category == Category.MEAL and claim.attendees:
        return total / claim.attendees <= rules.meal_limit_per_person
    if claim.category == Category.HOTEL and claim.nights:
        limit = rules.hotel_limit.tier1 if claim.city in rules.tier1_cities else rules.hotel_limit.other
        return total / claim.nights <= limit
    if claim.category == Category.TRANSPORT:
        return total <= rules.transport_limit
    if claim.category == Category.OFFICE:
        return total <= rules.office_limit
    return True


def test_files_exist(dataset):
    out, claims, labels, _ = dataset
    assert len(claims) == len(labels) == N
    for claim in claims:
        assert (out / claim.invoice_file).exists()


def test_every_error_type_present(dataset):
    _, _, labels, _ = dataset
    seen = {e for label in labels for e in label.error_types}
    assert seen == set(ErrorType)


def test_clean_samples_have_no_problems(dataset):
    """没有注入错误的样本，必须真的挑不出毛病，否则会被误判为驳回。"""
    _, claims, labels, history = dataset
    for claim, label in zip(claims, labels):
        if label.error_types:
            continue
        assert label.expected_decision == Decision.APPROVE
        assert amounts_balance(label), claim.claim_id
        assert claim.claim_amount == label.invoice.total_amount, claim.claim_id
        assert (claim.submit_date - label.invoice.issue_date).days <= rules_for(claim.submit_date).expiry_days, claim.claim_id
        assert within_limit(claim, label), claim.claim_id
        assert label.invoice.invoice_no not in history, claim.claim_id
        assert item_category(label.invoice.item) == claim.category, claim.claim_id


def test_injected_errors_are_real(dataset):
    """每种注入的错误，在数据里都要能被客观检查出来。"""
    _, claims, labels, history = dataset
    banned = {item for item, _ in NON_REIMBURSABLE_ITEMS}
    for claim, label in zip(claims, labels):
        inv = label.invoice
        for err in label.error_types:
            if err == ErrorType.EXPIRED:
                assert (claim.submit_date - inv.issue_date).days > rules_for(claim.submit_date).expiry_days
            elif err == ErrorType.DUPLICATE:
                assert inv.invoice_no in history
            elif err == ErrorType.CLAIM_MISMATCH:
                assert claim.claim_amount != inv.total_amount
            elif err == ErrorType.AMOUNT_MISMATCH:
                assert not amounts_balance(label)
            elif err == ErrorType.OVER_LIMIT:
                assert not within_limit(claim, label)
            elif err == ErrorType.NON_REIMBURSABLE:
                assert inv.item in banned
            elif err == ErrorType.CATEGORY_MISMATCH:
                assert item_category(inv.item) not in (None, claim.category)
                assert label.expected_decision == Decision.HUMAN_REVIEW


def test_each_sample_has_single_error(dataset):
    """每条样本只注入一种错误，评测时才能分清是哪条规则起作用。"""
    _, claims, labels, history = dataset
    for claim, label in zip(claims, labels):
        if not label.error_types:
            continue
        err = label.error_types[0]
        inv = label.invoice
        if err != ErrorType.EXPIRED:
            assert (claim.submit_date - inv.issue_date).days <= rules_for(claim.submit_date).expiry_days, claim.claim_id
        if err != ErrorType.DUPLICATE:
            assert inv.invoice_no not in history, claim.claim_id
        if err != ErrorType.AMOUNT_MISMATCH:
            assert amounts_balance(label), claim.claim_id
        if err != ErrorType.OVER_LIMIT:
            assert within_limit(claim, label), claim.claim_id


def detect_errors(claim: Claim, label: Label, history: set[str]) -> set[ErrorType]:
    """用客观规则从数据里把所有错误都找出来，不看标准答案。"""
    inv = label.invoice
    found = set()
    if (claim.submit_date - inv.issue_date).days > rules_for(claim.submit_date).expiry_days:
        found.add(ErrorType.EXPIRED)
    if inv.invoice_no in history:
        found.add(ErrorType.DUPLICATE)
    if claim.claim_amount != inv.total_amount:
        found.add(ErrorType.CLAIM_MISMATCH)
    if not amounts_balance(label):
        found.add(ErrorType.AMOUNT_MISMATCH)
    if not within_limit(claim, label):
        found.add(ErrorType.OVER_LIMIT)
    if claim.claim_amount > rules_for(claim.submit_date).large_amount:
        found.add(ErrorType.LARGE_AMOUNT)
    if claim.invoice_no != inv.invoice_no:
        found.add(ErrorType.INVOICE_NO_MISMATCH)
    cat = item_category(inv.item)
    if cat is None:
        found.add(ErrorType.NON_REIMBURSABLE)
    elif cat != claim.category:
        found.add(ErrorType.CATEGORY_MISMATCH)
    return found


@pytest.mark.parametrize("seed", range(30))
def test_labels_match_data_across_seeds(seed):
    """多个随机种子下，数据里实际存在的错误必须和标准答案完全一致（不多不少）。

    曾经抓到过的 bug：篡改价税合计时，顺带让人均超标，多出一个没标注的错误。
    这里不渲染 PDF，只测数据，所以跑得很快。
    """
    import random

    from data.generate import build_sample, new_invoice_no

    rng = random.Random(seed)
    used: set[str] = set()
    history = [new_invoice_no(rng, used) for _ in range(10)]
    cases: list[ErrorType | None] = [None, *ErrorType]
    for i in range(50):
        err = cases[i % len(cases)]
        claim, label = build_sample(i, err, rng, used, history)
        assert detect_errors(claim, label, set(history)) == set(label.error_types), (seed, i, err)


def test_same_seed_is_reproducible(tmp_path):
    generate(n=10, seed=7, error_rate=0.5, out_dir=tmp_path / "a")
    generate(n=10, seed=7, error_rate=0.5, out_dir=tmp_path / "b")
    a = (tmp_path / "a" / "labels.jsonl").read_text("utf-8")
    b = (tmp_path / "b" / "labels.jsonl").read_text("utf-8")
    assert a == b
