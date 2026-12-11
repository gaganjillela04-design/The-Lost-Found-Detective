# LinkedIn Post Draft

Built **The Lost & Found Detective** for the **PromptWars** challenge—an AI-powered campus Lost & Found platform solving the problem statement of reconnecting misplaced ID cards, electronics, wallets, books, and accessories through a coordinated multi-agent workflow.

Instead of disconnected lost/found logs, five specialized Python/FastAPI agents collaborate end to end:
1. **Intake Agent** extracts structured attributes from photos and descriptions, strips EXIF GPS data, blurs personal ID cards, splits private verification clues, and computes an embedding once.
2. **Matching Agent** runs autonomously on every submission—pre-filtering by category, 14-day window, and campus haversine distance before scoring and explaining matches.
3. **Verification Agent** generates 3 non-leaking ownership questions from hidden details and enforces a 3-attempt lock.
4. **Notification Agent** alerts both parties across match, verification, pickup, and return events.
5. **Recovery Coordinator Agent** assigns the nearest staffed campus desk, issues a one-time pickup code, and enforces the recovery state machine.

Powered by **Google Gemini** (`google-genai`), **FastAPI**, **Supabase** (Postgres + private Storage), and **Vercel** (with full **Google Cloud Run** / **Firestore** / **Vertex AI** support).

Try it live: https://thelostfounddetective.vercel.app
