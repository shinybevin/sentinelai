import os

from google import genai
from google.genai.types import HttpOptions


class GeminiReporter:

    def __init__(self):

        self.model = os.getenv(
            "REPORTING_MODEL",
            "gemini-3.5-flash-lite",
        )

        self.client = genai.Client(
            http_options=HttpOptions(
                api_version="v1"
            )
        )

    def generate(self, prompt):

        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
        )

        text = response.text or ""

        if not text.strip():
            raise RuntimeError(
                "Gemini Reporting Agent returned empty output"
            )

        return text
