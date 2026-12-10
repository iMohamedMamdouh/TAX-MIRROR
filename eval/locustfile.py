"""Locust load test: realistic chat traffic (no personal data).

    locust -f eval/locustfile.py --headless -u 50 -r 10 -t 60s --host http://localhost:8000
    (run_eval.py --load URL runs this and adds p95 + error rate to the report)

Each simulated user asks a question, answers a clarifying question when one comes back, sometimes asks for the
simplified-regime estimate, and waits 1–3 s between actions like a person would.
"""

import random

from locust import HttpUser, between, task

QUESTIONS = [
    "عندي ورشة صغيرة فيه تسهيلات ليا؟",
    "إيه شروط النظام المبسط؟",
    "آخر ميعاد لتسوية الأوضاع إمتى؟",
    "ما المستندات المطلوبة للنظام المبسط؟",
    "ana 3andy warsha soghayara, el nezam el mobasat yenfa3ny?",
    "What are the conditions of the simplified regime for small businesses?",
    "عايز أقدم الإقرار بتاعي دلوقتي",
    "هدفع كام ضريبة في النظام المبسط؟",
]


class Citizen(HttpUser):
    wait_time = between(1, 3)

    @task(6)
    def ask(self):
        with self.client.post("/api/ask", json={"text": random.choice(QUESTIONS)}, name="/api/ask",
                              catch_response=True) as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return
            a = r.json()
            if len(a.get("suggested_questions", [])) != 3 or not a.get("disclaimer"):
                r.failure("answer contract broken")
                return
        q = a.get("clarifying_question") or {}
        if a["status"] == "clarify" and q.get("fact") and q.get("values"):
            self.client.post("/api/ask", json={"session_id": a["session_id"], "answer": {
                "fact": q["fact"], "value": random.choice(q["values"])}}, name="/api/ask (clarify answer)")

    @task(2)
    def estimate(self):
        turnover = str(random.randrange(10_000, 990_000, 1_000))
        self.client.post("/api/estimate", json={"annual_turnover": turnover, "facts": {"activity_type": "workshop"}},
                         name="/api/estimate")

    @task(1)
    def health(self):
        self.client.get("/health", name="/health")
