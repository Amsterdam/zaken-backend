import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from utils.unittest_helpers import get_authenticated_client, get_test_user


@patch("apps.feedback.views.requests.post")
class FeedbackViewTest(APITestCase):
    def setUp(self):
        self.client = get_authenticated_client()
        self.user = get_test_user()
        self.user.first_name = "Fien"
        self.user.save()

    def _post(self, mock_post, **extra):
        data = {
            "feedback": "Knop doet het niet | echt > niet",
            "url": "https://aza.amsterdam.nl/zaken/1?tab=a&b=c",
            "app_name": "AZA",
            "user_agent": "Firefox",
            "screen": "1920x1080",
            **extra,
        }
        response = self.client.post(reverse("feedback"), data, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return json.loads(mock_post.call_args.kwargs["data"])

    def _reply_links(self, body):
        texts = [
            block["text"]["text"]
            for block in body["blocks"]
            if block.get("text", {}).get("text", "").startswith(":email:")
        ]
        if not texts:
            return []
        # Slack-links: <url|label>
        return [part.split("|")[0] for part in texts[0].split("<")[1:]]

    def _mailto(self, link):
        parts = urlsplit(link)
        query = parse_qs(parts.query)
        return parts.path, query["subject"][0], query["body"][0]

    def test_mailto_links_addressed_to_user(self, mock_post):
        links = self._reply_links(self._post(mock_post))

        self.assertEqual(len(links), 2)
        for link in links:
            self.assertTrue(link.startswith("mailto:"))
            self.assertEqual(self._mailto(link)[0], self.user.email)

    def test_mailto_opgelost(self, mock_post):
        opgelost = self._reply_links(self._post(mock_post))[0]

        _, subject, body = self._mailto(opgelost)
        self.assertEqual(subject, "Je melding over AZA is afgehandeld")
        self.assertEqual(
            body,
            "Beste Fien,\r\n\r\n"
            "Bedankt voor je melding over AZA op "
            "https://aza.amsterdam.nl/zaken/1?tab=a&b=c. We hebben ernaar gekeken en het is "
            "inmiddels afgehandeld.\r\n\r\n"
            "Je melding:\r\n\r\n"
            "Knop doet het niet | echt > niet\r\n\r\n"
            "Met vriendelijke groet,\r\n\r\n",
        )

    def test_mailto_vervolgvraag(self, mock_post):
        vervolgvraag = self._reply_links(self._post(mock_post))[1]

        _, subject, body = self._mailto(vervolgvraag)
        self.assertEqual(subject, "Vraag over je melding over AZA")
        self.assertIn(
            "Ik heb nog een vraag over je melding over AZA op "
            "https://aza.amsterdam.nl/zaken/1?tab=a&b=c: ",
            body,
        )

    def test_mailto_is_url_safe(self, mock_post):
        for link in self._reply_links(self._post(mock_post)):
            query = urlsplit(link).query
            for teken in (" ", "\n", "|", ">", "+"):
                self.assertNotIn(teken, query)
            self.assertIn("%20", query)
            self.assertIn("%0D%0A", query)

    def test_lange_melding_ingekort_in_mailto(self, mock_post):
        feedback = "a" * 299 + " " + "b" * 2000

        body = self._post(mock_post, feedback=feedback)

        for link in self._reply_links(body):
            mail = self._mailto(link)[2]
            self.assertIn("\r\n\r\n" + "a" * 299 + "…\r\n\r\nMet vriendelijke", mail)
            self.assertNotIn("b", mail.split("Je melding:")[1])
        # De volledige melding staat wel in Slack.
        self.assertIn("b" * 2000, json.dumps(body))

    def test_slack_tekens_ge_escaped(self, mock_post):
        body = self._post(mock_post, feedback="a < b & c > d", app_name="A&B")
        teksten = [
            veld["text"]
            for block in body["blocks"]
            for veld in [block.get("text", {}), *block.get("fields", [])]
            if veld
        ]

        self.assertIn(":loudspeaker: *Feedback: *\n> a &lt; b &amp; c &gt; d", teksten)
        self.assertIn("*Applicatie:*\n:house: A&amp;B", teksten)

    def test_aanhef_zonder_voornaam(self, mock_post):
        self.user.first_name = ""
        self.user.save()

        opgelost = self._reply_links(self._post(mock_post))[0]

        self.assertTrue(self._mailto(opgelost)[2].startswith("Beste,\r\n"))

    def test_zonder_user_agent_en_scherm(self, mock_post):
        data = {
            "feedback": "Test",
            "url": "https://aza.amsterdam.nl",
        }
        response = self.client.post(reverse("feedback"), data, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
