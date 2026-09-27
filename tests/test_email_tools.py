import email
from email.header import decode_header, make_header
import smtplib
import unittest
from unittest.mock import MagicMock, patch
from tools.email_tools import (
    HEAL_EMOJI,
    SEVERITY_EMOJI,
    build_email_html,
    mock_email_notify,
    send_email_notification,
)


class TestEmailTools(unittest.TestCase):
    """Comprehensive tests for HTML alert generation and SMTP notification tools."""

    def test_severity_emoji_keys(self):
        self.assertEqual(set(SEVERITY_EMOJI.keys()), {"critical", "high", "medium", "low"})

    def test_heal_emoji_keys(self):
        self.assertEqual(set(HEAL_EMOJI.keys()), {"healed", "heal_failed", "skipped", "idle"})

    def test_build_email_html_contains_dashboard_name(self):
        html = build_email_html(
            "Order Lifecycle", "failed", "healed", "Null key", "fct_orders", 0.92, "high", "Rebuild model"
        )
        self.assertIn("Order Lifecycle", html)

    def test_build_email_html_contains_uppercased_statuses(self):
        html = build_email_html(
            "Revenue", "degraded", "heal_failed", "Timeout", "fct_revenue", 0.75, "critical", "Check warehouse"
        )
        self.assertIn("DEGRADED", html)
        self.assertIn("HEAL_FAILED", html)
        self.assertIn("CRITICAL", html)

    def test_build_email_html_formats_confidence_percentage(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.87, "medium", "Fix"
        )
        self.assertIn("87%", html)

    def test_build_email_html_failed_uses_red_color(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.9, "high", "Fix"
        )
        self.assertIn("color:red", html)

    def test_build_email_html_degraded_uses_orange_color(self):
        html = build_email_html(
            "Dash", "degraded", "healed", "Cause", "fct_orders", 0.9, "medium", "Fix"
        )
        self.assertIn("color:orange", html)

    def test_build_email_html_list_fix_recommendation_renders_ol(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.9, "high", ["Step 1", "Step 2"]
        )
        self.assertIn("<ol><li>Step 1</li><li>Step 2</li></ol>", html)

    def test_build_email_html_string_fix_recommendation_renders_paragraph(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.9, "high", "Run dbt build"
        )
        self.assertIn("<p>Run dbt build</p>", html)

    def test_build_email_html_empty_fix_recommendation_uses_default_text(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.9, "high", ""
        )
        self.assertIn("See logs for details", html)

    def test_build_email_html_none_model_displays_na(self):
        html = build_email_html(
            "Dash", "failed", "skipped", "Gateway down", None, 0.5, "critical", "Restart gateway"
        )
        self.assertIn("N/A", html)

    def test_build_email_html_unknown_severity_falls_back(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.8, "unknown_sev", "Fix"
        )
        self.assertIn("UNKNOWN_SEV", html)

    def test_build_email_html_unknown_heal_status_falls_back(self):
        html = build_email_html(
            "Dash", "failed", "mystery", "Cause", "fct_orders", 0.8, "low", "Fix"
        )
        self.assertIn("MYSTERY", html)

    def test_build_email_html_includes_root_cause(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Upstream raw_orders schema drift", "fct_orders", 0.95, "high", "Fix"
        )
        self.assertIn("Upstream raw_orders schema drift", html)

    def test_build_email_html_is_valid_html_wrapper(self):
        html = build_email_html(
            "Dash", "failed", "healed", "Cause", "fct_orders", 0.95, "high", "Fix"
        )
        self.assertIn("<html>", html)
        self.assertIn("</html>", html)

    def test_mock_email_notify_returns_mock_success(self):
        res = mock_email_notify("Order Lifecycle", "failed", "healed")
        self.assertEqual(res, {"success": True, "message": "mock"})

    def test_send_email_notification_falls_back_to_mock_when_sender_empty(self):
        with patch("tools.email_tools.EMAIL_SENDER", ""), patch("tools.email_tools.EMAIL_PASSWORD", "secret"):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)
        self.assertEqual(res, {"success": True, "message": "mock"})

    def test_send_email_notification_falls_back_to_mock_when_password_empty(self):
        with patch("tools.email_tools.EMAIL_SENDER", "a@b.com"), patch("tools.email_tools.EMAIL_PASSWORD", ""):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)
        self.assertEqual(res, {"success": True, "message": "mock"})

    def test_send_email_notification_smtp_success(self):
        mock_server = MagicMock()
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "app-pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "recv@example.com"),
            patch("tools.email_tools.SMTP_HOST", "smtp.example.com"),
            patch("tools.email_tools.SMTP_PORT", 587),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification(
                "Order Dash", "failed", "healed", "Null key", "fct_orders", 0.91, "critical", "Rebuild"
            )

        self.assertTrue(res["success"])
        self.assertIn("recv@example.com", res["message"])
        mock_smtp_cls.assert_called_once_with("smtp.example.com", 587)
        mock_server.starttls.assert_called_once()
        mock_server.login.assert_called_once_with("sender@example.com", "app-pass")
        mock_server.sendmail.assert_called_once()

    def test_send_email_notification_smtp_subject_contains_severity_and_dashboard(self):
        mock_server = MagicMock()
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "app-pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "recv@example.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            send_email_notification("Supply Chain", "degraded", "healed", "Slow query", "fct_supply_chain", 0.8, "medium")

        raw_msg = mock_server.sendmail.call_args[0][2]
        parsed_msg = email.message_from_string(raw_msg)
        decoded_subject = str(make_header(decode_header(parsed_msg["Subject"])))
        self.assertIn("Supply Chain", decoded_subject)
        self.assertIn("[MEDIUM]", decoded_subject)
        self.assertIn("DEGRADED", decoded_subject)

    def test_send_email_notification_smtp_auth_error(self):
        mock_server = MagicMock()
        mock_server.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Auth failed")
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "bad-pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "recv@example.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)

        self.assertFalse(res["success"])
        self.assertIn("SMTP Auth failed", res["message"])

    def test_send_email_notification_generic_exception(self):
        mock_smtp_cls = MagicMock(side_effect=ConnectionRefusedError("Connection refused"))

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "recv@example.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)

        self.assertFalse(res["success"])
        self.assertIn("Connection refused", res["message"])

    def test_send_email_notification_starttls_error(self):
        mock_server = MagicMock()
        mock_server.starttls.side_effect = smtplib.SMTPException("TLS error")
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "recv@example.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)

        self.assertFalse(res["success"])
        self.assertIn("TLS error", res["message"])

    def test_send_email_notification_sendmail_error(self):
        mock_server = MagicMock()
        mock_server.sendmail.side_effect = smtplib.SMTPRecipientsRefused({})
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "sender@example.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "pass"),
            patch("tools.email_tools.EMAIL_RECEIVER", "bad@example.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.9)

        self.assertFalse(res["success"])

    def test_send_email_notification_zero_confidence(self):
        html = build_email_html("Dash", "failed", "heal_failed", "Unknown", "fct_orders", 0.0, "low", "Check")
        self.assertIn("0%", html)

    def test_send_email_notification_full_confidence(self):
        html = build_email_html("Dash", "failed", "healed", "Exact match", "fct_orders", 1.0, "high", "Done")
        self.assertIn("100%", html)

    def test_send_email_notification_passes_correct_envelope_addresses(self):
        mock_server = MagicMock()
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "from@test.io"),
            patch("tools.email_tools.EMAIL_PASSWORD", "pw"),
            patch("tools.email_tools.EMAIL_RECEIVER", "to@test.io"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.5)

        args = mock_server.sendmail.call_args[0]
        self.assertEqual(args[0], "from@test.io")
        self.assertEqual(args[1], "to@test.io")

    def test_build_email_html_contains_html_mime_content_sections(self):
        html = build_email_html("Dash", "failed", "healed", "Cause", "fct_orders", 0.5, "high", "Fix")
        self.assertIn("Root Cause Analysis", html)
        self.assertIn("Fix Recommendation", html)
        self.assertIn("dbt Model Rebuilt", html)

    def test_build_email_html_escapes_not_required_for_plain_model_name(self):
        html = build_email_html("Dash", "failed", "healed", "Cause", "fct_supply_chain", 0.5, "high", "Fix")
        self.assertIn("fct_supply_chain", html)

    def test_send_email_notification_default_severity_and_fix(self):
        mock_server = MagicMock()
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_server

        with (
            patch("tools.email_tools.EMAIL_SENDER", "s@e.com"),
            patch("tools.email_tools.EMAIL_PASSWORD", "pw"),
            patch("tools.email_tools.EMAIL_RECEIVER", "r@e.com"),
            patch("tools.email_tools.smtplib.SMTP", mock_smtp_cls),
        ):
            res = send_email_notification("Dash", "failed", "healed", "Cause", "fct_orders", 0.8)

        self.assertTrue(res["success"])
        raw_msg = mock_server.sendmail.call_args[0][2]
        parsed_msg = email.message_from_string(raw_msg)
        decoded_subject = str(make_header(decode_header(parsed_msg["Subject"])))
        self.assertIn("[HIGH]", decoded_subject)


if __name__ == "__main__":
    unittest.main()
