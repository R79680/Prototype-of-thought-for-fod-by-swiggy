# ShareBite — single-tab two-user prototype

A student concept demo with two customer panels in one browser tab, delivery-order matching through the FastAPI backend, and a simulated Community Contribution group.

## Run locally

Requirements: Python 3.10+ and Node.js 20.19+ (or 22.12+).

### Backend (terminal 1)
```bash
cd backend
python -m venv .venv
# Linux/macOS Bash: source .venv/bin/activate
# Linux Fish: source .venv/bin/activate.fish
# Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
API docs: http://localhost:8000/docs

### Frontend (terminal 2)
```bash
cd frontend
npm install
npm run dev
```
Open the Vite URL (normally http://localhost:5173). Both User A and User B appear side by side in this single tab. Each panel has its own restaurant, building, and food selection. To match, choose the same restaurant and building in both panels, then click Search in each. After a match, User A must click **Confirm shared delivery** and User B must accept the invitation popup. Each panel polls the backend independently, so each sees the other user's latest confirmation and the fee updates to ₹15 only after both accept. The shared delivery fee stays at ₹30 per user until both independently accept; only then does it become ₹15 per user. If either user declines, the match is cancelled and the fee remains ₹30.

## Community Contribution demo
Each user can select a pizza and press **Join pizza contribution group**. When both users join the same restaurant group, the prototype displays each food contribution and an illustrative delivery split. The farther delivery address is assigned a higher illustrative delivery share. This community matching state is held in the browser only and is not persisted by the backend.

## Share Delivery confirmation flow
- Each customer confirms their own order independently. One acceptance never confirms the other customer.
- The backend serializes confirmation updates and applies the reduced fee only when both matched orders have `confirmed=1`.
- Declining cancels the shared match for both customers and keeps the original delivery fee.

## Important limitations
- No real payments, restaurant integration, rider GPS, maps, authentication, or real dispatch.
- The community contribution group is a front-end simulation. A production version needs a backend contribution pool, consent and cancellation rules, payment escrow/refunds, fraud prevention, and route-based delivery pricing.
- Current delivery match API matches same restaurant and same building; it does not yet support two addresses 2 km apart. The per-user distance slider is used only for the illustrative community contribution split.
- The demo fee calculations are not live Swiggy prices. This is an independent student concept, not affiliated with Swiggy.

## Review fixes in this build
- User A and User B now have independent restaurant, delivery community, and food selections.
- Starting a new search removes the previous matched pair together, preventing the other panel from being stuck with a one-sided/orphaned match.
- New-order writes are serialized in SQLite to avoid simultaneous searches creating inconsistent matches.
- Declining without a match now returns a clear conflict response.

## Deploy: Render (backend) + Vercel (frontend)

The frontend's production backend URL is in `frontend/.env.production`.

1. Push to GitHub. Render must redeploy the backend with this code.
2. In Vercel, import the repo, set **Root Directory** to `frontend`, and deploy. No environment variable is needed.

The backend accepts any `https://*.vercel.app` address. For a custom domain, add it to `CORS_ORIGINS` on Render.
On Render's free plan the server sleeps when idle and SQLite data is lost on restarts.
