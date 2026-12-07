# 📜 Mission 02: The Hidden Scroll

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-4479A1?style=for-the-badge&logo=mysql&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white)

> **A Japanese-inspired Hackathon Submission & Judging Platform where teams forge project submissions as Mission Scrolls, stamp them with a cryptographic Hanko seal, and have them evaluated inside a traditional Review Chamber.**

---

## ✨ Overview

**Mission 02: The Hidden Scroll** reimagines the hackathon experience—from team formation and project submission to rubric-based judging and leaderboard rankings. Teams register as **Clans** with selectable *Kamon* crests, draft and attach decks/repos to their **Mission Scroll**, lock their final entry with a **Hanko Seal**, and submit their craft to judges inside the **Review Chamber**.

### 🎨 Visual Design Direction
* **Color Palette:** Ink Black (`#0D0E11`), Charcoal Slate (`#16181D`), Washi Parchment (`#F3ECE0`), Crimson Hanko (`#B8292F`), and Muted Gold (`#C5A059`)
* **Motifs & Atmosphere:** Japanese geometric lattice patterns (*Asanoha* / *Seigaiha*), custom clan emblems (*Kamon*), interactive crimson *Hanko* seal stamps, clean typography, and smooth scroll-unrolling transitions

---

## 🚀 Key Features

* **🔐 Role-Based Authentication (JWT):** Secure registration and login with bcrypt password hashing and role guards (`participant`, `judge`, `admin`).
* **🛡️ Clan (Team) Management:** Create teams with a chosen competition track and *Kamon* symbol, or join existing clans via auto-generated 6-character invite codes.
* **📜 Mission Scroll Submissions:** Draft and update project metadata (title, tagline, description, tech stack, GitHub repository URL, and live demo link).
* **📎 Document & Deck Uploads:** Attach pitch decks or supporting documentation (`.pdf`, `.ppt`, `.pptx`, `.doc`, `.docx`, `.md`, `.txt`, `.zip` up to 15 MB).
* **💮 Cryptographic Hanko Sealing:** Finalize submissions with a tamper-evident `HANKO-...` verification hash that locks edits prior to judging.
* **⚖️ The Review Chamber *(Phase 3)*:** Judge assignment queue, unrolled scroll inspection, weighted custom rubrics, and structured feedback.
* **🏆 Hall of Honor *(Phase 4)*:** Weighted multi-judge score aggregation, track filtering, and final podium standings.

---

## 🛠️ Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend Framework** | FastAPI, Uvicorn |
| **ORM & Validation** | SQLAlchemy 2.0, Pydantic v2, Pydantic Settings |
| **Database** | MySQL 8.0+ (`PyMySQL`) |
| **Security & Auth** | JWT (`python-jose`), `passlib[bcrypt]` |
| **Frontend *(Planned)*** | React, Vite, Tailwind CSS |

---

## 📂 Repository Structure

```text
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI entry point, CORS, static mounts & default rubric seeding
│   ├── config.py                # Environment configuration & JWT settings
│   ├── database.py              # SQLAlchemy engine & session dependency
│   ├── models.py                # Relational models (Users, Teams, Submissions, Rubrics, Evaluations)
│   ├── schemas.py               # Pydantic request & response schemas
│   ├── auth.py                  # Password hashing, JWT encoding/decoding & RBAC dependencies
│   └── routers/
│       ├── __init__.py
│       ├── auth.py              # /api/auth endpoints (register, login, me)
│       ├── teams.py             # /api/teams endpoints (create, join, mine)
│       └── submissions.py       # /api/submissions endpoints (upsert, upload, seal, list)
├── uploads/
│   └── scroll_docs/             # Uploaded presentation decks and supporting files (gitignored)
├── .env.example                 # Template for required environment variables
├── .gitignore
└── README.md
```

---

## ⚙️ Local Setup & Installation

### 1. Prerequisites
* **Python** 3.10 or higher
* **MySQL Server** 8.0 or higher

### 2. Clone the Repository
```bash
git clone https://github.com/<your-username>/<your-repo-name>.git
cd <your-repo-name>
```

### 3. Create a Virtual Environment & Install Dependencies
```bash
python -m venv .venv

# Windows (Git Bash)
source .venv/Scripts/activate

# macOS / Linux
source .venv/bin/activate

pip install fastapi "uvicorn[standard]" sqlalchemy pydantic pydantic-settings "python-jose[cryptography]" "passlib[bcrypt]" "bcrypt==4.0.1" python-multipart email-validator pymysql
```

### 4. Configure MySQL & Environment Variables
Create the MySQL database:
```sql
CREATE DATABASE hidden_scroll CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

Create a `.env` file in the project root:
```env
DATABASE_URL=mysql+pymysql://root:YOUR_MYSQL_PASSWORD@localhost:3306/hidden_scroll
SECRET_KEY=replace-with-a-long-random-secret-key
```

### 5. Start the API Server
```bash
uvicorn app.main:app --reload
```

Once started, explore the interactive API documentation at:
* **Swagger UI:** `http://127.0.0.1:8000/docs`
* **ReDoc:** `http://127.0.0.1:8000/redoc`
* **Health Check:** `http://127.0.0.1:8000/api/health`

---

## 📡 API Reference

### Authentication (`/api/auth`)
| Method | Endpoint | Description | Access |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/auth/register` | Register a new `participant` or `judge` account | Public |
| `POST` | `/api/auth/login` | Authenticate credentials and receive a JWT bearer token | Public |
| `GET` | `/api/auth/me` | Retrieve the current authenticated user's profile | Authenticated |

### Clans / Teams (`/api/teams`)
| Method | Endpoint | Description | Access |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/teams` | Create a new clan team with track & *Kamon* symbol | Authenticated |
| `POST` | `/api/teams/join` | Join an existing clan using a 6-character invite code | Authenticated |
| `GET` | `/api/teams/mine` | Retrieve all clans the current user belongs to | Authenticated |

### Mission Scrolls (`/api/submissions`)
| Method | Endpoint | Description | Access |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/submissions` | Create or update a draft Mission Scroll for a team | Team Member |
| `POST` | `/api/submissions/{id}/document` | Upload a pitch deck or supporting file (max 15 MB) | Team Member |
| `POST` | `/api/submissions/{id}/seal` | Seal and lock the submission with a `HANKO-...` stamp | Team Member |
| `GET` | `/api/submissions` | List sealed scrolls (plus drafts for your own team) | Authenticated |

---

## 🗺️ Roadmap

- [x] **Phase 1:** Authentication, JWT security, RBAC, and MySQL relational database schema
- [x] **Phase 2:** Clan team management, Mission Scroll drafts, file uploads, and *Hanko* sealing
- [ ] **Phase 3:** The Review Chamber (judge assignments, custom rubric scoring, and feedback)
- [ ] **Phase 4:** Hall of Honor leaderboard aggregation & Japanese-themed React frontend

---

## 📄 License

Distributed under the MIT License. See `LICENSE` for more information.