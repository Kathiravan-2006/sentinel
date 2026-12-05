# 3-minute demo script

## Before you go on stage (10 minutes earlier)

1. `docker compose up -d` and start Sentinel (locally or the cloud VM). Open the dashboard full screen, voice **on**.
2. **Teach the knowledge base:** click **Crash payments** twice, waiting for ✅ each time (about 15 s each).
   Now Sentinel "has seen it" and will skip the AI on stage.
3. Make sure orders is on **v1** and has **1** container (Demo panel). Wait until "ALL SYSTEMS NOMINAL".
4. Have the cloud URL open in a second tab (or on a phone) to prove the cloud deployment.

## On stage

| Time | Do | Say |
|---|---|---|
| 0:00-0:20 | Show the dashboard | "Engineers spend hours on incidents: detect, investigate, fix, check. Sentinel does all four by itself. Three real microservices run here: frontend calls orders, orders calls payments. Four AI agents watch them: Watcher, Investigator, Healer, Verifier." |
| 0:20-0:55 | **Memory leak in orders** | "I've injected a memory leak. Watch the orders card: Sentinel fits a trend line and predicts *memory will hit 300 MB in 15 seconds*. That's a **predicted** incident; the container hasn't failed yet. Gemini reads the logs, finds the cache leak with evidence, and the Healer restarts orders **before** it crashes. The Verifier confirms." (Approve if asked) |
| 0:55-1:35 | **Crash payments** | "Now a real crash. Payments dies, and orders and frontend start failing too: three alerts. Look at the dependency map: Sentinel correlated them into **one** incident, marked payments as the **root cause** and the others as victims, and heals only payments. And because the knowledge base has seen this before ('seen 2 times, restart worked 2/2'), it **skipped the AI call**: faster and cheaper. Recovered in under 10 seconds, all three verified." |
| 1:35-2:15 | **Deploy buggy orders v2** | "A developer ships version 2 of orders with a bug. Errors jump to 45 %. Sentinel notices the errors started right after a deploy, classifies it as a **bad deploy**, and recommends a **rollback** to v1. Rollback is a sensitive action, so a human approves." Click **Approve**. "Back on v1, errors zero, verified." |
| 2:15-2:40 | **Traffic surge** (start it during the previous step if time is short) | "Black-Friday traffic: 15 times normal. Orders is overloaded; Sentinel **scales it out to 3 containers** and the load per container drops. When the surge ends, the cost panel recommends scaling back, with one click." |
| 2:40-3:00 | Open an incident → **Save as PDF**; show the Cost panel; ask Sentinel by voice "What happened today?" | "Every incident has a full timeline, evidence, AI self-check and a downloadable report. Everything is stored in SQLite, so Sentinel learns. It's deployed on Google Cloud, here's the live URL. Sentinel doesn't just monitor systems, it makes them resilient." |

**If Gemini is slow or the quota is hit:** say "Sentinel falls back to a cheaper model, then to its rules engine, so
operations never stop." The header shows the mode. In rules mode, click **Approve** when asked.

**If something gets stuck:** `docker compose up -d` and `docker compose --profile scale up -d --scale orders-replica=0 orders-replica`.

## ShopEase store demo (the customer's view, about 1 minute)

ShopEase is a small online store served by the **frontend** service. When a customer clicks **Buy now**,
the order really travels **frontend → orders → payments**, the same chain Sentinel watches.
So when payments breaks, real customers see "Payment failed", and when Sentinel heals it, orders work again.

**Setup:** open two browser windows side by side:
left = ShopEase at **http://localhost:8001/shop**, right = Sentinel dashboard at **http://localhost:9000**.

| Do | Say |
|---|---|
| Click **Buy now** in ShopEase. A green box appears: "Order placed successfully!" | "This is our store. A customer buys headphones; the order goes through orders and payments. All green." |
| Tick **Keep ordering every 2 s**. Little green squares start to fill the bar. | "Now customers are ordering continuously." |
| On the Sentinel dashboard, click **Crash payments**. | "Payments just crashed." |
| ShopEase turns red: banner "Payments is down", checkout shows "❌ Payment failed", red squares appear. | "Customers can't pay. This is lost revenue every second." |
| Sentinel detects, finds payments as the root cause and restarts it (about 10 s). | "Sentinel found the root cause and healed it by itself. No engineer woke up." |
| ShopEase turns green again: banner "All systems operational", green squares return. | "Customers are buying again. The red strip in the order bar is the whole outage: seconds, not hours." |

**Optional:** **Deploy buggy orders v2** shows "Order could not be placed (error in the new orders release)" for about
half the orders until Sentinel rolls back. **Memory leak in orders** makes checkouts slow (yellow "payment was slow").

## Judge question: "Does this work for any store, like Amazon or Zepto?"

Yes, the idea is the same for any product. Sentinel does not care what the app sells; it watches **services**.
Any app built from services (store, food delivery, banking) can be watched if each service has a `/health` and a
`/metrics` endpoint and is listed in `sentinel-core/config.py` (`SERVICES` and `DEPENDS_ON`).
ShopEase is just our sample company. Sentinel cannot watch the real Amazon or Zepto websites, because healing needs
access to the company's own servers; a company like that would run Sentinel inside its own cloud
(for example on Kubernetes instead of Docker Compose).

## Judge Q&A cheat sheet

- **How is AI used?** Statistics for detection/prediction (fast, free); Gemini for root cause with evidence;
  knowledge base to skip Gemini on known problems; self-check + guardrails before acting.
- **How do you evaluate the AI?** Evidence must be found in the real logs/metrics; root must be inside the incident;
  agreement with rules; and the Verifier measures whether the fix actually worked, so each fix has a success rate.
- **Safety?** Allow-listed actions only, confidence threshold 80, risky actions need human approval, root-only healing,
  fallback strategies, full audit trail.
- **Why SQLite?** Zero setup and persistent; for production, Postgres/Cloud SQL.
- **Scale beyond the demo?** Same agents against the Kubernetes API (rollout undo, HPA), one Watcher per cluster.

## Slides (6 slides)

1. **Title:** SENTINEL: AI that detects, diagnoses, heals and verifies. Team names.
2. **Problem:** alerts need humans, MTTR is high, cascades hide root causes (one picture of three red services).
3. **Solution:** the 4 agents loop (Watcher → Investigator → Healer → Verifier) + knowledge base.
4. **Architecture:** the mermaid diagram from `docs/ARCHITECTURE.md` (paste it into https://mermaid.live and export PNG).
5. **AI and safety:** statistical layer, Gemini RCA, self-check, guardrails, human approval, cost savings numbers from the Cost panel.
6. **Results:** screenshot of the dashboard with numbers (incidents healed, predicted early, alerts correlated,
   AI calls saved, average recovery time from the knowledge base) + cloud URL + "what's next" (Kubernetes, Slack alerts).

## Recording the demo video

- Windows: press **Win + Alt + R** (Xbox Game Bar) to record the browser window, or use OBS Studio.
- Record the 3-minute script above in one take; turn voice on so the JARVIS lines are in the recording.
- Keep the browser at 100-110 % zoom on a 1080p screen so the dependency map and agents are readable.
