"""The settings that decide whether and how the hub sends mail."""

import pytest

from contracting_hub.config import load_settings

HUB = {
    "CONTRACTING_HUB_ENV": "production",
    "CONTRACTING_HUB_PUBLIC_URL": "https://hub.example.test",
    "SMTP_HOST": "smtp.example.test",
    "CONTACT_EMAIL_FROM": "hub@example.test",
}


def _settings(tmp_path, **changes):
    return load_settings(project_root=tmp_path, environ={**HUB, **changes})


def test_the_defaults_are_those_of_the_main_website(tmp_path) -> None:
    settings = _settings(tmp_path)

    assert settings.mail_problems == ()
    assert not settings.prints_mail
    assert (settings.mail.port, settings.mail.use_tls, settings.mail.use_ssl) == (587, True, False)
    assert settings.mail.sender == "hub@example.test"


def test_every_smtp_setting_is_read(tmp_path) -> None:
    mail = _settings(
        tmp_path,
        SMTP_PORT="465",
        SMTP_USERNAME="mailer@example.test",
        SMTP_PASSWORD=" secret ",
        SMTP_USE_TLS="off",
        SMTP_USE_SSL="Yes",
        CONTACT_EMAIL_FROM="",
    ).mail

    assert (mail.host, mail.port, mail.username) == (
        "smtp.example.test",
        465,
        "mailer@example.test",
    )
    assert (mail.password, mail.use_tls, mail.use_ssl) == ("secret", False, True)
    assert mail.sender == "mailer@example.test"
    assert "secret" not in repr(mail)


@pytest.mark.parametrize("word", ["", "of", "flase", "2"])
def test_a_typo_never_turns_encryption_off(tmp_path, word) -> None:
    assert _settings(tmp_path, SMTP_USE_TLS=word).mail.use_tls


@pytest.mark.parametrize("port", ["", "smtp", "0", "-1", "65536", "70000", "2.5"])
def test_an_unusable_port_becomes_the_default(tmp_path, port) -> None:
    assert _settings(tmp_path, SMTP_PORT=port).mail.port == 587


def test_a_sender_may_carry_a_name_on_one_line(tmp_path) -> None:
    settings = _settings(tmp_path, CONTACT_EMAIL_FROM="Xian Hub\r\n <hub@example.test>")

    assert settings.mail.sender == "Xian Hub <hub@example.test>"
    assert settings.mail_problems == ()


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({"SMTP_HOST": " "}, "SMTP_HOST"),
        ({"SMTP_USERNAME": "mailer"}, "SMTP_PASSWORD"),
        ({"CONTACT_EMAIL_FROM": ""}, "CONTACT_EMAIL_FROM"),
        ({"CONTACT_EMAIL_FROM": "hub"}, "CONTACT_EMAIL_FROM"),
        ({"CONTRACTING_HUB_PUBLIC_URL": ""}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "hub.example.test"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "ftp://hub.example.test"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://[x"}, "CONTRACTING_HUB_PUBLIC_URL"),
        (
            {"CONTRACTING_HUB_PUBLIC_URL": "https://hub.example.test/x"},
            "CONTRACTING_HUB_PUBLIC_URL",
        ),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://a b.test"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://:8443"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://a.test:99999"}, "CONTRACTING_HUB_PUBLIC_URL"),
        ({"CONTRACTING_HUB_PUBLIC_URL": "https://hub@a.test"}, "CONTRACTING_HUB_PUBLIC_URL"),
    ],
)
def test_a_missing_or_unusable_setting_is_named(tmp_path, changes, named) -> None:
    settings = _settings(tmp_path, **changes)

    [problem] = settings.mail_problems
    assert problem.startswith(named)
    assert not settings.prints_mail


def test_the_public_url_has_no_slash_at_the_end(tmp_path) -> None:
    settings = _settings(tmp_path, CONTRACTING_HUB_PUBLIC_URL="https://hub.example.test:8443/")

    assert settings.public_url == "https://hub.example.test:8443"


def test_development_prints_mails_until_a_server_is_set(tmp_path) -> None:
    local = load_settings(project_root=tmp_path, environ={})
    assert local.prints_mail
    assert local.mail_problems == ()
    assert local.public_url == "http://localhost:3000"

    assert not _settings(tmp_path, CONTRACTING_HUB_ENV="development").prints_mail


def test_production_without_mail_settings_loads_and_names_everything(tmp_path) -> None:
    settings = load_settings(project_root=tmp_path, environ={"CONTRACTING_HUB_ENV": "production"})

    assert [problem.split()[0] for problem in settings.mail_problems] == [
        "SMTP_HOST",
        "CONTACT_EMAIL_FROM",
        "CONTRACTING_HUB_PUBLIC_URL",
    ]
