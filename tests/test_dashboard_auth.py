import os
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


APP_FILE = Path(__file__).resolve().parents[1] / "app.py"


class DashboardAuthenticationTests(unittest.TestCase):
    def run_app(self):
        return AppTest.from_file(str(APP_FILE)).run(timeout=10)

    def test_dashboard_stays_locked_when_credentials_are_not_configured(self):
        incomplete_credentials = (
            {"DASHBOARD_USERNAME": "", "DASHBOARD_ID_NUMBER": "123456"},
            {"DASHBOARD_USERNAME": "admin", "DASHBOARD_ID_NUMBER": ""},
        )
        for credentials in incomplete_credentials:
            with self.subTest(credentials=credentials):
                with patch.dict(os.environ, credentials):
                    app = self.run_app()

                self.assertTrue(
                    any("DASHBOARD_USERNAME" in item.value for item in app.error)
                )
                self.assertEqual(len(app.text_input), 0)
                self.assertEqual(len(app.radio), 0)

    def test_incorrect_id_number_does_not_unlock_dashboard(self):
        with patch.dict(
            os.environ,
            {
                "DASHBOARD_USERNAME": "admin",
                "DASHBOARD_ID_NUMBER": "123456",
            },
        ):
            app = self.run_app()
            app.text_input[0].set_value("admin")
            app.text_input[1].set_value("incorrect-id")
            app.button[0].click().run(timeout=10)

        self.assertTrue(
            any("Incorrect username or ID number" in item.value for item in app.error)
        )
        self.assertEqual(len(app.radio), 0)

    def test_correct_credentials_unlock_dashboard_and_show_logout(self):
        with patch.dict(
            os.environ,
            {
                "DASHBOARD_USERNAME": "admin",
                "DASHBOARD_ID_NUMBER": "123456",
            },
        ):
            app = self.run_app()
            app.text_input[0].set_value("admin")
            app.text_input[1].set_value("123456")
            app.button[0].click().run(timeout=10)

        self.assertFalse(app.exception)
        self.assertEqual(app.radio[0].value, "Dashboard")
        self.assertTrue(any(button.label == "Log out" for button in app.button))


if __name__ == "__main__":
    unittest.main()
