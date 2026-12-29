# FUN GAMES

A real-time multiplayer gaming website built with React, Django Channels, PostgreSQL, Redis, and Vite.

## Current implementation

- Responsive FUN GAMES home page
- Guest player sessions
- Private room creation, key joining, room-name search, and invitation URLs
- Real-time lobby via Django Channels WebSockets
- Host start/rematch controls and host transfer
- Independent shuffled 1–25 BINGO cards for every player
- Server-synchronized countdown and random first-player selection
- Circular turn-based number calling synchronized through the backend
- Shared called-number markings and announcement history
- Server-validated five-point scoring (one point per distinct completed line) and game-end screen
- PostgreSQL and Redis Docker Compose services
- SQLite development fallback

## Run locally

1. Start the frontend:

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1
```

2. Start the backend:

```powershell
cd backend
python manage.py migrate
python -m daphne -b 127.0.0.1 -p 8008 config.asgi:application
```

Open `http://127.0.0.1:5177`. Each player gets a different shuffled board
containing 1-25. Any player can call an unannounced number by selecting it;
the server broadcasts and marks it on every board. The first player to
complete five distinct horizontal, vertical, or diagonal lines earns five
points and wins. Each player's point total is synchronized to every player.

## Production deployment

The frontend and Django backend must both be deployed. Production defaults to
the configured Render backend; for another backend, set the frontend's
`VITE_API_URL` build environment variable to its API URL, including `/api`
(for example, `https://<your-backend>.onrender.com/api`), then rebuild and
redeploy the frontend. The frontend uses that backend host for both HTTP
requests and room WebSockets. In local development, leaving it unset uses
`/api` and the Vite proxy to Django.
The Django backend responds to `/` and `/api/health/` with a health status for
hosting-platform checks.

## PostgreSQL and Redis

```powershell
docker compose up -d
```

Set these environment variables in `backend/.env`:

```text
POSTGRES_DB=fun_games
POSTGRES_USER=fun_games
POSTGRES_PASSWORD=fun_games
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
USE_REDIS=true
REDIS_URL=redis://127.0.0.1:6379/0
DJANGO_SECRET_KEY=replace-in-production
```

## Test commands

```powershell
cd backend
python manage.py test core
python manage.py check
cd ..\frontend
npm run build
```
