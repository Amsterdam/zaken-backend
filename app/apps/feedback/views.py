import json
from urllib.parse import quote

import requests
from django.conf import settings
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from .serializers import FeedbackSerializer

# Het citaat in de mailto houden we kort: Slack accepteert maximaal 3000 tekens
# per tekstblok en klassieke Outlook kapt lange mailto-links af.
MAILTO_CITAAT_MAX_TEKENS = 300
AFSLUITING = "\r\n\r\nMet vriendelijke groet,\r\n\r\n"


def slack_escape(tekst):
    # Slack mrkdwn: &, < en > zijn stuurtekens en moeten ge-escaped worden.
    return tekst.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class FeedbackViewset(GenericAPIView):
    serializer_class = FeedbackSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(
            data=request.data, context={"request": request}
        )
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data
        body = self._create_slack_message_body(data)
        response = requests.post(
            settings.SLACK_WEBHOOK_URL,
            data=json.dumps(body),
            headers={"Content-Type": "application/json"},
        )
        response.raise_for_status()
        return Response(status=status.HTTP_200_OK)

    def _create_slack_message_body(self, data):
        return {
            "blocks": [
                *self._header_blocks(data),
                *self._reply_blocks(data),
                {"type": "divider"},
            ]
        }

    def _header_blocks(self, data):
        return [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": ":rocket: Nieuwe feedback ontvangen! ",
                },
            },
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*Applicatie:*\n:house: {slack_escape(data['app_name'])}",
                    },
                    {"type": "mrkdwn", "text": f"*E-mail:*\n {data['user'].email}"},
                ],
            },
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*User-Agent:*\n `{slack_escape(data.get('user_agent', '-'))}`",
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Schermgrootte:*\n `{slack_escape(data.get('screen', '-'))}`",
                    },
                ],
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*URL:*\n <{data['url']}>"},
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":loudspeaker: *Feedback: *\n> {slack_escape(data['feedback'])}",
                },
            },
        ]

    def _reply_blocks(self, data):
        # Mailto-links om de melder direct vanuit Slack te antwoorden.
        email = data["user"].email
        if not email:
            return []
        app_name = data["app_name"]
        first_name = data["user"].first_name
        aanhef = f"Beste {first_name}," if first_name else "Beste,"
        feedback = data["feedback"]
        if len(feedback) > MAILTO_CITAAT_MAX_TEKENS:
            feedback = feedback[:MAILTO_CITAAT_MAX_TEKENS].rstrip() + "…"
        citaat = f"\r\n\r\nJe melding:\r\n\r\n{feedback}"
        opgelost = self._mailto(
            email,
            f"Je melding over {app_name} is afgehandeld",
            f"{aanhef}\r\n\r\nBedankt voor je melding over {app_name} op {data['url']}. "
            f"We hebben ernaar gekeken en het is inmiddels afgehandeld.{citaat}"
            f"{AFSLUITING}",
        )
        vervolgvraag = self._mailto(
            email,
            f"Vraag over je melding over {app_name}",
            f"{aanhef}\r\n\r\nIk heb nog een vraag over je melding over {app_name} "
            f"op {data['url']}: {citaat}{AFSLUITING}",
        )
        return [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f":email: *Reageren:*\n<{opgelost}|Melding opgelost>"
                        f"  |  <{vervolgvraag}|Vervolgvraag>"
                    ),
                },
            }
        ]

    def _mailto(self, email, subject, body):
        # Volledig URL-encoden (zoals encodeURIComponent): spaties als %20 voor
        # Outlook, en | en > zouden anders de Slack-link breken.
        return (
            f"mailto:{quote(email, safe='@')}"
            f"?subject={quote(subject, safe='')}&body={quote(body, safe='')}"
        )
