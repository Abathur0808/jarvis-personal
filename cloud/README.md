# JARVIS Cloud experimental

Deploy this directory alone with Vercel FastAPI preset. Set GROQ_API_KEY, GROQ_MODEL (default openai/gpt-oss-120b), and JARVIS_API_TOKEN (random secret). GET /health is public; POST /chat requires Authorization: Bearer <token> and JSON {"message":"Hola"}. No persistent memory, voice, browsing or local PC control yet. latency_ms measures provider round trip, not cold start or client network. Never commit secrets.
