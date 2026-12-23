"""Legal pages (privacy, terms, and specified commercial transactions)."""

import pytest

from app import create_app
from config.app_config import AppConfig


@pytest.fixture
def client():
    app, _ = create_app()
    app.config["TESTING"] = True
    return app.test_client()


@pytest.mark.parametrize(
    "path,needle",
    [
        ("/legal/sct", "特定商取引法"),
        ("/legal/privacy", "プライバシーポリシー"),
        ("/legal/terms", "利用規約"),
    ],
)
def test_legal_pages_ok(client, path, needle):
    res = client.get(path)
    assert res.status_code == 200
    text = res.get_data(as_text=True)
    assert needle in text
    assert "/legal/privacy" in text
    assert "/legal/terms" in text
    assert 'href="/legal/sct"' in text


def test_legal_pages_are_indexable(client):
    for path in ("/legal/sct", "/legal/privacy", "/legal/terms"):
        text = client.get(path).get_data(as_text=True)
        assert 'content="index, follow"' in text


def test_legal_pages_avoid_ai_summary_label(client):
    for path in ("/legal/sct", "/legal/privacy", "/legal/terms"):
        text = client.get(path).get_data(as_text=True)
        assert "AI サマリー" not in text
        assert "AIサマリー" not in text


def test_sitemap_includes_privacy_terms_sct(client):
    res = client.get("/sitemap.xml")
    assert res.status_code == 200
    text = res.get_data(as_text=True)
    assert "/legal/sct" in text
    assert "/legal/privacy" in text
    assert "/legal/terms" in text


def test_privacy_names_gumroad_not_payjp_as_processor(client):
    privacy = client.get("/legal/privacy").get_data(as_text=True)
    terms = client.get("/legal/terms").get_data(as_text=True)
    assert "Gumroad" in privacy
    assert "Resend" in privacy
    assert "PAY.JP" not in privacy
    assert "お試し購入" not in privacy
    assert "購入・問い合わせ" in privacy
    assert "Gumroad" in terms
    sct = client.get("/legal/sct").get_data(as_text=True)
    assert "Gumroad" in sct
    assert "月額" in sct
    assert "お試し" not in sct
    assert "PAY.JP" not in sct


def test_about_footer_links_sct(client):
    text = client.get("/about").get_data(as_text=True)
    assert 'href="/legal/sct"' in text
    assert 'href="/legal/privacy"' in text
    assert 'href="/legal/terms"' in text


def test_sct_page_omits_identity_and_offers_disclosure_on_request(client, monkeypatch):
    monkeypatch.setattr(AppConfig, "LEGAL_SELLER_NAME", "SCT_TEST_SELLER_NAME_XYZ")
    monkeypatch.setattr(AppConfig, "LEGAL_OPERATOR_NAME", "SCT_TEST_OPERATOR_NAME_XYZ")
    monkeypatch.setattr(AppConfig, "LEGAL_ADDRESS", "SCT_TEST_ADDRESS_XYZ")
    monkeypatch.setattr(AppConfig, "LEGAL_PHONE", "SCT_TEST_PHONE_XYZ")
    monkeypatch.setattr(AppConfig, "LEGAL_EMAIL", "sct-test@example.com")

    html = client.get("/legal/sct").get_data(as_text=True)
    privacy = client.get("/legal/privacy").get_data(as_text=True)

    assert "SCT_TEST_SELLER_NAME_XYZ" not in html
    assert "SCT_TEST_OPERATOR_NAME_XYZ" not in html
    assert "SCT_TEST_ADDRESS_XYZ" not in html
    assert "SCT_TEST_PHONE_XYZ" not in html
    assert "sct-test@example.com" in html
    assert "遅滞なく開示" in html
    assert "販売事業者名" in html
    assert "所在地" in html
    assert "sct-test@example.com" in privacy
    assert "SCT_TEST_ADDRESS_XYZ" not in privacy
    assert "SCT_TEST_SELLER_NAME_XYZ" not in privacy
